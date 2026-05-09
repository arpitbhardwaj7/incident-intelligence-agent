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


SYSTEM_PROMPT = """You are an expert SRE diagnostician. Analyze the incident context and determine the root cause.

Return ONLY a JSON object with:
- "root_cause_explanation": 2-3 paragraphs explaining the root cause. Reference specific historical incidents and runbook steps by name. Be concrete about mechanisms and contributing factors.
- "confidence_score": float 0.0-1.0
  0.8-1.0 = High: clear match between alert, runbook steps, and historical precedent
  0.5-0.79 = Medium: some supporting evidence, root cause plausible but not certain
  0.0-0.49 = Low: limited evidence, possible mis-classification
- "confidence_label": "High", "Medium", or "Low" matching the score"""


def _format_incidents(incidents: list) -> str:
    if not incidents:
        return "No similar incidents found (P3/P4 alert or no matches)."
    parts = []
    for i, inc in enumerate(incidents[:5], 1):
        company = inc.get("company", "Unknown")
        desc = inc.get("description", "")
        text = inc.get("text", "")[:400]
        parts.append(f"**Incident {i}** ({company}): {desc}\n{text}")
    return "\n\n".join(parts)


def _format_runbook(steps: list) -> str:
    if not steps:
        return "No runbook steps retrieved."
    parts = []
    for step in steps[:8]:
        num = step.get("step_number", "?")
        title = step.get("title", "")
        desc = step.get("description", "")
        cmds = step.get("commands", "[]")
        try:
            cmd_list = json.loads(cmds) if isinstance(cmds, str) else cmds
        except Exception:
            cmd_list = [cmds]
        cmd_str = ", ".join(cmd_list[:3]) if cmd_list else ""
        parts.append(f"Step {num}: {title}\n{desc}\nCommands: {cmd_str}")
    return "\n\n".join(parts)


async def diagnostician_agent(state: dict) -> dict:
    alert_text = state.get("alert_text", "")
    service = state.get("service", "")
    severity = state.get("severity", "")
    category = state.get("root_cause_category", "")
    summary = state.get("triage_summary", "")
    incidents = state.get("historical_incidents", [])
    runbook_steps = state.get("runbook_steps", [])

    user_content = f"""Alert: {alert_text}

Service: {service} | Severity: {severity} | Category: {category}
Triage Summary: {summary}

--- Similar Historical Incidents ---
{_format_incidents(incidents)}

--- Relevant Runbook Steps ({service}) ---
{_format_runbook(runbook_steps)}"""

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

    score = float(result.get("confidence_score", 0.5))
    score = max(0.0, min(1.0, score))

    if score >= 0.8:
        label = "High"
    elif score >= 0.5:
        label = "Medium"
    else:
        label = "Low"

    return {
        "root_cause_explanation": result.get("root_cause_explanation", "Root cause analysis unavailable."),
        "confidence_score": round(score, 3),
        "confidence_label": label,
    }
