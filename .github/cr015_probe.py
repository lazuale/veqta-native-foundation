"""Experimental CR-R01.5 paired requests. Run only on an isolated CI DB."""
import hashlib
import json
import os
import statistics
import subprocess
import sys
from pathlib import Path
from time import perf_counter_ns, process_time_ns

SCRIPT = Path(__file__).resolve()


def django_setup():
    sys.path.insert(0, os.getcwd())
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from django.test.utils import setup_test_environment
    setup_test_environment()


def seed(path):
    django_setup()
    from activity.models import Purpose, Request, RequestStatus, Work, WorkDocument, WorkEntry, WorkKind, WorkStatus
    from catalogs.models import Position, WorkwearItem
    from documents.models import Document
    from tests.test_context_originals import ContextOriginals
    from tests.test_workwear_admin import WorkwearAdminTests
    from django.utils import timezone
    C = ContextOriginals
    C.setUpTestData()
    A = WorkwearAdminTests
    A.setUpTestData()
    work = Work.objects.create(direction=C.direction, operation_kind=C.operation, creator=C.user, assignee=C.user)
    work.organizations.add(C.org)
    work.departments.add(C.site)
    closed = Work.objects.create(direction=C.direction, operation_kind=C.operation, creator=C.user, assignee=C.user, status=WorkStatus.COMPLETED)
    event = WorkEntry.objects.create(work=work, actor=C.user, kind=WorkKind.CREATED)
    request = Request.objects.create(work=work, created_by=C.user, recipient="Synthetic", subject="Pending", due_date=timezone.localdate())
    fulfilled = Request.objects.create(work=work, created_by=C.user, recipient="Synthetic", subject="Fulfilled", due_date=timezone.localdate(), status=RequestStatus.FULFILLED)
    WorkEntry.objects.create(work=work, actor=C.user, request=fulfilled, kind=WorkKind.FULFILLED)
    doc = Document.objects.create(direction=C.direction, operation_kind=C.operation, document_kind=C.kind, registrar=C.user, original_name="synthetic.png", file="synthetic.png", sha256="0"*64, size_bytes=1)
    doc.organizations.add(C.org)
    link = WorkDocument.objects.create(work=work, document=doc, purpose=Purpose.BASIS)
    Position.objects.bulk_create([Position(name=f"Bench position {i}") for i in range(300)])
    WorkwearItem.objects.bulk_create([WorkwearItem(code=f"BENCH-{i}", name=f"Bench item {i}", interval_days=180, is_active=i%2==0) for i in range(60)])
    path.write_text(json.dumps(dict(user=C.user.pk, admin=A.admin.pk, direction=C.direction.pk, operation=C.operation.pk, kind=C.kind.pk, org=C.org.pk, department=C.site.pk, work=work.pk, closed=closed.pk, event=event.pk, request=request.pk, fulfilled=fulfilled.pk, document=doc.pk, link=link.pk, wear_request=A.req.pk, line=A.line.pk, position=Position.objects.first().pk)))


def worker(path, variant):
    django_setup()
    from django.contrib import admin
    from django.contrib.auth import get_user_model
    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.db import connection, reset_queries
    from django.test import Client
    from django.test.utils import CaptureQueriesContext
    from django.urls import reverse
    from unittest.mock import patch
    from activity.models import Work
    from activity.originals import context_token
    from catalogs.admin import CatalogAdmin
    from documents.models import Document
    from tests.test_context_originals import PNG
    from tests.test_workflows import route
    f = json.loads(path.read_text())
    user, staff = Client(), Client()
    user.force_login(get_user_model().objects.get(pk=f["user"]))
    staff.force_login(get_user_model().objects.get(pk=f["admin"]))
    urls = {
        "work_edit": (f["work"],), "work_assign": (f["work"],),
        "work_cancel": (f["work"],), "work_reopen": (f["closed"],),
        "work_attention": (f["work"],), "history_correct": (f["work"], f["event"]),
        "request_create": (f["work"],), "request_control": (f["work"], f["request"]),
        "request_cancel": (f["work"], f["request"]), "request_correct": (f["work"], f["fulfilled"]),
        "attachment_create": (f["work"], "basis"), "attachment_correct": (f["work"], f["link"]),
        "document_edit": (f["document"],),
    }
    admin_urls = {
        "position_change": ("catalogs_position_change", [f["position"]]),
        "wear_request_change": ("workwear_workwearrequest_change", [f["wear_request"]]),
        "wear_line_add": ("workwear_workwearline_add", []),
        "wear_line_change": ("workwear_workwearline_change", [f["line"]]),
        "wear_line_delete": ("workwear_workwearline_delete", [f["line"]]),
    }

    def measure(action):
        reset_queries()  # CaptureQueriesContext disconnects the per-request reset signal.
        start, cpu = perf_counter_ns(), process_time_ns()
        with CaptureQueriesContext(connection) as captured:
            response = action()
        wall, elapsed_cpu = perf_counter_ns()-start, process_time_ns()-cpu
        assert response.status_code in (200, 302), (response.status_code, response.content[:200])
        sql = [q["sql"] for q in captured.captured_queries]
        assert sql, "Missing SQL trace for database-backed HTTP request"
        tx = {key: sum(q.upper().startswith(key) for q in sql) for key in ("BEGIN", "COMMIT", "SAVEPOINT", "RELEASE SAVEPOINT", "ROLLBACK TO SAVEPOINT")}
        tx["FOR UPDATE"] = sum("FOR UPDATE" in q.upper() for q in sql)
        tx["DISTINCT ACTIVE"] = sum("SELECT DISTINCT" in q.upper() and "is_active" in q and "LIMIT 2" in q for q in sql)
        sig = {"status": response.status_code}
        if response.status_code == 200 and response.context:
            for name in ("form", "adminform", "cl"):
                try:
                    obj = response.context[name]
                except KeyError:
                    continue
                if name == "cl":
                    sig["list"] = [obj.result_count, [x.pk for x in obj.result_list], obj.has_filters, [type(x).__name__ for x in obj.filter_specs]]
                else:
                    form = obj.form if name == "adminform" else obj
                    sig[name] = list(form.fields)
        return {"wall_ns":wall, "cpu_ns":elapsed_cpu, "sql_count":len(sql), "sql_bytes":sum(len(q.encode()) for q in sql), "tx":tx, "sig":sig}

    def batch(round_id, phase):
        out = {}
        if phase == "read":
            for name, args in urls.items():
                out["F10/"+name] = measure(lambda name=name,args=args: user.get(route(name,*args)))
                assert out["F10/"+name]["sig"]["status"] == 200, (name,out["F10/"+name])
            for name,(endpoint,args) in admin_urls.items():
                out["F23/"+name] = measure(lambda endpoint=endpoint,args=args: staff.get(reverse("admin:"+endpoint,args=args)))
                assert out["F23/"+name]["sig"]["status"] == 200, name
            for model in ("position", "workwearitem"):
                url = reverse("admin:catalogs_"+model+"_changelist")
                order = ("native","bypass") if round_id%2==0 else ("bypass","native")
                for mode in order:
                    if mode=="bypass":
                        with patch.object(CatalogAdmin,"get_list_filter",admin.ModelAdmin.get_list_filter):
                            out["F22/"+model+"/"+mode] = measure(lambda: staff.get(url))
                    else:
                        out["F22/"+model+"/"+mode] = measure(lambda: staff.get(url))
            return out
        mark = f"cr015-{variant[0]}-{round_id + 2:02d}"
        data = {"direction":f["direction"],"operation_kind":f["operation"],"organizations":[f["org"]],"departments":[f["department"]],"period_start":"2026-12-01","period_end":"2026-12-31","priority":"normal","assignee":f["user"]}
        for slot in ("basis","result_documents"):
            data.update({f"new_{slot}-file":SimpleUploadedFile("original.png",PNG), f"new_{slot}-document_kind":f["kind"], f"new_{slot}-context_note":mark+"-"+slot})
        out["F09/two_originals"] = measure(lambda: user.post(route("work_done"),data))
        assert out["F09/two_originals"]["sig"]["status"] == 302, out["F09/two_originals"]
        docs = list(Document.objects.filter(context_note__startswith=mark+"-").order_by("context_note"))
        assert len(docs)==2
        work = Work.objects.filter(attachments__document=docs[0]).get()
        signature = {"status":work.status,"attachments":sorted(work.attachments.values_list("purpose",flat=True)),"entries":sorted(work.entries.values_list("kind",flat=True)),"docs":[[doc.sha256,doc.size_bytes,doc.entries.count()] for doc in docs]}
        out["F09/two_originals"]["sig"]["publication"] = signature
        direct_work = Work.objects.create(direction_id=f["direction"],operation_kind_id=f["operation"],creator_id=f["user"],assignee_id=f["user"])
        direct_work.organizations.add(f["org"])
        direct_work.departments.add(f["department"])
        direct_mark = mark+"-direct"
        direct_data = {"file":SimpleUploadedFile("original.png",PNG),"document_kind":f["kind"],"context_note":direct_mark,"context_token":context_token(direct_work)}
        out["F09/direct_attachment"] = measure(lambda: user.post(route("attachment_upload",direct_work.pk,"material"),direct_data))
        assert out["F09/direct_attachment"]["sig"]["status"] == 302, out["F09/direct_attachment"]
        direct_doc = Document.objects.get(context_note=direct_mark)
        out["F09/direct_attachment"]["sig"]["publication"] = [direct_doc.sha256,direct_doc.entries.count(),list(direct_work.attachments.values_list("purpose",flat=True)),list(direct_work.entries.values_list("kind",flat=True))]
        standalone_mark = mark+"-standalone"
        standalone_data = {"direction":f["direction"],"operation_kind":f["operation"],"document_kind":f["kind"],"file":SimpleUploadedFile("original.png",PNG),"context_note":standalone_mark}
        out["F09/standalone_control"] = measure(lambda: user.post(route("document_create"),standalone_data))
        assert out["F09/standalone_control"]["sig"]["status"] == 302, out["F09/standalone_control"]
        standalone_doc = Document.objects.get(context_note=standalone_mark)
        out["F09/standalone_control"]["sig"]["publication"] = [standalone_doc.sha256,standalone_doc.entries.count(),standalone_doc.works.count()]
        return out

    print("READY",flush=True)
    for line in sys.stdin:
        phase, round_id = line.split()
        print(json.dumps(batch(int(round_id), phase),sort_keys=True),flush=True)


def orchestrate(base, candidate, evidence):
    evidence.mkdir(parents=True,exist_ok=True)
    fixture = evidence/"fixture.json"
    subprocess.run([sys.executable,str(SCRIPT),"seed",str(fixture)],cwd=base,check=True)
    workers = {name:subprocess.Popen([sys.executable,str(SCRIPT),"worker",str(fixture),name],cwd=root,text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE) for name,root in (("baseline",base),("candidate",candidate))}
    samples = [{"round": i+1, "baseline": {}, "candidate": {}} for i in range(30)]
    try:
        for process in workers.values():
            assert process.stdout.readline().strip()=="READY"
        for phase in ("read", "write"):
            with (evidence/(phase+".jsonl")).open("w") as stream:
                for round_id in range(-2,30):
                    names = ["baseline","candidate"]
                    if round_id%2:
                        names.reverse()
                    results = {}
                    for name in names:
                        process = workers[name]
                        process.stdin.write(phase+" "+str(round_id)+"\n")
                        process.stdin.flush()
                        results[name]=json.loads(process.stdout.readline())
                    for key in results["baseline"]:
                        a, b = results["baseline"][key], results["candidate"][key]
                        assert a["sig"] == b["sig"], (key,a["sig"],b["sig"])
                        assert a["sql_count"] > 0 and b["sql_count"] > 0, (key,a,b)
                        at, bt = a["tx"], b["tx"]
                        assert at["FOR UPDATE"] == bt["FOR UPDATE"], (key,at,bt)
                        assert at["ROLLBACK TO SAVEPOINT"] == bt["ROLLBACK TO SAVEPOINT"] == 0, (key,at,bt)
                        if key.startswith(("F10/","F23/")):
                            assert (at["BEGIN"],at["COMMIT"],bt["BEGIN"],bt["COMMIT"]) == (1,1,0,0), (key,at,bt)
                            assert a["sql_count"] - b["sql_count"] == 2, (key,a,b)
                        elif key.startswith("F09/"):
                            expected = {"F09/two_originals":2,"F09/direct_attachment":1,"F09/standalone_control":0}[key]
                            commits = 2 if key.endswith("direct_attachment") else 1
                            assert at["BEGIN"] == bt["BEGIN"] == at["COMMIT"] == bt["COMMIT"] == commits, (key,at,bt)
                            assert at["SAVEPOINT"] - bt["SAVEPOINT"] == at["RELEASE SAVEPOINT"] - bt["RELEASE SAVEPOINT"] == expected, (key,at,bt)
                            assert a["sql_count"] - b["sql_count"] == 2*expected, (key,a,b)
                        else:
                            assert a["sql_count"] == b["sql_count"], (key,a,b)
                    if round_id>=0:
                        row={"round":round_id+1,**results}
                        for name in names:
                            samples[round_id][name].update(results[name])
                        stream.write(json.dumps(row,sort_keys=True)+"\n")
                        stream.flush()
                        print(f"{phase} PAIR {round_id+1} PASS",flush=True)
        (evidence/"pairs.jsonl").write_text("".join(json.dumps(row, sort_keys=True)+"\n" for row in samples))
        summary={}
        for key in samples[0]["baseline"]:
            summary[key]={}
            for name in ("baseline","candidate"):
                values=[pair[name][key] for pair in samples]
                summary[key][name]={k:statistics.median(v[k] for v in values) for k in ("wall_ns","cpu_ns","sql_count","sql_bytes")}
                summary[key][name]["tx"]={k:statistics.median(v["tx"][k] for v in values) for k in values[0]["tx"]}
                summary[key][name]["sig"]=values[0]["sig"]
        (evidence/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2))
        print("SUMMARY "+json.dumps(summary,ensure_ascii=False,sort_keys=True),flush=True)
        print("PAIRS_SHA256 "+hashlib.sha256((evidence/"pairs.jsonl").read_bytes()).hexdigest())
    finally:
        for process in workers.values():
            process.stdin.close()
        for process in workers.values():
            process.wait(timeout=30)


if __name__=="__main__":
    if sys.argv[1]=="seed":
        seed(Path(sys.argv[2]))
    elif sys.argv[1]=="worker":
        worker(Path(sys.argv[2]),sys.argv[3])
    else:
        orchestrate(*(Path(x).resolve() for x in sys.argv[1:]))
