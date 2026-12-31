"""The LangGraph state machine.

ingest -> extract -> retrieve -> verify -> guard -> record -> report
                        ^           ^        |         |
                        |           +-retry--+         |
                        +--search again / next claim---+
"""
import time
from dataclasses import dataclass, field
from typing import Callable, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from . import agents, guard
from . import config as settings
from .github import Repo
from .llm import LLM, LLMUnavailable
from .retrieval import Chunk, Index
from .schemas import Draft


@dataclass
class Context:
    """Per-run collaborators. Kept out of graph state because they are not data."""
    load: Callable[[], Repo]
    trace: Callable[..., None]
    save_claim: Callable[[int, dict], None] = lambda i, d: None
    llm: LLM | None = None
    max_claims: int = settings.MAX_CLAIMS
    inject_fault: bool = False
    preset_claims: list[dict] | None = None     # used by the evaluation script
    repo: Repo | None = None
    index: Index | None = None
    degraded: bool = False
    started: float = field(default_factory=time.time)

    @property
    def engine(self) -> str:
        return "llm" if self.llm and not self.degraded else "keyword"

    def degrade(self, why: str):
        self.degraded = True
        self.trace("System", f"{why}. Continuing in keyword mode, which is weaker.", "warn")


class State(TypedDict, total=False):
    claims: list[dict]
    idx: int
    query: str
    chunks: list[Chunk]
    seen: list[tuple[str, int]]
    search_round: int
    attempt: int
    rejections: int
    feedback: str
    fault_used: bool
    draft: Draft
    engine: str
    outcome: dict
    route: str
    results: list[dict]
    report: dict


def ctx_of(cfg: RunnableConfig) -> Context:
    return cfg["configurable"]["ctx"]


def fresh_claim(idx: int, claims: list[dict]) -> dict:
    return {"idx": idx, "query": claims[idx]["text"] if idx < len(claims) else "", "seen": [],
            "search_round": 1, "attempt": 0, "rejections": 0, "feedback": ""}


def ingest(state: State, config: RunnableConfig) -> State:
    ctx = ctx_of(config)
    ctx.trace("Ingest", "Reading the repository. No code is executed.")
    ctx.repo = ctx.load()
    ctx.index = Index(ctx.repo.files)
    ctx.trace("Ingest", f"Read {len(ctx.repo.files)} files, skipped {len(ctx.repo.skipped)}, "
                        f"indexed {len(ctx.index.chunks)} code chunks.")
    return {"results": [], "fault_used": False}


def extract(state: State, config: RunnableConfig) -> State:
    ctx = ctx_of(config)
    if ctx.preset_claims is not None:
        claims, dropped = ctx.preset_claims, 0
    else:
        readme = ctx.repo.readme[:settings.MAX_README_CHARS]
        found = None
        if ctx.engine == "llm":
            try:
                found = agents.extract_llm(ctx.llm, readme, ctx.max_claims)
            except LLMUnavailable as exc:
                ctx.degrade(str(exc))
        if found is None:
            found = agents.extract_keyword(readme, ctx.max_claims)
        claims, dropped = agents.ground_claims(found, readme, ctx.max_claims)
    note = f" Dropped {dropped} that the README does not state or repeats." if dropped else ""
    ctx.trace("Extractor", f"Found {len(claims)} checkable claims in {ctx.repo.readme_path}.{note}")
    return {"claims": claims, **fresh_claim(0, claims)}


def retrieve(state: State, config: RunnableConfig) -> State:
    ctx, idx = ctx_of(config), state["idx"]
    if state["search_round"] == 1:
        ctx.trace("Retriever", f"Claim {idx + 1}: {state['claims'][idx]['text']}", claim_idx=idx)
    # A second search adds to the first one's evidence instead of replacing it.
    earlier = state["chunks"] if state["search_round"] > 1 else []
    hits, size = [], 0
    for chunk in ctx.index.search(state["query"], exclude=set(map(tuple, state["seen"]))):
        if hits and size + len(chunk.text) > settings.EVIDENCE_CHARS:
            continue
        if len(chunk.text) > settings.EVIDENCE_CHARS:    # minified or very long lines
            chunk = Chunk(chunk.path, chunk.start, chunk.end, chunk.text[:settings.EVIDENCE_CHARS])
        hits.append(chunk)
        size += len(chunk.text)
    places = ", ".join(f"{c.path}:{c.start}" for c in hits[:4]) or "nothing"
    ctx.trace("Retriever", f"Search {state['search_round']} returned {places}", claim_idx=idx)
    if earlier and not hits:
        return {"route": "record"}      # nothing new to judge, so "not found" stands
    return {"route": "verify", "chunks": hits + earlier,
            "seen": state["seen"] + [(c.path, c.start) for c in hits]}


def verify(state: State, config: RunnableConfig) -> State:
    ctx, idx = ctx_of(config), state["idx"]
    claim, draft, used = state["claims"][idx]["text"], None, state["fault_used"]
    if ctx.engine == "llm":
        try:
            draft = agents.verify_llm(ctx.llm, claim, state["chunks"], state["feedback"])
        except LLMUnavailable as exc:
            ctx.degrade(str(exc))
    engine = ctx.engine
    if draft is None:
        draft = agents.verify_keyword(claim, state["chunks"])
    if ctx.inject_fault and not used and draft.verdict != "not_found":
        used = True
        draft = draft.model_copy(update={"quote": "def totally_real_feature(): return 'trust me'"})
        ctx.trace("Fault test", "Replaced the quote with a fabricated one, as requested.", "warn", idx)
    where = f" citing {draft.file_path}" if draft.verdict != "not_found" else ""
    ctx.trace("Verifier", f"Proposes {draft.verdict.replace('_', ' ')}{where}", claim_idx=idx)
    return {"draft": draft, "fault_used": used, "engine": engine}


def guard_node(state: State, config: RunnableConfig) -> State:
    ctx, idx, draft = ctx_of(config), state["idx"], state["draft"]
    base = {"verdict": draft.verdict, "reasoning": draft.reasoning, "file_path": "", "quote": "",
            "line_start": 0, "line_end": 0}
    if draft.verdict == "not_found":
        # Keyword mode cannot invent new queries, so only the LLM earns a second search.
        if draft.next_query.strip() and state["search_round"] < settings.MAX_SEARCH_ROUNDS:
            ctx.trace("Guard", f"Not accepting 'not found' yet. Searching again for: {draft.next_query[:120]}",
                      claim_idx=idx)
            return {"route": "search", "query": draft.next_query, "search_round": state["search_round"] + 1,
                    "outcome": base}
        return {"route": "record", "outcome": base}

    result = guard.check(ctx.repo.files, draft.file_path, draft.quote)
    if result.ok:
        path = draft.file_path.strip().removeprefix("./")
        ctx.trace("Guard", f"Passed. Quote found at {path}:{result.line_start}", "ok", idx)
        return {"route": "record", "outcome": {**base, "file_path": path, "quote": draft.quote,
                                               "line_start": result.line_start, "line_end": result.line_end}}
    rejections = state["rejections"] + 1
    ctx.trace("Guard", f"Rejected: {result.reason}", "reject", idx)
    if state["attempt"] < settings.MAX_GUARD_RETRIES:
        return {"route": "retry", "attempt": state["attempt"] + 1, "feedback": result.reason,
                "rejections": rejections}
    return {"route": "record", "rejections": rejections, "outcome": {
        **base, "verdict": "unverified",
        "reasoning": f"No verdict: evidence was rejected {rejections} times. Last reason: {result.reason}."}}


def record(state: State, config: RunnableConfig) -> State:
    ctx, idx = ctx_of(config), state["idx"]
    row = {**state["claims"][idx], **state["outcome"], "engine": state["engine"],
           "rejections": state["rejections"], "searches": state["search_round"]}
    ctx.save_claim(idx, row)
    level = {"supported": "ok", "not_found": "reject"}.get(row["verdict"], "warn")
    ctx.trace("Recorder", f"Claim {idx + 1} is {row['verdict'].replace('_', ' ')}", level, idx)
    return {"results": state["results"] + [row], **fresh_claim(idx + 1, state["claims"])}


def score(results: list[dict]) -> int | None:
    """Supported = 1, partial = 0.5, not found = 0. Unverified claims are left out."""
    judged = [r for r in results if r["verdict"] != "unverified"]
    if not judged:
        return None
    points = {"supported": 1, "partial": 0.5, "not_found": 0}
    return round(100 * sum(points[r["verdict"]] for r in judged) / len(judged))


def report(state: State, config: RunnableConfig) -> State:
    ctx, results = ctx_of(config), state["results"]
    counts = {v: sum(r["verdict"] == v for r in results)
              for v in ("supported", "partial", "not_found", "unverified")}
    out = {"score": score(results), "counts": counts, "files_read": len(ctx.repo.files),
           "skipped": ctx.repo.skipped, "readme_path": ctx.repo.readme_path,
           "readme_truncated": len(ctx.repo.readme) > settings.MAX_README_CHARS,
           "rejections": sum(r["rejections"] for r in results),
           "llm_calls": ctx.llm.calls if ctx.llm else 0, "llm_tokens": ctx.llm.tokens if ctx.llm else 0,
           "seconds": round(time.time() - ctx.started, 1), "degraded": ctx.degraded}
    ctx.trace("Reporter", f"Audit finished in {out['seconds']}s.", "ok")
    return {"report": out}



def build():
    g = StateGraph(State)
    for name, fn in [("ingest", ingest), ("extract", extract), ("retrieve", retrieve), ("verify", verify),
                     ("guard", guard_node), ("record", record), ("reporter", report)]:
        g.add_node(name, fn)
    more = lambda s: "retrieve" if s["idx"] < len(s["claims"]) else "reporter"
    g.add_edge(START, "ingest")
    g.add_edge("ingest", "extract")
    g.add_conditional_edges("extract", more, ["retrieve", "reporter"])
    g.add_conditional_edges("retrieve", lambda s: s["route"], ["verify", "record"])
    g.add_edge("verify", "guard")
    g.add_conditional_edges("guard", lambda s: s["route"],
                            {"retry": "verify", "search": "retrieve", "record": "record"})
    g.add_conditional_edges("record", more, ["retrieve", "reporter"])
    g.add_edge("reporter", END)
    return g.compile()


GRAPH = build()


def run(ctx: Context) -> State:
    return GRAPH.invoke({}, {"configurable": {"ctx": ctx}, "recursion_limit": 300})
