import json
from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage
from config import settings

_llm = None


def _get_llm():
    global _llm
    if _llm is None:
        _llm = ChatOpenAI(
            model="gpt-4o",
            api_key=settings.openai_api_key,
            model_kwargs={"response_format": {"type": "json_object"}},
        )
    return _llm


SYSTEM_PROMPT = """You are an expert SRE remediation engineer. Generate a concrete, actionable remediation plan.

Return ONLY a JSON object with key "remediation_plan" containing an array of step objects. Each step:
- "step_number": integer starting at 1
- "action": specific action to take (include exact commands, flag values, thresholds)
- "citation_type": one of "RUNBOOK", "INCIDENT", "HEURISTIC"
  RUNBOOK  = step directly from the retrieved runbook
  INCIDENT = based on how a similar incident was resolved
  HEURISTIC = SRE best practice not specifically referenced in retrieved context
- "citation_ref": short reference (e.g., "Redis high_memory_response Step 3", "GitHub MySQL split-brain 2013", "SRE best practice")

Generate 6-10 steps. Prioritize RUNBOOK and INCIDENT citations over HEURISTIC. Be specific — include real commands."""


def _format_incidents(incidents: list) -> str:
    if not incidents:
        return "None."
    parts = []
    for i, inc in enumerate(incidents[:3], 1):
        company = inc.get("company", "Unknown")
        text = inc.get("text", "")[:300]
        parts.append(f"{i}. {company}: {text}")
    return "\n".join(parts)


def _format_runbook(steps: list) -> str:
    if not steps:
        return "None."
    parts = []
    for step in steps[:8]:
        num = step.get("step_number", "?")
        title = step.get("title", "")
        procedure = step.get("procedure", "")
        cmds = step.get("commands", "[]")
        try:
            cmd_list = json.loads(cmds) if isinstance(cmds, str) else cmds
        except Exception:
            cmd_list = []
        cmd_str = " | ".join(cmd_list[:2]) if cmd_list else "N/A"
        parts.append(f"Step {num} ({procedure}): {title} — {cmd_str}")
    return "\n".join(parts)


async def recommender_agent(state: dict) -> dict:
    alert_text = state.get("alert_text", "")
    service = state.get("service", "")
    severity = state.get("severity", "")
    category = state.get("root_cause_category", "")
    summary = state.get("triage_summary", "")
    explanation = state.get("root_cause_explanation", "")
    confidence = state.get("confidence_label", "Medium")
    incidents = state.get("historical_incidents", [])
    runbook_steps = state.get("runbook_steps", [])

    user_content = f"""Incident Context:
Alert: {alert_text}
Service: {service} | Severity: {severity} | Category: {category}
Triage: {summary}
Root Cause ({confidence} confidence): {explanation[:600]}

Available Runbook Steps:
{_format_runbook(runbook_steps)}

Similar Resolved Incidents:
{_format_incidents(incidents)}

Generate a step-by-step remediation plan. Prioritize immediate stabilisation, then full resolution."""

    llm = _get_llm()
    response = await llm.ainvoke([
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=user_content),
    ])

    try:
        result = json.loads(response.content)
    except json.JSONDecodeError:
        import re
        match = re.search(r'\{.*\}', response.content, re.DOTALL)
        result = json.loads(match.group()) if match else {}

    plan = result.get("remediation_plan", [])

    # Validate and normalise each step
    validated = []
    for i, step in enumerate(plan, 1):
        validated.append({
            "step_number": step.get("step_number", i),
            "action": step.get("action", ""),
            "citation_type": step.get("citation_type", "HEURISTIC"),
            "citation_ref": step.get("citation_ref", ""),
        })

    return {"remediation_plan": validated}
