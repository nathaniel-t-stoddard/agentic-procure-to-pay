"""One Messages API call, run live, recorded or replayed.

* ``LiveClient``      - the official SDK (``beta.messages.create``): adaptive thinking, explicit effort,
                        server-side refusal fallbacks.
* ``ReplayClient``    - returns a recorded response for the same request; no network, no cost (CI, the demo).
* ``RecordingClient`` - live calls that also save fixtures for replay.
* ``ScriptedClient``  - canned responses for unit tests.

The replay key is a hash of everything the response depends on: the prompt version, model, system prompt,
tools and the full message history (which includes earlier recorded assistant turns, so a multi-turn tool
loop replays turn by turn). Any change to the prompt, the tools or the data a tool returned misses the
recording, and the caller falls back rather than replaying a stale answer.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Protocol

import structlog

log = structlog.get_logger("llm")
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(RuntimeError):
    pass


class ReplayMissError(LLMError):
    def __init__(self, key: str) -> None:
        super().__init__(f"No recorded response for this request (replay key {key[:12]}).")
        self.key = key


class LLMClient(Protocol):
    mode: str

    def has_recording(self, key: str) -> bool: ...
    async def create(self, request: dict[str, Any], key: str, label: str) -> dict[str, Any]: ...


def request_key(request: dict[str, Any], prompt_version: str, model: str) -> str:
    blob = json.dumps(
        {"v": prompt_version, "model": model, **request}, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(blob.encode()).hexdigest()


class LiveClient:
    mode = "live"

    def __init__(self, model: str, effort: str, max_tokens: int, timeout_s: float = 180.0) -> None:
        import anthropic  # lazily, so replay and tests need neither credentials nor network

        # The zero-argument client resolves ANTHROPIC_API_KEY or an `ant auth login` profile.
        self._client = anthropic.AsyncAnthropic(timeout=timeout_s, max_retries=2)
        self.model, self.effort, self.max_tokens = model, effort, max_tokens

    def has_recording(self, key: str) -> bool:
        return True

    async def create(self, request: dict[str, Any], key: str, label: str) -> dict[str, Any]:
        output_config = {"effort": self.effort, **request.pop("output_config", {})}
        message = await self._client.beta.messages.create(  # type: ignore[call-overload]
            model=self.model,
            max_tokens=self.max_tokens,
            thinking={"type": "adaptive"},
            output_config=output_config,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            # Automatic prompt caching: the agent re-sends its system prompt, tools and growing history each
            # turn, so later turns read the prefix from cache. Not part of the replay key.
            cache_control={"type": "ephemeral"},
            **request,
        )
        data: dict[str, Any] = message.to_dict()
        log.info(
            "llm_call",
            label=label,
            model=data.get("model"),
            stop_reason=data.get("stop_reason"),
            request_id=getattr(message, "_request_id", None),
            usage=data.get("usage"),
            key=key[:12],
        )
        return data


class ReplayClient:
    mode = "replay"

    def __init__(self, fixtures_dir: Path) -> None:
        self.dir = fixtures_dir

    def path_for(self, key: str) -> Path:
        return self.dir / f"{key}.json"

    def has_recording(self, key: str) -> bool:
        return self.path_for(key).exists()

    async def create(self, request: dict[str, Any], key: str, label: str) -> dict[str, Any]:
        path = self.path_for(key)
        if not path.exists():
            raise ReplayMissError(key)
        response: dict[str, Any] = json.loads(path.read_text())["response"]
        return response


class RecordingClient:
    mode = "record"

    def __init__(self, live: LiveClient, replay: ReplayClient) -> None:
        self.live, self.replay = live, replay

    def has_recording(self, key: str) -> bool:
        return True

    async def create(self, request: dict[str, Any], key: str, label: str) -> dict[str, Any]:
        response = await self.live.create(dict(request), key, label)
        self.replay.dir.mkdir(parents=True, exist_ok=True)
        self.replay.path_for(key).write_text(
            json.dumps({"key": key, "label": label, "response": response}, indent=1, sort_keys=True, default=str)
        )
        return response


class ScriptedClient:
    """Returns pre-baked responses in order and records the requests it saw (tests)."""

    mode = "scripted"

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    def has_recording(self, key: str) -> bool:
        return bool(self.responses)

    async def create(self, request: dict[str, Any], key: str, label: str) -> dict[str, Any]:
        self.requests.append(json.loads(json.dumps(request, default=str)))
        if not self.responses:
            raise LLMError("ScriptedClient exhausted")
        return self.responses.pop(0)


def build_client(mode: str, *, model: str, effort: str, max_tokens: int, fixtures_dir: Path) -> LLMClient:
    replay = ReplayClient(fixtures_dir)
    if mode == "replay":
        return replay
    live = LiveClient(model, effort, max_tokens)
    return RecordingClient(live, replay) if mode == "record" else live
