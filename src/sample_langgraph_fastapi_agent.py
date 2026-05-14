"""Single-file LangGraph agent packaged behind FastAPI for OCI hosting.

Dependencies:
    pip install fastapi uvicorn langgraph openai httpx oci-genai-auth

Local dry run:
    OCI_GENAI_AUTH_MODE=stub \
    uvicorn src.sample_langgraph_fastapi_agent:app --host 0.0.0.0 --port 8080

Local IAM run:
    OCI_GENAI_AUTH_MODE=session \
    OCI_GENAI_REGION=<region> \
    OCI_GENAI_PROJECT_OCID=<project_ocid> \
    OCI_GENAI_MODEL=<supported_model_id> \
    uvicorn src.sample_langgraph_fastapi_agent:app --host 0.0.0.0 --port 8080

OCI runtime:
    OCI_GENAI_AUTH_MODE=resource_principal \
    OCI_GENAI_REGION=<region> \
    OCI_GENAI_PROJECT_OCID=<project_ocid> \
    OCI_GENAI_MODEL=<supported_model_id> \
    uvicorn src.sample_langgraph_fastapi_agent:app --host 0.0.0.0 --port 8080
"""

from __future__ import annotations

import json
import os
from typing import Literal, TypedDict
from uuid import uuid4

from fastapi import FastAPI
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse

from langgraph.graph import END, START, StateGraph


class InvokeRequest(BaseModel):
    customer_id: str | None = None
    ticket: str = Field(min_length=1, max_length=4000)


class InvokeResponse(BaseModel):
    run_id: str
    category: str
    severity: Literal["low", "medium", "high", "critical"]
    routed_to: Literal["self_service", "support_queue", "urgent_handoff"]
    response: str
    trace: list[str]


class AgentState(TypedDict, total=False):
    run_id: str
    customer_id: str | None
    ticket: str
    category: str
    severity: Literal["low", "medium", "high", "critical"]
    needs_human: bool
    response: str
    routed_to: Literal["self_service", "support_queue", "urgent_handoff"]
    trace: list[str]


def _auth_mode() -> str:
    return os.getenv("OCI_GENAI_AUTH_MODE", "stub").strip().lower()


def _base_url() -> str:
    region = os.environ["OCI_GENAI_REGION"]
    return f"https://inference.generativeai.{region}.oci.oraclecloud.com/openai/v1"


def _missing_ready_values() -> list[str]:
    if _auth_mode() == "stub":
        return []

    required = ["OCI_GENAI_REGION", "OCI_GENAI_PROJECT_OCID", "OCI_GENAI_MODEL"]
    return [name for name in required if not os.getenv(name)]


def _extract_json_object(text: str) -> dict:
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("Model response did not contain a JSON object.")
    return json.loads(text[start : end + 1])


def _stub_triage(ticket: str) -> dict:
    text = ticket.lower()
    if any(word in text for word in ("outage", "down", "data loss", "security")):
        return {
            "category": "availability_or_security",
            "severity": "critical",
            "needs_human": True,
        }
    if any(word in text for word in ("error", "failed", "timeout", "cannot")):
        return {
            "category": "technical_support",
            "severity": "high",
            "needs_human": True,
        }
    return {
        "category": "how_to",
        "severity": "medium",
        "needs_human": False,
    }


def _call_oci_responses(prompt: str) -> str:
    if _auth_mode() == "stub":
        return json.dumps(_stub_triage(prompt))

    from openai import OpenAI

    project_ocid = os.environ["OCI_GENAI_PROJECT_OCID"]
    model = os.environ["OCI_GENAI_MODEL"]

    import httpx
    from oci_openai import OciResourcePrincipalAuth, OciSessionAuth

    auth_mode = _auth_mode()
    if auth_mode == "resource_principal":
        auth = OciResourcePrincipalAuth()
    elif auth_mode in {"session", "oci_session"}:
        auth = OciSessionAuth(profile_name=os.getenv("OCI_CLI_PROFILE", "DEFAULT"))
    else:
        raise ValueError(
            "OCI_GENAI_AUTH_MODE must be stub, session, oci_session, "
            "or resource_principal."
        )

    client = OpenAI(
        base_url=_base_url(),
        api_key="not-used",
        project=project_ocid,
        http_client=httpx.Client(auth=auth, timeout=30.0),
    )

    response = client.responses.create(
        model=model,
        store=False,
        input=prompt,
    )
    return response.output_text.strip()


def classify_ticket(state: AgentState) -> AgentState:
    prompt = f"""
Return only JSON with these keys: category, severity, needs_human.
severity must be one of: low, medium, high, critical.
needs_human must be true for outages, security concerns, data loss, or blocked users.

Ticket:
{state["ticket"]}
""".strip()
    trace = [*state.get("trace", []), "classify_ticket"]
    try:
        model_output = _call_oci_responses(prompt)
        parsed = _extract_json_object(model_output)
    except Exception:
        if _auth_mode() == "stub":
            parsed = _stub_triage(state["ticket"])
        else:
            parsed = {
                "category": "classification_review",
                "severity": "high",
                "needs_human": True,
            }
            trace.append("classification_review_fallback")

    return {
        "category": str(parsed.get("category", "unknown")),
        "severity": parsed.get("severity", "medium"),
        "needs_human": bool(parsed.get("needs_human", True)),
        "trace": trace,
    }


def route_after_classification(
    state: AgentState,
) -> Literal["urgent_handoff", "draft_reply"]:
    if state.get("severity") == "critical" or state.get("needs_human"):
        return "urgent_handoff"
    return "draft_reply"


def draft_reply(state: AgentState) -> AgentState:
    if _auth_mode() == "stub":
        response_text = (
            "Thanks for the details. I classified this as a how-to request and "
            "suggest starting with the documented self-service steps."
        )
    else:
        response_text = _call_oci_responses(
            "Write a concise customer support reply. "
            f"Category: {state['category']}. Severity: {state['severity']}. "
            f"Ticket: {state['ticket']}"
        )

    return {
        "response": response_text,
        "routed_to": "self_service",
        "trace": [*state.get("trace", []), "draft_reply"],
    }


def urgent_handoff(state: AgentState) -> AgentState:
    response_text = (
        "This request needs a support engineer. I created an urgent handoff with "
        f"category={state['category']} and severity={state['severity']}."
    )
    return {
        "response": response_text,
        "routed_to": "urgent_handoff",
        "trace": [*state.get("trace", []), "urgent_handoff"],
    }


def build_graph():
    graph = StateGraph(AgentState)
    graph.add_node("classify_ticket", classify_ticket)
    graph.add_node("draft_reply", draft_reply)
    graph.add_node("urgent_handoff", urgent_handoff)
    graph.add_edge(START, "classify_ticket")
    graph.add_conditional_edges(
        "classify_ticket",
        route_after_classification,
        {
            "draft_reply": "draft_reply",
            "urgent_handoff": "urgent_handoff",
        },
    )
    graph.add_edge("draft_reply", END)
    graph.add_edge("urgent_handoff", END)
    return graph.compile()


app = FastAPI(title="LangGraph OCI hosted agent sample", version="0.1.0")
agent_graph = build_graph()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready")
def ready():
    missing = _missing_ready_values()
    if missing:
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "missing": missing},
        )
    return {"status": "ready", "auth_mode": _auth_mode()}


@app.post("/invoke", response_model=InvokeResponse)
def invoke(payload: InvokeRequest) -> InvokeResponse:
    run_id = str(uuid4())
    final_state = agent_graph.invoke(
        {
            "run_id": run_id,
            "customer_id": payload.customer_id,
            "ticket": payload.ticket,
            "trace": [],
        }
    )
    return InvokeResponse(
        run_id=run_id,
        category=final_state["category"],
        severity=final_state["severity"],
        routed_to=final_state["routed_to"],
        response=final_state["response"],
        trace=final_state["trace"],
    )


@app.get("/")
def root() -> dict[str, str]:
    return {"service": "langgraph-oci-hosted-agent-sample", "status": "ok"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "src.sample_langgraph_fastapi_agent:app",
        host="0.0.0.0",
        port=8080,
        reload=False,
    )
