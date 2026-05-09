from typing import Optional
from typing_extensions import TypedDict
from langgraph.graph import StateGraph, END

from agents.triage_agent import triage_agent
from agents.historian_agent import historian_agent
from agents.runbook_agent import runbook_agent
from agents.diagnostician_agent import diagnostician_agent
from agents.recommender_agent import recommender_agent


class PipelineState(TypedDict, total=False):
    # ── Input ──────────────────────────────────────────────────
    alert_text: str
    session_id: str

    # ── Triage output ──────────────────────────────────────────
    service: str               # "redis" | "postgresql" | "kubernetes" | "nginx"
    severity: str              # "P0"–"P4"
    severity_int: int          # 0–4
    root_cause_category: str
    triage_summary: str

    # ── Historian output ───────────────────────────────────────
    historical_incidents: list  # list[dict]; empty for P3/P4
    historian_skipped: bool

    # ── Runbook output ─────────────────────────────────────────
    runbook_steps: list         # list[dict], sorted by step_number

    # ── Diagnostician output ───────────────────────────────────
    root_cause_explanation: str
    confidence_score: float     # 0.0–1.0
    confidence_label: str       # "High" | "Medium" | "Low"

    # ── Recommender output ─────────────────────────────────────
    remediation_plan: list      # list[{step_number, action, citation_type, citation_ref}]

    # ── Post-mortem output (populated after /resolve) ──────────
    postmortem_draft: Optional[str]

    # ── Pipeline metadata ──────────────────────────────────────
    pipeline_status: str        # "running" | "complete" | "error"
    current_agent: str
    error: Optional[str]
    completed_at: Optional[str]


AGENT_SEQUENCE = ["triage", "historian", "runbook", "diagnostician", "recommender"]

AGENT_NEXT: dict[str, str] = {
    "triage": "historian",
    "historian": "runbook",
    "runbook": "diagnostician",
    "diagnostician": "recommender",
    "recommender": "complete",
}


def build_pipeline():
    graph = StateGraph(PipelineState)

    graph.add_node("triage", triage_agent)
    graph.add_node("historian", historian_agent)
    graph.add_node("runbook", runbook_agent)
    graph.add_node("diagnostician", diagnostician_agent)
    graph.add_node("recommender", recommender_agent)

    graph.set_entry_point("triage")
    graph.add_edge("triage", "historian")
    graph.add_edge("historian", "runbook")
    graph.add_edge("runbook", "diagnostician")
    graph.add_edge("diagnostician", "recommender")
    graph.add_edge("recommender", END)

    return graph.compile()
