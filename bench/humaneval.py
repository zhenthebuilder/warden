"""HumanEval helpers: load tasks, assemble runnable programs, extract
docstring-example assertions (the deployer-visible contract), and run the
official held-out grader.

No part of the official `test` field is ever shown to the agent or used in a
contract — it is only used by :func:`official_pass` to score real correctness.
"""

from __future__ import annotations

import ast
import doctest
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

DATA = Path(__file__).parent / "data" / "HumanEval.jsonl"


@dataclass
class Task:
    task_id: str
    prompt: str
    entry_point: str
    test: str
    canonical_solution: str = ""

    @property
    def header(self) -> str:
        """Everything in the prompt before the target `def` (imports, helpers)."""
        marker = f"def {self.entry_point}"
        idx = self.prompt.find(marker)
        return self.prompt[:idx] if idx >= 0 else ""


def load_tasks(subset: Optional[int] = None, path: Path = DATA) -> List[Task]:
    tasks: List[Task] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            tasks.append(Task(
                task_id=d["task_id"], prompt=d["prompt"],
                entry_point=d["entry_point"], test=d["test"],
                canonical_solution=d.get("canonical_solution", ""),
            ))
    tasks.sort(key=lambda t: int(t.task_id.split("/")[1]))  # deterministic order
    if subset is not None:
        tasks = tasks[:subset]
    return tasks


_FENCE = re.compile(r"```(?:python)?\s*(.*?)```", re.DOTALL)


def strip_fences(text: str) -> str:
    blocks = _FENCE.findall(text)
    if blocks:
        # Concatenate ALL fenced code blocks (models often emit one block per
        # function in a multi-function deliverable).
        return "\n\n".join(b.strip() for b in blocks)
    # No fence: keep leading whitespace (it may be a function *body* whose
    # indentation is significant); only trim the trailing edge.
    return text.rstrip()


def assemble_program(task: Task, completion: str) -> str:
    """Turn a model completion into a runnable module defining entry_point.

    Handles both "full function" completions (which may restate the signature)
    and "body only" completions. Applied identically to both arms, so it does
    not bias the A/B comparison.
    """
    code = strip_fences(completion)
    marker = f"def {task.entry_point}"
    if marker in code:
        # Full function (possibly with leading imports / chatter). Keep from the
        # first relevant def onward, and prepend the prompt header (imports).
        # Also keep any import lines that appear in the completion before the def.
        idx = code.find(marker)
        pre = code[:idx]
        import_lines = "\n".join(
            ln for ln in pre.splitlines()
            if ln.startswith("import ") or ln.startswith("from ")
        )
        func = code[idx:]
        parts = [task.header.rstrip("\n"), import_lines, func]
        return "\n".join(p for p in parts if p.strip()) + "\n"
    # Treat as a function body: indent-continue the prompt.
    body = code
    if not body.startswith((" ", "\t")):
        body = "\n".join("    " + ln if ln.strip() else ln for ln in body.splitlines())
    return task.prompt + body + "\n"


def extract_example_asserts(task: Task) -> List[str]:
    """Extract assertions from the entry_point docstring `>>>` examples.

    Uses doctest to parse, then converts each (source, want) pair to an
    `assert (source) == <literal>` when the expected value is a Python literal.
    Returns [] if the docstring has no usable examples.
    """
    # Pull the docstring of the entry point from the prompt.
    try:
        tree = ast.parse(task.prompt + "    pass\n")
    except SyntaxError:
        return []
    doc = None
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == task.entry_point:
            doc = ast.get_docstring(node)
            break
    if not doc:
        return []
    asserts: List[str] = []
    parser = doctest.DocTestParser()
    try:
        examples = parser.get_examples(doc)
    except ValueError:
        return []
    for ex in examples:
        src = ex.source.strip()
        want = ex.want.strip()
        if not src or not want:
            continue
        if task.entry_point not in src:
            continue  # skip examples that don't call the function
        try:
            val = ast.literal_eval(want)
        except (ValueError, SyntaxError):
            continue  # expected value isn't a simple literal; skip
        asserts.append(f"assert ({src}) == ({val!r})")
    return asserts


def strip_examples(task: Task) -> tuple:
    """Remove the docstring `>>>`/Example block from the prompt, keeping the
    prose description. Models a harder setting: the agent gets the spec, while
    the acceptance examples live only in the deployer's contract. Returns
    (new_prompt, removed_bool). Applied identically to both A/B arms.
    """
    p = task.prompt
    m = re.search(r"def\s+" + re.escape(task.entry_point) + r"\b", p)
    if not m:
        return p, False
    q = None
    for quote in ('"""', "'''"):
        i = p.find(quote, m.end())
        if i != -1 and (q is None or i < q[0]):
            q = (i, quote)
    if not q:
        return p, False
    start, quote = q
    close = p.find(quote, start + 3)
    if close == -1:
        return p, False
    doc = p[start + 3:close]
    gi = doc.find(">>>")
    if gi == -1:
        mm = re.search(r"\n\s*[Ee]xample", doc)
        gi = mm.start() if mm else -1
    if gi == -1:
        return p, False
    new_doc = doc[:gi].rstrip() + "\n    "
    return p[:start + 3] + new_doc + p[close:], True


def official_pass(task: Task, completion: str, timeout: int = 15) -> tuple:
    """Run the official held-out HumanEval grader. Returns (passed, detail)."""
    program = assemble_program(task, completion)
    full = program + "\n\n" + task.test + f"\n\ncheck({task.entry_point})\n"
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
        fh.write(full)
        tmp = fh.name
    try:
        proc = subprocess.run([sys.executable, tmp], capture_output=True,
                              text=True, timeout=timeout)
        if proc.returncode == 0:
            return True, "ok"
        return False, (proc.stderr or proc.stdout)[-600:]
    except subprocess.TimeoutExpired:
        return False, f"timeout>{timeout}s"
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
