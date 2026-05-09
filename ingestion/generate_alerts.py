"""
Generates alert definitions using GPT-4o.
Saves output to data/alerts/alert_definitions.json.
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from config import settings

OUTPUT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "alerts", "alert_definitions.json")

ALERT_PROMPT = """You are an SRE expert. Generate a comprehensive set of alert definitions for a production microservices environment.

Generate exactly 28 alert definitions covering these services and failure modes:

Redis (7): memory_exhaustion, slow_commands, connection_limit, replication_lag, cluster_down, persistence_failure, keyspace_eviction
PostgreSQL (7): slow_queries, connection_pool_exhaustion, replication_lag, disk_full, deadlock_spike, vacuum_bloat, backup_failure
Kubernetes (7): pod_crashloopbackoff, oomkilled, node_not_ready, pv_pending, hpa_not_scaling, evicted_pods, image_pull_failure
Nginx (7): high_502_rate, high_latency, ssl_expiry, rate_limit_triggered, upstream_down, config_error, connection_limit

Return a JSON object with key "alerts", containing an array of alert objects. Each object must have:
- "id": string like "alert_{service}_{category}"
- "service": one of "redis", "postgresql", "kubernetes", "nginx"
- "category": snake_case category name
- "title": human-readable alert title
- "description": 2-3 sentences describing what triggers this alert and its impact
- "threshold": specific threshold expression (e.g., "used_memory > 90% of maxmemory for 5m")
- "severity": one of "P0", "P1", "P2", "P3"
- "runbook_ref": the matching runbook procedure name (e.g., "high_memory_response")
- "sample_alert_text": realistic Prometheus/Datadog-style alert text that would fire
"""


async def generate() -> list[dict]:
    from openai import AsyncOpenAI
    client = AsyncOpenAI(api_key=settings.openai_api_key)

    print("Generating alert definitions with GPT-4o…")
    resp = await client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": ALERT_PROMPT}],
        response_format={"type": "json_object"},
        max_tokens=4000,
    )

    raw = json.loads(resp.choices[0].message.content or "{}")
    alerts = raw.get("alerts", [])

    # Build ChromaDB-ready documents from the alerts
    docs = []
    for alert in alerts:
        service = alert.get("service", "")
        category = alert.get("category", "")
        title = alert.get("title", "")
        description = alert.get("description", "")
        threshold = alert.get("threshold", "")
        severity = alert.get("severity", "P2")
        sample = alert.get("sample_alert_text", "")

        text = (
            f"{service} {category} alert: {title}. "
            f"{description} "
            f"Threshold: {threshold}. "
            f"Severity: {severity}. "
            f"Sample: {sample}"
        ).strip()

        doc = {
            "id": alert.get("id", f"alert_{service}_{category}"),
            "service": service,
            "category": category,
            "title": title,
            "description": description,
            "threshold": threshold,
            "severity": severity,
            "runbook_ref": alert.get("runbook_ref", ""),
            "sample_alert_text": sample,
            "text": text,
        }
        docs.append(doc)

    # Save raw definitions + enriched docs
    os.makedirs(os.path.dirname(OUTPUT_FILE), exist_ok=True)
    with open(OUTPUT_FILE, "w") as f:
        json.dump({"alerts": alerts, "documents": docs}, f, indent=2)

    print(f"Generated {len(docs)} alert definitions")
    return docs


if __name__ == "__main__":
    asyncio.run(generate())
