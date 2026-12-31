"""Data contracts between agents. Every LLM reply is validated against these."""
from typing import Literal

from pydantic import BaseModel, Field, field_validator

Verdict = Literal["supported", "partial", "not_found", "unverified"]


class Claim(BaseModel):
    text: str = Field(min_length=3, max_length=400)
    readme_quote: str = Field(min_length=3, max_length=600)


class ClaimList(BaseModel):
    claims: list[Claim]


class Draft(BaseModel):
    """What the Verifier proposes. Nothing here is trusted until the Guard passes it."""
    verdict: Literal["supported", "partial", "not_found"]
    file_path: str = ""
    quote: str = ""
    reasoning: str = ""
    next_query: str = ""

    @field_validator("reasoning")
    @classmethod
    def trim(cls, v: str) -> str:
        return v[:600]


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props),
            "additionalProperties": False}


_S = {"type": "string"}
CLAIMS_SCHEMA = _obj({"claims": {"type": "array", "items": _obj({"text": _S, "readme_quote": _S})}})


def draft_schema(paths: list[str]) -> dict:
    """The model may only cite files it was shown, so a misspelled path is impossible."""
    return _obj({
        "verdict": {"type": "string", "enum": ["supported", "partial", "not_found"]},
        "file_path": {"type": "string", "enum": [*dict.fromkeys(paths), ""]},
        "quote": _S, "reasoning": _S, "next_query": _S,
    })
