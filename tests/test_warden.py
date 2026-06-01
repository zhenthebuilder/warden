"""Tests for the Warden engine, checks, and governed loop.

Run with:  python -m pytest -q   (or: python tests/test_warden.py)
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from warden import Contract, evaluate, govern  # noqa: E402
from warden.contract import Check  # noqa: E402
from warden.agent import AgentResult  # noqa: E402


def _workdir_with(files):
    d = tempfile.mkdtemp()
    for name, content in files.items():
        p = Path(d) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return d


def test_file_exists_and_absent():
    d = _workdir_with({"a.txt": "hi"})
    c = Contract("t", [
        Check("has-a", "file_exists", {"path": "a.txt"}),
        Check("no-b", "file_absent", {"path": "b.txt"}),
    ])
    v = evaluate(c, d)
    assert v.accepted and v.score == 1.0


def test_regex_present_absent():
    d = _workdir_with({"s.py": "API_KEY = 'x'\n# clean\n"})
    c = Contract("t", [
        Check("has-key", "regex_present", {"path": "s.py", "pattern": "API_KEY"}),
        Check("no-todo", "regex_absent", {"path": "s.py", "pattern": "TODO"}),
    ])
    assert evaluate(c, d).accepted


def test_python_defines_and_assert():
    d = _workdir_with({"solution.py": "def add(a,b):\n    return a+b\n"})
    c = Contract("t", [
        Check("def", "python_defines", {"file": "solution.py", "symbol": "add"}),
        Check("works", "python_assert",
              {"file": "solution.py", "asserts": ["assert add(2,3)==5"]}),
    ])
    assert evaluate(c, d).accepted


def test_required_failure_rejects():
    d = _workdir_with({"solution.py": "def add(a,b):\n    return a-b\n"})
    c = Contract("t", [
        Check("works", "python_assert",
              {"file": "solution.py", "asserts": ["assert add(2,3)==5"]}),
    ])
    v = evaluate(c, d)
    assert not v.accepted
    assert v.failing[0].name == "works"


def test_advisory_does_not_block():
    d = _workdir_with({"s.py": "TODO: later\n"})
    c = Contract("t", [
        Check("advice", "regex_absent", {"path": "s.py", "pattern": "TODO"}, required=False),
    ])
    v = evaluate(c, d)
    assert v.accepted          # advisory failure does not block
    assert v.score < 1.0       # but is reflected in the score


def test_command_check():
    d = _workdir_with({})
    c = Contract("t", [
        Check("ok", "command", {"run": "exit 0"}),
        Check("bad", "command", {"run": "exit 3"}, required=False),
    ])
    v = evaluate(c, d)
    assert v.accepted
    assert any(r.name == "bad" and r.status == "fail" for r in v.results)


def test_governed_loop_repairs():
    """A fake agent that writes wrong code first, then correct code on retry
    after seeing the failing-check evidence."""
    d = tempfile.mkdtemp()
    state = {"n": 0}

    class FakeAgent:
        def run(self, prompt):
            if state["n"] == 0 and "GOVERNANCE FEEDBACK" not in prompt:
                code = "def add(a,b):\n    return a-b\n"   # wrong
            else:
                code = "def add(a,b):\n    return a+b\n"   # correct
            state["n"] += 1
            (Path(d) / "solution.py").write_text(code, encoding="utf-8")
            return AgentResult(text=code, cost_usd=0.001)

    c = Contract("t", [
        Check("works", "python_assert",
              {"file": "solution.py", "asserts": ["assert add(2,3)==5"]}),
    ])
    res = govern(c, FakeAgent(), "implement add", workdir=d, max_iters=3)
    assert res.accepted
    assert res.iterations == 2          # failed once, fixed on second try
    assert res.total_cost_usd > 0


def test_unknown_check_type_errors_not_crashes():
    d = _workdir_with({})
    c = Contract("t", [Check("x", "no_such_type", {})])
    v = evaluate(c, d)
    assert not v.accepted
    assert v.results[0].status == "error"


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"ok  {fn.__name__}")
    print(f"\n{len(fns)} passed")


if __name__ == "__main__":
    _run_all()
