"""LLM backend: headless Claude Code (`claude -p`) on the user's subscription.

- No tools, no MCP, no settings, no session persistence, run from an empty cwd (no CLAUDE.md).
- ANTHROPIC_API_KEY is stripped from the child env so calls never fall through to API billing.
- Disk cache (sha256 of model + system + prompt + schema) makes reruns free and deterministic.
- Token-bucket limiter on call rate + exponential backoff on rate/usage-limit errors.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from watchfloor.config import REPO_ROOT

DEFAULT_CACHE = REPO_ROOT / ".cache" / "llm"
# Subscription window exhausted: waiting minutes will not help, so stop immediately (the run is resumable).
_USAGE_LIMIT = ("usage limit", "hit your", "-hour limit", "weekly limit", "limit reached", "limit · resets")
_RETRYABLE = ("rate limit", "rate_limit", "429", "overloaded", "529", "usage limit", "try again", "timed out")


class LLMError(RuntimeError):
    pass


class UsageLimitError(LLMError):
    """Subscription usage limit still hit after all retries: a hard stop for a bench run."""


@dataclass
class LLMResult:
    text: str
    structured: Any | None
    model: str               # canonical model id reported by the CLI, e.g. claude-sonnet-5-5
    usage: dict
    cached: bool
    duration_s: float = 0.0

    @property
    def input_tokens(self) -> int:
        u = self.usage or {}
        return int(u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0))

    @property
    def output_tokens(self) -> int:
        return int((self.usage or {}).get("output_tokens", 0))


class TokenBucket:
    def __init__(self, rate_per_min: float, burst: int):
        self.rate = rate_per_min / 60.0
        self.capacity = burst
        self.tokens = float(burst)
        self.t = time.monotonic()
        self.lock = threading.Lock()

    def acquire(self, sleep: Callable[[float], None] = time.sleep) -> None:
        while True:
            with self.lock:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.t) * self.rate)
                self.t = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                wait = (1 - self.tokens) / self.rate
            sleep(wait)


Runner = Callable[[list[str], str, dict, str, int], tuple[int, str, str]]


def _subprocess_runner(cmd: list[str], stdin: str, env: dict, cwd: str, timeout: int) -> tuple[int, str, str]:
    p = subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8",
                       env=env, cwd=cwd, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


@dataclass
class ClaudeCLI:
    model: str = "sonnet"
    cache_dir: Path | None = DEFAULT_CACHE
    calls_per_min: float = 20
    burst: int = 5
    max_retries: int = 6
    backoff_base_s: float = 20.0
    timeout_s: int = 300
    effort: str | None = None
    runner: Runner = _subprocess_runner
    sleep: Callable[[float], None] = time.sleep
    stats: dict = field(default_factory=lambda: {"calls": 0, "cache_hits": 0, "retries": 0,
                                                  "input_tokens": 0, "output_tokens": 0})

    def __post_init__(self):
        self.bucket = TokenBucket(self.calls_per_min, self.burst)
        self._cwd = tempfile.mkdtemp(prefix="watchfloor_llm_")  # empty: no CLAUDE.md, no project settings
        self.exe = shutil.which("claude") or "claude"

    def _key(self, system: str, prompt: str, schema: dict | None) -> str:
        blob = json.dumps({"m": self.model, "e": self.effort, "s": system, "p": prompt, "j": schema}, sort_keys=True)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def complete(self, system: str, prompt: str, schema: dict | None = None) -> LLMResult:
        key = self._key(system, prompt, schema)
        path = self.cache_dir / key[:2] / f"{key}.json" if self.cache_dir else None
        if path and path.exists():
            d = json.loads(path.read_text(encoding="utf-8"))
            self.stats["cache_hits"] += 1
            return LLMResult(d["text"], d.get("structured"), d["model"], d.get("usage", {}), True)

        cmd = [self.exe, "-p", "--output-format", "json", "--model", self.model, "--tools", "",
               "--no-session-persistence", "--strict-mcp-config", "--setting-sources", "",
               "--system-prompt", system]
        if schema is not None:
            cmd += ["--json-schema", json.dumps(schema)]
        if self.effort:
            cmd += ["--effort", self.effort]
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}

        last = ""
        for attempt in range(self.max_retries + 1):
            self.bucket.acquire(self.sleep)
            t0 = time.monotonic()
            try:
                rc, out, err = self.runner(cmd, prompt, env, self._cwd, self.timeout_s)
            except subprocess.TimeoutExpired:
                rc, out, err = 1, "", "timed out"
            dur = time.monotonic() - t0
            d = _parse(out)
            ok = rc == 0 and d is not None and not d.get("is_error")
            if ok and schema is not None and d.get("structured_output") is None:
                ok, err = False, "missing structured_output"
            if ok:
                model = next(iter(d.get("modelUsage") or {}), self.model)
                res = LLMResult(d.get("result", ""), d.get("structured_output"), model, d.get("usage", {}), False, dur)
                self.stats["calls"] += 1
                self.stats["input_tokens"] += res.input_tokens
                self.stats["output_tokens"] += res.output_tokens
                if path:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(json.dumps({"text": res.text, "structured": res.structured, "model": res.model,
                                                "usage": res.usage, "model_alias": self.model}), encoding="utf-8")
                return res
            last = (str(d.get("result")) if d else "") + " " + (err or "")[-500:]
            if any(u in last.lower() for u in _USAGE_LIMIT):
                raise UsageLimitError(last.strip()[:500])
            retryable = any(s in last.lower() for s in _RETRYABLE) or err == "missing structured_output"
            if not retryable or attempt == self.max_retries:
                break
            self.stats["retries"] += 1
            self.sleep(min(self.backoff_base_s * (2 ** attempt), 600))
        if "rate limit" in last.lower() or "429" in last:
            raise UsageLimitError(last.strip()[:500])
        raise LLMError(last.strip()[:500])


def _parse(out: str) -> dict | None:
    try:
        d = json.loads(out)
        return d if isinstance(d, dict) else None
    except (json.JSONDecodeError, TypeError):
        return None
