"""
Scrapes real post-mortems from danluu/post-mortems GitHub repo.
Falls back to GPT-4o-generated post-mortems if < 50 scraped.
"""
import asyncio
import json
import os
import re
import sys

import httpx
from bs4 import BeautifulSoup

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from config import settings

README_URL = "https://raw.githubusercontent.com/danluu/post-mortems/master/README.md"
OUTPUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "postmortems")

FALLBACK_INCIDENTS = [
    ("GitHub", "MySQL split-brain during January 2013 network partition caused 4.5 hours of degraded service. Primary and replica both accepted writes."),
    ("Amazon EC2/EBS", "US-East-1 EBS volume latency storm in April 2011 triggered cascading failures. Multi-AZ failovers made the problem worse."),
    ("Cloudflare", "BGP route leak in June 2019 knocked out 15% of internet traffic for 2 hours. A software update pushed bad routes globally."),
    ("GitLab", "Database admin accidentally deleted 300GB of production PostgreSQL data in January 2017. Six backup strategies all failed."),
    ("Facebook", "BGP route withdrawal in October 2021 took down all Facebook properties for 6 hours. DNS and BGP were coupled."),
    ("Slack", "MySQL deadlocks during 2015 caused cascading connection pool exhaustion and 6 hours of degraded messaging."),
    ("Netflix", "AWS US-East-1 Cassandra cluster failure in 2012 caused 4-hour streaming outage due to insufficient cross-region failover."),
    ("Google", "Cloud Storage 18-hour outage in 2014 caused by incorrect load balancer configuration update that dropped traffic."),
    ("Stripe", "Payment processing outage in 2016 caused by Redis memory exhaustion and eviction of critical session keys."),
    ("Etsy", "MySQL replication lag reached 30 minutes during 2012 Black Friday due to slow queries on large tables."),
    ("Twitter", "Cascading failure in 2013 when Redis OOM caused session invalidation for 200M users simultaneously."),
    ("LinkedIn", "Graph database memory exhaustion in 2012 caused people-you-may-know feature to fail for 6 hours."),
    ("Dropbox", "Block storage corruption bug in 2014 caused silent data loss for 5000 users over 3 weeks before detection."),
    ("Heroku", "PostgreSQL primary promotion failure in 2013 left apps unable to connect for 2 hours due to DNS TTL issues."),
    ("PagerDuty", "Alerting system circular dependency in 2014 caused 18-minute outage during infrastructure migration."),
    ("Datadog", "Kafka consumer lag caused metrics to be 45 minutes delayed during 2018 high-cardinality metric ingestion spike."),
    ("Kubernetes at Monzo", "Pod CrashLoopBackOff cascade in 2019 when init container OOMKilled due to memory leak in config loader."),
    ("Redis Labs", "Cluster split-brain in 2018 when network partition caused two primaries to accept writes for 8 minutes."),
    ("PostgreSQL at Instagram", "Autovacuum blocked by long-running transaction caused table bloat and replication lag of 12 hours in 2016."),
    ("Nginx at Cloudflare", "502 Bad Gateway storm in 2020 when upstream services returned non-standard HTTP headers that triggered parser bug."),
    ("Redis at Shopify", "Keyspace eviction cascade in 2019 Black Friday: maxmemory-policy allkeys-lru evicted hot keys, causing DB stampede."),
    ("Kubernetes at GitHub", "Node NotReady cascade in 2018 when kubelet memory leak caused 60 nodes to fail within 20 minutes."),
    ("PostgreSQL at Mailchimp", "Connection pool exhaustion in 2017 when PgBouncer misconfiguration allowed 10x normal connections to accumulate."),
    ("Nginx at Pinterest", "SSL certificate expiry caused HTTPS failures for mobile apps in 2015. Certificate auto-renewal had silently failed."),
    ("Redis at Discord", "Memory fragmentation ratio reached 3.5 causing OOM kills despite reported usage being under maxmemory in 2017."),
    ("Kubernetes etcd", "etcd split-brain during leader election in 2019 caused API server to return stale state for 12 minutes."),
    ("PostgreSQL deadlock", "Distributed transaction deadlock in 2018 at Airbnb caused booking failures for 45 minutes during peak hours."),
    ("Redis persistence", "RDB snapshot blocking Redis for 8 seconds during fork caused P99 latency spike from 2ms to 400ms in 2016 at Uber."),
    ("Kubernetes HPA", "HPA thrashing in 2020 when custom metrics delay caused pods to scale up and down every 30 seconds."),
    ("Nginx rate limiting", "Rate limit configuration error in 2019 at Twilio blocked legitimate API traffic for 2 hours during incident response."),
    ("PostgreSQL vacuum", "Dead tuple accumulation after high-churn workload caused table bloat, slowing queries 100x at Zendesk in 2017."),
    ("Redis Cluster", "Hash slot migration stall in 2018 caused intermittent MOVED errors affecting 5% of requests for 3 hours."),
    ("Kubernetes PVC", "Persistent volume detach/attach race condition in 2019 caused StatefulSet pods to fail to start after node failure."),
    ("PostgreSQL replica", "Streaming replication interruption due to WAL archive gap in 2016 caused 6-hour replica rebuild at Basecamp."),
    ("Redis eviction", "Active expiry thread falling behind caused 200ms latency spikes every 10 seconds in high-TTL-key workload."),
    ("Nginx upstream", "Upstream keepalive pool exhaustion in 2018 caused gradual degradation over 4 hours before 100% failure."),
    ("Kubernetes OOMKilled", "Memory limit set too low for JVM heap caused repeated OOMKills until canary detected regression."),
    ("PostgreSQL disk", "Transaction log (WAL) filled disk in 2017 at Segment causing primary to halt all writes to prevent corruption."),
    ("Redis slowlog", "Lua script with O(N) operation on large set caused 2-second command latency affecting all Redis clients."),
    ("Kubernetes eviction", "Node disk pressure caused pod eviction cascade in 2019 when log rotation failed and logs filled node disk."),
    ("PostgreSQL locks", "Unindexed foreign key caused table-level lock during bulk delete, blocking all writes for 40 minutes."),
    ("Redis clustering", "Client-side consistent hashing mismatch after cluster reshard caused cache misses for 20% of traffic."),
    ("Nginx health check", "Passive health checks missed upstream failure because error threshold was set to 50% instead of 5%."),
    ("Kubernetes configmap", "ConfigMap hot-reload race condition caused application to start with empty config, causing crash loop."),
    ("PostgreSQL autovacuum", "Autovacuum daemon killed by OOM killer caused XID wraparound risk requiring emergency maintenance window."),
    ("Redis keyspace", "SCAN command with MATCH pattern caused 100ms pauses on 50M key database due to linear scan."),
    ("Kubernetes ingress", "Ingress controller reload caused 30-second downtime in 2019 when TLS secret update triggered full nginx restart."),
    ("PostgreSQL backup", "pg_dump backup process competed with production queries causing replication lag and query timeouts."),
    ("Redis replication", "Partial resync failure caused full replication restart on high-write-rate primary, using 100% network bandwidth."),
    ("Kubernetes DNS", "CoreDNS CrashLoopBackOff caused by etcd connection failure left all pods unable to resolve service names."),
]


async def _fetch_page(client: httpx.AsyncClient, url: str, sem: asyncio.Semaphore) -> str:
    async with sem:
        try:
            r = await client.get(url, timeout=8.0, follow_redirects=True)
            return r.text if r.status_code < 400 else ""
        except Exception:
            return ""


def _extract_text(html: str, max_chars: int) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
        tag.decompose()
    main = soup.find("main") or soup.find("article") or soup.find("body")
    raw = main.get_text(separator="\n") if main else soup.get_text(separator="\n")
    lines = [ln.strip() for ln in raw.splitlines() if len(ln.strip()) > 20]
    return "\n".join(lines)[:max_chars]


def _parse_readme(text: str) -> list[dict]:
    entries = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped[0] not in ("*", "-", "+"):
            continue
        links = re.findall(r'\[([^\]]+)\]\((https?://[^)]+)\)', stripped)
        if not links:
            continue
        after = re.sub(r'\[([^\]]+)\]\((https?://[^)]+)\)', "", stripped)
        desc = re.sub(r'^[-*+\s]+', "", after).strip().lstrip("—-– ").strip()
        for link_text, url in links:
            if any(s in url for s in ["github.com/danluu", "twitter.com", "linkedin.com", "#"]):
                continue
            entries.append({"company": link_text.strip(), "url": url, "description": desc[:400]})
    return entries


async def _generate_fallback(count: int) -> list[dict]:
    """Use GPT-4o to write post-mortems for famous incidents."""
    from openai import AsyncOpenAI
    client_ai = AsyncOpenAI(api_key=settings.openai_api_key)
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    docs = []
    needed = min(count, len(FALLBACK_INCIDENTS))
    print(f"  Generating {needed} fallback post-mortems with GPT-4o…")

    async def _gen(idx: int, company: str, description: str) -> dict:
        prompt = (
            f"Write a realistic 400-600 word SRE post-mortem for this incident:\n\n"
            f"Company: {company}\nIncident: {description}\n\n"
            "Structure: ## Summary, ## Timeline, ## Root Cause, ## Impact, ## Resolution, ## Action Items\n"
            "Be specific with commands, metrics, and timings. Use realistic numbers."
        )
        resp = await client_ai.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=800,
        )
        content = resp.choices[0].message.content or ""
        doc = {
            "id": f"postmortem_{idx+1:04d}",
            "company": company,
            "url": "",
            "description": description[:300],
            "text": f"{company}. {description}\n\n{content}"[:settings.max_postmortem_chars],
            "source": "generated",
        }
        path = os.path.join(OUTPUT_DIR, f"postmortem_{idx+1:04d}.json")
        with open(path, "w") as f:
            json.dump(doc, f, indent=2)
        return doc

    tasks = [_gen(i, company, desc) for i, (company, desc) in enumerate(FALLBACK_INCIDENTS[:needed])]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for r in results:
        if isinstance(r, dict):
            docs.append(r)
    return docs


async def scrape() -> list[dict]:
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    print("Fetching danluu/post-mortems README…")
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            resp = await client.get(README_URL)
            readme = resp.text
        except Exception as e:
            print(f"  Failed to fetch README: {e}")
            readme = ""

    entries = _parse_readme(readme)
    print(f"Found {len(entries)} post-mortem links")

    documents: list[dict] = []

    if entries:
        sem = asyncio.Semaphore(settings.scrape_concurrency)
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(8.0),
            headers={"User-Agent": "Mozilla/5.0 (compatible; SREBot/1.0)"},
            follow_redirects=True,
        ) as client:
            batch = entries[:300]
            pages = await asyncio.gather(
                *[_fetch_page(client, e["url"], sem) for e in batch],
                return_exceptions=True,
            )

        for i, (entry, page) in enumerate(zip(batch, pages)):
            page_text = "" if isinstance(page, Exception) or not page else _extract_text(page, settings.max_postmortem_chars)
            combined = f"{entry['company']}. {entry['description']}. {page_text}".strip()
            if len(combined) < 50:
                combined = f"{entry['company']}. {entry['description']}"
            doc = {
                "id": f"postmortem_{i+1:04d}",
                "company": entry["company"],
                "url": entry["url"],
                "description": entry["description"],
                "text": combined[:settings.max_postmortem_chars],
                "source": "scraped",
            }
            documents.append(doc)
            path = os.path.join(OUTPUT_DIR, f"postmortem_{i+1:04d}.json")
            with open(path, "w") as f:
                json.dump(doc, f, indent=2)

        print(f"Scraped {len(documents)} post-mortems")

    if len(documents) < 50:
        print(f"Only {len(documents)} scraped — using fallback generator")
        existing_count = len(documents)
        fallback_docs = await _generate_fallback(50 - existing_count)
        # Renumber fallback docs to avoid ID collision
        for j, doc in enumerate(fallback_docs):
            doc["id"] = f"postmortem_{existing_count + j + 1:04d}"
            path = os.path.join(OUTPUT_DIR, f"postmortem_{existing_count + j + 1:04d}.json")
            with open(path, "w") as f:
                json.dump(doc, f, indent=2)
        documents.extend(fallback_docs)

    # Save manifest
    manifest = [{"id": d["id"], "company": d["company"], "url": d["url"]} for d in documents]
    with open(os.path.join(OUTPUT_DIR, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=2)

    print(f"Total post-mortems: {len(documents)}")
    return documents


if __name__ == "__main__":
    asyncio.run(scrape())
