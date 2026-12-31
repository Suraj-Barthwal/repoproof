"""Build the explainer PDF and the Devpost upload zip.

python docs/build.py    (needs: pip install reportlab)
Fill docs/links.json first; empty links are left out. LLM results appear once evals have been run.
"""
import json
import subprocess
import zipfile
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (Flowable, Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer,
                                Table, TableStyle)

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT.parent / "submission"
PDF = OUT / "RepoProof_Explainer.pdf"
BRAND, INK, SOFT, LINE = map(colors.HexColor, ("#123c3a", "#132326", "#526468", "#cbd6d9"))
WIDTH = A4[0] - 40 * mm - 12    # the page frame has 6pt padding each side

body = ParagraphStyle("b", fontName="Helvetica", fontSize=10.5, leading=15.5, textColor=INK, spaceAfter=7)
small = ParagraphStyle("s", parent=body, fontSize=9, leading=12.5, spaceAfter=0)
head = ParagraphStyle("th", parent=small, fontName="Helvetica-Bold", textColor=colors.white)
h1 = ParagraphStyle("h1", parent=body, fontName="Helvetica-Bold", fontSize=26, leading=31, textColor=BRAND, spaceAfter=6)
h2 = ParagraphStyle("h2", parent=body, fontName="Helvetica-Bold", fontSize=15, leading=19, textColor=BRAND,
                    spaceBefore=12, spaceAfter=6)
cap = ParagraphStyle("cap", parent=small, textColor=SOFT, alignment=TA_CENTER, spaceBefore=4, spaceAfter=8)
P = lambda t, s=body: Paragraph(t, s)


def table(rows, widths):
    data = [[P(c, head) for c in rows[0]]] + [[P(c, small) for c in r] for r in rows[1:]]
    t = Table(data, colWidths=[WIDTH * w for w in widths], repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), BRAND), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("LINEBELOW", (0, 1), (-1, -1), 0.5, LINE), ("TOPPADDING", (0, 0), (-1, -1), 5),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    return t


def bullets(items):
    st = ParagraphStyle("li", parent=body, leftIndent=12, bulletIndent=2, spaceAfter=3)
    return [Paragraph(i, st, bulletText="\u2022") for i in items]


class Pipeline(Flowable):
    """Graph diagram: seven steps and the three loops."""
    def __init__(self):
        super().__init__()
        self.width, self.height = WIDTH, 128

    def draw(self):
        c, names = self.canv, ["Ingest", "Extract", "Retrieve", "Verify", "Guard", "Record", "Report"]
        gap = 12
        w, h, y = (WIDTH - gap * 6) / 7, 34, 50
        mid = lambda i: i * (w + gap) + w / 2

        def arrow(x, y0, dx, dy):
            p = c.beginPath()
            p.moveTo(x, y0)
            if dx:
                p.lineTo(x - 5 * dx, y0 + 3); p.lineTo(x - 5 * dx, y0 - 3)
            else:
                p.lineTo(x - 3, y0 - 5 * dy); p.lineTo(x + 3, y0 - 5 * dy)
            p.close()
            c.drawPath(p, fill=1, stroke=0)
        for i, name in enumerate(names):
            x, llm, guard = i * (w + gap), name in ("Extract", "Verify"), name == "Guard"
            c.setFillColor(BRAND if guard else colors.HexColor("#dcefed") if llm else colors.white)
            c.setStrokeColor(BRAND)
            c.roundRect(x, y, w, h, 5, fill=1, stroke=1)
            c.setFillColor(colors.white if guard else INK)
            c.setFont("Helvetica-Bold", 9.5)
            c.drawCentredString(x + w / 2, y + h / 2 - 3, name)
            if i:
                c.setFillColor(SOFT); c.setStrokeColor(SOFT)
                c.line(x - gap, y + h / 2, x - 3, y + h / 2)
                arrow(x, y + h / 2, 1, 0)

        def loop(a, b, level, label, up):
            base = y + h if up else y
            edge = base + level if up else base - level
            c.setStrokeColor(SOFT); c.setFillColor(SOFT)
            c.line(a, base, a, edge); c.line(a, edge, b, edge); c.line(b, edge, b, base)
            arrow(b, base, 0, -1 if up else 1)
            c.setFont("Helvetica", 8)
            c.drawCentredString((a + b) / 2, edge + 4 if up else edge - 10, label)
        loop(mid(4) - 8, mid(3) + 8, 12, "quote rejected: retry", True)
        loop(mid(4) + 8, mid(2) - 8, 32, "not found: search again", True)
        loop(mid(5), mid(2), 18, "next claim", False)
        c.setFont("Helvetica", 8); c.setFillColor(SOFT)
        c.drawString(0, 4, "Shaded: uses the LLM.  Solid: the guard, plain Python.  White: no LLM.")


def results():
    rows = [["Engine", "Correct", "Notes"]]
    for engine, name in (("llm", "LLM (Groq)"), ("keyword", "Keyword baseline, no LLM")):
        path = ROOT / "evals" / f"results_{engine}.json"
        if path.exists():
            r = json.loads(path.read_text("utf-8"))
            rows.append([name, f"{r['correct']} of {r['total']}",
                         f"Guard rejections: {r['guard_rejections']}. " + (", ".join(r["models"]) or "Runs offline.")])
    return rows


def story():
    links = json.loads((ROOT / "docs" / "links.json").read_text("utf-8"))
    names = {"live": "Live app", "repo": "Source code", "video": "Demo video"}
    s = [P("RepoProof", h1), P("Does the code do what the README says?",
                               ParagraphStyle("sub", parent=body, fontSize=14, leading=19, textColor=SOFT)),
         P("Zyrelyx Global AI Hackathon, December 2026", small), Spacer(1, 6)]
    s += [P(f'<b>{names[k]}:</b> <a href="{v}" color="#0b5a63">{v}</a>', small) for k, v in links.items() if v]
    s += [P("The problem", h2),
          P("Judges, recruiters and developers rely on README files, but checking whether a project really does what it "
            "claims means reading its code by hand. Asking an LLM is faster, but it can invent convincing evidence."),
          P("What RepoProof does", h2),
          P("Give it a public GitHub repository. It extracts the README's checkable claims, searches the source for each "
            "one, and returns a verdict with the file, line and exact quote behind it. Links point to the audited commit, "
            "so anyone can confirm the evidence in one click."),
          P("<b>The key idea: the LLM proposes, plain code decides whether the evidence is real.</b> Every quote is "
            "searched for in the actual file. If it is not there, the verdict is rejected and the Verifier must try "
            "again. After three failed attempts the claim is marked unverified."),
          Spacer(1, 4), Image(str(ROOT / "docs" / "screenshot.png"), width=WIDTH, height=WIDTH * 900 / 1280),
          P("An audit of the open-source project python-dotenv. The red line in the trace is the guard "
            "rejecting a quote from the LLM that is not in the file.", cap), PageBreak(),
          P("How it works", h2), Pipeline(), Spacer(1, 8),
          table([["Step", "Role"],
                 ["Ingest", "Pins the latest commit and reads up to 60 text files. Repository code is never executed."],
                 ["Extractor", "Turns the README into claims. Any claim whose source sentence is not in the README is dropped."],
                 ["Retriever", "BM25 search over overlapping 40-line code chunks. Documentation is excluded from evidence."],
                 ["Verifier", "Proposes supported, partial or not found, with a file and an exact quote."],
                 ["Guard", "Checks the quote deterministically. Before accepting \"not found\" from the LLM, it runs a "
                           "second search with new terms the Verifier suggests."],
                 ["Recorder and Reporter", "Save each verdict, then compute the score and list the files not searched."]],
                [0.22, 0.78]),
          P("The orchestration is a LangGraph state machine. Runs, claims and every agent step are stored in SQLite, and "
            "the browser follows them live through server-sent events. The app is one FastAPI service with one HTML page.",
            ParagraphStyle("x", parent=body, spaceBefore=10)),
          P("When things go wrong", h2),
          table([["Problem", "Response"],
                 ["The LLM fabricates a quote", "Rejected with a reason, up to two retries, then unverified."],
                 ["Invalid JSON", "Strict schema, Pydantic validation and one retry."],
                 ["Groq rate limit", "Switch to a fallback model, then wait as long as Groq asks."],
                 ["GitHub API limit reached", "Reads the same commit through GitHub's normal download route."],
                 ["Several audits at once", "They take turns on the Groq quota, so none is starved."],
                 ["Groq quota used up", "The audit continues in keyword mode, labelled as weaker."],
                 ["Malicious text in a repository", "Fenced with a random marker and treated as data. The guard still applies."],
                 ["Large repository", "Limits apply, and every skipped file is listed in the report."],
                 ["Repeat audits", "Finished audits are reused for the same commit, which saves quota."]], [0.32, 0.68]),
          PageBreak(),
          P("Measured results", h2),
          P("Ten labelled claims about the bundled test repository: five true, two partly true and three false."),
          table(results(), [0.34, 0.16, 0.5]),
          P("In the LLM run, the Verifier corrected every rejected quote. Its one miss is a half-true claim: tasks can be "
            "deleted but not restored. This is a small set written for a small repository. It is a sanity check, not a benchmark. Automated tests "
            "cover the guard, retry loops, rate-limit handling, input validation and the full audit flow.",
            ParagraphStyle("y", parent=body, spaceBefore=8)),
          P("Try it", h2)]
    s += bullets(["Choose <b>Try the test repo</b> to audit a README that contains lies.",
                  "Tick <b>Slip in one fake quote</b> and watch the guard reject it in the agent trace.",
                  "Paste any public GitHub URL and open the evidence links.",
                  "To run it locally, follow the README in the source code. It works without an API key in keyword mode."])
    s += [P("Who it helps", h2)]
    s += bullets(["Hackathon judges who need to check many submissions quickly.",
                  "Recruiters and hiring managers reviewing portfolio projects.",
                  "Teams choosing an open-source dependency, and maintainers keeping their README honest."])
    s += [KeepTogether([P("Limitations", h2)] + bullets([
        "The guard proves that a quote exists. Whether it supports the claim is still the LLM's judgement.",
        "\"Not found\" means not found in the files that were read.",
        "RepoProof reads code without running it, so it cannot confirm performance or runtime behaviour.",
        "Free hosting sleeps when idle and loses saved audits when it restarts."])),
          P("Next steps", h2)]
    s += bullets(["A GitHub Action that flags README claims a pull request makes untrue.",
                  "A larger labelled set drawn from real repositories.",
                  "Persistent storage and private repository support."])
    s += [P("Credits", h2),
          P("FastAPI, Uvicorn, LangGraph, rank-bm25, HTTPX, Pydantic, python-dotenv and ReportLab. LLM inference by Groq "
            "running OpenAI's gpt-oss open-weight models. Developed with AI coding assistance from Claude Code."
            " The demo video's voiceover is AI generated with Kokoro (open source).")]
    return s


def footer(c, doc):
    c.setFont("Helvetica", 8)
    c.setFillColor(SOFT)
    c.drawString(20 * mm, 11 * mm, "RepoProof")
    c.drawRightString(A4[0] - 20 * mm, 11 * mm, str(doc.page))


def source_files():
    """Only files git would track, so .env and databases can never end up in the zip."""
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                         cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    return sorted(p for p in out.split("\0") if p and (ROOT / p).is_file())


def main():
    OUT.mkdir(exist_ok=True)
    SimpleDocTemplate(str(PDF), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm,
                      bottomMargin=20 * mm, title="RepoProof: project explainer", author="RepoProof team"
                      ).build(story(), onFirstPage=footer, onLaterPages=footer)
    target = OUT / "RepoProof_Submission.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(PDF, PDF.name)
        for path in source_files():
            z.write(ROOT / path, f"repoproof/{path}")
    print(f"{PDF}\n{target} ({target.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
