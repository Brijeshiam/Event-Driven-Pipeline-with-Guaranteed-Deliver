"""
LangGraph AI Workflow Engine (LangGraph 1.x compatible).
Defines the AI processing pipeline as a stateful graph.
Supports: TEXT_SUMMARIZATION, IMAGE_ANALYSIS, CODE_REVIEW, DATA_EXTRACTION, GENERIC_JOB
"""

import json
import os
import time
from typing import Any, Dict, Optional, TypedDict

from langchain_openai import ChatOpenAI
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import StateGraph, END

from logger import get_logger

logger = get_logger(__name__)

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
JOB_TIMEOUT_S = int(os.getenv("JOB_TIMEOUT_S", "300"))

# Detect if API keys are real
OPENAI_AVAILABLE = bool(OPENAI_API_KEY and not OPENAI_API_KEY.startswith("sk-placeholder"))
ANTHROPIC_AVAILABLE = bool(ANTHROPIC_API_KEY and ANTHROPIC_API_KEY != "placeholder")


# ─── Workflow State ───────────────────────────────────────────────────────────

class WorkflowState(TypedDict):
    job_id: str
    correlation_id: str
    job_type: str
    payload: Dict[str, Any]
    result: Dict[str, Any]
    error: Optional[str]
    step: str


# ─── Workflow Nodes ───────────────────────────────────────────────────────────

def validate_input(state: WorkflowState) -> WorkflowState:
    """Validate and sanitize input payload."""
    logger.info("Workflow: validate_input", job_id=state["job_id"])
    if not state.get("payload"):
        return {**state, "error": "Empty payload", "step": "error"}
    return {**state, "step": "route"}


def route_by_type(state: WorkflowState) -> str:
    """Route to the correct processing node based on job type."""
    job_type = state.get("job_type", "GENERIC_JOB")
    routes = {
        "TEXT_SUMMARIZATION": "text_summarization",
        "IMAGE_ANALYSIS": "image_analysis",
        "CODE_REVIEW": "code_review",
        "DATA_EXTRACTION": "data_extraction",
        "GENERIC_JOB": "generic_processing",
    }
    return routes.get(job_type, "generic_processing")


def text_summarization(state: WorkflowState) -> WorkflowState:
    """Summarize text using OpenAI (or mock if no API key)."""
    logger.info("Workflow: text_summarization", job_id=state["job_id"])
    try:
        text = state["payload"].get("text", "")
        if OPENAI_AVAILABLE:
            llm = ChatOpenAI(model="gpt-4o-mini", api_key=OPENAI_API_KEY, timeout=JOB_TIMEOUT_S)
            messages = [
                SystemMessage(content="You are an expert summarizer. Provide concise, accurate summaries."),
                HumanMessage(content=f"Summarize the following text:\n\n{text}"),
            ]
            response = llm.invoke(messages)
            summary = response.content
            model = "gpt-4o-mini"
        else:
            # Mock response for demo without API key
            summary = f"[DEMO MODE] Summary of text ({len(text)} chars): {text[:100]}..."
            model = "mock"

        return {
            **state,
            "result": {
                "summary": summary,
                "model": model,
                "input_length": len(text),
                "output_length": len(summary),
            },
            "step": "post_process",
        }
    except Exception as e:
        logger.error("text_summarization failed", job_id=state["job_id"], error=str(e))
        return {**state, "error": str(e), "step": "error"}


def code_review(state: WorkflowState) -> WorkflowState:
    """Review code using Anthropic Claude (or mock)."""
    logger.info("Workflow: code_review", job_id=state["job_id"])
    try:
        code = state["payload"].get("code", "")
        language = state["payload"].get("language", "unknown")
        if ANTHROPIC_AVAILABLE:
            llm = ChatAnthropic(model="claude-3-haiku-20240307", api_key=ANTHROPIC_API_KEY, timeout=JOB_TIMEOUT_S)
            messages = [
                HumanMessage(content=f"Review this {language} code:\n\n```{language}\n{code}\n```")
            ]
            response = llm.invoke(messages)
            review = response.content
            model = "claude-3-haiku"
        elif OPENAI_AVAILABLE:
            llm = ChatOpenAI(model="gpt-4o-mini", api_key=OPENAI_API_KEY, timeout=JOB_TIMEOUT_S)
            messages = [HumanMessage(content=f"Review this {language} code:\n\n{code}")]
            response = llm.invoke(messages)
            review = response.content
            model = "gpt-4o-mini"
        else:
            review = f"[DEMO MODE] Code review for {language} ({len(code)} chars). No API key configured."
            model = "mock"

        return {**state, "result": {"review": review, "model": model, "language": language}, "step": "post_process"}
    except Exception as e:
        logger.error("code_review failed", job_id=state["job_id"], error=str(e))
        return {**state, "error": str(e), "step": "error"}


def image_analysis(state: WorkflowState) -> WorkflowState:
    """Analyze image using vision model (or mock)."""
    logger.info("Workflow: image_analysis", job_id=state["job_id"])
    try:
        image_url = state["payload"].get("image_url", "")
        prompt = state["payload"].get("prompt", "Describe this image in detail.")
        if OPENAI_AVAILABLE:
            llm = ChatOpenAI(model="gpt-4o", api_key=OPENAI_API_KEY, timeout=JOB_TIMEOUT_S)
            messages = [
                HumanMessage(content=[
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": image_url}},
                ])
            ]
            response = llm.invoke(messages)
            analysis = response.content
            model = "gpt-4o"
        else:
            analysis = f"[DEMO MODE] Image analysis of {image_url}. No API key configured."
            model = "mock"

        return {**state, "result": {"analysis": analysis, "model": model}, "step": "post_process"}
    except Exception as e:
        logger.error("image_analysis failed", job_id=state["job_id"], error=str(e))
        return {**state, "error": str(e), "step": "error"}


def data_extraction(state: WorkflowState) -> WorkflowState:
    """Extract structured data from unstructured text."""
    logger.info("Workflow: data_extraction", job_id=state["job_id"])
    try:
        text = state["payload"].get("text", "")
        schema = state["payload"].get("schema", {})
        if OPENAI_AVAILABLE:
            llm = ChatOpenAI(model="gpt-4o-mini", api_key=OPENAI_API_KEY, timeout=JOB_TIMEOUT_S)
            messages = [
                SystemMessage(content="Extract structured data as JSON. Return only valid JSON."),
                HumanMessage(content=f"Extract data matching this schema: {schema}\n\nFrom text:\n{text}"),
            ]
            response = llm.invoke(messages)
            try:
                extracted = json.loads(response.content)
            except json.JSONDecodeError:
                extracted = {"raw": response.content}
            model = "gpt-4o-mini"
        else:
            extracted = {k: f"[DEMO] extracted_{k}" for k in schema.keys()} if schema else {"demo": "value"}
            model = "mock"

        return {**state, "result": {"extracted": extracted, "model": model}, "step": "post_process"}
    except Exception as e:
        logger.error("data_extraction failed", job_id=state["job_id"], error=str(e))
        return {**state, "error": str(e), "step": "error"}


def generic_processing(state: WorkflowState) -> WorkflowState:
    """Fallback generic job processor — always succeeds."""
    logger.info("Workflow: generic_processing", job_id=state["job_id"])
    return {
        **state,
        "result": {
            "status": "processed",
            "job_type": state["job_type"],
            "payload_keys": list(state.get("payload", {}).keys()),
            "demo_mode": not (OPENAI_AVAILABLE or ANTHROPIC_AVAILABLE),
        },
        "step": "post_process",
    }


def post_process(state: WorkflowState) -> WorkflowState:
    """Post-processing: add pipeline metadata to result."""
    return {
        **state,
        "result": {
            **(state.get("result") or {}),
            "job_id": state["job_id"],
            "correlation_id": state["correlation_id"],
            "processed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        },
        "step": "done",
    }


def handle_error(state: WorkflowState) -> WorkflowState:
    """Handle workflow errors — raises to trigger retry."""
    error_msg = state.get("error", "Unknown workflow error")
    logger.error("Workflow error node reached", job_id=state["job_id"], error=error_msg)
    raise RuntimeError(error_msg)


# ─── Build Graph ──────────────────────────────────────────────────────────────

def build_workflow():
    graph = StateGraph(WorkflowState)

    graph.add_node("validate_input", validate_input)
    graph.add_node("text_summarization", text_summarization)
    graph.add_node("code_review", code_review)
    graph.add_node("image_analysis", image_analysis)
    graph.add_node("data_extraction", data_extraction)
    graph.add_node("generic_processing", generic_processing)
    graph.add_node("post_process", post_process)
    graph.add_node("error_handler", handle_error)

    graph.set_entry_point("validate_input")

    graph.add_conditional_edges(
        "validate_input",
        route_by_type,
        {
            "text_summarization": "text_summarization",
            "code_review": "code_review",
            "image_analysis": "image_analysis",
            "data_extraction": "data_extraction",
            "generic_processing": "generic_processing",
            "error": "error_handler",
        },
    )

    for node in ["text_summarization", "code_review", "image_analysis", "data_extraction", "generic_processing"]:
        graph.add_edge(node, "post_process")

    graph.add_edge("post_process", END)
    graph.add_edge("error_handler", END)

    return graph.compile()


# Singleton compiled workflow
_workflow = build_workflow()


def run_ai_workflow(job_id: str, message: Dict[str, Any], correlation_id: str) -> Dict[str, Any]:
    """Entry point for running the LangGraph workflow."""
    initial_state: WorkflowState = {
        "job_id": job_id,
        "correlation_id": correlation_id,
        "job_type": message.get("type", "GENERIC_JOB"),
        "payload": message.get("payload", {}),
        "result": {},
        "error": None,
        "step": "start",
    }

    logger.info("LangGraph workflow invoked", job_id=job_id, job_type=initial_state["job_type"])
    final_state = _workflow.invoke(initial_state)
    return final_state.get("result", {})
