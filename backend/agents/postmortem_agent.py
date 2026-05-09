"""
Post-mortem agent — runs as asyncio.Task after /resolve, NOT in the LangGraph pipeline.
Writes a structured markdown post-mortem from the completed pipeline state.
"""
import json
from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage
from config import settings

_llm = None


def _get_llm():
    global _llm
    if _llm is None:
        _llm = ChatOpenAI(model="gpt-4o", api_key=settings.openai_api_key)
    return _llm


SYSTEM_PROMPT = """You are an expert SRE post-mortem writer. Write a blameless, actionable post-mortem.

Structure the document with exactly these markdown sections:
## Summary
## Timeline
## Root Cause
## Impact
## Resolution Steps Taken
## Action Items
## Lessons Learned

Guidelines:
- Be specific: use real metrics, timestamps (relative: T+0, T+5m, etc.), and command names from the context
- Timeline should have 6-10 bullet points
- Action Items should be numbered and assigned to a team/role (e.g., "SRE team", "App team")
- No blame, focus on systems and processes
- Keep it under 800 words"""


def _format_plan(plan: list) -> str:
    if not plan:
        return "No remediation steps recorded."
    return "\n".join(
        f"{s.get('step_number', i+1)}. [{s.get('citation_type', 'HEURISTIC')}] {s.get('action', '')}"
        for i, s in enumerate(plan)
    )


def _format_incidents(incidents: list) -> str:
    if not incidents:
        return "None (skipped for this severity level)."
    return "\n".join(
        f"- {inc.get('company', 'Unknown')}: {inc.get('description', '')}"
        for inc in incidents[:3]
    )


async def postmortem_agent(state: dict) -> str:
    alert_text = state.get("alert_text", "")
    service = state.get("service", "")
    severity = state.get("severity", "")
    category = state.get("root_cause_category", "")
    summary = state.get("triage_summary", "")
    explanation = state.get("root_cause_explanation", "")
    confidence = state.get("confidence_label", "Medium")
    confidence_score = state.get("confidence_score", 0.5)
    plan = state.get("remediation_plan", [])
    incidents = state.get("historical_incidents", [])
    completed_at = state.get("completed_at", "unknown")

    user_content = f"""Incident Details:
Alert: {alert_text}
Service: {service} | Severity: {severity} | Category: {category}
Detected: {completed_at}

Triage Summary: {summary}

Root Cause (confidence: {confidence} — {confidence_score:.0%}):
{explanation}

Remediation Steps Applied:
{_format_plan(plan)}

Similar Historical Incidents Referenced:
{_format_incidents(incidents)}

Write the post-mortem now."""

    llm = _get_llm()
    response = await llm.ainvoke([
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=user_content),
    ])

    return response.content or ""
