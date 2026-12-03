"""SecRL's own BaselineAgent (pinned source, unmodified), driven by the same `claude -p` model as Watchfloor.

Adapter choices (stated in the README):
- Only secgym/agents/baseline_agent.py is loaded: the `secgym.agents` package __init__ (which imports every agent
  and their dependencies) is bypassed with a namespace stub. No SecRL file is modified.
- `_call_llm` is overridden: the chat history is rendered into one prompt for `claude -p` (single-turn CLI),
  exactly as Watchfloor's own calls are. The agent's prompts, parsing and retry logic are SecRL's.
- The environment mirrors ExcytinEnv.step (raw SQL, stringified rows, 15-row cut only when the string exceeds
  100000 chars, error text format, 30 s statement timeout) but connects as the read-only user, not root.
"""
from __future__ import annotations

import sys
import types
from typing import Any

from watchfloor import config
from watchfloor.db import ro_connect
from watchfloor.graph.run import full_question

_SECRL = str(config.SECRL_ROOT)


def _load():
    if _SECRL not in sys.path:
        sys.path.insert(0, _SECRL)
    if "secgym.agents" not in sys.modules:
        import secgym  # noqa: F401  (plain package, empty __init__)
        pkg = types.ModuleType("secgym.agents")
        pkg.__path__ = [str(config.SECRL_ROOT / "secgym" / "agents")]
        sys.modules["secgym.agents"] = pkg
    from secgym.agents import baseline_agent
    return baseline_agent


class _NoClient:
    def __init__(self, *a, **k):
        pass


BASELINE_SYSTEM = "You are a helpful assistant."


def render_messages(messages: list[dict]) -> str:
    parts = [f"<{m['role']}>\n{m['content']}\n</{m['role']}>" for m in messages]
    return ("Below is a conversation so far. Write the assistant's next message only.\n\n" + "\n\n".join(parts))


def make_baseline_agent(llm, max_steps: int = 25):
    mod = _load()
    Base = mod.BaselineAgent

    class ClaudeCLIBaselineAgent(Base):
        def __init__(self):
            orig = mod.OpenAIWrapper
            mod.OpenAIWrapper = _NoClient           # never construct an OpenAI/autogen client
            try:
                # model name contains "claude" => SecRL's Claude path: O1_PROMPT as the first user message
                super().__init__(config_list=[{"model": f"claude-{llm.model}", "api_type": "claude_cli"}],
                                 max_steps=max_steps)
            finally:
                mod.OpenAIWrapper = orig
            self.llm = llm
            self.models: list[str] = []
            self.tokens_in = 0
            self.tokens_out = 0
            self.llm_calls = 0

        def _call_llm(self, messages):
            res = self.llm.complete(BASELINE_SYSTEM, render_messages(messages))
            if res.model not in self.models:
                self.models.append(res.model)
            self.tokens_in += res.input_tokens
            self.tokens_out += res.output_tokens
            self.llm_calls += 1
            return res.text

        def reset(self, change_seed=True):
            super().reset(change_seed)
            self.models, self.tokens_in, self.tokens_out, self.llm_calls = [], 0, 0, 0

    return ClaudeCLIBaselineAgent()


class SecRLStyleEnv:
    """ExcytinEnv.step semantics over the read-only connection."""

    def __init__(self, incident: str, max_steps: int = 25, max_entry_return: int = 15, max_str_len: int = 100000):
        self.conn = ro_connect(incident, timeout_ms=30000)   # SecRL: SET SESSION MAX_EXECUTION_TIME=30000
        self.cursor = self.conn.cursor()
        self.max_steps, self.max_entry_return, self.max_str_len = max_steps, max_entry_return, max_str_len
        self.step_count = 0
        self.trajectory: list[dict] = []

    def reset(self, question: dict) -> str:
        self.step_count, self.trajectory = 0, []
        return full_question(question)

    def step(self, action: str, submit: bool = False) -> tuple[Any, bool]:
        ok = True
        if submit:
            obs = ""
        elif self.step_count < self.max_steps:
            try:
                self.cursor.execute(action)
                rows = self.cursor.fetchall() if self.cursor.with_rows else []
                n = len(rows)
                cut = len(str(rows)) > self.max_str_len and n > self.max_entry_return
                if cut:
                    rows = rows[: self.max_entry_return]
                obs = str(rows)
                if cut:
                    obs = f"Retrieved {n} entries. Displaying first {self.max_entry_return} entries.\n{obs}"
            except Exception as e:
                obs, ok = f"{e.__class__.__name__}: {e.__context__}", False
                try:  # keep the connection usable after an error
                    self.cursor.close()
                except Exception:
                    pass
                self.cursor = self.conn.cursor()
        else:
            obs = ""
        self.step_count += 1
        self.trajectory.append({"action": action, "observation": str(obs)[:2000], "submit": submit, "query_success": ok})
        return obs, ok

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass


def run_baseline(question: dict, incident: str, llm, max_steps: int = 25) -> dict:
    """Same loop as SecRL experiments/run_exp.py (one trial)."""
    agent = make_baseline_agent(llm, max_steps=max_steps)
    env = SecRLStyleEnv(incident, max_steps=max_steps)
    try:
        agent.reset()
        obs = env.reset(question)
        answer, submitted = "", False
        for _ in range(max_steps):
            action, submit = agent.act(obs)
            obs, _ok = env.step(action, submit=submit)
            if submit:
                answer, submitted = action, True
                break
        return {"answer": answer, "submitted": submitted, "steps": env.step_count, "llm_calls": agent.llm_calls,
                "llm_models": agent.models, "tokens_in": agent.tokens_in, "tokens_out": agent.tokens_out,
                "stop_reason": "answered" if submitted else "max_steps", "transcript": env.trajectory}
    finally:
        env.close()
