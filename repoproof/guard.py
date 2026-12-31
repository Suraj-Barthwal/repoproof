"""The Guard: deterministic evidence checking. No LLM is involved here.

A quote passes only if it occurs in the named file, ignoring whitespace and typographic
variants of dashes, quotation marks and spaces, which LLMs often substitute.
This proves the evidence EXISTS. Whether it supports the claim is the Verifier's judgement.
"""
import re
from dataclasses import dataclass

MIN_QUOTE_CHARS = 8
MAX_QUOTE_CHARS = 800
DOC_SUFFIXES = (".md", ".rst", ".txt", ".adoc")
# Plain-text manifests that are real configuration, not prose.
TEXT_MANIFESTS = ("requirements", "constraints", "cmakelists")


# One-to-one replacements, applied to both the quote and the file.
TYPOGRAPHY = str.maketrans({**dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2212", "-"),
                            **dict.fromkeys("\u2018\u2019", "'"), **dict.fromkeys("\u201c\u201d", '"'),
                            **dict.fromkeys("\u00a0\u202f", " ")})


def flatten(text: str) -> str:
    return " ".join(text.translate(TYPOGRAPHY).split())


@dataclass
class GuardResult:
    ok: bool
    reason: str
    line_start: int = 0
    line_end: int = 0


def is_doc(path: str) -> bool:
    name = path.lower().rsplit("/", 1)[-1]
    return name.endswith(DOC_SUFFIXES) and not name.startswith(TEXT_MANIFESTS)


def locate(content: str, quote: str) -> tuple[int, int] | None:
    """Return the 1-based (start, end) lines of quote in content, or None."""
    needle = flatten(quote)
    if not needle:
        return None
    pieces, starts, pos = [], [], 0
    for number, line in enumerate(content.splitlines(), 1):
        flat = flatten(line)
        if flat:
            starts.append((pos, number))
            pieces.append(flat)
            pos += len(flat) + 1
    at = " ".join(pieces).find(needle)
    if at < 0:
        return None
    last = at + len(needle) - 1
    first_line = max(n for p, n in starts if p <= at)
    last_line = max(n for p, n in starts if p <= last)
    return first_line, last_line


def check(files: dict[str, str], path: str, quote: str) -> GuardResult:
    path = path.strip().removeprefix("./")
    if not path or not quote.strip():
        return GuardResult(False, "a positive verdict needs both a file path and a quote")
    if path not in files:
        return GuardResult(False, f"file '{path[:120]}' is not in the ingested repository")
    if is_doc(path):
        return GuardResult(False, "documentation cannot be evidence for documentation")
    size = len(re.sub(r"\s", "", quote))
    if size < MIN_QUOTE_CHARS:
        return GuardResult(False, f"quote is too short to be evidence ({size} characters)")
    if len(quote) > MAX_QUOTE_CHARS:
        return GuardResult(False, "quote is too long; quote only the decisive lines")
    span = locate(files[path], quote)
    if span is None:
        return GuardResult(False, f"quote does not occur in {path}")
    return GuardResult(True, "exact match", *span)
