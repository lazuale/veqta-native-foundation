"""Paired SQL/HTTP audit on one isolated PostgreSQL runner; no application monkeypatches."""
import json
import os
import resource
import subprocess
import sys
from collections import Counter
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from statistics import median
from time import perf_counter_ns, process_time_ns

SIZES = (1, 15, 100)
MODES = ("noop", "scalar", "sparse", "full", "direct")
REPEATS = 30


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def worker(root, variant):
    sys.path.insert(0, root)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from django.db import connection
    from django.test import Client
    from django.test.utils import CaptureQueriesContext, setup_test_environment
    from activity.criteria import replace_criteria
    from activity.models import Work
    from catalogs.card_snapshot import normalize_payload, snapshot
    from catalogs.models import Department, Direction, DocumentKind, Employee, Equipment, OperationKind, Organization
    from documents.criteria import replace_criteria as replace_document_criteria
    from documents.models import Document
    from tests.test_workflows import REGULAR, actor, fresh_edit_token, route
    from django.contrib.auth import get_user_model

    setup_test_environment()
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), current_user, current_setting('server_version_num')")
        assert cursor.fetchone() == ("veqta_dev", "veqta_dev_migrator", "190000")
    if variant == "base":
        user = actor("cr019-probe", *REGULAR, "view_employee", "view_equipment", "manage_work", "correct_archive")
        org = Organization.objects.create(name="CR019 synthetic")
        department = Department.objects.create(name="CR019 synthetic department")
        Employee.objects.bulk_create([
            Employee(organization=org, department=department, personnel_number=f"CR019-{i:03}", full_name=f"CR019 person {i}")
            for i in range(200)
        ])
        Equipment.objects.bulk_create([
            Equipment(organization=org, department=department, inv_number=f"CR019-{i:03}", name=f"CR019 equipment {i}")
            for i in range(200)
        ])
    else:
        user = get_user_model().objects.get(username="cr019-probe")
        org = Organization.objects.get(name="CR019 synthetic")
        department = Department.objects.get(name="CR019 synthetic department")
    people = list(Employee.objects.filter(organization=org).order_by("personnel_number"))
    equipment = list(Equipment.objects.filter(organization=org).order_by("inv_number"))
    operation = OperationKind.objects.get(code="timesheet_operations")
    direction = operation.direction
    direct = Direction.objects.get(code="analytics")
    kind = DocumentKind.objects.get(code="memo")
    client = Client()
    client.force_login(user)
    print(json.dumps({"ready": variant, "fixture": digest([org.pk, department.pk, [p.pk for p in people], [e.pk for e in equipment]])}), flush=True)

    def payload(document, size, offset):
        origin = {"origin": "confirmed"} if document else {}
        def rows(objects):
            return [{
                "object_id": obj.pk,
                "organization_at_id": org.pk,
                "department_at_id": department.pk,
                "affiliation_on": "2026-01-01",
                "subjects": [{"code": "ts_hours", **origin}],
                **origin,
            } for obj in objects[offset:offset + size]]
        value = {
            "systems": "one_c", "discrepancies": [],
            "subjects": [{"code": "ts_hours", **origin}],
            "employees": rows(people), "equipment": rows(equipment),
        }
        if document:
            value.update(systems_origin="confirmed", discrepancies_origin=None)
        else:
            value.update(action="correct", personnel_effective_on=None)
        return normalize_payload(value)

    def relation_ids(owner):
        result = {}
        for name in ("subjects", "employee_links", "equipment_links"):
            manager = getattr(owner, name)
            result[name] = set(manager.values_list("pk", flat=True))
            if name != "subjects":
                result[name + "_maps"] = set(manager.values_list("subject_links__pk", flat=True)) - {None}
        return result

    def sample(doc, size, mode, label):
        direct_leaf = mode == "direct_null"
        attrs = {"direction": direct if direct_leaf else direction, "operation_kind": None if direct_leaf else operation}
        if doc:
            owner = Document.objects.create(**attrs, registrar=user, document_kind=kind, file=f"synthetic/{variant}/{label}", original_name="test.txt", sha256="a"*64, size_bytes=1)
            replace = replace_document_criteria
            url = route("document_edit", owner.pk)
        else:
            owner = Work.objects.create(**attrs, creator=user, assignee=user)
            replace = replace_criteria
            url = route("work_edit", owner.pk)
        old = payload(doc, size, 0)
        if direct_leaf:
            old.update(systems=None, subjects=[], employees=[], equipment=[])
            old["systems_origin" if doc else "action"] = None
        replace(owner, old)
        before_ids = relation_ids(owner)
        proposed = deepcopy(old)
        if mode == "scalar":
            proposed["systems"] = "mstroi"
        elif mode == "sparse":
            proposed["employees"][0]["subjects"][0].update(period_start="2026-01-01", period_end="2026-01-02")
        elif mode in ("full", "direct"):
            proposed = payload(doc, size, size)
        if mode not in ("direct", "direct_null"):
            token = fresh_edit_token(client, url)
            data = {
                "direction": direction.pk, "operation_kind": operation.pk,
                "card_present": "True", "card_subjects": ["ts_hours"],
                "card_systems": proposed["systems"],
                "card_employees": json.dumps(proposed["employees"]),
                "card_equipment": json.dumps(proposed["equipment"]),
                "edit_token": token,
            }
            if doc:
                data.update(document_kind=kind.pk, reason="Correction")
            else:
                data.update(priority="normal", card_action="correct")

        with CaptureQueriesContext(connection) as trace:
            wall = perf_counter_ns()
            cpu = process_time_ns()
            if mode in ("direct", "direct_null"):
                replace(owner, proposed)
                status = 0
            else:
                response = client.post(url, data)
                status = response.status_code
                assert status == 302, (variant, mode, size, doc, status, str(response.context["form"].errors) if status == 200 else "")
            cpu = (process_time_ns() - cpu) / 1e6
            wall = (perf_counter_ns() - wall) / 1e6
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        queries = [row["sql"] for row in trace.captured_queries]
        owner.refresh_from_db()
        actual = snapshot(owner, document=doc)
        assert actual == proposed, (variant, mode, size, doc, actual, proposed)
        history = list(owner.entries.values("kind", "actor_id", "changes", "text"))
        expected_history = int(mode in ("scalar", "sparse", "full"))
        assert len(history) == expected_history, (variant, mode, history)
        if expected_history:
            assert history[0]["changes"]["card_context_v2"] == {"before": old, "after": proposed}
        after_ids = relation_ids(owner)
        churn = {name: [len(before_ids[name] - ids), len(ids - before_ids[name])] for name, ids in after_ids.items()}
        verbs = Counter(q.split()[0].upper() for q in queries if q.strip())
        result = {
            "wall_ms": wall, "cpu_ms": cpu, "rss_peak_kib": rss, "sql": len(queries),
            "sql_bytes": sum(len(q.encode()) for q in queries),
            "commits": verbs["COMMIT"], "owner_locks": sum("FOR UPDATE" in q for q in queries),
            "direction_reads": sum('FROM "catalogs_direction"' in q for q in queries),
            "operation_reads": sum('FROM "catalogs_operationkind"' in q for q in queries),
            "employee_counts": sum('COUNT(' in q and 'FROM "catalogs_employee"' in q for q in queries),
            "equipment_counts": sum('COUNT(' in q and 'FROM "catalogs_equipment"' in q for q in queries),
            "verbs": dict(verbs), "churn": churn, "signature": digest([status, actual, history]),
        }
        assert result["commits"] == 1, result
        if label.endswith("-0"):
            # Synthetic queries only; do not persist session keys or complete bind values.
            result["trace"] = [
                {"verb": q.split()[0], "tables": [t for t in (
                    "activity_work", "documents_document", "catalogs_direction",
                    "catalogs_operationkind", "catalogs_employee", "catalogs_equipment",
                    "catalogs_organization", "catalogs_department",
                ) if f'"{t}"' in q], "lock": "FOR UPDATE" in q, "count": "COUNT(" in q,
                 "bytes": len(q.encode())}
                for q in queries if q.strip()
            ]
        return result

    for line in sys.stdin:
        args = json.loads(line)
        print(json.dumps(sample(*args)), flush=True)


def paired(base, candidate, output):
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("VEQTA_NF_ENV") == "isolated"
    path = Path(__file__).resolve()
    out = Path(output)
    cases = [(doc, size, mode) for doc in (False, True) for size in SIZES for mode in MODES]
    cases += [(doc, 0, "direct_null") for doc in (False, True)]
    workers = {}
    try:
        for name, root in (("base", base), ("candidate", candidate)):
            workers[name] = subprocess.Popen(
                [sys.executable, "-u", str(path), "worker", str(Path(root).resolve()), name],
                cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            )
            ready = json.loads(workers[name].stdout.readline())
            print(ready, flush=True)
            if name == "base":
                fixture = ready["fixture"]
            else:
                assert fixture == ready["fixture"]
        results = []
        def call(name, args):
            proc = workers[name]
            proc.stdin.write(json.dumps(args) + "\n")
            proc.stdin.flush()
            line = proc.stdout.readline()
            assert line, (name, args, proc.poll())
            return json.loads(line)
        with (out / "samples.jsonl").open("w") as stream:
            for iteration in range(-1, REPEATS):
                for index, (doc, size, mode) in enumerate(cases):
                    order = ("base", "candidate") if (index + iteration) % 2 else ("candidate", "base")
                    label = f"{index}-{iteration}"
                    pair = {name: call(name, [doc, size, mode, label]) for name in order}
                    a, b = pair["base"], pair["candidate"]
                    assert a["signature"] == b["signature"], (doc, size, mode, iteration)
                    assert a["owner_locks"] == b["owner_locks"]
                    assert a["churn"] == b["churn"]
                    expected = 0 if mode in ("noop", "direct_null") else 1
                    assert a["sql"] - b["sql"] == expected, (doc, size, mode, a, b)
                    assert a["direction_reads"] - b["direction_reads"] == expected
                    if iteration >= 0:
                        row = {"document": doc, "size_each": size, "mode": mode, "iteration": iteration, "order": order, **pair}
                        results.append(row)
                        stream.write(json.dumps(row) + "\n")
                        stream.flush()
                print(f"pair iteration {iteration}", flush=True)
        summary = []
        for doc, size, mode in cases:
            rows = [r for r in results if (r["document"], r["size_each"], r["mode"]) == (doc, size, mode)]
            summary.append({
                "document": doc, "size_each": size, "mode": mode, "pairs": len(rows),
                **{metric: {name: median(r[name][metric] for r in rows) for name in ("base", "candidate")}
                   for metric in ("wall_ms", "cpu_ms", "rss_peak_kib", "sql", "sql_bytes", "commits", "owner_locks", "direction_reads", "operation_reads", "employee_counts", "equipment_counts")},
                "faster": sum(r["candidate"]["wall_ms"] < r["base"]["wall_ms"] for r in rows),
            })
        (out / "summary.json").write_text(json.dumps(summary, indent=2))
        print(f"PASS {len(results)} pairs", flush=True)
    finally:
        for proc in workers.values():
            if proc.stdin:
                proc.stdin.close()
        for proc in workers.values():
            proc.wait(timeout=30)


if __name__ == "__main__":
    if sys.argv[1] == "worker":
        worker(*sys.argv[2:])
    else:
        paired(*sys.argv[1:])
