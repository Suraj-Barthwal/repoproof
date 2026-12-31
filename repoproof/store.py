"""SQLite state: runs, claims and traces. The live UI is served from the trace table."""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
  id TEXT PRIMARY KEY, repo TEXT, sha TEXT, engine TEXT, max_claims INT, fault INT,
  status TEXT, error TEXT, report TEXT, created REAL, finished REAL);
CREATE TABLE IF NOT EXISTS claims(run_id TEXT, idx INT, data TEXT, PRIMARY KEY(run_id, idx));
CREATE TABLE IF NOT EXISTS traces(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, ts REAL, agent TEXT, level TEXT,
  claim_idx INT, message TEXT);
CREATE INDEX IF NOT EXISTS traces_run ON traces(run_id, seq);
"""


@contextmanager
def db():
    con = sqlite3.connect(config.DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def init():
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        c.execute("UPDATE runs SET status='failed', error='The server restarted during this audit.' "
                  "WHERE status='running'")


def create_run(repo, sha, engine, max_claims, fault) -> str:
    run_id = uuid.uuid4().hex[:12]
    with db() as c:
        c.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,'running',NULL,NULL,?,NULL)",
                  (run_id, repo, sha, engine, max_claims, int(fault), time.time()))
    return run_id


def find_cached(repo, sha, engine, max_claims) -> str | None:
    """Same commit, same settings: reuse the finished audit instead of spending quota."""
    with db() as c:
        row = c.execute("SELECT id FROM runs WHERE repo=? AND sha=? AND engine=? AND max_claims=? AND fault=0 "
                        "AND status='done' ORDER BY created DESC LIMIT 1",
                        (repo, sha, engine, max_claims)).fetchone()
    return row["id"] if row else None


def active_runs() -> int:
    with db() as c:
        return c.execute("SELECT COUNT(*) FROM runs WHERE status='running'").fetchone()[0]


def trace(run_id, agent, message, level="info", claim_idx=None):
    with db() as c:
        c.execute("INSERT INTO traces(run_id,ts,agent,level,claim_idx,message) VALUES(?,?,?,?,?,?)",
                  (run_id, time.time(), agent, level, claim_idx, message))


def save_claim(run_id, idx, data):
    with db() as c:
        c.execute("INSERT OR REPLACE INTO claims VALUES(?,?,?)", (run_id, idx, json.dumps(data)))


def finish(run_id, report=None, error=None, engine=None):
    with db() as c:
        c.execute("UPDATE runs SET status=?, report=?, error=?, engine=COALESCE(?,engine), finished=? WHERE id=?",
                  ("failed" if error else "done", json.dumps(report) if report else None, error, engine,
                   time.time(), run_id))


def get_run(run_id) -> dict | None:
    with db() as c:
        row = c.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            return None
        claims = c.execute("SELECT data FROM claims WHERE run_id=? ORDER BY idx", (run_id,)).fetchall()
    run = dict(row)
    run["report"] = json.loads(run["report"]) if run["report"] else None
    run["claims"] = [json.loads(r["data"]) for r in claims]
    return run


def recent(limit=8) -> list[dict]:
    with db() as c:
        rows = c.execute("SELECT id,repo,engine,report FROM runs WHERE status='done' "
                         "ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
    return [{"id": r["id"], "repo": r["repo"], "engine": r["engine"],
             "score": json.loads(r["report"])["score"]} for r in rows]


def traces_after(run_id, seq) -> list[dict]:
    with db() as c:
        rows = c.execute("SELECT * FROM traces WHERE run_id=? AND seq>? ORDER BY seq", (run_id, seq)).fetchall()
    return [dict(r) for r in rows]
