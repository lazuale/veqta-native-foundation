"""Isolated synthetic PostgreSQL paired experiment, no production data."""
import hashlib
import json
import os
import statistics
import subprocess
import sys
from pathlib import Path
from time import perf_counter_ns, process_time_ns

SCRIPT = Path(__file__).resolve()


def setup():
    sys.path.insert(0, os.getcwd())
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from django.test.utils import setup_test_environment
    setup_test_environment()
    from django.db import connection
    assert os.environ["VEQTA_NF_ENV"] == "isolated"
    with connection.cursor() as c:
        c.execute("SELECT current_database(), current_user, current_setting('server_version_num')")
        assert c.fetchone() == ("veqta_dev", "veqta_dev_migrator", "190000")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def seed(out):
    setup()
    from activity.models import Work, WorkDocument, WorkEntry, WorkEmployee, WorkKind, Purpose
    from catalogs.models import Direction, OperationKind, DocumentKind, Organization, Department, Employee
    from documents.models import Document
    from tests.test_workflows import actor
    from django.db import connection
    user = actor("cr016-full", "view_work", "change_work", "view_document")
    restricted = actor("cr016-restricted", "view_work", "change_work")
    d = Direction.objects.create(code="cr016", name="Табель")
    op = OperationKind.objects.create(code="cr016", name="Сверка", direction=d)
    kind = DocumentKind.objects.create(code="cr016", name="Служебка")
    org = Organization.objects.create(name="Синтетическая организация")
    dep = Department.objects.create(name="Синтетический отдел")
    n = 6000
    docs = Document.objects.bulk_create([Document(direction=d, operation_kind=op if i%7 else None, document_kind=kind, registrar=user, number=f"CR016-{i}", original_name=f"doc-{i}.pdf", file=f"cr016/{i}", sha256="0"*64, size_bytes=1, context_note="метка%_" if i%97==0 else "") for i in range(n)], batch_size=500)
    works = Work.objects.bulk_create([Work(direction=d, operation_kind=op if i%7 else None, creator=user, assignee=user if i%2 else restricted, description="метка%_" if i%89==0 else "прочее") for i in range(n)],batch_size=500)
    for model,own,objs,target,obj in [(Work.organizations.through,"work",works,"organization",org),(Work.departments.through,"work",works,"department",dep),(Document.organizations.through,"document",docs,"organization",org),(Document.departments.through,"document",docs,"department",dep)]:
        model.objects.bulk_create([model(**{own+"_id":row.pk,target+"_id":obj.pk}) for row in objs],batch_size=500)
    WorkEntry.objects.bulk_create([WorkEntry(work=w, actor=user, kind=WorkKind.NOTE, text="метка%_" if i%101==0 else "история") for i,w in enumerate(works)], batch_size=500)
    WorkDocument.objects.bulk_create([WorkDocument(work=w,document=docs[i],purpose=Purpose.BASIS) for i,w in enumerate(works) if i%3==0],batch_size=500)
    employees=Employee.objects.bulk_create([Employee(organization=org,department=dep,personnel_number=f"CR016-{i}",full_name=f"Иванов Тест {i}") for i in range(1000)],batch_size=500)
    WorkEmployee.objects.bulk_create([WorkEmployee(work=w,employee=employees[(i*13+j)%1000]) for i,w in enumerate(works) for j in range(12)]+[WorkEmployee(work=w,employee=employees[0]) for i,w in enumerate(works) if 0 not in [(i*13+j)%1000 for j in range(12)]],batch_size=500)
    with connection.cursor() as c:
        c.execute("ANALYZE")
    out.write_text(json.dumps({"user":user.pk,"restricted":restricted.pk,"work":works[0].pk,"doc":docs[0].pk,"selected":[x.pk for x in docs[:30]],"rare_employee":employees[1].pk,"common_employee":employees[0].pk,"direction":d.pk,"works":n,"documents":n,"links":WorkEmployee.objects.count()}))


def worker(fixture, evidence, variant):
    setup()
    from activity.models import Work, WorkDocument, WorkEntry, WorkEmployee
    from activity.queries import work_search, work_queryset
    from activity.forms import AttachmentForm
    from documents.queries import documents_for_choice, document_choice_labels
    from catalogs.models import Employee
    from catalogs.search import search_employees
    from django import forms
    from django.contrib.auth import get_user_model
    from django.db import connection, reset_queries, transaction
    from django.test import Client
    from django.test.utils import CaptureQueriesContext
    from tests.test_workflows import route
    f=json.loads(fixture.read_text())
    user=Client()
    user.force_login(get_user_model().objects.get(pk=f["user"]))
    restricted=Client()
    restricted.force_login(get_user_model().objects.get(pk=f["restricted"]))
    term_cases={"direction":"табель","operation":"сверка","combined":"сверка табель","literal":"метка%_","missing":"несуществующее", "id":f"Работа № {f['work']}"}
    def trace(fn):
        reset_queries()
        start,cpu=perf_counter_ns(),process_time_ns()
        with CaptureQueriesContext(connection) as captured:
            sig=fn()
        wall,elapsed_cpu=perf_counter_ns()-start,process_time_ns()-cpu
        sql=[q["sql"] for q in captured.captured_queries]
        assert sql
        return {"wall_ns":wall,"cpu_ns":elapsed_cpu,"sql":len(sql),"sql_bytes":sum(len(q.encode()) for q in sql),"signature":digest(sig),"sql_trace":sql}
    def search(term,access):
        qs=work_search(work_queryset(),term,access).order_by("pk")
        return [qs.count(),[(w.pk,getattr(w,"direct_match",False),getattr(w,"history_match",False),getattr(w,"document_match",False),w.registry_name) for w in qs[:25]]]
    def catalog_search(term):
        qs=search_employees(Employee.objects.filter(is_active=True),term)
        return [qs.count(),list(qs.values_list("pk","full_name")[:25])]
    def picker():
        response=user.get(route("attachment_create",f["work"],"material"),{"document_q":"CR016","document_page":"2"})
        assert response.status_code==200
        field=response.context["form"].fields["document"]
        return list(field.widget.choices)
    def invalid_attach():
        response=user.post(route("attachment_create",f["work"],"material"),{"document":"0"})
        assert response.status_code==200
        form=response.context["form"]
        assert form.errors
        return [str(form.errors),list(form.fields["document"].widget.choices)]
    def selected_labels():
        qs=document_choice_labels(documents_for_choice().filter(pk__in=f["selected"]))
        return [(d.pk,str(d)) for d in qs]
    def validate(single):
        if single:
            form=AttachmentForm({"document":f["doc"]})
            assert form.is_valid(), form.errors
            return form.cleaned_data["document"].pk
        field=forms.ModelMultipleChoiceField(queryset=documents_for_choice())
        return sorted(x.pk for x in field.clean(f["selected"]))
    def attach():
        with transaction.atomic():
            response=user.post(route("attachment_create",f["work"],"material"),{"document":f["doc"]})
            assert response.status_code==302, response.status_code
            sig=[response.status_code,list(WorkDocument.objects.filter(work_id=f["work"],purpose="material").values_list("document_id",flat=True)),list(WorkEntry.objects.filter(work_id=f["work"],kind="attached").values_list("documents__pk",flat=True))]
            transaction.set_rollback(True)
        return sig
    def denied():
        response=restricted.get(route("attachment_create",f["work"],"material"))
        assert response.status_code==403
        return response.status_code
    def index_inventory():
        with connection.cursor() as c:
            c.execute("""SELECT t.relname, i.relname, x.indisunique, x.indisprimary, x.indisvalid, x.indkey::text, x.indclass::text, x.indcollation::text, x.indoption::text, pg_get_expr(x.indpred,x.indrelid), pg_get_indexdef(i.oid), pg_relation_size(i.oid), con.conname FROM pg_index x JOIN pg_class i ON i.oid=x.indexrelid JOIN pg_class t ON t.oid=x.indrelid JOIN pg_namespace n ON n.oid=t.relnamespace LEFT JOIN pg_constraint con ON con.conindid=i.oid AND con.contype IN ('p','u','x') WHERE n.nspname='public' ORDER BY t.relname,i.relname""")
            return c.fetchall()
    if variant=="baseline":
        inv=index_inventory()
        (evidence/"indexes.json").write_text(json.dumps(inv,default=str))
        overlaps=[]
        for a in inv:
            if a[2] or a[3] or not a[4] or a[9] or a[12] or len(a[5].split())!=1:
                continue
            for b in inv:
                if a[0]==b[0] and a[1]!=b[1] and b[4] and not b[9] and len(b[5].split())>1 and all(a[j].split()[0]==b[j].split()[0] for j in (5,6,7,8)) and "USING btree" in a[10] and "USING btree" in b[10]:
                    overlaps.append({"table":a[0],"single":a[1],"cover":b[1],"single_bytes":a[11],"cover_bytes":b[11]})
        (evidence/"index-overlaps.json").write_text(json.dumps(overlaps,indent=2))
        rows=[r for r in inv if r[0]=="activity_workemployee" and not r[2] and "USING btree (employee_id)" in r[10]]
        assert len(rows)==1,rows
        index=rows[0][1]
        def index_trial(drop):
            with transaction.atomic():
                with connection.cursor() as c:
                    if drop:
                        c.execute("DROP INDEX "+connection.ops.quote_name(index))
                    result={}
                    for key in ("rare_employee","common_employee"):
                        for projection in ("ids","full"):
                            qs=WorkEmployee.objects.filter(employee_id=f[key]).order_by("work_id")
                            if projection=="ids":
                                qs=qs.values_list("work_id",flat=True)
                            else:
                                qs=qs.values_list("pk","work_id","employee_id","period_start")
                            label=key+"/"+projection
                            start=perf_counter_ns()
                            projection_rows=list(qs)
                            wall=perf_counter_ns()-start
                            plan=json.loads(qs.explain(analyze=True,buffers=True,format="json"))[0]
                            result[label]={"wall_ns":wall,"signature":digest(projection_rows),"plan":plan}
                transaction.set_rollback(True)
            return result
        plans=[]
        for i in range(-2,30):
            pair={}
            for drop in (False,True) if i%2==0 else (True,False):
                pair["without" if drop else "with"]=index_trial(drop)
            for k in pair["with"]:
                assert pair["with"][k]["signature"]==pair["without"][k]["signature"]
            if i>=0: plans.append(pair)
        (evidence/"index-trial.json").write_text(json.dumps({"removed_in_rollback_only":index,"rounds":plans}))
        assert index_inventory()==inv
    explain={}
    functional={}
    for k,t in term_cases.items():
        for access in (True,False):
            qs=work_search(work_queryset(),t,access).order_by("pk")
            flags=[x for x in ("direct_match","history_match","document_match") if x in qs.query.annotations]
            rows=list(qs.values_list("pk",*flags))
            functional[k+str(access)]={"rows":len(rows),"flags":flags,"signature":digest(rows)}
            explain[k+str(access)]=json.loads(qs[:25].explain(analyze=True,buffers=True,format="json"))[0]
    for key,term in (("employee_name","Иванов Тест"),("employee_number","CR016-123"),("employee_reverse","Тест Иванов")):
        qs=search_employees(Employee.objects.filter(is_active=True),term)
        functional[key]={"signature":digest(list(qs.values_list("pk",flat=True))),"rows":qs.count()}
        explain[key]=json.loads(qs[:25].explain(analyze=True,buffers=True,format="json"))[0]
    (evidence/(variant+"-plans.json")).write_text(json.dumps(explain))
    (evidence/(variant+"-functional.json")).write_text(json.dumps(functional,sort_keys=True))
    def batch():
        result={}
        for k,t in term_cases.items():
            for access in (True,False):
                result["F25/"+k+"/"+str(access)]=trace(lambda:search(t,access))
        for key,term in (("employee_name","Иванов Тест"),("employee_number","CR016-123"),("employee_reverse","Тест Иванов")):
            result["F25/control/"+key]=trace(lambda:catalog_search(term))
        for key,fn in [("single",lambda:validate(True)),("multiple",lambda:validate(False)),("picker",picker),("selected_labels",selected_labels),("attach",attach),("invalid_attach",invalid_attach),("denied",denied)]:
            result["F26/"+key]=trace(fn)
        return result
    print("READY",flush=True)
    for line in sys.stdin:
        print(json.dumps(batch()),flush=True)


def orchestrate(base,candidate,out):
    fixture=out/"fixture.json"
    subprocess.run([sys.executable,str(SCRIPT),"seed",str(fixture)],cwd=base,check=True)
    workers={}
    pairs=[]
    try:
        for k,root in [("baseline",base),("candidate",candidate)]:
            p=subprocess.Popen([sys.executable,str(SCRIPT),"worker",str(fixture),str(out),k],cwd=root,text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE)
            workers[k]=p
            assert p.stdout.readline().strip()=="READY"
        assert (out/"baseline-functional.json").read_bytes()==(out/"candidate-functional.json").read_bytes()
        with (out/"pairs.jsonl").open("w") as stream:
            for i in range(-2,30):
                pair={}
                for k in ("baseline","candidate") if i%2==0 else ("candidate","baseline"):
                    p=workers[k];p.stdin.write("run\n");p.stdin.flush()
                    pair[k]=json.loads(p.stdout.readline())
                assert pair["baseline"].keys()==pair["candidate"].keys()
                for k in pair["baseline"]:
                    assert pair["baseline"][k]["signature"]==pair["candidate"][k]["signature"],k
                if i>=0:
                    pair["round"]=i+1
                    stream.write(json.dumps(pair)+"\n");stream.flush();pairs.append(pair)
                    print("round",i+1,flush=True)
        summary={}
        for k in pairs[0]["baseline"]:
            summary[k]={}
            for variant in ("baseline","candidate"):
                rows=[p[variant][k] for p in pairs]
                summary[k][variant]={field:{"p50":statistics.median(r[field] for r in rows),"p95":sorted(r[field] for r in rows)[28]} for field in ("wall_ns","cpu_ns","sql","sql_bytes")}
        (out/"summary.json").write_text(json.dumps(summary,indent=2))
    finally:
        for p in workers.values():
            p.stdin.close()
            p.wait(timeout=60)
            assert p.returncode==0


if __name__=="__main__":
    if sys.argv[1]=="seed":seed(Path(sys.argv[2]))
    elif sys.argv[1]=="worker":worker(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4])
    else:orchestrate(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),Path(sys.argv[3]).resolve())
