import json

import pytest

from watchfloor.llm import ClaudeCLI, LLMError, UsageLimitError


def ok_payload(text="hi", structured=None):
    return json.dumps({"is_error": False, "result": text, "structured_output": structured,
                       "usage": {"input_tokens": 3, "output_tokens": 2},
                       "modelUsage": {"claude-sonnet-5-5": {}}})


def make(tmp_path, responses):
    calls = []

    def runner(cmd, stdin, env, cwd, timeout):
        calls.append((cmd, stdin, env))
        return responses.pop(0)
    llm = ClaudeCLI(cache_dir=tmp_path, runner=runner, sleep=lambda s: None)
    return llm, calls


def test_cache_hit_skips_cli(tmp_path):
    llm, calls = make(tmp_path, [(0, ok_payload("A"), "")])
    r1 = llm.complete("sys", "q")
    r2 = llm.complete("sys", "q")
    assert (r1.text, r1.cached, r2.text, r2.cached) == ("A", False, "A", True)
    assert len(calls) == 1 and r1.model == "claude-sonnet-5-5"


def test_no_tools_no_api_key(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    llm, calls = make(tmp_path, [(0, ok_payload(), "")])
    llm.complete("sys", "q")
    cmd, stdin, env = calls[0]
    assert cmd[cmd.index("--tools") + 1] == "" and "--no-session-persistence" in cmd
    assert "ANTHROPIC_API_KEY" not in env and stdin == "q"


def test_backoff_then_success(tmp_path):
    llm, calls = make(tmp_path, [(1, "", "API Error: 429 rate limit"), (0, ok_payload("B"), "")])
    assert llm.complete("s", "p").text == "B" and llm.stats["retries"] == 1


def test_usage_limit_raises_after_retries(tmp_path):
    llm, _ = make(tmp_path, [(1, "", "usage limit reached")] * 7)
    with pytest.raises(UsageLimitError):
        llm.complete("s", "p")


def test_non_retryable_error(tmp_path):
    llm, calls = make(tmp_path, [(1, "", "some fatal error")])
    with pytest.raises(LLMError):
        llm.complete("s", "p")
    assert len(calls) == 1


def test_structured_output_required_when_schema(tmp_path):
    llm, _ = make(tmp_path, [(0, ok_payload("x", None), ""), (0, ok_payload("x", {"a": 1}), "")])
    assert llm.complete("s", "p", schema={"type": "object"}).structured == {"a": 1}


def test_subscription_window_stops_immediately(tmp_path):
    llm, calls = make(tmp_path, [(1, json.dumps({"is_error": True, "result": "You've hit your 5-hour limit · resets 5:10am"}), "")])
    with pytest.raises(UsageLimitError):
        llm.complete("s", "p")
    assert len(calls) == 1
