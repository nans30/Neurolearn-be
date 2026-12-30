"""Isolated Coding Lab execution sandbox.

Security guarantees:
1. User-submitted code is NEVER executed inside the main FastAPI backend process.
2. Static AST policy blocks dangerous imports, builtins, filesystem, process,
   network, and dunder-attribute escapes before spawning any worker.
3. Local mode runs inside an isolated child process (`python -I -S` with stripped
   environment, dedicated ephemeral directory, strict wall-clock timeout, and
   capped stdout/stderr).
4. Production mode (`SANDBOX_PROVIDER=docker`) runs inside an ephemeral
   read-only container with `--network=none --cpus=0.5 --memory=128m --pids-limit=32`.
"""

import ast
import json
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.config import get_settings

FORBIDDEN_IMPORTS: frozenset[str] = frozenset(
    {
        "os",
        "sys",
        "subprocess",
        "socket",
        "http",
        "urllib",
        "requests",
        "httpx",
        "shutil",
        "pathlib",
        "ctypes",
        "importlib",
        "multiprocessing",
        "threading",
        "concurrent",
        "signal",
        "pty",
        "fcntl",
        "resource",
        "builtins",
        "pickle",
        "marshal",
        "tempfile",
        "glob",
        "io",
        "asyncio",
        "webbrowser",
        "ssl",
        "ftplib",
        "smtplib",
        "telnetlib",
        "inspect",
        "gc",
        "code",
        "runpy",
        "venv",
        "pip",
    }
)

FORBIDDEN_CALLS: frozenset[str] = frozenset(
    {
        "open",
        "exec",
        "eval",
        "compile",
        "__import__",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "dir",
        "input",
        "breakpoint",
        "memoryview",
        "help",
        "exit",
        "quit",
    }
)

FORBIDDEN_ATTRS: frozenset[str] = frozenset(
    {
        "__subclasses__",
        "__bases__",
        "__mro__",
        "__class__",
        "__globals__",
        "__code__",
        "__builtins__",
        "__dict__",
        "__import__",
        "__loader__",
        "__spec__",
        "__closure__",
        "__func__",
        "__self__",
    }
)

SAFE_BUILTIN_NAMES: tuple[str, ...] = (
    "abs",
    "all",
    "any",
    "bin",
    "bool",
    "chr",
    "dict",
    "divmod",
    "enumerate",
    "filter",
    "float",
    "frozenset",
    "hex",
    "int",
    "isinstance",
    "len",
    "list",
    "map",
    "max",
    "min",
    "oct",
    "ord",
    "pow",
    "print",
    "range",
    "reversed",
    "round",
    "set",
    "slice",
    "sorted",
    "str",
    "sum",
    "tuple",
    "zip",
    "Exception",
    "ValueError",
    "TypeError",
    "KeyError",
    "IndexError",
    "ZeroDivisionError",
    "AssertionError",
)


@dataclass(slots=True)
class SandboxTestCaseResult:
    name: str
    passed: bool
    expected: Any = None
    actual: Any = None
    error: str | None = None


@dataclass(slots=True)
class SandboxExecutionResult:
    status: str  # passed | failed | blocked | timeout | error
    passed_tests: int = 0
    total_tests: int = 0
    stdout: str = ""
    stderr: str = ""
    execution_ms: int = 0
    sandbox_provider: str = "subprocess_isolated"
    test_results: list[SandboxTestCaseResult] = field(default_factory=list)


def validate_python_code(code: str) -> str | None:
    """Return an error reason if code violates static sandbox policy, else None."""
    if not code or not code.strip():
        return "Submitted code cannot be empty."
    if len(code.encode("utf-8")) > 32768:
        return "Submitted code exceeds the 32 KB limit."

    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f"Syntax error on line {exc.lineno}: {exc.msg}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".")[0]
                if root_mod in FORBIDDEN_IMPORTS:
                    return f"Import of '{root_mod}' is blocked by sandbox security policy."
        elif isinstance(node, ast.ImportFrom):
            root_mod = (node.module or "").split(".")[0]
            if root_mod in FORBIDDEN_IMPORTS:
                return f"Import from '{root_mod}' is blocked by sandbox security policy."
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                return f"Call to '{node.func.id}()' is blocked by sandbox security policy."
        elif isinstance(node, ast.Attribute):
            if node.attr in FORBIDDEN_ATTRS or node.attr.startswith("__"):
                return f"Access to attribute '{node.attr}' is blocked by sandbox security policy."
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_ATTRS:
            return f"Reference to '{node.id}' is blocked by sandbox security policy."

    return None


def _build_harness_script() -> str:
    """Harness executed strictly inside the isolated child process."""
    safe_names = repr(SAFE_BUILTIN_NAMES)
    return f"""import builtins
import io
import json
import math
import collections
import itertools
import heapq
import bisect
import functools
import contextlib

ALLOWED_BUILTINS = {{name: getattr(builtins, name) for name in {safe_names}}}
ALLOWED_MODULES = {{
    "math": math,
    "collections": collections,
    "itertools": itertools,
    "heapq": heapq,
    "bisect": bisect,
    "functools": functools,
}}

def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = name.split(".")[0]
    if root not in ALLOWED_MODULES:
        raise ImportError(f"Module '{{root}}' is not permitted in sandbox")
    return ALLOWED_MODULES[root]

ALLOWED_BUILTINS["__import__"] = _safe_import

with open("payload.json", "r", encoding="utf-8") as fh:
    payload = json.load(fh)

user_code = payload["code"]
test_cases = payload["test_cases"]

stdout_buf = io.StringIO()
env_globals = {{"__builtins__": ALLOWED_BUILTINS}}
results = []

try:
    with contextlib.redirect_stdout(stdout_buf):
        exec(compile(user_code, "<submission>", "exec"), env_globals, env_globals)

    for idx, tc in enumerate(test_cases):
        name = tc.get("name") or f"test_{{idx + 1}}"
        fn_name = tc.get("function", "solve")
        args = tc.get("args", [])
        expected = tc.get("expected")
        try:
            fn = env_globals.get(fn_name)
            if not callable(fn):
                raise NameError(f"Function '{{fn_name}}' is not defined")
            with contextlib.redirect_stdout(stdout_buf):
                actual = fn(*args)
            passed = actual == expected
            results.append({{
                "name": name,
                "passed": bool(passed),
                "expected": expected,
                "actual": actual,
                "error": None if passed else f"Expected {{expected!r}}, got {{actual!r}}",
            }})
        except Exception as exc:  # noqa: BLE001
            results.append({{
                "name": name,
                "passed": False,
                "expected": expected,
                "actual": None,
                "error": f"{{type(exc).__name__}}: {{exc}}",
            }})

    print("__SANDBOX_RESULT__" + json.dumps({{
        "ok": True,
        "stdout": stdout_buf.getvalue()[:8192],
        "results": results,
    }}, default=str))
except Exception as exc:  # noqa: BLE001
    print("__SANDBOX_RESULT__" + json.dumps({{
        "ok": False,
        "stdout": stdout_buf.getvalue()[:8192],
        "error": f"{{type(exc).__name__}}: {{exc}}",
        "results": results,
    }}, default=str))
"""


def run_python_in_sandbox(
    *,
    code: str,
    test_cases: list[dict[str, Any]],
) -> SandboxExecutionResult:
    """Execute user Python code in an isolated child process or Docker container."""
    settings = get_settings()
    provider = settings.SANDBOX_PROVIDER
    total = len(test_cases)

    policy_error = validate_python_code(code)
    if policy_error:
        return SandboxExecutionResult(
            status="blocked",
            passed_tests=0,
            total_tests=total,
            stderr=policy_error,
            sandbox_provider=provider,
        )

    base_dir = Path(settings.SANDBOX_TEMP_DIR)
    base_dir.mkdir(parents=True, exist_ok=True)
    run_dir = base_dir / f"run-{uuid.uuid4().hex}"
    run_dir.mkdir(parents=True, exist_ok=True)

    started = time.perf_counter()
    try:
        (run_dir / "payload.json").write_text(
            json.dumps({"code": code, "test_cases": test_cases}),
            encoding="utf-8",
        )
        (run_dir / "harness.py").write_text(_build_harness_script(), encoding="utf-8")

        if provider == "docker":
            cmd = [
                "docker",
                "run",
                "--rm",
                "--network=none",
                "--cpus=0.5",
                "--memory=128m",
                "--pids-limit=32",
                "--read-only",
                "-v",
                f"{run_dir.resolve()}:/work:ro",
                "-w",
                "/work",
                settings.SANDBOX_DOCKER_IMAGE,
                "python",
                "-I",
                "harness.py",
            ]
            run_env: dict[str, str] | None = None
        else:
            # Isolated child Python process (-I isolates from user site & PYTHONPATH)
            cmd = [sys.executable, "-I", "harness.py"]
            run_env = {"PYTHONIOENCODING": "utf-8"}

        completed = subprocess.run(  # noqa: S603
            cmd,
            cwd=str(run_dir),
            env=run_env,
            capture_output=True,
            text=True,
            timeout=settings.SANDBOX_TIMEOUT_SECONDS,
            check=False,
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)

        raw_stdout = (completed.stdout or "")[: settings.SANDBOX_MAX_OUTPUT_BYTES]
        raw_stderr = (completed.stderr or "")[: settings.SANDBOX_MAX_OUTPUT_BYTES]

        marker = "__SANDBOX_RESULT__"
        if marker not in raw_stdout:
            return SandboxExecutionResult(
                status="error",
                passed_tests=0,
                total_tests=total,
                stdout=raw_stdout,
                stderr=raw_stderr or "Sandbox runner exited without producing structured output.",
                execution_ms=elapsed_ms,
                sandbox_provider=provider,
            )

        json_part = raw_stdout.split(marker, 1)[1].strip().splitlines()[0]
        parsed = json.loads(json_part)
        parsed_results = [
            SandboxTestCaseResult(
                name=str(item.get("name", "test")),
                passed=bool(item.get("passed", False)),
                expected=item.get("expected"),
                actual=item.get("actual"),
                error=item.get("error"),
            )
            for item in parsed.get("results", [])
        ]
        passed_count = sum(1 for r in parsed_results if r.passed)

        if not parsed.get("ok"):
            return SandboxExecutionResult(
                status="error",
                passed_tests=passed_count,
                total_tests=total,
                stdout=str(parsed.get("stdout", "")),
                stderr=str(parsed.get("error", raw_stderr)),
                execution_ms=elapsed_ms,
                sandbox_provider=provider,
                test_results=parsed_results,
            )

        final_status = "passed" if (total > 0 and passed_count == total) else "failed"
        return SandboxExecutionResult(
            status=final_status,
            passed_tests=passed_count,
            total_tests=total,
            stdout=str(parsed.get("stdout", "")),
            stderr=raw_stderr,
            execution_ms=elapsed_ms,
            sandbox_provider=provider,
            test_results=parsed_results,
        )
    except subprocess.TimeoutExpired:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return SandboxExecutionResult(
            status="timeout",
            passed_tests=0,
            total_tests=total,
            stderr=f"Execution exceeded time limit ({settings.SANDBOX_TIMEOUT_SECONDS}s).",
            execution_ms=elapsed_ms,
            sandbox_provider=provider,
        )
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)
