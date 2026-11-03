"""分层纪律检查：Controller 不碰 SQL、Repository 不碰 HTTP、Service 不碰 FastAPI。

用法：python scripts/check_layering.py
退出码 0 表示通过，1 表示存在越层 import。
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "hotpress"

RULES = {
    "controllers": {
        "forbid": {"sqlalchemy", "hotpress.models", "hotpress.repositories"},
        "hint": "Controller 只做校验/鉴权/调 Service，SQL 与数据访问应在 Repository",
    },
    "repositories": {
        "forbid": {"fastapi", "starlette", "hotpress.controllers", "hotpress.services"},
        "allow_suffixes": {"fastapi.encoders"},
        "hint": "Repository 只做数据访问，序列化工具 fastapi.encoders 允许",
    },
    "services": {
        "forbid": {"fastapi", "starlette", "hotpress.controllers"},
        "hint": "Service 应可脱离 HTTP 单测",
    },
}


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.level == 0:
                modules.add(node.module)
    return modules


def check() -> list[str]:
    problems = []
    for layer, rule in RULES.items():
        layer_dir = PACKAGE / layer
        if not layer_dir.is_dir():
            continue
        for path in sorted(layer_dir.rglob("*.py")):
            for module in imported_modules(path):
                allowed = module in rule.get("allow_suffixes", set())
                if allowed:
                    continue
                blocked = module in rule["forbid"] or any(
                    module.startswith(f"{item}.") for item in rule["forbid"]
                )
                if blocked:
                    problems.append(
                        f"{path.relative_to(ROOT)}: 越层依赖 {module} —— {rule['hint']}"
                    )
    return problems


def main() -> int:
    problems = check()
    if problems:
        print("分层检查未通过：")
        for item in problems:
            print("  -", item)
        return 1
    print("分层检查通过：Controller 无 SQL、Repository 无 HTTP、Service 无 FastAPI。")
    return 0


if __name__ == "__main__":
    sys.exit(main())