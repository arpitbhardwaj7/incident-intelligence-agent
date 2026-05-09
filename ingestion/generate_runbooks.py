"""
Generates 24 SRE runbooks using GPT-4o (4 services × ~6 failure modes).
Saves each as data/runbooks/{service}_{procedure}.json.
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from config import settings

OUTPUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "runbooks")

RUNBOOK_SPECS = [
    ("redis", "high_memory_response", "Redis memory usage exceeding maxmemory threshold (>90%), key evictions occurring"),
    ("redis", "slow_query_investigation", "Redis commands taking >10ms, slowlog entries accumulating"),
    ("redis", "connection_exhaustion", "Redis maxclients limit reached, new connections being refused"),
    ("redis", "replication_lag_keyspace_eviction", "Redis replica lag >30s combined with keyspace eviction events"),
    ("redis", "cluster_failover", "Redis cluster primary node unreachable, automatic failover in progress"),
    ("redis", "persistence_rdb_aof", "Redis RDB/AOF persistence failures, BGSAVE errors, disk I/O issues"),
    ("postgresql", "slow_query_investigation", "PostgreSQL queries taking >1s, pg_stat_activity showing idle in transaction"),
    ("postgresql", "connection_pool_exhaustion", "PgBouncer or pg connection pool at max_connections, new connections queuing"),
    ("postgresql", "replication_lag", "PostgreSQL streaming replication lag >60s, WAL sender/receiver mismatch"),
    ("postgresql", "disk_full", "PostgreSQL data directory or WAL partition approaching 100% disk usage"),
    ("postgresql", "deadlock_investigation", "PostgreSQL deadlock errors in logs, transactions being rolled back"),
    ("postgresql", "vacuum_bloat", "PostgreSQL table bloat, autovacuum not keeping up, dead tuple accumulation"),
    ("kubernetes", "pod_crashloopbackoff", "Kubernetes pod in CrashLoopBackOff, back-off delay increasing exponentially"),
    ("kubernetes", "oomkilled_investigation", "Kubernetes pod killed with OOMKilled reason, exit code 137"),
    ("kubernetes", "node_not_ready", "Kubernetes node in NotReady state, pods being evicted or not scheduled"),
    ("kubernetes", "persistent_volume_issue", "Kubernetes PersistentVolumeClaim stuck in Pending or pod failing to mount PV"),
    ("kubernetes", "hpa_not_scaling", "Kubernetes HorizontalPodAutoscaler not scaling despite high CPU/memory metrics"),
    ("kubernetes", "evicted_pods", "Kubernetes pods being evicted due to node disk pressure or memory pressure"),
    ("nginx", "502_bad_gateway", "Nginx returning 502 Bad Gateway errors, upstream service connection failures"),
    ("nginx", "high_latency_investigation", "Nginx upstream response time P99 >500ms, request queuing observed"),
    ("nginx", "ssl_certificate_expiry", "Nginx SSL certificate expired or expiring within 30 days"),
    ("nginx", "rate_limit_triggered", "Nginx rate limiting blocking legitimate traffic, limit_req_zone overloaded"),
    ("nginx", "upstream_health_check", "Nginx upstream health checks failing, servers being marked as down"),
    ("nginx", "config_reload", "Nginx config reload failing or causing brief downtime during deployment"),
]

RUNBOOK_PROMPT = """You are a senior SRE. Write a detailed runbook for the following scenario.

Service: {service}
Procedure: {procedure}
Scenario: {scenario}

Return a JSON object with:
- "service": "{service}"
- "procedure": "{procedure}"
- "description": one-sentence description of what this runbook covers
- "steps": array of 6-10 objects, each with:
  - "step_number": integer starting at 1
  - "title": short title (5-10 words)
  - "description": 2-4 sentences explaining what to do and why
  - "commands": array of specific shell commands (realistic, service-specific)
  - "expected_output": what a successful outcome looks like
  - "escalate_if": condition that means this step failed and you need to escalate

Commands must be real and specific (e.g., `redis-cli info memory`, `kubectl describe pod`, `psql -c "SELECT ..."`).
"""


async def generate_runbook(service: str, procedure: str, scenario: str) -> list[dict]:
    from openai import AsyncOpenAI
    client = AsyncOpenAI(api_key=settings.openai_api_key)

    resp = await client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {
                "role": "user",
                "content": RUNBOOK_PROMPT.format(service=service, procedure=procedure, scenario=scenario),
            }
        ],
        response_format={"type": "json_object"},
        max_tokens=2000,
    )

    raw = json.loads(resp.choices[0].message.content or "{}")
    steps = raw.get("steps", [])
    description = raw.get("description", scenario)

    docs = []
    for step in steps:
        step_num = int(step.get("step_number", 1))
        title = step.get("title", f"Step {step_num}")
        desc = step.get("description", "")
        commands = step.get("commands", [])
        expected = step.get("expected_output", "")
        escalate = step.get("escalate_if", "")

        commands_str = " | ".join(commands) if commands else ""
        text = (
            f"{service} {procedure} runbook - Step {step_num}: {title}. "
            f"{desc} "
            f"Commands: {commands_str}. "
            f"Expected: {expected}"
        ).strip()

        doc = {
            "id": f"runbook_{service}_{procedure}_{step_num:03d}",
            "service": service,
            "procedure": procedure,
            "procedure_description": description,
            "step_number": step_num,
            "title": title,
            "description": desc,
            "commands": json.dumps(commands),
            "expected_output": expected,
            "escalate_if": escalate,
            "text": text,
        }
        docs.append(doc)

    # Save the full runbook as one JSON file
    output = {
        "service": service,
        "procedure": procedure,
        "description": description,
        "steps": steps,
    }
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    path = os.path.join(OUTPUT_DIR, f"{service}_{procedure}.json")
    with open(path, "w") as f:
        json.dump(output, f, indent=2)

    return docs


async def generate_all() -> list[dict]:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    print(f"Generating {len(RUNBOOK_SPECS)} runbooks with GPT-4o…")

    # Generate in batches of 6 to avoid rate limits
    all_docs: list[dict] = []
    batch_size = 6
    for i in range(0, len(RUNBOOK_SPECS), batch_size):
        batch = RUNBOOK_SPECS[i : i + batch_size]
        results = await asyncio.gather(
            *[generate_runbook(s, p, sc) for s, p, sc in batch],
            return_exceptions=True,
        )
        for j, result in enumerate(results):
            spec = batch[j]
            if isinstance(result, Exception):
                print(f"  ✗ {spec[0]}/{spec[1]}: {result}")
            else:
                all_docs.extend(result)
                print(f"  ✓ {spec[0]}/{spec[1]} ({len(result)} steps)")

    print(f"Generated {len(all_docs)} runbook step documents across {len(RUNBOOK_SPECS)} runbooks")
    return all_docs


if __name__ == "__main__":
    asyncio.run(generate_all())
