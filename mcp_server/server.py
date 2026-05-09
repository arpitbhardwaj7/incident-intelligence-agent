"""
FastMCP server — proxies to the FastAPI backend.
Exposes tools for Claude Desktop / on-call engineers.

Run: python mcp_server/server.py
SSE endpoint: http://localhost:8001/sse
"""
import os

import httpx
from fastmcp import FastMCP

BACKEND_URL = os.environ.get("BACKEND_URL", "http://localhost:8000")
MCP_PORT    = int(os.environ.get("MCP_PORT", "8001"))

mcp = FastMCP("Incident Intelligence Agent")

_timeout = httpx.Timeout(30.0)


# ── Tools ──────────────────────────────────────────────────────────────────


@mcp.tool()
async def search_incidents(query: str, top_k: int = 5) -> dict:
    """
    Search the post-mortem knowledge base for incidents similar to the query.
    Use this to find historical precedents for a production issue.

    Args:
        query: Natural language description of the incident or alert text
        top_k: Number of results to return (1-10)
    """
    async with httpx.AsyncClient(timeout=_timeout) as client:
        resp = await client.post(
            f"{BACKEND_URL}/api/search",
            json={"query": query, "collection": "postmortems", "top_k": top_k},
        )
        resp.raise_for_status()
        return resp.json()


@mcp.tool()
async def search_runbooks(service: str, procedure: str, top_k: int = 5) -> dict:
    """
    Search the runbook knowledge base for relevant remediation steps.

    Args:
        service: Service name — one of: redis, postgresql, kubernetes, nginx
        procedure: Failure mode or procedure to look up (e.g., "high memory", "502 errors")
        top_k: Number of steps to return
    """
    query = f"{service} {procedure}"
    async with httpx.AsyncClient(timeout=_timeout) as client:
        resp = await client.post(
            f"{BACKEND_URL}/api/search",
            json={"query": query, "collection": "runbooks", "top_k": top_k},
        )
        resp.raise_for_status()
        return resp.json()


@mcp.tool()
async def analyze_alert(alert_text: str) -> dict:
    """
    Submit a production alert for full AI triage analysis.
    Returns a session_id; use get_session_result to retrieve the analysis.
    The pipeline takes 20-60 seconds to complete.

    Args:
        alert_text: The full alert text from your monitoring system
    """
    async with httpx.AsyncClient(timeout=_timeout) as client:
        resp = await client.post(
            f"{BACKEND_URL}/api/analyze",
            json={"alert_text": alert_text},
        )
        resp.raise_for_status()
        return resp.json()


@mcp.tool()
async def get_session_status(session_id: str) -> dict:
    """
    Get the current status of a pipeline analysis session.

    Args:
        session_id: Session ID returned by analyze_alert
    """
    async with httpx.AsyncClient(timeout=_timeout) as client:
        resp = await client.get(f"{BACKEND_URL}/api/sessions/{session_id}/status")
        resp.raise_for_status()
        return resp.json()


@mcp.tool()
async def get_session_result(session_id: str) -> dict:
    """
    Get the full analysis result for a completed session.
    Includes root cause explanation, confidence score, remediation plan,
    and similar historical incidents.

    Args:
        session_id: Session ID returned by analyze_alert
    """
    async with httpx.AsyncClient(timeout=_timeout) as client:
        resp = await client.get(f"{BACKEND_URL}/api/sessions/{session_id}/result")
        resp.raise_for_status()
        return resp.json()


@mcp.tool()
async def list_recent_sessions(limit: int = 10) -> dict:
    """
    List recent incident analysis sessions with their status and key findings.

    Args:
        limit: Maximum number of sessions to return (1-50)
    """
    async with httpx.AsyncClient(timeout=_timeout) as client:
        resp = await client.get(f"{BACKEND_URL}/api/sessions")
        resp.raise_for_status()
        sessions = resp.json()
        return {"sessions": sessions[:limit]}


@mcp.tool()
async def ingest_incident(company: str, description: str, text: str, url: str = "") -> dict:
    """
    Add a new post-mortem to the knowledge base for future retrieval.

    Args:
        company: Company or team name
        description: One-line description of the incident
        text: Full post-mortem text (markdown or plain text)
        url: Optional URL to the original post-mortem
    """
    async with httpx.AsyncClient(timeout=_timeout) as client:
        resp = await client.post(
            f"{BACKEND_URL}/api/incidents",
            json={"company": company, "description": description, "text": text, "url": url},
        )
        resp.raise_for_status()
        return resp.json()


@mcp.tool()
async def health_check() -> dict:
    """Check that the Incident Intelligence backend is running and show indexed document counts."""
    async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
        resp = await client.get(f"{BACKEND_URL}/api/health")
        resp.raise_for_status()
        return resp.json()


# ── Entry point ────────────────────────────────────────────────────────────

if __name__ == "__main__":
    mcp.run(transport="sse", host="0.0.0.0", port=MCP_PORT)
