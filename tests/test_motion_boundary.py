import ast
import subprocess
import sys
from importlib.util import resolve_name
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_motion_is_synchronous_and_independent():
    src = ROOT / "src"
    for path in (src / "loom_gateway/motion").rglob("*.py"):
        package = ".".join(path.relative_to(src).parent.parts)
        tree = ast.parse(path.read_text(encoding="utf8"), filename=str(path))
        for node in ast.walk(tree):
            assert not isinstance(node, ast.AsyncFunctionDef), path
            if isinstance(node, ast.Import):
                imports = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                module = resolve_name("." * node.level + (node.module or ""), package)
                imports = [f"{module}.{alias.name}" for alias in node.names]
            else:
                continue
            for name in imports:
                parts = name.split(".")
                source = f"{path}:{node.lineno} imports {name}"
                assert parts[0] not in {"fastapi", "uvicorn", "httpx", "asyncio"}, source
                if parts[0] == "loom_gateway":
                    assert len(parts) > 1 and parts[1] == "motion", source


def test_gateway_motion_dry_run_without_matplotlib():
    # Use a fresh interpreter so the PNG tests cannot mask an eager import.
    script = """
import sys
sys.modules["matplotlib"] = None
from loom_gateway.cli import app
app()
"""
    result = subprocess.run(
        [sys.executable, "-c", script, "motion", "dry-run"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert "M3 S1000" in result.stdout
