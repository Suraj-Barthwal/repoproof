<div align="center">

# RepoProof

**Does the code do what the README says?**

An AI agent reads a repository, checks every README claim against the source code, and shows the proof.
If the AI invents the proof, plain code catches it.

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?logo=langgraph&logoColor=white)
![Groq](https://img.shields.io/badge/Groq-gpt--oss-F55036)
![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)

[**Open the live app**](https://repoproof-l6vb.onrender.com) · [**Watch the video**](https://youtu.be/jNPPqjdnRNE) · [Run it yourself](#run-it) · [How it works](#how-it-works)

[![RepoProof start page: paste a public GitHub repository](docs/screenshots/home.png)](https://repoproof-l6vb.onrender.com)

</div>

> The live app uses free hosting, so the first visit can take a minute to wake up.

## The story

A README makes promises. *Passwords are hashed. Payments go through Stripe. Updates arrive in real time.*
Before you trust a project, judge it or build on it, you want to know which of those promises are true. Reading
all the code takes hours, so most people simply believe the page.

Asking an AI sounds like the answer, but it brings a new problem: **an AI can invent its evidence.** It can
quote a line of code that looks right and does not exist.

RepoProof is built around that problem. The AI may suggest a verdict, but it must also name a file and quote the exact
code. Then a small piece of ordinary Python, the **guard**, opens the real file and looks for that quote.
No quote, no verdict.

## Watch it work

[![RepoProof launch video](docs/screenshots/video.jpg)](https://youtu.be/jNPPqjdnRNE)

**[Launch video, 2 minutes](https://youtu.be/jNPPqjdnRNE)**

## One audit, step by step

These are real screenshots of the live app, taken on 31 December 2026.

### 1. Give it a repository

Here it audits `python-dotenv`, a real open-source library. All five claims it checked were supported. Each verdict has a file, a line
number and the quoted code, and the link opens that exact line on GitHub. The agent trace on the right shows
every step, including searches that had to be repeated.

![Audit of python-dotenv: score 100, claims with quoted code, and the live agent trace](docs/screenshots/real-repo.png)

### 2. The guard catches a fake

For this run we ticked **Slip in one fake quote**. The Verifier cited `tinytasks/main.py` with a quote that is not there. The guard
rejected it, the Verifier had to try again, and only a real quote was accepted.

![Agent trace: a fabricated quote is rejected, then a real quote passes at tinytasks/main.py line 21](docs/screenshots/guard.png)

### 3. The README's lies come out

The bundled test repository has a README with deliberate lies. It scored **55 out of 100**. The title limit is
120 characters and not the promised 200, and there is no trash folder, no WebSocket, no Stripe and no two-factor
login in the code.

![Verdicts for the test repository: one partial claim and four claims that were not found](docs/screenshots/test-repo.png)

## Four possible verdicts

| Verdict | Meaning | Score |
|---|---|---|
| **Supported** | The code backs the claim | 1 |
| **Partial** | Only part of the claim is true | 0.5 |
| **Not found** | A second search found nothing either | 0 |
| **Unverified** | The guard rejected three attempts in a row | Not counted |

The final score is the average of the judged claims. Unverified claims are shown separately.

## How it works

```mermaid
flowchart LR
  A[GitHub repository] --> B[Ingest]
  B --> C[Extractor<br/>finds claims]
  C --> D[Retriever<br/>searches code]
  D --> E[Verifier<br/>verdict and quote]
  E --> F{Guard<br/>is the quote real?}
  F -->|no, try again| E
  F -->|nothing found, search again| D
  F -->|yes| G[Recorder]
  G -->|next claim| D
  G -->|all done| H[Report]
```

| Step | What it does | Uses the LLM |
|---|---|---|
| Ingest | Pins the latest commit and reads up to 60 text files through GitHub | No |
| Extractor | Turns the README into checkable claims; drops any the README does not state | Yes |
| Retriever | Finds relevant code with BM25 | No |
| Verifier | Proposes a verdict, file and exact quote | Yes |
| Guard | Checks that the quote exists, and asks for a second search before accepting "not found" | No |
| Recorder, Reporter | Save each verdict, then compute the score and coverage | No |

### Under the hood

- Agents are orchestrated as a LangGraph state machine with retry and search-again loops
- Code search uses BM25 over overlapping 40-line chunks
- LLM replies are validated with Pydantic and retried once if invalid
- Rate-limited Groq calls switch to a fallback model, then wait and retry
- The agent trace is streamed live to the browser with server-sent events
- Runs, claims and traces are stored in SQLite
- Finished audits are cached by commit
- Each audit can be downloaded as a Markdown report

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

## Tests and evaluation

```
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m evals.run_eval
.venv\Scripts\python -m evals.run_eval --llm
```

The last command needs a Groq key.

## Deploy on Render

`render.yaml` describes the service. In Render choose New, then Blueprint, select this repository and
enter `GROQ_API_KEY`. `GITHUB_TOKEN` is optional and raises the GitHub API limit.

## When things go wrong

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

## How well does it do?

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

## What it cannot do

- The guard proves that a quote exists. Whether the quote supports the claim is still the LLM's judgement. It can
  accept a description inside a source file, such as text on a web page, as proof.
- Results can vary slightly between runs because the LLM words claims differently.
- "Not found" means not found in the files that were read. Check the skipped-files list.
- Static reading only: performance and runtime behaviour cannot be verified.
- Free hosting sleeps when idle, and its SQLite file is lost on restart.
- Groq's free tier has low limits, such as 100 requests a day per model at the time of writing. A 5-claim audit usually takes
  about a minute, longer when several run at once.

## Credits

Built as a team project for the Zyrelyx Global AI Hackathon, December 2026.

FastAPI, Uvicorn, LangGraph, rank-bm25, HTTPX, Pydantic and python-dotenv. LLM inference by Groq running
OpenAI's gpt-oss open-weight models. The PDF is made with ReportLab. Developed with AI coding assistance
from Claude Code. The video's voiceover is AI generated with Kokoro (open source). Video music: Sascha Ende (ende.app), CC BY 4.0. All application code was written during the hackathon window.
