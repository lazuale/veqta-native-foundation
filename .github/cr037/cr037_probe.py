"""Experimental CR-R03.7 only: actual HTTP, separate PostgreSQL sessions, synthetic data."""
import json
import os
import signal
import multiprocessing as mp
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Lock
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection, connections, close_old_connections
from django.test import TransactionTestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone

from activity.history import request_anchor
from activity.models import Work, WorkStatus, WorkKind, Request, RequestStatus, WorkDocument
from catalogs import imports
from catalogs.models import Direction, OperationKind, DocumentKind, Organization, CatalogImport, Position, Department, Employee, Equipment
from documents import originals
from documents.models import Document
from tests.test_workflows import REGULAR, actor, anchor, route

OUTPUT = Path(os.environ["CR037_EVIDENCE"])
LOG_LOCK = Lock()

def log(**data):
    with LOG_LOCK, (OUTPUT / "events.jsonl").open("a") as f:
        f.write(json.dumps(data, default=str, ensure_ascii=False) + "\n")

def session():
    with connection.cursor() as c:
        c.execute("SET lock_timeout = '5s'")
        c.execute("SET statement_timeout = '15s'")
        c.execute("SELECT pg_backend_pid(), current_database(), current_setting('server_version_num'), current_setting('transaction_isolation')")
        pid, db, version, isolation = c.fetchone()
    assert db == "test_veqta_dev" and version == "190000" and isolation == "read committed", (db, version, isolation)
    return pid

def blocking(pid):
    with connection.cursor() as c:
        c.execute("SELECT pg_blocking_pids(%s)", [pid])
        return c.fetchone()[0]

def lock_snapshot(pids):
    with connection.cursor() as c:
        c.execute("SELECT pid, locktype, mode, granted, relation::regclass::text, transactionid::text FROM pg_locks WHERE pid=ANY(%s) ORDER BY pid,granted,locktype,mode", [pids])
        return c.fetchall()

def fresh_client(uid):
    c = Client()
    c.force_login(get_user_model().objects.get(pk=uid))
    return c

def run_worker(action, ready=None, wrapper=None):
    close_old_connections()
    try:
        pid = session()
        if ready:
            ready(pid)
        if wrapper:
            with connection.execute_wrapper(wrapper):
                return action()
        return action()
    except Exception as e:
        log(event="worker_error", error=type(e).__name__, sqlstate=getattr(e.__cause__, "sqlstate", None))
        raise
    finally:
        connections.close_all()

def pause_after(predicate, reached, release):
    paused = False
    def wrapper(execute, sql, params, many, context):
        nonlocal paused
        result = execute(sql, params, many, context)
        if not paused and predicate(sql):
            paused = True
            reached.set()
            if not release.wait(12):
                raise TimeoutError("first worker release watchdog")
        return result
    return wrapper

def owner_lock(sql):
    return "FOR UPDATE" in sql.upper() and '"activity_work"' in sql

def advisory(sql):
    return "pg_advisory_xact_lock" in sql.lower()

def ordered(label, first, second, predicate=owner_lock):
    """Hold real first lock after SQL executes; require observed blocking before releasing."""
    got, release, second_pid = Event(), Event(), Event()
    pids = {}
    def pid_a(pid):
        pids["first"] = pid
    def pid_b(pid):
        pids["second"] = pid
        second_pid.set()
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(run_worker, first, pid_a, pause_after(predicate, got, release))
        try:
            assert got.wait(12), ("first did not reach SQL", label, a.done())
            b = pool.submit(run_worker, second, pid_b)
            assert second_pid.wait(10)
            deadline = monotonic() + 4
            seen = False
            while monotonic() < deadline:
                if pids["first"] in blocking(pids["second"]):
                    seen = True
                    log(event="blocked", case=label, pids=pids, locks=lock_snapshot(list(pids.values())))
                    break
                if b.done():
                    break
                sleep(.01)
            assert seen, ("no expected blocking edge", label)
        finally:
            release.set()
        result = (a.result(timeout=25), b.result(timeout=25))
    log(event="pair", case=label, result=result)
    return result

def parallel(label, actions):
    barrier = Barrier(len(actions), timeout=15)
    def invoke(action):
        barrier.wait()
        return action()
    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        result = list(pool.map(lambda action: run_worker(lambda: invoke(action)), actions))
    log(event="parallel", case=label, result=result)
    return result

def package(label, ids=None):
    organization, position, root, department, employee, equipment = ids or [uuid4() for _ in range(6)]
    return imports.parse_files({
        "Positions.csv": f"extId;name\n{position};Position {label}\n".encode(),
        "Units.csv": ("extId;code;name;parentExtId;orgExtId;orgName\n"
                     f"{root};01;Root;NULL;NULL;NULL\n"
                     f"{department};02;Department;{root};{organization};Org {label}\n").encode(),
        "Employees.csv": ("extId;tabNumber;name;schedule;positionExtId;unitExtId;orgExtId;orgName\n"
                          f"{employee};001;Synthetic {label};Shift;{position};{department};{organization};Org {label}\n").encode(),
        "Equipment.csv": ("extId;name;type;govNumber;invNumber;unitExtId;orgExtId;orgName\n"
                          f"{equipment};Machine {label};Type;A001;42;NULL;NULL;NULL\n").encode(),
    })

class Probe(TransactionTestCase):
    def setUp(self):
        session()
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        settings = override_settings(MEDIA_ROOT=self.tmp.name)
        settings.enable()
        self.addCleanup(settings.disable)
        self.a = actor("cr037-a", *REGULAR, "manage_work", "correct_archive")
        self.b = actor("cr037-b", *REGULAR, "manage_work", "correct_archive")
        self.client.force_login(self.a)
        self.direction = Direction.objects.create(code="cr037", name="CR037")
        self.op = OperationKind.objects.create(direction=self.direction, code="cr037", name="CR037")
        self.kind = DocumentKind.objects.create(code="cr037", name="CR037")
    
    def work(self):
        return Work.objects.create(direction=self.direction, operation_kind=self.op, creator=self.a, assignee=self.a)

    def req(self, w):
        return Request.objects.create(work=w, created_by=self.a, recipient="Synthetic", subject="Request", due_date=timezone.localdate())

    def token(self, url, field="edit_token"):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.context["form"][field].value()

    def post(self, url, data, uid=None):
        return lambda: fresh_client(uid or self.a.pk).post(url, data() if callable(data) else data).status_code

    def work_data(self, w, **kw):
        return {"direction":self.direction.pk, "operation_kind":self.op.pk, "priority":"normal", "description":"changed", "edit_token":self.token(route("work_edit", w.pk)), **kw}

    def doc_data(self, content=b"original", **kw):
        return {"direction":self.direction.pk,"operation_kind":self.op.pk,"document_kind":self.kind.pk,"file":SimpleUploadedFile("same.txt",content), **kw}

    def upload(self, content=b"original"):
        r = self.client.post(route("document_create"), self.doc_data(content))
        self.assertEqual(r.status_code, 302)
        return Document.objects.latest("pk")

    def verify_files(self, *, allow_orphan=False):
        expected = {d.file.name: (d.size_bytes,d.sha256) for d in Document.objects.all()}
        actual = {p.relative_to(self.tmp.name).as_posix(): (p.stat().st_size,sha256(p.read_bytes()).hexdigest()) for p in Path(self.tmp.name).rglob("*") if p.is_file()}
        self.assertTrue(expected.keys() <= actual.keys())
        self.assertEqual(expected, {n:actual[n] for n in expected})
        if not allow_orphan:
            self.assertEqual(expected, actual)
        return expected, actual

    def state(self, w):
        w.refresh_from_db()
        return {"status":w.status,"description":w.description,"next":w.next_check_at,"entries":list(w.entries.order_by("pk").values_list("kind",flat=True)), "pending":w.requests.filter(status=RequestStatus.PENDING).count(),"links":list(w.attachments.order_by("pk").values_list("purpose","document_id"))}

    def test_G01(self):
        for transition, final, kind in [("work_complete",WorkStatus.COMPLETED,WorkKind.COMPLETED),("work_cancel",WorkStatus.CANCELLED,WorkKind.CANCELLED)]:
            for reverse_order in (False,True):
                for i in range(10):
                    with self.subTest(transition=transition,reverse=reverse_order,iteration=i):
                        w=self.work()
                        edit=self.post(route("work_edit",w.pk),self.work_data(w))
                        close=self.post(route(transition,w.pk),{"anchor":anchor(w),"text":"close"})
                        name=f"G01/{transition}/{reverse_order}/{i}"
                        got=ordered(name,*( (close,edit) if reverse_order else (edit,close)))
                        self.assertEqual(got,(302,409) if reverse_order else (302,302))
                        state=self.state(w)
                        self.assertEqual(state["status"],final)
                        self.assertEqual(state["description"],"" if reverse_order else "changed")
                        self.assertEqual(state["entries"],[kind] if reverse_order else [WorkKind.EDITED,kind])
                        self.assertEqual(state["pending"],0)
                        log(event="oracle",case=name,state=state)

    def test_G09(self):
        for variant in ("attention","answer","cancel"):
            for reverse_order in (False,True):
                for i in range(10):
                    with self.subTest(variant=variant,reverse=reverse_order,iteration=i):
                        w=self.work()
                        if variant=="attention":
                            control=self.post(route("work_attention",w.pk),{"next_check_at":(timezone.localtime()+timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"),"text":"control"})
                            close=self.post(route("work_cancel",w.pk),{"anchor":0,"text":"close"})
                            terminal=WorkKind.CANCELLED
                        else:
                            r=self.req(w)
                            url=route("request_control",w.pk,r.pk)
                            due=r.due_date+timedelta(days=3)
                            control=self.post(url,{"edit_token":self.token(url),"due_date":due.isoformat(),"next_check_at":"","text":"control"})
                            close=self.post(route("request_"+variant,w.pk,r.pk),{"anchor":request_anchor(r),"text":"close","assessment":"fulfilled"})
                            terminal=WorkKind.FULFILLED if variant=="answer" else WorkKind.REQUEST_CANCELLED
                        name=f"G09/{variant}/{reverse_order}/{i}"
                        got=ordered(name,*((close,control) if reverse_order else (control,close)))
                        self.assertEqual(got,(302,409) if reverse_order else (302,302))
                        state=self.state(w)
                        self.assertEqual(state["entries"],[terminal] if reverse_order else [WorkKind.CONTROL,terminal])
                        self.assertEqual(state["pending"],0)
                        if variant=="attention":
                            self.assertIsNone(state["next"])
                            self.assertEqual(state["status"],WorkStatus.CANCELLED)
                        else:
                            r.refresh_from_db()
                            self.assertEqual(r.due_date,timezone.localdate() if reverse_order else due)
                        log(event="oracle",case=name,state=state)

    def test_G02_links(self):
        for reverse_order in (False,True):
            for i in range(10):
                with self.subTest(reverse=reverse_order,iteration=i):
                    w=self.work()
                    doc=self.upload()
                    link=WorkDocument.objects.create(work=w,document=doc,purpose="basis")
                    correction=self.post(route("attachment_correct",w.pk,link.pk),{"text":"correct"})
                    attach=self.post(route("attachment_create",w.pk,"basis"),{"document":doc.pk})
                    name=f"G02/link/{reverse_order}/{i}"
                    self.assertEqual(ordered(name,*((attach,correction) if reverse_order else (correction,attach))),(302,302))
                    state=self.state(w)
                    self.assertEqual(len(state["links"]),0 if reverse_order else 1)
                    self.assertEqual(state["entries"],[WorkKind.CORRECTION] if reverse_order else [WorkKind.CORRECTION,WorkKind.ATTACHED])
                    self.verify_files()
                    log(event="oracle",case=name,state=state)

    def test_G02_revision(self):
        # Independent revision and metadata writes: actual overlap, no assumed reverse owner lock.
        for edit_first in (True,False):
            for i in range(10):
                doc=self.upload()
                url=route("document_edit",doc.pk)
                data={"direction":self.direction.pk,"operation_kind":self.op.pk,"document_kind":self.kind.pk,"context_note":"edited","reason":"correction","edit_token":self.token(url)}
                edit=self.post(url,data)
                revise=self.post(route("document_revision",doc.pk),lambda:self.doc_data(b"revision"))
                reached,release=Event(),Event()
                first,second=(edit,revise) if edit_first else (revise,edit)
                predicate=(lambda sql: "FOR UPDATE" in sql.upper() and '"documents_document"' in sql) if edit_first else (lambda sql: 'INSERT INTO "documents_document"' in sql)
                # A revision FK may block on the edit lock: use release only once second started or blocked.
                second_started=Event()
                with ThreadPoolExecutor(max_workers=2) as pool:
                    a=pool.submit(run_worker,first,None,pause_after(predicate,reached,release))
                    try:
                        self.assertTrue(reached.wait(12))
                        def second_marker(execute,sql,params,many,context):
                            if (('INSERT INTO "documents_document"' in sql) if edit_first else ("FOR UPDATE" in sql.upper() and '"documents_document"' in sql)):
                                second_started.set()
                            return execute(sql,params,many,context)
                        b=pool.submit(run_worker,second,None,second_marker)
                        self.assertTrue(second_started.wait(10))
                    finally:
                        release.set()
                    result=(a.result(timeout=25),b.result(timeout=25))
                self.assertEqual(result,(302,302))
                doc.refresh_from_db()
                self.assertEqual(doc.context_note,"edited")
                child=Document.objects.get(supersedes=doc)
                self.assertNotEqual(doc.file.name,child.file.name)
                self.verify_files()
                log(event="oracle",case=f"G02/revision/{edit_first}/{i}",result=result,old=doc.pk,new=child.pk)

    def context_upload(self,w,content):
        url=route("attachment_upload",w.pk,"basis")
        token=self.token(url,"context_token")
        return self.post(url,lambda:{"document_kind":self.kind.pk,"context_token":token,"file":SimpleUploadedFile("same.txt",content)})

    def test_G02_split(self):
        for i in range(10):
            w=self.work()
            upload=self.context_upload(w,b"split")
            published,release=Event(),Event()
            original=type(connections["default"])._commit
            pid_holder={}
            def commit(conn):
                result=original(conn)
                if conn.connection and conn.connection.info.backend_pid==pid_holder.get("pid") and not published.is_set():
                    # Only a commit after archive INSERT; the marker is set by execute_wrapper below.
                    if pid_holder.get("inserted"):
                        published.set()
                        if not release.wait(15):
                            raise TimeoutError("split release")
                return result
            def marker(execute,sql,params,many,context):
                result=execute(sql,params,many,context)
                if 'INSERT INTO "documents_document"' in sql:
                    pid_holder["inserted"]=True
                return result
            with patch.object(type(connections["default"]),"_commit",commit), ThreadPoolExecutor(max_workers=1) as pool:
                worker=pool.submit(run_worker,upload,lambda pid:pid_holder.update(pid=pid),marker)
                try:
                    self.assertTrue(published.wait(15))
                    doc=Document.objects.latest("pk")
                    self.assertEqual(self.client.post(route("work_cancel",w.pk),{"anchor":0,"text":"closed"}).status_code,302)
                finally:
                    release.set()
                self.assertEqual(worker.result(timeout=25),302)
            self.assertFalse(w.attachments.exists())
            self.assertTrue(w.entries.filter(kind=WorkKind.ATTACHED,documents=doc).exists())
            self.verify_files()
            log(event="oracle",case=f"G02/split/{i}",state=self.state(w),doc=doc.pk)

    def test_G05(self):
        for same in (True,False):
            for i in range(10):
                w=self.work()
                other=w if same else self.work()
                before=set(Document.objects.values_list("pk",flat=True))
                uploads=[self.context_upload(w,b"first"),self.context_upload(other,b"second")]
                gate=Barrier(2,timeout=15)
                prepare_original=originals.prepare_original
                def both_prepared(form,user,previous=None):
                    doc=prepare_original(form,user,previous)
                    gate.wait()
                    return doc
                with patch.object(originals,"prepare_original",both_prepared):
                    result=parallel(f"G05/{same}/{i}",uploads)
                self.assertEqual(result,[302,302])
                docs=Document.objects.exclude(pk__in=before)
                self.assertEqual(docs.count(),2)
                self.assertEqual(set(docs.values_list("sha256",flat=True)),{sha256(b"first").hexdigest(),sha256(b"second").hexdigest()})
                self.assertEqual(w.attachments.count(),2 if same else 1)
                self.assertEqual(other.attachments.count(),2 if same else 1)
                self.verify_files()
                log(event="oracle",case=f"G05/{same}/{i}",paths=list(docs.values_list("file",flat=True)))
        for i in range(10):
            w=self.work()
            loser=self.context_upload(w,b"loser")
            ready, release=Event(),Event()
            real=originals.prepare_original
            names={}
            def prepare(form,user,previous=None):
                doc=real(form,user,previous)
                with doc.file.open("rb") as f:
                    content=f.read()
                if content==b"loser":
                    names["loser"]=doc.file.name
                    ready.set()
                    if not release.wait(15):
                        raise TimeoutError("loser release")
                return doc
            with patch.object(originals,"prepare_original",prepare),ThreadPoolExecutor(max_workers=1) as pool:
                worker=pool.submit(run_worker,loser)
                try:
                    self.assertTrue(ready.wait(15))
                    data=self.work_data(w,period_start="2026-12-01",period_end="2026-12-31")
                    self.assertEqual(self.client.post(route("work_edit",w.pk),data).status_code,302)
                    self.assertEqual(run_worker(self.context_upload(w,b"winner")),302)
                finally:
                    release.set()
                self.assertEqual(worker.result(timeout=25),409)
            self.assertFalse((Path(self.tmp.name)/names["loser"]).exists())
            self.verify_files()
            self.assertEqual(w.attachments.count(),1)
            log(event="oracle",case=f"G05/cleanup/{i}",loser=names["loser"])

    def test_G04(self):
        ids=[uuid4() for _ in range(6)]
        today=timezone.localdate()
        def digest(pkg):
            return imports.confirmation_digest(pkg,today,imports.accept(pkg,today))
        def accept_action(pkg,expected):
            def invoke():
                try:
                    imports.accept(pkg,today,apply=True,expected=expected)
                    return "applied"
                except ValidationError as error:
                    if "Нет актуального подтверждения" not in str(error):
                        raise
                    return "stale"
            return invoke
        baseline=package("baseline",ids)
        self.assertEqual(accept_action(baseline,digest(baseline))(),"applied")
        admin=get_user_model().objects.create_superuser(username="cr037-admin",password="synthetic")
        org=Organization.objects.get(external_id=ids[0])
        url=reverse("admin:catalogs_organization_change",args=[org.pk])
        for admin_first in (True,False):
            for i in range(10):
                pkg=package(f"import-{admin_first}-{i}",ids)
                expected=digest(pkg)
                before=CatalogImport.objects.count()
                edit=self.post(url,{"name":f"manual-{admin_first}-{i}","_save":"Save"},admin.pk)
                accept=accept_action(pkg,expected)
                name=f"G04/admin/{admin_first}/{i}"
                result=ordered(name,*((edit,accept) if admin_first else (accept,edit)),predicate=advisory)
                self.assertEqual(result,(302,"stale") if admin_first else ("applied",302))
                self.assertEqual(CatalogImport.objects.count(),before+(not admin_first))
                org.refresh_from_db()
                self.assertEqual(org.name,f"manual-{admin_first}-{i}")
                log(event="oracle",case=name,result=result,batches=CatalogImport.objects.count(),org=org.name)
        for first_a in (True,False):
            for i in range(10):
                a,b=package(f"A-{i}",ids),package(f"B-{i}",ids)
                aa,bb=accept_action(a,digest(a)),accept_action(b,digest(b))
                before=CatalogImport.objects.count()
                name=f"G04/previews/{first_a}/{i}"
                self.assertEqual(ordered(name,*((aa,bb) if first_a else (bb,aa)),predicate=advisory),("applied","stale"))
                self.assertEqual(CatalogImport.objects.count(),before+1)
                org.refresh_from_db()
                self.assertEqual(org.name,f"Org {'A' if first_a else 'B'}-{i}")
                log(event="oracle",case=name,batches=CatalogImport.objects.count(),org=org.name)

        def snapshot():
            return {m.__name__:list(m.objects.order_by("pk").values()) for m in (Organization,Position,Department,Employee,Equipment,CatalogImport)}
        for i in range(10):
            late=package(f"rollback-{i}",ids)
            expected=digest(late)
            before=snapshot()
            with connection.cursor() as cur:
                cur.execute("CREATE FUNCTION cr037_abort_equipment() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'cr037 late equipment failure' USING ERRCODE='23514'; END $$")
                cur.execute("CREATE TRIGGER cr037_abort_equipment BEFORE INSERT OR UPDATE ON catalogs_equipment FOR EACH ROW EXECUTE FUNCTION cr037_abort_equipment()")
            try:
                with self.assertRaises(DatabaseError) as caught:
                    imports.accept(late,today,apply=True,expected=expected)
                self.assertEqual(caught.exception.__cause__.sqlstate,"23514")
                self.assertEqual(snapshot(),before)
                log(event="oracle",case=f"G04/late_rollback/{i}",sqlstate="23514",batch_count=CatalogImport.objects.count())
            finally:
                with connection.cursor() as cur:
                    cur.execute("DROP TRIGGER cr037_abort_equipment ON catalogs_equipment")
                    cur.execute("DROP FUNCTION cr037_abort_equipment()")

    def test_G06(self):
        # A separate POSIX process and actual SIGKILL; no synthetic DB exception.
        # The observer witnesses file creation or commit before killing worker.
        for phase in ("prepared","before_commit","after_commit"):
            for i in range(5):
                before=set(Document.objects.values_list("pk",flat=True))
                _, disk_before=self.verify_files(allow_orphan=True)
                parent,child=mp.get_context("fork").Pipe(False)
                uid=self.a.pk
                connections.close_all()
                def worker():
                    def stop():
                        child.send("reached")
                        while True:
                            signal.pause()
                    cls=type(connections["default"])
                    real_commit=cls._commit
                    real_prepare=originals.prepare_original
                    inserted=False
                    def mark(execute,sql,params,many,context):
                        nonlocal inserted
                        result=execute(sql,params,many,context)
                        if 'INSERT INTO "documents_document"' in sql:
                            inserted=True
                        return result
                    def prepare(form,user,previous=None):
                        doc=real_prepare(form,user,previous)
                        if phase=="prepared":
                            stop()
                        return doc
                    def commit(conn):
                        if inserted and phase=="before_commit":
                            stop()
                        result=real_commit(conn)
                        if inserted and phase=="after_commit":
                            stop()
                        return result
                    try:
                        session()
                        client=fresh_client(uid)
                        with patch.object(originals,"prepare_original",prepare),patch.object(cls,"_commit",commit),connection.execute_wrapper(mark):
                            status=client.post(route("document_create"), self.doc_data(b"crash")).status_code
                            child.send(("unexpected_response",status))
                    except BaseException as e:
                        child.send(("error",type(e).__name__,str(e)))
                    finally:
                        connections.close_all()
                process=mp.get_context("fork").Process(target=worker)
                process.start()
                child.close()
                try:
                    self.assertTrue(parent.poll(20),"worker never reached phase")
                    self.assertEqual(parent.recv(),"reached")
                    session()
                    during=set(Document.objects.values_list("pk",flat=True))-before
                    self.assertEqual(len(during),1 if phase=="after_commit" else 0)
                    if phase=="prepared":
                        out,err=StringIO(),StringIO()
                        with self.assertRaises(CommandError):
                            call_command("check_originals",stdout=out,stderr=err)
                        log(event="transient_scan",case=f"G06/{phase}/{i}",stdout=out.getvalue(),stderr=err.getvalue())
                finally:
                    if process.is_alive():
                        process.kill()
                    process.join(10)
                    parent.close()
                self.assertEqual(process.exitcode,-signal.SIGKILL)
                deadline=monotonic()+10
                while monotonic()<deadline:
                    # Check committed view after process/session disappearance.
                    with connection.cursor() as c:
                        c.execute("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()")
                        if c.fetchone()[0]==0:
                            break
                    sleep(.05)
                else:
                    self.fail("database worker did not quiesce")
                expected,disk_after=self.verify_files(allow_orphan=True)
                new=set(Document.objects.values_list("pk",flat=True))-before
                self.assertEqual(len(new),1 if phase=="after_commit" else 0)
                new_paths=disk_after.keys()-disk_before.keys()
                self.assertEqual(len(new_paths),1)
                self.assertEqual(len(set(new_paths)&expected.keys()),1 if phase=="after_commit" else 0)
                if new:
                    self.assertEqual(Document.objects.get(pk=next(iter(new))).entries.count(),1)
                log(event="oracle",case=f"G06/{phase}/{i}",new_documents=list(new),new_paths=list(new_paths),orphans=sorted(disk_after.keys()-expected.keys()))
        # Intentional retained orphan must be reported by the read-only management command.
        out,err=StringIO(),StringIO()
        with self.assertRaises(CommandError):
            call_command("check_originals",stdout=out,stderr=err)
        self.assertEqual(err.getvalue().count("Без записи в БД"),10)
        log(event="archive_scan",stdout=out.getvalue(),stderr=err.getvalue())

    def test_G08(self):
        # Real mixed entry points, bounded 15 series. Common references and distinct/overlapping owners.
        today=timezone.localdate()
        ids=[uuid4() for _ in range(6)]
        baseline=package("mixed",ids)
        def accept(pkg):
            digest=imports.confirmation_digest(pkg,today,imports.accept(pkg,today))
            try:
                imports.accept(pkg,today,apply=True,expected=digest)
                return "applied"
            except ValidationError as error:
                if "Нет актуального подтверждения" not in str(error):
                    raise
                return "stale"
        self.assertEqual(accept(baseline),"applied")
        org=Organization.objects.get(external_id=ids[0])
        works=[self.work() for _ in range(4)]
        docs=[self.upload() for _ in range(4)]
        for w in works:
            w.organizations.add(org)
        for d in docs:
            d.organizations.add(org)
        for count in (2,4,8):
            for trial in range(5):
                name=f"G08/{count}/{trial}"
                start=Barrier(count+1,timeout=20)
                deadline=monotonic()+65
                finished=Event()
                pids={}
                def loop(index):
                    close_old_connections()
                    counters={}
                    try:
                        pids[index]=session()
                        c=fresh_client(self.a.pk)
                        start.wait()
                        end=monotonic()+60
                        n=0
                        while monotonic()<end:
                            choice=(n+index)%4
                            w=works[index%len(works)]
                            doc=docs[index%len(docs)]
                            if choice==0:
                                # Metadata update of real owner under signed edit token.
                                url=route("work_edit",w.pk)
                                get=c.get(url)
                                assert get.status_code==200
                                response=c.post(url,{"direction":self.direction.pk,"operation_kind":self.op.pk,"priority":"normal","description":f"{count}/{trial}/{index}/{n}","organizations":[org.pk],"edit_token":get.context["form"]["edit_token"].value()})
                                result=response.status_code
                                assert result in (302,409),result
                            elif choice==1:
                                url=route("document_edit",doc.pk)
                                get=c.get(url)
                                assert get.status_code==200
                                response=c.post(url,{"direction":self.direction.pk,"operation_kind":self.op.pk,"document_kind":self.kind.pk,"organizations":[org.pk],"reason":"mixed","context_note":f"{count}/{trial}/{index}/{n}","edit_token":get.context["form"]["edit_token"].value()})
                                result=response.status_code
                                assert result in (302,409),result
                            elif choice==2:
                                result=c.post(route("document_revision",doc.pk),self.doc_data(f"{count}/{trial}/{index}/{n}".encode(),organizations=[org.pk])).status_code
                                assert result==302,result
                            else:
                                result=accept(package("mixed",ids))
                            counters[f"{choice}/{result}"]=counters.get(f"{choice}/{result}",0)+1
                            log(event="mixed_op",case=name,worker=index,sequence=n,operation=choice,result=result)
                            n+=1
                        return counters
                    except Exception as ex:
                        log(event="worker_error",case=name,worker=index,error=type(ex).__name__,sqlstate=getattr(ex.__cause__,"sqlstate",None),detail=str(ex))
                        raise
                    finally:
                        connections.close_all()
                with ThreadPoolExecutor(max_workers=count) as pool:
                    futures=[pool.submit(loop,i) for i in range(count)]
                    start.wait()
                    while not all(f.done() for f in futures):
                        with connection.cursor() as c:
                            c.execute("SELECT pid, pg_blocking_pids(pid) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()")
                            edges=[(pid,b) for pid,b in c.fetchall() if b]
                        if edges:
                            log(event="mixed_wait",case=name,edges=edges,locks=lock_snapshot(list({p for x,y in edges for p in [x,*y]})))
                        if monotonic()>deadline+60:
                            raise TimeoutError(name)
                        sleep(.1)
                    results=[f.result() for f in futures]
                self.assertFalse(Work.objects.exclude(status=WorkStatus.OPEN).exists())
                self.assertFalse(Request.objects.exists())
                self.assertFalse(WorkDocument.objects.exists())
                for w in works:
                    w.refresh_from_db()
                    self.assertEqual(list(w.organizations.values_list("pk",flat=True)),[org.pk])
                    if w.description:
                        self.assertTrue(w.entries.filter(kind=WorkKind.EDITED).exists())
                for d in docs:
                    d.refresh_from_db()
                    self.assertEqual(list(d.organizations.values_list("pk",flat=True)),[org.pk])
                    if d.context_note:
                        self.assertGreaterEqual(d.entries.count(),2)
                self.verify_files()
                log(event="mixed_summary",case=name,workers=count,counts=results)
