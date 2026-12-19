"""Guard: the engine must never contain broker order placement.

Scans every module under src/ and scripts/ with the AST. Fails if any call or attribute
looks like order placement, modification or cancellation on a broker client.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN_DIRS = [ROOT / "src", ROOT / "scripts"]
FORBIDDEN = {
    "place_order", "modify_order", "cancel_order", "place_gtt", "modify_gtt",
    "delete_gtt", "convert_position", "exit_order", "place_basket_order",
}


def _violations():
    found = []
    for path in [p for d in SCAN_DIRS if d.exists() for p in d.rglob("*.py")]:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            name = None
            if isinstance(node, ast.Attribute):
                name = node.attr
            elif isinstance(node, ast.Name):
                name = node.id
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = node.name
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names]
                if any(n.split(".")[-1] in FORBIDDEN for n in names):
                    found.append(f"{path}:{node.lineno}")
            if name in FORBIDDEN:
                found.append(f"{path}:{getattr(node, 'lineno', '?')} {name}")
    return found


def test_no_order_placement_anywhere_in_src_or_scripts():
    assert _violations() == []
