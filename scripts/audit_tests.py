"""Inventory every pytest file in the *actual* local repository.

This script never deletes or rewrites tests. It produces actionable inventory
so a human can review stale copies before removing them.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
from collections import defaultdict
from pathlib import Path


GROUPS = {
    "API, auth, quotas": ("admin", "api_keys", "auth", "quota", "redis_rate_limit", "rate_limit"),
    "Routing, fallback, circuit": (
        "bound",
        "circuit",
        "fallback",
        "router",
        "priority",
        "registry",
        "resilience",
        "routing",
    ),
    "Streaming": ("streaming", "ollama"),
    "Health": ("backend_health",),
    "Cache": ("cache",),
    "Observability": ("metrics", "observability"),
    "Infrastructure and benchmarks": ("gateway", "cli", "load_bench"),
}


def classify(filename: str) -> str:
    stem = Path(filename).stem.removeprefix("test_")
    for group, prefixes in GROUPS.items():
        if stem.startswith(prefixes):
            return group
    return "Other"


def inspected_tests(path: Path) -> tuple[list[str], list[tuple[str, str]]]:
    """Return test names and body fingerprints (not parametrization counts)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names = []
    bodies = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
            "test_"
        ):
            names.append(node.name)
            structure = ast.dump(
                ast.Module(body=node.body, type_ignores=[]), include_attributes=False
            )
            bodies.append((node.name, hashlib.sha256(structure.encode()).hexdigest()))
    return names, bodies


def make_inventory(root: Path) -> dict:
    tests_dir = root / "tests"
    files = sorted(tests_dir.rglob("test_*.py")) if tests_dir.exists() else []
    records = []
    duplicates: dict[str, list[str]] = defaultdict(list)
    failures: list[str] = []
    for file in files:
        rel = file.relative_to(root).as_posix()
        try:
            names, bodies = inspected_tests(file)
        except (SyntaxError, UnicodeDecodeError) as exc:
            failures.append(f"{rel}: {exc}")
            names, bodies = [], []
        for name, fingerprint in bodies:
            duplicates[fingerprint].append(f"{rel}::{name}")
        records.append(
            {
                "file": rel,
                "group": classify(file.name),
                "test_functions": len(names),
                "tests": sorted(names),
                "review_candidate": (
                    file.stem.endswith("_updated")
                    or "copy" in file.stem
                    or "копия" in file.stem
                    or "(" in file.stem
                ),
            }
        )
    identical = [values for values in duplicates.values() if len(values) > 1]
    return {
        "root": str(root),
        "test_files": len(records),
        "test_functions_without_parametrization_expansion": sum(
            x["test_functions"] for x in records
        ),
        "files": records,
        "identical_test_bodies": identical,
        "parse_errors": failures,
    }


def markdown_report(inventory: dict) -> str:
    lines = [
        "# Аудит тестов по фактической директории проекта",
        "",
        f"Файлов: **{inventory['test_files']}**, тестовых функций: "
        f"**{inventory['test_functions_without_parametrization_expansion']}** ",
        "(это число функций в AST, а не количество кейсов pytest после параметризации).",
        "",
        "| Файл | Группа | Тестовых функций | Рекомендация |",
        "|---|---|---:|---|",
    ]
    for item in inventory["files"]:
        decision = (
            "**Ручная проверка кандидата на дубликат**"
            if item["review_candidate"]
            else "Оставить до ревизии покрытия"
        )
        lines.append(
            f"| `{item['file']}` | {item['group']} | {item['test_functions']} | {decision} |"
        )
    lines += ["", "## Идентичные тела тестов (подозрение на дубли)", ""]
    if inventory["identical_test_bodies"]:
        for group in inventory["identical_test_bodies"]:
            lines.append("- " + ", ".join(f"`{x}`" for x in group))
    else:
        lines.append("Автоматически идентичных тел тестовых функций не обнаружено.")
    lines += ["", "## Ошибки разбора", ""]
    lines.extend("- " + error for error in inventory["parse_errors"])
    if not inventory["parse_errors"]:
        lines.append("Нет.")
    lines += [
        "",
        "Этот отчёт **не удаляет файлы**. Совпадение кода — только сигнал к ручной проверке,",
        "ведь похожие тесты могут проверять разные контрактные условия и полезные регрессии.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit test files without deleting anything")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, default=Path("reports/test_inventory.md"))
    parser.add_argument("--json-output", type=Path, default=Path("reports/test_inventory.json"))
    args = parser.parse_args()

    inventory = make_inventory(args.root.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.json_output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(markdown_report(inventory), encoding="utf-8")
    args.json_output.write_text(
        json.dumps(inventory, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Audited {inventory['test_files']} test files; report: {args.output}")
    if inventory["parse_errors"]:
        print("Some files failed to parse; inspect report")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
