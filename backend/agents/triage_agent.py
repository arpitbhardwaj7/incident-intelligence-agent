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


SYSTEM_PROMPT = """You are an expert SRE triage engineer. Analyze the production alert and classify it.

Return ONLY a JSON object with exactly these fields:
- "service": one of "redis", "postgresql", "kubernetes", "nginx"
- "severity": one of "P0", "P1", "P2", "P3", "P4"
  P0 = complete outage, revenue impact right now
  P1 = major degradation, significant customer impact
  P2 = partial degradation, moderate impact
  P3 = minor issue, low impact, SLA not at risk
  P4 = informational, no immediate action needed
- "severity_int": integer 0-4 matching the severity label
- "root_cause_category": concise snake_case category
  Examples: memory_exhaustion, replication_lag, connection_pool_exhaustion,
  crashloopbackoff, oomkilled, 502_bad_gateway, slow_queries, disk_full,
  ssl_expiry, rate_limit_triggered, node_not_ready, deadlock_spike
- "triage_summary": 1-2 sentences summarising what is failing and its immediate impact

Be decisive. When in doubt, classify higher severity."""


async def triage_agent(state: dict) -> dict:
    alert_text = state.get("alert_text", "")
    llm = _get_llm()

    response = await llm.ainvoke([
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=f"Alert:\n{alert_text}"),
    ])

    try:
        result = json.loads(response.content)
    except json.JSONDecodeError:
        # Fallback: extract JSON block if the model wrapped it
        import re
        match = re.search(r'\{.*\}', response.content, re.DOTALL)
        result = json.loads(match.group()) if match else {}

    severity = result.get("severity", "P2")
    severity_int = result.get("severity_int", 2)
    if isinstance(severity_int, str):
        severity_int = int(severity_int.replace("P", ""))

    return {
        "service": result.get("service", "redis"),
        "severity": severity,
        "severity_int": severity_int,
        "root_cause_category": result.get("root_cause_category", "unknown"),
        "triage_summary": result.get("triage_summary", ""),
    }
