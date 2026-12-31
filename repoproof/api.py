"""HTTP layer: start audits, stream traces, serve the single-page UI."""
import asyncio
import json
import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import config, github, graph, store
from .llm import LLM

log = logging.getLogger("repoproof")
STATIC = Path(__file__).parent / "static"
_start_lock = threading.Lock()


@asynccontextmanager
async def lifespan(_: FastAPI):
    store.init()
    yield


app = FastAPI(title="RepoProof", lifespan=lifespan)


class StartRequest(BaseModel):
    url: str = Field(default="", max_length=300)
    sample: bool = False
    max_claims: int = Field(default=5, ge=1, le=config.MAX_CLAIMS)
    inject_fault: bool = False


def execute(run_id: str, repo: github.Repo, req: StartRequest):
    trace = lambda agent, msg, level="info", claim_idx=None: store.trace(run_id, agent, msg, level, claim_idx)
    llm = LLM(on_event=lambda m: trace("Groq", m, "warn")) if config.GROQ_API_KEY else None
    ctx = graph.Context(
        load=github.ingest_sample if req.sample else lambda: github.ingest(repo),
        trace=trace, save_claim=lambda i, d: store.save_claim(run_id, i, d),
        llm=llm, max_claims=req.max_claims, inject_fault=req.inject_fault)
    try:
        if not llm:
            trace("System", "No Groq key is set. Running in keyword mode, which is weaker.", "warn")
        result = graph.run(ctx)
        store.finish(run_id, report=result["report"], engine="mixed" if ctx.degraded else None)
    except github.IngestError as exc:
        trace("System", str(exc), "reject")
        store.finish(run_id, error=str(exc))
    except Exception:
        log.exception("run %s failed", run_id)
        store.finish(run_id, error="The audit stopped because of an internal error.")
    finally:
        if llm:
            llm.close()


@app.post("/api/runs")
def start(req: StartRequest):
    try:
        repo = github.Repo("sample/tinytasks", "bundled") if req.sample else github.resolve(req.url)
    except github.IngestError as exc:
        raise HTTPException(400, str(exc))
    engine = "llm" if config.GROQ_API_KEY else "keyword"
    if not req.inject_fault and (cached := store.find_cached(repo.name, repo.sha, engine, req.max_claims)):
        return {"id": cached, "cached": True}
    with _start_lock:
        if store.active_runs() >= config.MAX_ACTIVE_RUNS:
            raise HTTPException(429, "Several audits are already running. Try again in a minute.")
        run_id = store.create_run(repo.name, repo.sha, engine, req.max_claims, req.inject_fault)
    threading.Thread(target=execute, args=(run_id, repo, req), daemon=True).start()
    return {"id": run_id, "cached": False}


def _load(run_id: str) -> dict:
    run = store.get_run(run_id)
    if not run:
        raise HTTPException(404, "Audit not found. Free hosting clears old audits when it restarts.")
    return run


@app.get("/api/runs")
def history():
    return store.recent()


@app.get("/api/runs/{run_id}")
def detail(run_id: str):
    return _load(run_id)


@app.get("/api/runs/{run_id}/events")
async def events(run_id: str, request: Request):
    await asyncio.to_thread(_load, run_id)
    last = request.headers.get("last-event-id", "0")
    seq = int(last) if last.isdigit() else 0

    async def stream():
        nonlocal seq
        idle = 0
        while not await request.is_disconnected():
            # Status is read before traces, so the final traces are never missed.
            status = (await asyncio.to_thread(store.get_run, run_id))["status"]
            rows = await asyncio.to_thread(store.traces_after, run_id, seq)
            for row in rows:
                seq = row["seq"]
                yield f"id: {seq}\ndata: {json.dumps(row)}\n\n"
            if status != "running":
                yield "event: end\ndata: {}\n\n"
                return
            idle = 0 if rows else idle + 1
            if idle and idle % 40 == 0:
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.3)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/runs/{run_id}/report.md", response_class=PlainTextResponse)
def markdown(run_id: str):
    run = _load(run_id)
    if not run["report"]:
        raise HTTPException(409, "This audit has no report yet.")
    rep = run["report"]
    cell = lambda s: " ".join(str(s).split()).replace("|", "\\|")
    lines = [f"# RepoProof report: {run['repo']}", "", f"Commit `{run['sha']}` · engine `{run['engine']}` · "
             f"score {'n/a' if rep['score'] is None else str(rep['score']) + '/100'}", "",
             "| Claim | Verdict | Evidence | Quote |", "|---|---|---|---|"]
    for c in run["claims"]:
        where = f"{c['file_path']}:{c['line_start']}" if c["file_path"] else ""
        lines.append(f"| {cell(c['text'])} | {c['verdict']} | {cell(where)} | {cell(c['quote'])} |")
    lines += ["", f"Files read: {rep['files_read']}. Files skipped: {len(rep['skipped'])}."]
    lines += [f"- {s['path']} ({s['reason']})" for s in rep["skipped"]]
    return "\n".join(lines) + "\n"


@app.get("/api/config")
def settings():
    return {"engine": "llm" if config.GROQ_API_KEY else "keyword", "model": config.GROQ_MODEL,
            "max_claims": config.MAX_CLAIMS}


@app.get("/healthz")
def health():
    return {"ok": True}


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html")
