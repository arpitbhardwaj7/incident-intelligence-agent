"""
RAGAS evaluation for the Incident Intelligence Agent.
Run from backend/ directory:
    python eval/run_eval.py

Outputs eval/results.json with:
- category_accuracy (custom)
- faithfulness, context_precision, context_recall (RAGAS)
"""
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from agents.pipeline import build_pipeline, PipelineState
from retrieval.hybrid_retriever import hybrid_search

TEST_CASES_PATH = os.path.join(os.path.dirname(__file__), "test_cases.json")
RESULTS_PATH    = os.path.join(os.path.dirname(__file__), "results.json")


# ── Run pipeline for one test case ────────────────────────────────────────────

async def run_case(case: dict) -> dict:
    pipeline = build_pipeline()
    initial: dict = {
        "alert_text": case["alert_text"],
        "session_id": f"eval_{case['id']}",
        "pipeline_status": "running",
        "current_agent": "triage",
        "historical_incidents": [],
        "historian_skipped": False,
        "runbook_steps": [],
    }
    merged = dict(initial)
    try:
        async for chunk in pipeline.astream(initial):
            for _, output in chunk.items():
                merged.update(output)
        merged["pipeline_status"] = "complete"
    except Exception as exc:
        merged["pipeline_status"] = "error"
        merged["error"] = str(exc)
    return merged


# ── Custom metrics ─────────────────────────────────────────────────────────────

def category_accuracy(result: dict, case: dict) -> int:
    predicted = result.get("root_cause_category", "")
    expected  = case["expected_root_cause_category"]
    return int(predicted == expected)


def service_accuracy(result: dict, case: dict) -> int:
    return int(result.get("service", "") == case["expected_service"])


def severity_accuracy(result: dict, case: dict) -> int:
    return int(result.get("severity", "") == case["expected_severity"])


def runbook_recall(result: dict, case: dict) -> float:
    """Does any retrieved runbook step mention the expected section?"""
    expected_kw = case.get("expected_runbook_section", "").lower()
    if not expected_kw:
        return 1.0
    steps = result.get("runbook_steps", [])
    for step in steps:
        text = (step.get("text", "") + " " + step.get("title", "")).lower()
        if any(kw in text for kw in expected_kw.split()):
            return 1.0
    return 0.0


def postmortem_keyword_recall(result: dict, case: dict) -> float:
    """Fraction of expected keywords appearing in retrieved historical incidents."""
    keywords = case.get("relevant_postmortem_keywords", [])
    if not keywords:
        return 1.0
    incidents = result.get("historical_incidents", [])
    combined  = " ".join(
        (i.get("text", "") + " " + i.get("description", "")).lower()
        for i in incidents
    )
    if not combined.strip():
        return 0.0
    hits = sum(1 for kw in keywords if kw.lower() in combined)
    return hits / len(keywords)


# ── RAGAS evaluation ───────────────────────────────────────────────────────────

def run_ragas(eval_records: list[dict]) -> dict:
    """Run RAGAS metrics on evaluation records. Returns metric scores."""
    try:
        from ragas import evaluate
        from ragas.metrics import Faithfulness, ResponseRelevancy, ContextPrecision
        from ragas.dataset_schema import SingleTurnSample, EvaluationDataset

        samples = []
        for r in eval_records:
            q = r["alert_text"]
            a = (r.get("root_cause_explanation", "") + " " +
                 json.dumps(r.get("remediation_plan", []))[:500])
            c = (
                [s.get("text", "")[:500] for s in r.get("runbook_steps", [])[:4]] +
                [i.get("text", "")[:500] for i in r.get("historical_incidents", [])[:3]]
            )
            if c:
                samples.append(SingleTurnSample(
                    user_input=q,
                    response=a,
                    retrieved_contexts=c,
                ))

        if not samples:
            return {"ragas_skipped": "No records with retrieved context"}

        dataset = EvaluationDataset(samples=samples)
        result = evaluate(
            dataset=dataset,
            metrics=[Faithfulness(), ResponseRelevancy(), ContextPrecision()],
        )
        scores = result.to_pandas()
        return {
            "faithfulness":      float(scores["faithfulness"].mean()),
            "response_relevancy": float(scores["response_relevancy"].mean()),
            "context_precision": float(scores["context_precision"].mean()),
        }

    except Exception as exc:
        return {"ragas_error": str(exc)}


# ── Main ───────────────────────────────────────────────────────────────────────

async def main():
    with open(TEST_CASES_PATH) as f:
        cases = json.load(f)

    print(f"Running evaluation on {len(cases)} test cases…")
    print("(Each case runs the full 5-agent pipeline — this takes a few minutes)\n")

    per_case_results = []
    eval_states      = []

    for i, case in enumerate(cases, 1):
        print(f"  [{i:02d}/{len(cases)}] {case['id']}: {case['alert_text'][:60]}…")
        t0    = time.time()
        state = await run_case(case)
        elapsed = time.time() - t0

        cat_acc  = category_accuracy(state, case)
        svc_acc  = service_accuracy(state, case)
        sev_acc  = severity_accuracy(state, case)
        rb_rec   = runbook_recall(state, case)
        kw_rec   = postmortem_keyword_recall(state, case)

        record = {
            "case_id":             case["id"],
            "status":              state.get("pipeline_status"),
            "elapsed_s":           round(elapsed, 1),
            "predicted_service":   state.get("service"),
            "expected_service":    case["expected_service"],
            "predicted_severity":  state.get("severity"),
            "expected_severity":   case["expected_severity"],
            "predicted_category":  state.get("root_cause_category"),
            "expected_category":   case["expected_root_cause_category"],
            "confidence_score":    state.get("confidence_score"),
            "confidence_label":    state.get("confidence_label"),
            "category_accuracy":   cat_acc,
            "service_accuracy":    svc_acc,
            "severity_accuracy":   sev_acc,
            "runbook_recall":      rb_rec,
            "keyword_recall":      kw_rec,
        }
        per_case_results.append(record)
        eval_states.append(state)

        icon = "✓" if cat_acc else "✗"
        print(f"       {icon} category={state.get('root_cause_category')} "
              f"service={state.get('service')} sev={state.get('severity')} "
              f"conf={state.get('confidence_score', 0):.2f} [{elapsed:.1f}s]")

    # ── Aggregate custom metrics
    n = len(per_case_results)
    agg = {
        "n_cases":                 n,
        "category_accuracy":       sum(r["category_accuracy"]  for r in per_case_results) / n,
        "service_accuracy":        sum(r["service_accuracy"]   for r in per_case_results) / n,
        "severity_accuracy":       sum(r["severity_accuracy"]  for r in per_case_results) / n,
        "avg_runbook_recall":      sum(r["runbook_recall"]     for r in per_case_results) / n,
        "avg_keyword_recall":      sum(r["keyword_recall"]     for r in per_case_results) / n,
        "avg_confidence":          sum(r["confidence_score"] or 0 for r in per_case_results) / n,
    }

    print(f"\n── Aggregate metrics ({'─'*40})")
    for k, v in agg.items():
        if isinstance(v, float):
            print(f"   {k:<30} {v:.3f}")
        else:
            print(f"   {k:<30} {v}")

    # ── RAGAS metrics
    print("\nRunning RAGAS metrics…")
    ragas_scores = run_ragas(eval_states)
    print("  RAGAS scores:", ragas_scores)

    output = {
        "summary":    {**agg, **ragas_scores},
        "per_case":   per_case_results,
    }

    with open(RESULTS_PATH, "w") as f:
        json.dump(output, f, indent=2)

    print(f"\nResults saved to {RESULTS_PATH}")
    return output


if __name__ == "__main__":
    asyncio.run(main())
