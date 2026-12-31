# RepoProof

RepoProof audits a public GitHub repository's README against its source code. Each claim gets a
verdict (supported, partial, not found or unverified) with the file, line and exact quote behind it.

**Live app:** https://repoproof-l6vb.onrender.com (free hosting, so the first visit can take a minute to wake up)

**Demo video (1 min):** https://youtu.be/jNPPqjdnRNE?si=Id1lyfxPbRzy5uim

Built for the Zyrelyx Global AI Hackathon, December 2026.

## Why it is different

An LLM can invent evidence. RepoProof never takes its word for it: a plain Python guard searches the
real file for every quote. If the quote is missing, the verdict is rejected and the Verifier must try
again. After three failed attempts the claim is marked unverified and does not count towards the score.

## Features

- Agents are orchestrated as a LangGraph state machine with retry and search-again loops
- The guard rejects any quote that does not occur in the cited file
- Code search uses BM25 over overlapping 40-line chunks
- Runs, claims and traces are stored in SQLite
- The agent trace is streamed live to the browser with server-sent events
- LLM replies are validated with Pydantic and retried once if invalid
- Rate-limited Groq calls switch to a fallback model, then wait and retry
- Finished audits are cached by commit
- Each audit can be downloaded as a Markdown report

## Screenshots

**Start page**

![RepoProof start page with a repository URL field](docs/screenshots/home.png)

**A real repository.** Each evidence link opens the exact line on GitHub.

![Audit of python-dotenv with verdicts, evidence and the agent trace](docs/screenshots/real-repo.png)

**The guard rejecting a wrong quote from the LLM.** The Verifier has to try again before the claim is accepted.

![Agent trace showing the guard rejecting a quote that is not in the file, then passing a real one](docs/screenshots/guard.png)

**The test repository.** Claims about Stripe, WebSockets and two-factor authentication are not found in the code.

![Verdicts for the bundled test repository](docs/screenshots/test-repo.png)

## Architecture

```
Browser (one HTML page)
   | POST /api/runs            ^ server-sent events
   v                           |
FastAPI ----------------> SQLite: runs, claims, traces
   |
   v  LangGraph
ingest -> extract -> retrieve -> verify -> guard -> record -> report
                        ^           ^        |        |
                        |           +-retry--+        |
                        +---search again / next claim-+
```

| Step | What it does | Uses the LLM |
|---|---|---|
| Ingest | Pins the latest commit and reads up to 60 text files through GitHub | No |
| Extractor | Turns the README into checkable claims; drops any the README does not state | Yes |
| Retriever | Finds relevant code with BM25 | No |
| Verifier | Proposes a verdict, file and exact quote | Yes |
| Guard | Checks that the quote exists, and asks for a second search before accepting "not found" | No |
| Recorder, Reporter | Save each verdict, then compute the score and coverage | No |

Score: supported = 1, partial = 0.5, not found = 0, averaged over judged claims. Unverified claims are
left out of the score and shown separately.

## What you need

| Requirement | Needed? | Notes |
|---|---|---|
| Python 3.11 or newer | Yes | Developed and tested on Python 3.14 |
| Git | Yes | To download the code |
| Internet access | Yes | To read repositories from GitHub |
| Groq API key | Recommended | Free from [console.groq.com](https://console.groq.com/keys). Without it the app runs in keyword mode |
| GitHub token | Optional | Raises the GitHub API limit from 60 to 5,000 requests an hour |

No database, Docker or Node.js setup is needed.

## Run it

**1. Download the code**

```
git clone https://github.com/Suraj-Barthwal/repoproof.git
cd repoproof
```

**2. Install the packages**

Windows:

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env
```

macOS or Linux:

```
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
cp .env.example .env
```

**3. Add your key.** Open `.env` and fill in `GROQ_API_KEY=`. Leave it empty for keyword mode. Never commit this file.

**4. Start the app**

```
.venv\Scripts\python -m uvicorn repoproof.api:app --port 8000
```

On macOS or Linux use `.venv/bin/python` instead. Then open http://localhost:8000.

Without a key, the same graph and guard run, but word overlap replaces the LLM. The interface labels this
clearly because the verdicts are weaker.

## How to use it

1. Paste a public GitHub URL, choose how many claims to check and select **Audit repository**.
2. Follow each step in the agent trace.
3. Read the verdicts. Open an evidence link to see the exact line on GitHub.
4. Select **Download report** to save the result as Markdown.

To see it catch problems, select **Try the test repo**, whose README contains deliberate lies. Tick
**Slip in one fake quote** first to watch the guard reject fabricated evidence.

### Tests and evaluation

```
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m evals.run_eval
.venv\Scripts\python -m evals.run_eval --llm
```

The last command needs a Groq key.

### Deploy on Render

`render.yaml` describes the service. In Render choose New, then Blueprint, select this repository and
enter `GROQ_API_KEY`. `GITHUB_TOKEN` is optional and raises the GitHub API limit.

## Error and edge-case handling

| Problem | Behaviour |
|---|---|
| Fabricated or altered quote | Rejected with a reason, up to two retries, then unverified |
| "Not found" on the first search | The Verifier proposes new search terms and searches once more |
| Invalid JSON from the LLM | Strict schema, Pydantic validation, one retry |
| Groq rate limit | Fallback model, then wait as instructed by `retry-after` |
| GitHub API limit reached | Reads the same commit through GitHub's normal download route; no token needed |
| Several audits at once | They take turns on the Groq quota, so none is starved |
| Groq quota used up or key rejected | The run continues in keyword mode and says so |
| Prompt injection in a repository | Content is fenced with a random marker and treated as data; the guard still applies |
| Private, missing or empty repository, or no README | A clear message |
| Large repository | 60 files of up to 50 KB each; skipped files are listed in the report |
| Server restart during a run | The run is marked failed instead of hanging |

Repository code is never executed. Only github.com URLs are accepted. Secrets live in environment variables.

## Evaluation

`evals/labels.json` holds 10 labelled claims about the bundled test repository. Measured results are
in `evals/results_*.json`.

| Engine | Correct |
|---|---|
| LLM (gpt-oss on Groq) | 9 of 10 |
| Keyword baseline, no LLM | 6 of 10 |

During the LLM run the guard rejected three quotes that were not in the code, and the Verifier corrected
each one. The single miss is a claim that is half true: tasks can be deleted, but not restored. This is a small set written for a small
repository, so it is a sanity check and not a benchmark.

## Project layout

| Path | Contents |
|---|---|
| `repoproof/graph.py` | The LangGraph state machine |
| `repoproof/agents.py`, `llm.py` | Extractor and Verifier, and the Groq client |
| `repoproof/guard.py` | The evidence check |
| `repoproof/github.py`, `retrieval.py` | Reading repositories and searching code |
| `repoproof/api.py`, `store.py`, `static/` | Web API, SQLite storage and the page |
| `sample_repo/` | The test repository with false claims |
| `tests/`, `evals/` | Automated tests and the labelled evaluation |
| `docs/` | Screenshots and the [project explainer PDF](docs/RepoProof_Explainer.pdf) |

## Limitations

- The guard proves that a quote exists. Whether the quote supports the claim is still the LLM's judgement. It can
  accept a description inside a source file, such as text on a web page, as proof.
- Results can vary slightly between runs because the LLM words claims differently.
- "Not found" means not found in the files that were read. Check the skipped-files list.
- Static reading only: performance and runtime behaviour cannot be verified.
- Free hosting sleeps when idle, and its SQLite file is lost on restart.
- Groq's free tier has low limits, such as 100 requests a day per model at the time of writing. A 5-claim audit usually takes
  about a minute, longer when several run at once.

## Credits

FastAPI, Uvicorn, LangGraph, rank-bm25, HTTPX, Pydantic and python-dotenv. LLM inference by Groq running
OpenAI's gpt-oss open-weight models. The PDF is made with ReportLab. Developed with AI coding assistance
from Claude Code. The demo video's voiceover is AI generated with Kokoro (open source). All application code was written during the hackathon window.

