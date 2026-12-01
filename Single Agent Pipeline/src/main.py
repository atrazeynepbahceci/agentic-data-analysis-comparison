#!/usr/bin/env python3

from config import config
from datetime import datetime, date
import google.generativeai as genai
from google.cloud import bigquery
import json
from langchain_community.agent_toolkits import SQLDatabaseToolkit
from langchain_community.utilities import SQLDatabase
from langchain_experimental.tools import PythonREPLTool
from langgraph.graph import START, END, StateGraph
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.prebuilt import create_react_agent
from langchain.agents import create_tool_calling_agent, AgentExecutor
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import Tool
from llm_prompts import get_prompts
import logging
from logger import setup_logging
from multiprocess import Pool
import os
import re
from sqlalchemy import create_engine, inspect
import time
from typing import Dict, Any, TypedDict, Literal
from token_callbacks import TokenUsageCallbackHandler


# -------------------------
# State definitions
# -------------------------
class State(TypedDict):
    question: str
    node_1_instructions_discard_result: str
    node_1_instructions_cutoff_result: str
    node_1_instructions_weightdev_result: str
    node_2_codegeneration_discard_result: str
    node_2_codegeneration_cutoff_result: str
    node_2_codegeneration_weightdev_result: str
    node_3_codeexecution_discard_result: str
    node_3_codeexecution_cutoff_result: str
    node_3_codeexecution_weightdev_result: str
    node_4_insights_result: str
    node_5_format_result: str
    error_discard: str
    error_cutoff: str
    error_weightdev: str
    retries_discard: int
    retries_cutoff: int
    retries_weightdev: int
    discard_done: bool
    cutoff_done: bool
    weightdev_done: bool


# -------------------------
# Utilities
# -------------------------
def get_sqlalchemy_url() -> str:
    if not config.DATABASE_URL:
        raise ValueError("DATABASE_URL environment variable is not set")
    if config.DATABASE_URL.startswith("jdbc:"):
        if "sqlite" in config.DATABASE_URL:
            path = config.DATABASE_URL.split("jdbc:sqlite:")[-1]
            return f"sqlite:///{path}"
        raise ValueError(f"Unsupported JDBC URL format: {config.DATABASE_URL}")
    return config.DATABASE_URL


genai.configure(api_key=config.GENAI_API_KEY)

llm_2_5pro = ChatGoogleGenerativeAI(
    model="gemini-flash-lite-latest",
    temperature=0,
    top_p=1,
    google_api_key=config.GENAI_API_KEY
)

llm_flash = ChatGoogleGenerativeAI(
    model="gemini-pro-latest",
    temperature=0,
    top_p=1,
    google_api_key=config.GENAI_API_KEY
)


# -------------------------
# Agentic workflow
# -------------------------
class MyAgent:
    
    def __init__(self, production_line_id: str):
        self.production_line_id = production_line_id
        self.logger = logging.getLogger(f"production_line_{production_line_id}")
        self.logger.info(f"Initializing agent for production line {production_line_id}")
        
        # Initialize global token tracker
        self.global_token_tracker = {
            "node_1_discard": {"prompt": 0, "completion": 0, "total": 0, "calls": 0},
            "node_1_cutoff": {"prompt": 0, "completion": 0, "total": 0, "calls": 0},
            "node_1_weightdev": {"prompt": 0, "completion": 0, "total": 0, "calls": 0},
            "node_2_discard": {"prompt": 0, "completion": 0, "total": 0, "calls": 0},
            "node_2_cutoff": {"prompt": 0, "completion": 0, "total": 0, "calls": 0},
            "node_2_weightdev": {"prompt": 0, "completion": 0, "total": 0, "calls": 0},
            "node_3_discard": {"prompt": 0, "completion": 0, "total": 0, "calls": 0},
            "node_3_cutoff": {"prompt": 0, "completion": 0, "total": 0, "calls": 0},
            "node_3_weightdev": {"prompt": 0, "completion": 0, "total": 0, "calls": 0},
            "node_4_insights": {"prompt": 0, "completion": 0, "total": 0, "calls": 0},
            "node_5_format": {"prompt": 0, "completion": 0, "total": 0, "calls": 0},
        }
        
        # Get prompts
        (self.n1_discard_prompts, self.n1_cutoff_prompts, self.n1_weightdev_prompts,
         self.n2_discard_prompts, self.n2_cutoff_prompts, self.n2_weightdev_prompts,
         self.n3_discard_prompts, self.n3_cutoff_prompts, self.n3_weightdev_prompts,
         self.n4_prompts, self.n5_prompts) = get_prompts(production_line_id)
        
        self.db = self._initialize_database()
        self.view_schemas = self._get_view_schemas()
        
        # Initialize tools
        repl_tool = PythonREPLTool()
        self.python_tool = Tool(
            name="python_repl",
            description=f"""Execute Python commands. Input should be valid Python code. Database URL: {config.DATABASE_URL}. Use print() to see output.""",
            func=repl_tool.run,
        )
        
        sql_toolkit = SQLDatabaseToolkit(db=self.db, llm=llm_2_5pro)
        sql_tools = sql_toolkit.get_tools()
        
        # Create agents
        sql_prompt = ChatPromptTemplate.from_messages([
            ("system", "You are a SQL expert. Use the provided tools to query the database."),
            ("human", "{input}"),
            MessagesPlaceholder("agent_scratchpad"),
        ])
        
        sql_agent = create_tool_calling_agent(
            llm=llm_2_5pro, 
            tools=sql_tools, 
            prompt=sql_prompt
        )
        
        self.sql_agent = AgentExecutor(
            agent=sql_agent,
            tools=sql_tools,
            verbose=False,
            handle_parsing_errors=True,
            max_iterations=1
        )
        
        python_prompt = ChatPromptTemplate.from_messages([
            ("system", "Execute the given Python code using the python_repl tool."),
             ("human", "{input}"),
            MessagesPlaceholder("agent_scratchpad"),
        ])
        
        self.python_agent = create_tool_calling_agent(
            llm=llm_2_5pro, 
            tools=[self.python_tool], 
            prompt=python_prompt
        )
        
        self.python_agent = AgentExecutor(
        agent=self.python_agent,
        tools=[self.python_tool],
        verbose=False,
        )
     
        self.llm_pro = llm_2_5pro
        self.llm_flash = llm_flash

    
    def _initialize_database(self) -> SQLDatabase:
        sqlalchemy_url = get_sqlalchemy_url()
        engine = create_engine(sqlalchemy_url)
        inspector = inspect(engine)
        tables = inspector.get_table_names()
        views = inspector.get_view_names()
        self.logger.info(f"Connected to database: {engine.dialect.name}")
        db = SQLDatabase(engine, include_tables=tables)
        db._usable_tables.update(views)
        return db

    
    # -------------------------
    # NODE 1
    # -------------------------
    def node_1_instructions(self, state: State, analysis_type: str) -> Dict[str, str]:
        if not state.get("question"):
            return {f"node_1_instructions_{analysis_type}_result": "", f"error_{analysis_type}": "No question"}
        
        prompt_map = {
            "discard": self.n1_discard_prompts,
            "cutoff": self.n1_cutoff_prompts,
            "weightdev": self.n1_weightdev_prompts
        }
          
        input_text = (
            f"{str(prompt_map[analysis_type])}\n\n"
            f"Analyze {analysis_type} ONLY!\n"
            f"Question: {state['question']}"
        )
        
        try:
            token_callback = TokenUsageCallbackHandler()
            
            response = self.sql_agent.invoke(
                {"input": input_text},
                config={"callbacks": [token_callback]}
            )
            
            usage_summary = token_callback.get_total_usage()
            self.logger.info(f"USAGE - Node 1 {analysis_type}: {usage_summary}")
            
            text = response.get("output", "")
            self.logger.info(f"Node 1 {analysis_type} output: {text}")
            return {f"node_1_instructions_{analysis_type}_result": text, f"error_{analysis_type}": ""}
        
        except Exception as e:
            self.logger.error(f"Node 1 {analysis_type} error: {e}")
            return {f"node_1_instructions_{analysis_type}_result": "", f"error_{analysis_type}": str(e)}
    
    def node_1_instructions_discard(self, state: State) -> Dict[str, str]:
        return self.node_1_instructions(state, "discard")
    
    def node_1_instructions_cutoff(self, state: State) -> Dict[str, str]:
        return self.node_1_instructions(state, "cutoff")
    
    def node_1_instructions_weightdeviation(self, state: State) -> Dict[str, str]:
        return self.node_1_instructions(state, "weightdev")

    
    # -------------------------
    # NODE 2
    # -------------------------
    def node_2_codegeneration(self, state: State, analysis_type: str) -> Dict[str, str]:
        is_regeneration = bool(state.get(f"error_{analysis_type}"))
        
        try:
            if is_regeneration and state.get(f"node_2_codegeneration_{analysis_type}_result"):
                self.logger.info(f"{analysis_type} code regeneration (attempt {state.get(f'retries_{analysis_type}', 0)})")
                user_content = (
                    f"Instructions:\n{state[f'node_1_instructions_{analysis_type}_result']}\n\n"
                    f"Original code:\n{state[f'node_2_codegeneration_{analysis_type}_result']}\n\n"
                    f"Error:\n{state[f'error_{analysis_type}']}\n\nFix the code."
                )
            else:
                self.logger.info(f"{analysis_type} code initial generation")
                user_content = state[f'node_1_instructions_{analysis_type}_result']
            
            prompt_map = {
                "discard": self.n2_discard_prompts,
                "cutoff": self.n2_cutoff_prompts,
                "weightdev": self.n2_weightdev_prompts
            }
            
            messages = [
                SystemMessage(content=str(prompt_map[analysis_type])),
                HumanMessage(content=user_content),
            ]
            
            token_callback = TokenUsageCallbackHandler()
            response = self.llm_pro.invoke(messages, config={"callbacks": [token_callback], "n": 1})
            
            usage_summary = token_callback.get_total_usage()
            self.logger.info(f"USAGE - Node 2 {analysis_type}: {usage_summary}")
            
            code = response.content
            self.logger.info(f"Node 2 {analysis_type} output: {code}")
            
            return {f"node_2_codegeneration_{analysis_type}_result": code, f"error_{analysis_type}": ""}
        
        except Exception as e:
            self.logger.error(f"Node 2 {analysis_type} error: {e}")
            return {f"node_2_codegeneration_{analysis_type}_result": "", f"error_{analysis_type}": str(e)}

    
    def node_2_codegeneration_discard(self, state: State) -> Dict[str, str]:
        return self.node_2_codegeneration(state, "discard")

    
    def node_2_codegeneration_cutoff(self, state: State) -> Dict[str, str]:
        return self.node_2_codegeneration(state, "cutoff")

    
    def node_2_codegeneration_weightdeviation(self, state: State) -> Dict[str, str]:
        return self.node_2_codegeneration(state, "weightdev")

    
    # -------------------------
    # NODE 3
    # -------------------------
    def node_3_codeexecution(self, state: State, analysis_type: str) -> Dict[str, str]:
        code = state.get(f"node_2_codegeneration_{analysis_type}_result")
        if not code:
            return {f"node_3_codeexecution_{analysis_type}_result": "", f"error_{analysis_type}": "No code"}
        
        prompt_map = {
            "discard": self.n3_discard_prompts,
            "cutoff": self.n3_cutoff_prompts,
            "weightdev": self.n3_weightdev_prompts
        }
        
        input_text = (
            f"{str(prompt_map[analysis_type])}\n\n"
            f"Run the Python code and ONLY return what is printed. Return errors if they occur. No commentary.\n"
            f"The required data exists in the database.\n\n"
            f"Code to execute:\n{code}"
        )
        try:
            token_callback = TokenUsageCallbackHandler()
            
            response = self.python_agent.invoke(
                 {"input": input_text},
                config={"callbacks": [token_callback]}
            )
            usage_summary = token_callback.get_total_usage()
            self.logger.info(f"USAGE - Node 3 {analysis_type}: {usage_summary}")
            
            result = response.get("output", "")
            self.logger.info(f"Node 3 {analysis_type} output: {result}")
            
            error_keywords = ["traceback", "error", "exception", "badrequest", "access denied", "invalidoperation"]
            if any(err in result.lower() for err in error_keywords):
                self.logger.error(f"Node 3 {analysis_type} execution error: {result}")
                return {f"node_3_codeexecution_{analysis_type}_result": "", f"error_{analysis_type}": result}
            
            if result == "":
                return {f"node_3_codeexecution_{analysis_type}_result": "", f"error_{analysis_type}": "Code not executed."}
            
            return {
                f"node_3_codeexecution_{analysis_type}_result": result,
                f"error_{analysis_type}": "",
                f"{analysis_type}_done": True
            }
        
        except Exception as e:
            self.logger.error(f"Node 3 {analysis_type} error: {e}")
            return {f"node_3_codeexecution_{analysis_type}_result": "", f"error_{analysis_type}": str(e)}

    
    def node_3_codeexecution_discard(self, state: State) -> Dict[str, str]:
        return self.node_3_codeexecution(state, "discard")

    
    def node_3_codeexecution_cutoff(self, state: State) -> Dict[str, str]:
        return self.node_3_codeexecution(state, "cutoff")

    
    def node_3_codeexecution_weightdeviation(self, state: State) -> Dict[str, str]:
        return self.node_3_codeexecution(state, "weightdev")

    
    # -------------------------
    # NODE 4
    # -------------------------
    def node_4_insights(self, state: State) -> Dict[str, str]:
        merged_instructions = (
            f"Instructions:\n"
            f"Discard: {state.get('node_1_instructions_discard_result', '')}\n\n"
            f"Cutoff: {state.get('node_1_instructions_cutoff_result', '')}\n\n"
            f"Weight dev: {state.get('node_1_instructions_weightdev_result', '')}"
        )
        
        merged_results = (
            f"Results:\n"
            f"Discard: {state.get('node_3_codeexecution_discard_result', '')}\n\n"
            f"Cutoff: {state.get('node_3_codeexecution_cutoff_result', '')}\n\n"
            f"Weight dev: {state.get('node_3_codeexecution_weightdev_result', '')}"
        )
        
        messages = [
            SystemMessage(content=str(self.n4_prompts)),
            SystemMessage(content="You will be given certain instructions and their results on various streams."),
            HumanMessage(content=merged_instructions),
            HumanMessage(content=merged_results),
        ]
        
        try:
            token_callback = TokenUsageCallbackHandler()
            response = self.llm_flash.invoke(messages, config={"callbacks": [token_callback]})
            
            usage_summary = token_callback.get_total_usage()
            self.logger.info(f"USAGE - Node 4: {usage_summary}")
            
            insights = response.content
            self.logger.info(f"Node 4 output: {insights}")
            return {"node_4_insights_result": insights}
        
        except Exception as e:
            self.logger.error(f"Node 4 error: {e}")
            return {"node_4_insights_result": ""}

    
    # -------------------------
    # NODE 5
    # -------------------------
    def node_5_format(self, state: State) -> Dict[str, str]:
        messages = [
            SystemMessage(content=str(self.n5_prompts)),
            HumanMessage(content=state.get("node_4_insights_result", ""))
        ]
        
        try:
            token_callback = TokenUsageCallbackHandler()
            response = self.llm_flash.invoke(messages, config={"callbacks": [token_callback]})
            
            usage_summary = token_callback.get_total_usage()
            self.logger.info(f"USAGE - Node 5: {usage_summary}")
            
            formatted = response.content
            self.logger.info(f"Node 5 output: {formatted}")
            return {"node_5_format_result": formatted}
        
        except Exception as e:
            self.logger.error(f"Node 5 error: {e}")
            return {"node_5_format_result": ""}

    
    # -------------------------
    # Retry routing functions
    # -------------------------
    def route_after_node3_discard(self, state: State) -> Literal["node_2_codegeneration_discard", "node_1_instructions_cutoff"]:
        if state.get("error_discard") and state.get("retries_discard", 0) < config.MAX_RETRIES_CODE:
            self.logger.info(f"Discard stream failed, retrying (attempt {state.get('retries_discard', 0)}/{config.MAX_RETRIES_CODE})")
            return "node_2_codegeneration_discard"
        self.logger.info(f"Discard stream complete (success={state.get('discard_done', False)}), proceeding to cutoff")
        return "node_1_instructions_cutoff"

    
    def route_after_node3_cutoff(self, state: State) -> Literal["node_2_codegeneration_cutoff", "node_1_instructions_weightdeviation"]:
        if state.get("error_cutoff") and state.get("retries_cutoff", 0) < config.MAX_RETRIES_CODE:
            self.logger.info(f"Cutoff stream failed, retrying (attempt {state.get('retries_cutoff', 0)}/{config.MAX_RETRIES_CODE})")
            return "node_2_codegeneration_cutoff"
        self.logger.info(f"Cutoff stream complete (success={state.get('cutoff_done', False)}), proceeding to weightdev")
        return "node_1_instructions_weightdeviation"

    
    def route_after_node3_weightdev(self, state: State) -> Literal["node_2_codegeneration_weightdeviation", "node_4_insights"]:
        if state.get("error_weightdev") and state.get("retries_weightdev", 0) < config.MAX_RETRIES_CODE:
            self.logger.info(f"Weight deviation stream failed, retrying (attempt {state.get('retries_weightdev', 0)}/{config.MAX_RETRIES_CODE})")
            return "node_2_codegeneration_weightdeviation"
        self.logger.info(f"Weight deviation stream complete (success={state.get('weightdev_done', False)}), all streams done")
        return "node_4_insights"

    
    def increment_retry_discard(self, state: State) -> Dict[str, int]:
        """Increment discard retry counter"""
        current = state.get("retries_discard", 0)
        return {"retries_discard": current + 1}

    
    def increment_retry_cutoff(self, state: State) -> Dict[str, int]:
        """Increment cutoff retry counter"""
        current = state.get("retries_cutoff", 0)
        return {"retries_cutoff": current + 1}

    
    def increment_retry_weightdev(self, state: State) -> Dict[str, int]:
        """Increment weightdev retry counter"""
        current = state.get("retries_weightdev", 0)
        return {"retries_weightdev": current + 1}

    
    # -------------------------
    # Workflow setup
    # -------------------------
    def setup_workflow(self) -> StateGraph:
        wf = StateGraph(State)

        # Node 1 (sequential)
        wf.add_node("node_1_instructions_discard", self.node_1_instructions_discard)
        wf.add_node("node_1_instructions_cutoff", self.node_1_instructions_cutoff)
        wf.add_node("node_1_instructions_weightdeviation", self.node_1_instructions_weightdeviation)

        # Node 2 (with retry capability)
        wf.add_node("node_2_codegeneration_discard", self.node_2_codegeneration_discard)
        wf.add_node("node_2_codegeneration_cutoff", self.node_2_codegeneration_cutoff)
        wf.add_node("node_2_codegeneration_weightdeviation", self.node_2_codegeneration_weightdeviation)

        # Retry increment nodes
        wf.add_node("increment_retry_discard", self.increment_retry_discard)
        wf.add_node("increment_retry_cutoff", self.increment_retry_cutoff)
        wf.add_node("increment_retry_weightdev", self.increment_retry_weightdev)

        # Node 3
        wf.add_node("node_3_codeexecution_discard", self.node_3_codeexecution_discard)
        wf.add_node("node_3_codeexecution_cutoff", self.node_3_codeexecution_cutoff)
        wf.add_node("node_3_codeexecution_weightdeviation", self.node_3_codeexecution_weightdeviation)

        # Node 4 & 5
        wf.add_node("node_4_insights", self.node_4_insights)
        wf.add_node("node_5_format", self.node_5_format)

        # --- Sequential Execution Flow ---

        wf.add_edge(START, "node_1_instructions_discard")
        wf.add_edge("node_1_instructions_discard", "node_2_codegeneration_discard") 
        wf.add_edge("node_2_codegeneration_discard", "increment_retry_discard")
        wf.add_edge("increment_retry_discard", "node_3_codeexecution_discard")
        wf.add_conditional_edges(
            "node_3_codeexecution_discard",
            self.route_after_node3_discard,
            {
                "node_2_codegeneration_discard": "node_2_codegeneration_discard",
                "node_1_instructions_cutoff": "node_1_instructions_cutoff"
            }
        )
        
        wf.add_edge("node_1_instructions_cutoff", "node_2_codegeneration_cutoff") 
        wf.add_edge("node_2_codegeneration_cutoff", "increment_retry_cutoff")
        wf.add_edge("increment_retry_cutoff", "node_3_codeexecution_cutoff")

        wf.add_conditional_edges(
            "node_3_codeexecution_cutoff",
            self.route_after_node3_cutoff,
            {
                "node_2_codegeneration_cutoff": "node_2_codegeneration_cutoff",
                "node_1_instructions_weightdeviation": "node_1_instructions_weightdeviation"
            }
        )
        
        wf.add_edge("node_1_instructions_weightdeviation", "node_2_codegeneration_weightdeviation")
        wf.add_edge("node_2_codegeneration_weightdeviation", "increment_retry_weightdev")
        wf.add_edge("increment_retry_weightdev", "node_3_codeexecution_weightdeviation")
    
        wf.add_conditional_edges(
            "node_3_codeexecution_weightdeviation",
            self.route_after_node3_weightdev,
            {
                "node_2_codegeneration_weightdeviation": "node_2_codegeneration_weightdeviation",
                "node_4_insights": "node_4_insights"
            }
        )
        
        wf.add_edge("node_4_insights", "node_5_format")
        wf.add_edge("node_5_format", END)

        return wf.compile()


# -------------------------
# Main
# -------------------------
logger = logging.getLogger(__name__)

def run_workflow_for_line(production_line_id: str):
    logger = setup_logging(production_line_id)
    agent = MyAgent(production_line_id)
    wf = agent.setup_workflow()
    attempt = 0
    flow_completed = False
    insights = ""
    
    while attempt < config.MAX_RETRIES_FLOW and not flow_completed:
        attempt += 1
        try:
            # Set ANALYSIS_PRODUCTION_ID for this run
            config.ANALYSIS_PRODUCTION_ID = production_line_id
            final_state = wf.invoke({
                "question": "Analyze data",
                "retries_discard": 0,
                "retries_cutoff": 0,
                "retries_weightdev": 0,
                "discard_done": False,
                "cutoff_done": False,
                "weightdev_done": False
            })
            insights = final_state.get("node_5_format_result", "")
            if insights != "":
                flow_completed = True
                break
        except Exception as e:
            logger.error(f"Flow failed for {production_line_id}: {e}")
            flow_completed = False
    
    try:
        client = bigquery.Client(project="project_name")
        logger.info(f"Insights for {production_line_id}: {insights}")
        insights = insights.strip()
        if insights.startswith("```json"):
            insights = insights.replace("```json", "").replace("```", "").strip()
        insights = json.loads(insights)
        client.insert_rows_json(config.SAVE_TABLE_ID, insights)
        logger.info(f"Insights for production line {production_line_id} saved to {config.SAVE_TABLE_ID}")
    except Exception as e:
        logger.error(f"Saving insights for production line {production_line_id} failed: {e}")


if __name__ == "__main__":
    client = bigquery.Client(project="project_name")
    query = """
        SELECT DISTINCT production_line_id
        FROM 'table'
        """
    query_job = client.query(query)
    production_line_ids = [row.production_line_id for row in query_job if row.production_line_id is not None]
    num_processes = min(os.cpu_count()*3, len(production_line_ids))
    with Pool(processes=num_processes) as pool:
        pool.map(run_workflow_for_line, production_line_ids)

