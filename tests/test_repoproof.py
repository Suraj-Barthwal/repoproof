import json

import httpx
import pytest
from fastapi.testclient import TestClient

from repoproof import agents, api, config, github, graph, guard, llm, store
from repoproof.retrieval import Index, tokenize
from repoproof.schemas import Claim, Draft

FILES = {"app/db.py": "import sqlite3\n\n\ndef connect():\n    con = sqlite3.connect('x.db')\n    return con\n",
         "README.md": "# Demo\n- Stores data in a SQLite database\n"}


# ---- Guard

def test_guard_accepts_real_quote_with_line_numbers():
    r = guard.check(FILES, "./app/db.py", "con = sqlite3.connect('x.db')\nreturn con")
    assert (r.ok, r.line_start, r.line_end) == (True, 5, 6)


@pytest.mark.parametrize("path,quote,reason", [
    ("app/db.py", "con = postgres.connect('x.db')", "does not occur"),
    ("app/nope.py", "con = sqlite3.connect('x.db')", "not in the ingested"),
    ("README.md", "Stores data in a SQLite database", "documentation"),
    ("app/db.py", "con", "too short"),
    ("app/db.py", "", "needs both"),
    ("app/db.py", "import sqlite3 ... return con", "does not occur"),
])
def test_guard_rejects(path, quote, reason):
    r = guard.check(FILES, path, quote)
    assert not r.ok and reason in r.reason


def test_requirements_txt_counts_as_evidence():
    assert not guard.is_doc("requirements.txt") and guard.is_doc("notes.txt")


# ---- Ingest and retrieval

@pytest.mark.parametrize("url", ["https://github.com/a/b", "https://github.com/a/b.git",
                                 "http://www.github.com/a/b/tree/main"])
def test_url_accepts(url):
    assert github.parse_url(url) == ("a", "b")


@pytest.mark.parametrize("url", ["", "https://gitlab.com/a/b", "https://github.com.evil.com/a/b", "file:///etc/passwd",
                                 "https://evil.com/https://github.com/a/b", "https://github.com/a",
                                 "https://user@github.com/a/b", "https://github.com/a/.."])
def test_url_rejects(url):
    with pytest.raises(github.IngestError):
        github.parse_url(url)


def test_select_reports_skipped_and_ignores_dependencies():
    entries = [(f"src/f{i}.py", 10) for i in range(70)] + [("README.md", 5), ("big.py", 60_000),
                                                         ("node_modules/x.js", 5), ("logo.png", 5)]
    picked, skipped = github.select(entries)
    assert len(picked) == config.MAX_FILES and picked[0] == "README.md"
    assert len(skipped) == 12 and not any("node_modules" in s["path"] for s in skipped)


def test_ingest_over_http_does_not_leak_token(monkeypatch):
    seen = []

    def handler(req):
        if req.url.host == "raw.githubusercontent.com":
            seen.append(req.headers.get("authorization", ""))
            return httpx.Response(200, text="# Hi" if "README" in req.url.path else "print('hello')")
        return httpx.Response(200, json={"tree": [{"path": p, "type": "blob", "size": 9}
                                                  for p in ("README.md", "a b.py")]})
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.github.com",
                          headers={"Authorization": "Bearer secret"})
    repo = github.ingest(github.Repo("o/r", "abc"), client)
    assert set(repo.files) == {"README.md", "a b.py"} and seen == ["", ""]


def test_index_finds_camel_case_and_skips_docs():
    assert "limit" in tokenize("rateLimiter rate_limits")
    assert [c.path for c in Index(FILES).search("sqlite database")] == ["app/db.py"]


# ---- Agents

def test_claims_not_in_readme_are_dropped():
    claims = [Claim(text="Stores data in SQLite", readme_quote="Stores data in a SQLite database"),
              Claim(text="Has invented feature", readme_quote="we also do blockchain")]
    kept, dropped = agents.ground_claims(claims, FILES["README.md"], 5)
    assert [k["readme_line"] for k in kept] == [2] and dropped == 1


def test_keyword_extractor_skips_contents_and_code():
    readme = "- [Getting started](#getting-started)\n```\n- not a claim, just code\n```\n- **Exports** tasks as CSV\n"
    assert [c.text for c in agents.extract_keyword(readme, 5)] == ["Exports tasks as CSV"]


def test_fence_marker_is_unpredictable():
    assert agents.fence("x")[0] != agents.fence("x")[0]


def run_graph(monkeypatch, drafts, **kw):
    """Drive the real graph with a scripted Verifier."""
    drafts, feedback, log = iter(drafts), [], []

    def fake(_llm, claim, chunks, fb):
        feedback.append(fb)
        return next(drafts)
    monkeypatch.setattr(agents, "verify_llm", fake)
    repo = github.Repo("o/r", "abc", files=FILES, readme_path="README.md", readme=FILES["README.md"])

    class Stub:
        calls = tokens = 0
    ctx = graph.Context(load=lambda: repo, trace=lambda a, m, level="info", claim_idx=None: log.append((a, m, level)),
                        llm=Stub(), preset_claims=[{"text": "Stores data in SQLite", "readme_quote": "", "readme_line": 2}],
                        **kw)
    return graph.run(ctx), feedback, log


GOOD = Draft(verdict="supported", file_path="app/db.py", quote="sqlite3.connect('x.db')")
FAKE = Draft(verdict="supported", file_path="app/db.py", quote="totally_fake_call()")


def test_fake_quote_is_rejected_then_corrected(monkeypatch):
    out, feedback, _ = run_graph(monkeypatch, [FAKE, GOOD])
    row = out["results"][0]
    assert (row["verdict"], row["rejections"], row["line_start"]) == ("supported", 1, 5)
    assert feedback[0] == "" and "does not occur" in feedback[1]


def test_persistent_fake_becomes_unverified_and_never_scores(monkeypatch):
    out, feedback, _ = run_graph(monkeypatch, [FAKE] * 3)
    assert out["results"][0]["verdict"] == "unverified" and out["results"][0]["quote"] == ""
    assert len(feedback) == 3 and out["report"]["score"] is None


def test_not_found_needs_a_second_search(monkeypatch):
    miss = Draft(verdict="not_found", next_query="sqlite3 connect")
    out, _, log = run_graph(monkeypatch, [miss, miss])
    assert out["results"][0]["verdict"] == "not_found" and out["results"][0]["searches"] == 2


def test_fault_injection_is_caught(monkeypatch):
    out, _, log = run_graph(monkeypatch, [GOOD, GOOD], inject_fault=True)
    assert out["results"][0]["rejections"] == 1 and out["results"][0]["verdict"] == "supported"
    assert any(a == "Fault test" for a, _, _ in log)


def test_llm_outage_degrades_to_keyword(monkeypatch):
    def boom(*_):
        raise llm.LLMUnavailable("quota")
    monkeypatch.setattr(agents, "verify_llm", boom)
    ctx = graph.Context(load=github.ingest_sample, trace=lambda *a, **k: None,
                        llm=type("S", (), {"calls": 0, "tokens": 0})(),
                        preset_claims=[{"text": "Export all tasks as CSV", "readme_quote": "", "readme_line": 1}])
    out = graph.run(ctx)
    assert out["results"][0]["engine"] == "keyword" and out["report"]["degraded"]


# ---- LLM client

def client(replies):
    replies, models, sleeps = iter(replies), [], []

    def handler(req):
        models.append(json.loads(req.content)["model"])
        return next(replies)
    return llm.LLM(transport=httpx.MockTransport(handler), sleep=sleeps.append), models, sleeps


def ok(content):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}], "usage": {"total_tokens": 7}})


DRAFT = json.dumps({"verdict": "not_found"})


def test_429_switches_model_then_waits():
    limited = httpx.Response(429, headers={"retry-after": "3"})
    c, models, sleeps = client([limited, httpx.Response(429, headers={"retry-after": "9"}), ok(DRAFT)])
    c.ask("s", "u", Draft, {})
    assert models == [*c.models, c.models[0]] and sleeps == [3.0]


def test_invalid_json_retried_once():
    c, models, _ = client([ok("nope"), ok(DRAFT)])
    assert c.ask("s", "u", Draft, {}).verdict == "not_found" and len(models) == 2


@pytest.mark.parametrize("reply", [httpx.Response(401), httpx.Response(429, headers={"retry-after": "9000"})])
def test_bad_key_or_daily_quota_raises(reply):
    c, _, sleeps = client([reply, reply])
    with pytest.raises(llm.LLMUnavailable):
        c.ask("s", "u", Draft, {})
    assert sleeps == []


# ---- API

@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(config, "GROQ_API_KEY", "")
    with TestClient(api.app) as c:
        yield c


def test_sample_audit_end_to_end(web):
    run_id = web.post("/api/runs", json={"sample": True, "max_claims": 10}).json()["id"]
    stream = web.get(f"/api/runs/{run_id}/events").text      # returns when the run ends
    assert "event: end" in stream and "Guard" in stream
    run = web.get(f"/api/runs/{run_id}").json()
    assert run["status"] == "done" and len(run["claims"]) == 10
    assert "| Claim | Verdict |" in web.get(f"/api/runs/{run_id}/report.md").text
    again = web.post("/api/runs", json={"sample": True, "max_claims": 10}).json()
    assert again == {"id": run_id, "cached": True}


def test_bad_input_and_missing_run(web):
    assert web.post("/api/runs", json={"url": "https://evil.com/a/b"}).status_code == 400
    assert web.post("/api/runs", json={"sample": True, "max_claims": 99}).status_code == 422
    assert web.get("/api/runs/nope").status_code == 404


def test_active_run_limit(web):
    for _ in range(config.MAX_ACTIVE_RUNS):
        store.create_run("a/b", "x", "keyword", 5, False)
    assert web.post("/api/runs", json={"sample": True}).status_code == 429


def test_restart_marks_interrupted_runs(web):
    run_id = store.create_run("a/b", "x", "keyword", 5, False)
    store.init()
    assert store.get_run(run_id)["status"] == "failed"
