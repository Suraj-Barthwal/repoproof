"""Groq client: strict JSON schema, validation retry, backoff and model fallback."""
import json
import threading
import time

import httpx
from pydantic import BaseModel, ValidationError

from . import config

URL = "https://api.groq.com/openai/v1/chat/completions"
MAX_WAIT = 65       # a longer wait means a daily quota, not a per-minute limit
MAX_ROUNDS = 5
# All audits share one Groq quota. Taking turns, including while waiting out a rate limit,
# stops one audit from starving another until it gives up.
_turn = threading.Lock()


class LLMUnavailable(Exception):
    """The LLM cannot be used right now; callers degrade to keyword mode."""


class LLM:
    def __init__(self, on_event=lambda msg: None, transport=None, sleep=time.sleep):
        self.on_event, self.sleep = on_event, sleep
        self.models = list(dict.fromkeys(m for m in (config.GROQ_MODEL, config.GROQ_FALLBACK_MODEL) if m))
        self.http = httpx.Client(timeout=60, transport=transport)
        self.calls = self.tokens = 0

    def close(self):
        self.http.close()

    def _post(self, messages: list[dict], name: str, schema: dict) -> str:
        with _turn:
            return self._post_now(messages, name, schema)

    def _post_now(self, messages: list[dict], name: str, schema: dict) -> str:
        """One completed call. 429 switches model first, then waits."""
        for round_no in range(MAX_ROUNDS):
            waits = []
            for model in self.models:
                body = {
                    "model": model, "messages": messages, "temperature": 0,
                    "max_completion_tokens": 2000,
                    "response_format": {"type": "json_schema", "json_schema": {
                        "name": name, "strict": "gpt-oss" in model, "schema": schema}},
                }
                if "gpt-oss" in model:
                    body["reasoning_effort"] = "low"
                try:
                    r = self.http.post(URL, json=body,
                                       headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"})
                except httpx.HTTPError:
                    waits.append(2.0 ** round_no)
                    continue
                if r.status_code == 200:
                    data = r.json()
                    self.calls += 1
                    self.tokens += data.get("usage", {}).get("total_tokens", 0)
                    return data["choices"][0]["message"].get("content") or ""
                if r.status_code in (401, 403):
                    raise LLMUnavailable("Groq rejected the API key")
                if r.status_code == 429:
                    try:
                        waits.append(float(r.headers.get("retry-after", "")))
                    except ValueError:
                        waits.append(2.0 ** (round_no + 1))
                    self.on_event(f"{model} is rate limited")
                elif r.status_code == 400:
                    return ""   # schema generation failed; the validation retry handles it
                else:
                    waits.append(2.0 ** round_no)
            wait = min(waits) if waits else 1.0
            if wait > MAX_WAIT:
                raise LLMUnavailable("Groq quota is exhausted for now")
            if round_no < MAX_ROUNDS - 1:
                self.on_event(f"waiting {wait:.0f}s before retrying")
                self.sleep(wait)
        raise LLMUnavailable("Groq did not answer after several retries")

    def ask(self, system: str, user: str, model_cls: type[BaseModel], schema: dict) -> BaseModel:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        for attempt in range(2):
            raw = self._post(messages, model_cls.__name__.lower(), schema)
            try:
                return model_cls.model_validate(json.loads(raw))
            except (json.JSONDecodeError, ValidationError):
                if attempt == 0:
                    self.on_event("reply failed schema validation, retrying once")
                    messages.append({"role": "user", "content": "Your last reply was not valid. "
                                     "Return only JSON that matches the schema."})
        raise LLMUnavailable("the model returned invalid JSON twice")
