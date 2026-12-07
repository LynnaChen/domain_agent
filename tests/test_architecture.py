import ast
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
PKG_DIR = SRC_DIR / "radar5"
FORMAL_LAYERS = ("api", "agent", "domain", "retrieval")
FORBIDDEN_LAYER_DEPS = {
    "domain": ("radar5.api", "radar5.agent"),
    "retrieval": ("radar5.api", "radar5.agent"),
    "agent": ("radar5.api",),
}


def _imported_targets(py_file: Path) -> list[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    pkg_parts = py_file.relative_to(SRC_DIR).with_suffix("").parts[:-1]
    targets: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            targets.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                up = node.level - 1
                base = pkg_parts[: len(pkg_parts) - up] if up <= len(pkg_parts) else ()
                prefix = ".".join((*base, node.module)) if node.module else ".".join(base)
                if node.module:
                    targets.append(prefix)
                else:
                    targets.extend(f"{prefix}.{alias.name}" if prefix else alias.name for alias in node.names)
            elif node.module:
                targets.append(node.module)
    return targets


def _matches(target: str, prefix: str) -> bool:
    return target == prefix or target.startswith(f"{prefix}.")


def test_no_demo4_imports_in_radar5():
    violations = [
        f"{p.relative_to(PKG_DIR)} imports {t}"
        for p in sorted(PKG_DIR.rglob("*.py"))
        for t in _imported_targets(p)
        if _matches(t, "demo_4")
    ]
    assert not violations, (
        "demo_5 必须保持独立，严禁在 src/radar5/ 中导入 demo_4（请将所需逻辑独立迁入 radar5 对应分层）：\n"
        + "\n".join(violations)
    )


def test_formal_layers_do_not_import_legacy():
    violations = [
        f"{p.relative_to(PKG_DIR)} imports {t}"
        for layer in FORMAL_LAYERS
        for p in sorted((PKG_DIR / layer).rglob("*.py"))
        for t in _imported_targets(p)
        if _matches(t, "radar5.legacy")
    ]
    assert not violations, (
        "正式 4 层代码（api/agent/domain/retrieval）严禁依赖 legacy/（请将复用逻辑迁入正式分层）：\n"
        + "\n".join(violations)
    )


def test_layer_dependency_direction():
    violations = [
        f"{p.relative_to(PKG_DIR)} imports {t} (layer '{layer}' cannot depend on '{forbidden}')"
        for layer, forbiddens in FORBIDDEN_LAYER_DEPS.items()
        for p in sorted((PKG_DIR / layer).rglob("*.py"))
        for t in _imported_targets(p)
        for forbidden in forbiddens
        if _matches(t, forbidden)
    ]
    assert not violations, (
        "违反分层依赖方向（允许 api -> agent -> domain/retrieval，禁止反向依赖上层）：\n"
        + "\n".join(violations)
    )
