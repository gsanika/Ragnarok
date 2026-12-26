"""A few safe starter skills. Importing this module registers them."""
import ast
import math
import operator
import os
from datetime import datetime
from pathlib import Path

from .skills import registry

_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.Pow: operator.pow, ast.USub: operator.neg,
    ast.Mod: operator.mod,
}


def _eval(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1 and abs(left) > 1 and abs(right) * math.log10(abs(left)) > 1000:
            raise ValueError("that power is too large")          # would freeze the agent
        return _OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    raise ValueError("unsupported expression")


@registry.register(description="Get the current local date and time.")
def get_time() -> str:
    return datetime.now().strftime("%A, %d %B %Y, %H:%M")


@registry.register(description="Evaluate an arithmetic expression like '12*(3+4)'.")
def calculate(expression: str) -> str:
    return str(_eval(ast.parse(expression, mode="eval").body))


@registry.register(description="List files in a folder inside the agent workspace (data/).")
def list_workspace(subdir: str = ".") -> str:
    base = Path(os.environ.get("RAGNAROK_HOME", "data")).resolve()
    target = (base / subdir).resolve()
    if base not in target.parents and target != base:
        raise PermissionError("outside workspace")
    return "\n".join(sorted(p.name for p in target.iterdir())) or "(empty)"


from .sandbox import run_python as _sandbox_run  # noqa: E402


@registry.register(name="run_python", description="Run a short Python snippet in an isolated sandbox and return its printed output.", risky=True)
def run_python(code: str) -> str:
    return _sandbox_run(code).text()
