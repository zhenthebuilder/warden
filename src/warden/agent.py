"""Pluggable agent/model backend.

An agent is any program that turns a prompt (stdin) into text (stdout). The
default :class:`ShellAgent` wraps a shell command template; a ``{prompt}``
placeholder is substituted, otherwise the prompt is piped to stdin.

A convenience constructor builds a backend around the local ``claude`` CLI,
but Warden never hard-codes a vendor: swap in any command (an Anthropic-API
script, ``ollama``, ``llm``, etc.).
"""

from __future__ import annotations

import json
import shlex
import subprocess
from dataclasses import dataclass
from typing import List, Optional


@dataclass
class AgentResult:
    text: str
    raw: str = ""
    cost_usd: float = 0.0
    ok: bool = True
    error: str = ""


class ShellAgent:
    def __init__(self, command: str, json_result: bool = False, timeout: int = 240,
                 cwd: Optional[str] = None):
        """command: shell template. If it contains '{prompt}', the prompt is
        substituted (shell-quoted); otherwise the prompt is sent on stdin.
        json_result: if true, parse stdout as JSON and read the 'result' and
        'total_cost_usd' fields (the shape emitted by `claude --output-format json`).
        cwd: working directory the agent runs in (so a file-writing agent acts on
        the deliverable directory).
        """
        self.command = command
        self.json_result = json_result
        self.timeout = timeout
        self.cwd = cwd

    @classmethod
    def claude(cls, model: str = "claude-haiku-4-5-20251001", timeout: int = 240,
               cwd: Optional[str] = None) -> "ShellAgent":
        cmd = f"claude -p --output-format json --model {shlex.quote(model)}"
        return cls(command=cmd, json_result=True, timeout=timeout, cwd=cwd)

    def complete(self, prompt: str) -> str:
        return self.run(prompt).text

    def run(self, prompt: str) -> AgentResult:
        use_stdin = "{prompt}" not in self.command
        cmd = self.command if use_stdin else self.command.format(prompt=shlex.quote(prompt))
        try:
            proc = subprocess.run(
                cmd, shell=True, input=prompt if use_stdin else None,
                capture_output=True, text=True, timeout=self.timeout,
                cwd=self.cwd,
            )
        except subprocess.TimeoutExpired:
            return AgentResult(text="", ok=False, error=f"agent timed out after {self.timeout}s")
        if proc.returncode != 0:
            return AgentResult(text="", raw=proc.stdout, ok=False,
                               error=f"agent exited {proc.returncode}: {proc.stderr[:500]}")
        out = proc.stdout
        if self.json_result:
            try:
                data = json.loads(out)
                return AgentResult(
                    text=str(data.get("result", "")),
                    raw=out,
                    cost_usd=float(data.get("total_cost_usd", 0.0) or 0.0),
                    ok=not data.get("is_error", False),
                    error=str(data.get("api_error_status") or ""),
                )
            except (json.JSONDecodeError, ValueError) as e:
                return AgentResult(text=out, raw=out, ok=False,
                                   error=f"could not parse JSON result: {e}")
        return AgentResult(text=out, raw=out, ok=True)
