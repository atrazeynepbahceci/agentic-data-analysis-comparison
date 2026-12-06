from __future__ import annotations

from dataclasses import dataclass


@dataclass
class UsageMeter:
    """Adds up the token usage LangChain reports on every model reply (provider-agnostic)."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    unknown_calls: int = 0  # replies that carried no usage data

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def add(self, usage) -> tuple[int, int] | None:
        """Record one model call; returns its (input, output) tokens, or None if unknown."""
        self.calls += 1
        if not usage:
            self.unknown_calls += 1
            return None
        tokens_in = int(usage.get("input_tokens") or 0)
        tokens_out = int(usage.get("output_tokens") or 0)
        self.input_tokens += tokens_in
        self.output_tokens += tokens_out
        return tokens_in, tokens_out

    def absorb(self, other: UsageMeter) -> None:
        """Add another meter's counts to this one (e.g. one production line's into the run total)."""
        self.calls += other.calls
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.unknown_calls += other.unknown_calls

    def summary(self) -> str:
        if self.unknown_calls == self.calls:
            return f"tokens: unknown ({self.calls} LLM calls; the provider returned no usage data)"
        text = (
            f"tokens: {self.input_tokens:,} in / {self.output_tokens:,} out "
            f"({self.total_tokens:,} total) over {self.calls} LLM calls"
        )
        if self.unknown_calls:
            text += f"; {self.unknown_calls} calls reported no usage"
        return text

    def footer(self) -> str:
        if self.unknown_calls == self.calls:
            return f"LLM token kullanımı: bilinmiyor ({self.calls} çağrı; sağlayıcı kullanım bilgisi döndürmedi)"
        text = (
            f"LLM token kullanımı: {self.input_tokens:,} girdi / {self.output_tokens:,} çıktı "
            f"(toplam {self.total_tokens:,}), {self.calls} çağrı"
        )
        if self.unknown_calls:
            text += f"; {self.unknown_calls} çağrıda kullanım bilgisi yok"
        return text
