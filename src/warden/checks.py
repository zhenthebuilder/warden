"""Built-in check implementations and a registry.

Each check is ``fn(params: dict, ctx: CheckContext) -> (status, evidence)``
where status is one of verdict.PASS / FAIL / ERROR. New check types can be
registered with :func:`register`.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from .verdict import PASS, FAIL, ERROR

CheckFn = Callable[[Dict[str, Any], "CheckContext"], Tuple[str, str]]
_REGISTRY: Dict[str, CheckFn] = {}


@dataclass
class CheckContext:
    workdir: Path
    backend: Optional[Any] = None  # ShellAgent-like, for llm_judge
    timeout: int = 60


def register(type_name: str) -> Callable[[CheckFn], CheckFn]:
    def deco(fn: CheckFn) -> CheckFn:
        _REGISTRY[type_name] = fn
        return fn
    return deco


def get_check(type_name: str) -> Optional[CheckFn]:
    return _REGISTRY.get(type_name)


def registered_types() -> list:
    return sorted(_REGISTRY)


def _resolve(ctx: CheckContext, path: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else (ctx.workdir / p)


# --------------------------------------------------------------------------- #
# File / content checks
# --------------------------------------------------------------------------- #
@register("file_exists")
def file_exists(params, ctx):
    path = params["path"]
    p = _resolve(ctx, path)
    if p.exists():
        return PASS, f"{path} exists"
    return FAIL, f"expected file '{path}' does not exist under {ctx.workdir}"


@register("file_absent")
def file_absent(params, ctx):
    path = params["path"]
    p = _resolve(ctx, path)
    if not p.exists():
        return PASS, f"{path} absent as required"
    return FAIL, f"file '{path}' should be absent but exists"


@register("regex_present")
def regex_present(params, ctx):
    path, pattern = params["path"], params["pattern"]
    p = _resolve(ctx, path)
    if not p.exists():
        return FAIL, f"{path} missing (cannot match /{pattern}/)"
    text = p.read_text(encoding="utf-8", errors="replace")
    if re.search(pattern, text, re.MULTILINE):
        return PASS, f"/{pattern}/ found in {path}"
    return FAIL, f"/{pattern}/ NOT found in {path}"


@register("regex_absent")
def regex_absent(params, ctx):
    path, pattern = params["path"], params["pattern"]
    p = _resolve(ctx, path)
    if not p.exists():
        return PASS, f"{path} missing, pattern trivially absent"
    text = p.read_text(encoding="utf-8", errors="replace")
    m = re.search(pattern, text, re.MULTILINE)
    if m:
        return FAIL, f"forbidden /{pattern}/ found in {path}: ...{m.group(0)[:80]}..."
    return PASS, f"/{pattern}/ absent from {path}"


# --------------------------------------------------------------------------- #
# Command check: the workhorse for "run the tests / linter / build"
# --------------------------------------------------------------------------- #
@register("command")
def command(params, ctx):
    cmd = params["run"]
    expect_exit = int(params.get("expect_exit", 0))
    cwd = _resolve(ctx, params["cwd"]) if params.get("cwd") else ctx.workdir
    timeout = int(params.get("timeout", ctx.timeout))
    try:
        proc = subprocess.run(
            cmd, shell=True, cwd=str(cwd), capture_output=True,
            text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return ERROR, f"command timed out after {timeout}s: {cmd}"
    tail = (proc.stdout + "\n" + proc.stderr).strip()
    if proc.returncode == expect_exit:
        return PASS, f"`{cmd}` exited {proc.returncode} (expected {expect_exit})"
    return FAIL, (f"`{cmd}` exited {proc.returncode} (expected {expect_exit})\n"
                  f"{tail[:1500]}")


# --------------------------------------------------------------------------- #
# Python checks
# --------------------------------------------------------------------------- #
def _run_python(code: str, ctx: CheckContext) -> subprocess.CompletedProcess:
    """Run a python snippet in a subprocess rooted at the workdir."""
    with tempfile.NamedTemporaryFile(
        "w", suffix=".py", dir=str(ctx.workdir), delete=False, encoding="utf-8"
    ) as fh:
        fh.write(code)
        tmp = fh.name
    try:
        return subprocess.run(
            [sys.executable, tmp], cwd=str(ctx.workdir),
            capture_output=True, text=True, timeout=ctx.timeout,
        )
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


@register("python_defines")
def python_defines(params, ctx):
    """Check that importing `file` yields a callable/attribute `symbol`."""
    file = params["file"]
    name = params.get("symbol", params.get("name"))
    if not name:
        return ERROR, "python_defines requires a 'symbol' param"
    must_call = bool(params.get("callable", True))
    code = textwrap.dedent(f"""
        import types
        _src = open({file!r}, encoding="utf-8").read()
        m = types.ModuleType("delivered")
        m.__file__ = {file!r}
        exec(compile(_src, {file!r}, "exec"), m.__dict__)
        assert hasattr(m, {name!r}), "missing symbol {name}"
        obj = getattr(m, {name!r})
        if {must_call!r}:
            assert callable(obj), "{name} is not callable"
        print("OK")
    """)
    proc = _run_python(code, ctx)
    if proc.returncode == 0:
        return PASS, f"{file} defines callable {name}"
    return FAIL, f"{file} failed to define {name}:\n{(proc.stderr or proc.stdout)[:1500]}"


@register("python_assert")
def python_assert(params, ctx):
    """Run a list of assertion lines after an optional setup block.

    params:
      file:    python file to import (its symbols become available)
      import_as: name to bind the module (default: module stem)
      setup:   optional code run before asserts
      asserts: list[str] of assertion statements (each must not raise)
      star_import: if true, do `from <mod> import *` (default true)
    """
    file = params.get("file")
    setup = params.get("setup", "")
    asserts = params.get("asserts", [])
    star = bool(params.get("star_import", True))
    if isinstance(asserts, str):
        asserts = [asserts]

    header = ""
    if file:
        header = textwrap.dedent(f"""
            import types as _types
            _src = open({file!r}, encoding="utf-8").read()
            _m = _types.ModuleType("delivered")
            _m.__file__ = {file!r}
            exec(compile(_src, {file!r}, "exec"), _m.__dict__)
        """)
        if star:
            header += f"globals().update({{k: getattr(_m, k) for k in dir(_m) if not k.startswith('__')}})\n"
        header += f"{Path(file).stem} = _m\n"

    body_lines = [header, setup or ""]
    for i, a in enumerate(asserts):
        body_lines.append(a)
    body_lines.append("print('ALL_ASSERTS_OK')")
    code = "\n".join(body_lines)
    proc = _run_python(code, ctx)
    if proc.returncode == 0 and "ALL_ASSERTS_OK" in proc.stdout:
        return PASS, f"{len(asserts)} assertion(s) passed"
    return FAIL, (f"assertion failure:\n{(proc.stderr or proc.stdout)[:1500]}")


# --------------------------------------------------------------------------- #
# LLM-judge check (fuzzy criteria) — uses a pluggable model backend
# --------------------------------------------------------------------------- #
@register("llm_judge")
def llm_judge(params, ctx):
    """Ask a model whether the deliverable satisfies a rubric.

    params:
      prompt:    rubric / question (the judge answers YES or NO)
      file:      optional file whose contents are appended to the prompt
    The judge must answer with a line starting YES or NO.
    """
    if ctx.backend is None:
        return ERROR, "llm_judge requires a model backend (none configured)"
    rubric = params["prompt"]
    content = ""
    if params.get("file"):
        p = _resolve(ctx, params["file"])
        if p.exists():
            content = p.read_text(encoding="utf-8", errors="replace")[:8000]
    full = (
        "You are a strict reviewer. Answer the question about the deliverable.\n"
        "Respond with a single line beginning with YES or NO, then a brief reason.\n\n"
        f"QUESTION:\n{rubric}\n\n"
        f"DELIVERABLE:\n{content}\n"
    )
    try:
        out = ctx.backend.complete(full).strip()
    except Exception as e:  # noqa: BLE001
        return ERROR, f"judge backend error: {e}"
    first = out.splitlines()[0].strip().upper() if out else ""
    if first.startswith("YES"):
        return PASS, out[:500]
    if first.startswith("NO"):
        return FAIL, out[:500]
    return ERROR, f"judge gave non-YES/NO answer: {out[:300]}"
