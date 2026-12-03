"""Model clients.  AnthropicClient calls the Messages API with the standard library only
(no SDK to install).  MockClient writes obviously fake placeholder content so the whole
pipeline can be tried offline."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request

DEFAULT_MODEL = "claude-sonnet-5-5"
API_URL = "https://api.anthropic.com/v1/messages"


class LLMError(Exception):
    pass


class BadReply(LLMError):
    """The model answered, but not with usable JSON. Worth asking again."""


def extract_json(text: str) -> dict:
    """Pull one JSON object out of a model reply (tolerates ```json fences and chatter)."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise BadReply("model reply contained no JSON object")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise BadReply(f"model reply was not valid JSON: {e}") from e


class AnthropicClient:
    name = "anthropic"

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, max_tokens: int = 8000, url: str = API_URL):
        self.api_key, self.model, self.max_tokens, self.url = api_key, model, max_tokens, url

    def generate(self, stage: str, system: str, prompt: str, context: dict) -> dict:
        body = json.dumps({
            "model": self.model, "max_tokens": self.max_tokens, "system": system,
            "messages": [{"role": "user", "content": prompt}],
        }).encode()
        req = urllib.request.Request(self.url, data=body, method="POST", headers={
            "content-type": "application/json", "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        })
        last = None
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=300) as r:
                    data = json.loads(r.read())
                break
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")[:300]
                if e.code in (429, 500, 502, 503, 529) and attempt < 3:
                    last = f"HTTP {e.code}"
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise LLMError(f"API error HTTP {e.code}: {detail}") from e
            except (urllib.error.URLError, TimeoutError) as e:
                last = str(e)
                if attempt < 3:
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise LLMError(f"could not reach the API: {last}") from e
        else:
            raise LLMError(f"API failed after retries: {last}")
        if data.get("stop_reason") == "max_tokens":
            raise LLMError("reply was cut off (max_tokens); try a smaller scene or raise --max-tokens")
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        return extract_json(text)


def make_client(mock: bool = False, model: str | None = None, max_tokens: int = 8000):
    if mock:
        from .mock import MockClient
        return MockClient()
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise LLMError("ANTHROPIC_API_KEY is not set. Export it, or add --mock to try the pipeline "
                       "with placeholder content.")
    return AnthropicClient(key, model or os.environ.get("DIRECTOR_MODEL", DEFAULT_MODEL), max_tokens)
