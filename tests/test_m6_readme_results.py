"""M6: the README results block is exactly what scripts/results_table.py generates from the committed run files."""
import importlib.util
import json
import re

from watchfloor.config import REPO_ROOT

spec = importlib.util.spec_from_file_location("results_table", REPO_ROOT / "scripts" / "results_table.py")
results_table = importlib.util.module_from_spec(spec)
spec.loader.exec_module(results_table)


def readme_block() -> str:
    text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    m = re.search(re.escape(results_table.START) + r"\n(.*)\n" + re.escape(results_table.END), text, re.S)
    assert m, "README has no results block"
    return m.group(1)


def cited_runs(block: str) -> list[str]:
    return re.findall(r"^#### Run `([^`]+)`", block, re.M)


def test_readme_results_match_run_files():
    block = readme_block()
    runs = cited_runs(block)
    assert runs, "results block cites no run"
    assert block == results_table.table(runs), "README results were edited by hand or the run files changed"


def test_every_cited_run_names_models_subset_date_and_evaluator():
    for rid in cited_runs(readme_block()):
        s = json.loads((REPO_ROOT / "runs" / rid / "summary.json").read_text(encoding="utf-8"))
        assert s["date"] and s["n_questions"] and s["seed"] is not None and s["incidents"]
        for a in s["agents"].values():
            assert a["models"], "agent model ids missing"
            assert a["scores"] and all(label.startswith(("free-judge[", "exact-norm[")) for label in a["scores"])
            if any(label.startswith("free-judge") for label in a["scores"]):
                assert a["judge_models"], "judge model ids missing"
