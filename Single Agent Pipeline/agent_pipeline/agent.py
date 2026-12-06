from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from agent_pipeline.llm import note_model_version
from agent_pipeline.scope import Scope
from agent_pipeline.tools.errors import ToolError

logger = logging.getLogger(__name__)

NUDGE = "Henüz rapor yazılmadı. Yeterli kanıt varsa write_report ile raporu yaz; değilse sorgulamaya devam et."
CUT_OFF_MSG = "Araç çağrısı geçersiz veya token limitinde kesildi, çalıştırılmadı. Daha kısa tut (örn. raporu kısalt) ve tekrar dene."
LIMIT_MSG = "İterasyon limitine ulaşıldı. Eldeki bulgularla şimdi write_report ile raporu yaz; hedefteki çıktı biçimine uy; biçim tarif edilmemişse eksikleri sınırlamalar bölümünde belirt."

# After the iteration limit the report is forced; a rejected report (content or format check) gets another
# forced attempt with the rejection in the history, so a fixable paragraph is rewritten instead of lost.
FORCED_ATTEMPTS = 3

# finish_reason spellings of Gemini ("MAX_TOKENS", "MALFORMED_FUNCTION_CALL"), Anthropic
# ("max_tokens") and OpenAI ("length"). Gemini returns no parts at all when it is cut off
# while writing a tool call, so a cut-off reply can also arrive without any tool call.
_CUT_OFF_REASONS = {"MAX_TOKENS", "MALFORMED_FUNCTION_CALL", "max_tokens", "length"}


class AgentError(Exception):
    pass


class DeadlineExceeded(AgentError):
    """The time limit (e.g. of a production line) ran out; no further LLM call is made."""


@dataclass(frozen=True)
class AgentResult:
    report_path: Path
    iterations: int


def build_system_prompt(scope: Scope, max_bytes: int, query_timeout: float | None = None) -> str:
    time_limit = (
        f"Her sorgu en fazla {query_timeout:.0f} saniye çalışabilir, aşarsa iptal edilir: tabloyu kendisiyle "
        "JOIN etme, çapraz JOIN ve büyük UNNEST patlamalarından kaçın; önce filtrele ve topla, sonra birleştir.\n"
        if query_timeout
        else ""
    )
    return (
        "Sen bir veri analistisin. BigQuery'de aşağıdaki kapsamda kullanıcının hedefini araştırırsın:\n"
        f"{scope.describe()}\n"
        "Yalnızca bu kapsamdaki tablolara erişebilirsin; kapsam dışı bir tabloya dokunan sorgu reddedilir.\n"
        "Önce list_tables ile tabloları (dataset.tablo adıyla) gör ve get_schema'ya aynı adı ver; "
        "queryable=false işaretli tablolar sorgulanamaz, onları sorgulama. Kolon adları ve tipleri için "
        "yalnızca get_schema kullan; INFORMATION_SCHEMA sorgulama (kapsam dışıdır, sorgu reddedilir). Sonra "
        "run_query ile hedefe yönelik SELECT sorguları çalıştır. SQL'de tabloları `proje.dataset.tablo` "
        "biçiminde yaz.\n"
        f"Her sorgu en fazla {max_bytes:,} byte tarayabilir: gereksiz kolon ve geniş taramalardan "
        "kaçın, filtre ve LIMIT kullan. Sorgu hata verirse düzeltip tekrar dene.\n"
        + time_limit +
        "Yalnızca sorgu sonuçlarının desteklediği iddiaları yaz.\n"
        "Yeterli kanıt toplayınca write_report ile raporu yaz; write_report çağrısı analizi bitirir. "
        "Hedefte çıktı biçimi tarif ediliyorsa (dil, paragraf sayısı, başlık kullanılıp kullanılmayacağı gibi) "
        "raporu aynen o biçimde yaz ve kendi başlığını, özetini ya da sınırlamalar bölümünü ekleme. "
        "Hedef biçim tarif etmiyorsa Türkçe bir Markdown raporu yaz: başlık, hedef, özet, bulgular "
        "(her biri destekleyen tablo ve çalıştırılan SQL ile), sınırlamalar."
    )


class Agent:
    def __init__(
        self,
        llm,
        toolbox,
        *,
        system: str,
        max_iterations: int,
        log: Callable[[str], None] = lambda m: None,
        usage=None,
        verbose: bool = False,
        deadline: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        if max_iterations < 1:
            raise ValueError("max_iterations must be >= 1")
        self.llm = llm
        self.toolbox = toolbox
        self.system = system
        self.max_iterations = max_iterations
        self.log = log
        self.usage = usage  # UsageMeter (optional)
        self.verbose = verbose
        self.deadline = deadline  # a clock() reading; None = no limit
        self.clock = clock

    def run(self, goal: str) -> AgentResult:
        messages: list = [SystemMessage(self.system), HumanMessage(goal)]
        runner = self.llm.bind_tools(self.toolbox.tools)
        logger.info("agent started (max %d iterations, %d chars of goal)", self.max_iterations, len(goal))
        for i in range(1, self.max_iterations + 1):
            logger.debug("iteration %d", i)
            ai = self._invoke(runner, messages)
            answered = self._handle(ai, messages)
            if self.toolbox.report_path:
                logger.info("agent finished after %d iterations", i)
                return AgentResult(self.toolbox.report_path, i)
            if not answered:
                cut_off = ai.response_metadata.get("finish_reason") in _CUT_OFF_REASONS
                logger.warning("iteration %d: the model made no tool call (%s)", i, "cut off at the token limit" if cut_off else "nudged to continue")
                messages.append(HumanMessage(CUT_OFF_MSG if cut_off else NUDGE))

        logger.warning("iteration limit (%d) reached; forcing write_report", self.max_iterations)
        messages.append(HumanMessage(LIMIT_MSG))
        forced = self.llm.bind_tools(self.toolbox.tools, tool_choice="write_report")
        for attempt in range(1, FORCED_ATTEMPTS + 1):
            ai = self._invoke(forced, messages)
            self._handle(ai, messages)
            if self.toolbox.report_path:
                return AgentResult(self.toolbox.report_path, self.max_iterations + attempt)
            logger.warning("forced write_report attempt %d of %d wrote no report", attempt, FORCED_ATTEMPTS)
        logger.error("no report after %d forced write_report attempts", FORCED_ATTEMPTS)
        raise AgentError("agent did not write a report even after the iteration limit was reached")

    def _invoke(self, runner, messages: list) -> AIMessage:
        if self.deadline is not None and self.clock() >= self.deadline:
            logger.warning("time limit reached; no further LLM call")
            raise DeadlineExceeded("time limit reached before the analysis was finished")
        start = time.monotonic()
        try:
            ai = runner.invoke(messages)
        except Exception as e:
            logger.error("LLM call failed after %.1fs: %s: %s", time.monotonic() - start, type(e).__name__, e)
            raise AgentError(f"LLM call failed: {type(e).__name__}: {e}") from e
        note_model_version(ai)
        logger.info(
            "LLM call took %.1fs (finish_reason=%s, %d tool calls)",
            time.monotonic() - start, ai.response_metadata.get("finish_reason"), len(ai.tool_calls),
        )
        if self.usage is not None:
            delta = self.usage.add(ai.usage_metadata)
            if self.verbose:
                self.log(f"  tokens: +{delta[0]:,} in / {delta[1]:,} out" if delta else "  tokens: n/a")
        return ai

    def _handle(self, ai: AIMessage, messages: list) -> bool:
        """Append the reply and answer its tool calls; True if it contained any."""
        if not ai.tool_calls and not ai.invalid_tool_calls and not ai.content:
            return False  # empty turn: keep it out of the history
        # Keep the model's own message untouched: Gemini 3 needs its thought signatures back.
        messages.append(ai)
        cut_off = ai.response_metadata.get("finish_reason") in _CUT_OFF_REASONS
        for call in ai.tool_calls:
            call_id = call["id"] or call["name"]
            if cut_off:
                self.log(f"  ! {call['name']} cut off at the token limit")
                messages.append(ToolMessage(content=CUT_OFF_MSG, tool_call_id=call_id, name=call["name"], status="error"))
                continue
            self.log(f"→ {call['name']}")
            started = time.monotonic()
            try:
                output = self.toolbox.call(call["name"], call["args"])
                logger.debug("tool %s ok in %.1fs (%d chars)", call["name"], time.monotonic() - started, len(output))
                messages.append(ToolMessage(content=output, tool_call_id=call_id, name=call["name"]))
            except ToolError as e:
                logger.warning("tool %s failed after %.1fs: %s", call["name"], time.monotonic() - started, e)
                self.log(f"  ! {e}")
                messages.append(ToolMessage(content=str(e), tool_call_id=call_id, name=call["name"], status="error"))
        for call in ai.invalid_tool_calls:
            name = call.get("name") or "unknown"
            self.log(f"  ! {name} call was invalid")
            messages.append(ToolMessage(content=CUT_OFF_MSG, tool_call_id=call.get("id") or name, name=name, status="error"))
        return bool(ai.tool_calls or ai.invalid_tool_calls)
