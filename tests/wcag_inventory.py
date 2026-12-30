"""Формирует перечень маршрутов, ролей и процессов для проверки WCAG по исходному коду.

Перечень служит только для сбора проверочных материалов CI.
Скрипт не присваивает критериям WCAG статус PASS.
Запускать после создания синтетических данных для браузерных проверок.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()

from django.contrib.auth import get_user_model
from django.urls import URLPattern, URLResolver, get_resolver

ROOT = Path(__file__).resolve().parents[1]
CRITERIA_FILE = ROOT / "tests" / "wcag-criteria.json"
PROCESS_FILE = ROOT / "tests" / "wcag-processes.json"


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def route_inventory():
    rows = []

    def walk(patterns, prefix="", namespaces=()):
        for entry in patterns:
            route = prefix + str(entry.pattern)
            if isinstance(entry, URLResolver):
                namespace = namespaces + ((entry.namespace,) if entry.namespace else ())
                walk(entry.url_patterns, route, namespace)
                continue
            if not isinstance(entry, URLPattern):
                continue
            callback = entry.callback
            name = entry.name
            rows.append(
                {
                    "route": route,
                    "name": name,
                    "qualified_name": ":".join((*namespaces, name)) if name else None,
                    "namespace": list(namespaces),
                    "view_module": getattr(callback, "__module__", None),
                    "view_name": getattr(
                        callback, "__qualname__", getattr(callback, "__name__", None)
                    ),
                    "is_admin": route.startswith("admin/") or "admin" in namespaces,
                    "dynamic": "<" in route and ">" in route,
                    "methods": "NOT_STATICALLY_DETERMINED",
                    "state_coverage": "REQUIRES_PROCESS_SCENARIOS",
                }
            )

    walk(get_resolver().url_patterns)
    unique = {}
    for row in rows:
        key = (
            row["route"],
            row["qualified_name"],
            row["view_module"],
            row["view_name"],
        )
        unique[key] = row
    return sorted(
        unique.values(), key=lambda row: (row["route"], row["qualified_name"] or "")
    )


def role_inventory(profiles):
    User = get_user_model()
    result = []
    for profile in profiles:
        fixture = profile["fixture"]
        row = {
            **profile,
            "fixture_found": None,
            "is_active": None,
            "is_staff": None,
            "is_superuser": None,
            "permission_count": None,
            "effective_permissions": None,
        }
        if fixture:
            user = User.objects.filter(username=fixture).first()
            row["fixture_found"] = user is not None
            if user is not None:
                row.update(
                    {
                        "is_active": user.is_active,
                        "is_staff": user.is_staff,
                        "is_superuser": user.is_superuser,
                        "permission_count": len(user.get_all_permissions()),
                        "effective_permissions": sorted(user.get_all_permissions()),
                    }
                )
        result.append(row)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, help="Directory for JSON evidence")
    args = parser.parse_args()
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)

    criteria = load_json(CRITERIA_FILE)
    process_data = load_json(PROCESS_FILE)
    ids = [item["id"] for item in criteria]
    assert len(ids) == 55, f"Expected 55 WCAG 2.2 A/AA criteria, got {len(ids)}"
    assert len(set(ids)) == 55, "Duplicate WCAG criterion identifiers"
    assert {item["level"] for item in criteria} == {"A", "AA"}
    assert all(item["result"] == "NOT_TESTED" for item in criteria)
    routes = route_inventory()
    roles = role_inventory(process_data["roles"])
    processes = process_data["processes"]
    role_ids = {row["id"] for row in roles}
    process_ids = [row["id"] for row in processes]
    assert len(process_ids) == len(set(process_ids)), "Duplicate process identifiers"
    assert len(processes) == 6, (
        f"Expected six in-scope process areas, got {len(processes)}"
    )
    assert all(row["roles"] for row in processes), (
        "Every process must reference at least one role"
    )
    unknown_roles = sorted(
        {role for row in processes for role in row["roles"]} - role_ids
    )
    assert not unknown_roles, (
        f"Process registry references undefined role profiles: {unknown_roles}"
    )
    required_permissions = {
        "WORK-01": {"activity.add_work", "activity.change_work", "activity.view_work"},
        "DOC-01": {
            "documents.add_document",
            "documents.change_document",
            "documents.view_document",
        },
        "CTRL-01": {"activity.read_control"},
        "PPE-01": {
            "workwear.add_workwearrequest",
            "workwear.change_workwearrequest",
            "workwear.view_workwearrequest",
        },
        "ADMIN-01": {"catalogs.view_employee"},
    }
    role_by_id = {row["id"]: row for row in roles}
    for process in processes:
        required = required_permissions.get(process["id"], set())
        for role_id in process["roles"]:
            actual = set(role_by_id[role_id]["effective_permissions"] or [])
            assert required <= actual, (
                f"Role {role_id} lacks permissions for {process['id']}: "
                f"{sorted(required - actual)}"
            )
    anonymous = next((row for row in roles if row["id"] == "anonymous"), None)
    assert anonymous is not None and anonymous["fixture"] is None, (
        "Anonymous profile must not require a user fixture"
    )
    assert sum(row["fixture_found"] is True for row in roles) == 4, (
        "Expected four authenticated synthetic role fixtures"
    )

    (output / "routes.json").write_text(
        json.dumps(routes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output / "roles.json").write_text(
        json.dumps(roles, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output / "processes.json").write_text(
        json.dumps(processes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output / "criteria.json").write_text(
        json.dumps(criteria, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    summary = {
        "standard": "WCAG 2.2 AA",
        "source_revision": os.environ.get("GITHUB_SHA", "LOCAL_OR_UNPINNED"),
        "route_count": len(routes),
        "named_route_count": sum(bool(row["qualified_name"]) for row in routes),
        "admin_route_count": sum(row["is_admin"] for row in routes),
        "dynamic_route_count": sum(row["dynamic"] for row in routes),
        "role_profiles": len(roles),
        "role_fixtures_found": sum(row["fixture_found"] is True for row in roles),
        "role_fixtures_missing": [
            row["fixture"]
            for row in roles
            if row["fixture"] and row["fixture_found"] is not True
        ],
        "process_count": len(processes),
        "criterion_count": len(criteria),
        "criterion_results": {"NOT_TESTED": len(criteria)},
        "conformance": "NOT_ESTABLISHED",
        "limitations": [
            "URL resolver inventory discovers server routes, not every rendered state or client-only transition.",
            "Allowed HTTP methods are not inferred from URL patterns; browser journey evidence must verify actual methods.",
            "Process registry is a reviewed sampling plan, not proof that all journeys have been executed.",
            "Role fixture snapshots expose effective Django permissions but do not prove every permission boundary.",
            "Axe results and route discovery cannot independently establish WCAG conformance.",
        ],
    }
    (output / "manifest.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    if summary["role_fixtures_missing"]:
        raise SystemExit(
            "Missing required synthetic role fixtures: "
            + ", ".join(summary["role_fixtures_missing"])
        )


if __name__ == "__main__":
    main()
