"""Score RepoProof against 10 labelled claims on the bundled test repository.

python -m evals.run_eval            keyword baseline (no key needed)
python -m evals.run_eval --llm      Groq; needs GROQ_API_KEY
Results are written to evals/results_<engine>.json.
"""
import json
import sys
from pathlib import Path

from repoproof import config, github, graph
from repoproof.llm import LLM

HERE = Path(__file__).parent


def main():
    use_llm = "--llm" in sys.argv
    if use_llm and not config.GROQ_API_KEY:
        sys.exit("Set GROQ_API_KEY first.")
    labels = json.loads((HERE / "labels.json").read_text("utf-8"))
    claims = [{"text": c["text"], "readme_quote": c["text"], "readme_line": 0} for c in labels]
    say = lambda agent, msg, level="info", claim_idx=None: print(f"  [{agent}] {msg}") if level != "info" else None
    llm = LLM(on_event=lambda m: print(f"  [Groq] {m}")) if use_llm else None
    ctx = graph.Context(load=github.ingest_sample, trace=say, llm=llm, preset_claims=claims)
    out = graph.run(ctx)
    if ctx.degraded:
        sys.exit("The LLM became unavailable during the run, so no score was recorded.")
    rows = [{"claim": c["text"], "label": c["label"], "verdict": r["verdict"], "correct": c["label"] == r["verdict"],
             "evidence": f"{r['file_path']}:{r['line_start']}" if r["file_path"] else ""}
            for c, r in zip(labels, out["results"])]
    correct = sum(r["correct"] for r in rows)
    engine = "llm" if use_llm else "keyword"
    summary = {"engine": engine, "models": llm.models if llm else [], "correct": correct, "total": len(rows),
               "guard_rejections": out["report"]["rejections"], "seconds": out["report"]["seconds"], "rows": rows}
    (HERE / f"results_{engine}.json").write_text(json.dumps(summary, indent=2) + "\n", "utf-8")
    for r in rows:
        print(f"{'ok  ' if r['correct'] else 'MISS'} label={r['label']:<10} got={r['verdict']:<10} {r['claim']}")
    print(f"\n{engine}: {correct}/{len(rows)} correct")


if __name__ == "__main__":
    main()
