"""Договор обратных ссылок: текущие связи и неизменяемая история."""

import re
from unittest.mock import patch

from django.db import connection
from django.db.models import Q
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from activity.models import Purpose, Work, WorkDocument, WorkEntry, WorkKind, WorkStatus
from activity.queries import related_works, work_queryset
from catalogs.models import (
    Department,
    Direction,
    DocumentKind,
    OperationKind,
    Organization,
)
from documents.models import Document, DocumentEntry, DocumentKindOfEntry

from .test_workflows import REGULAR, actor, route


class ReverseLinkTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = actor("reverse-links", *REGULAR)
        cls.direction = Direction.objects.create(code="rl", name="ПЛ")
        cls.operation = OperationKind.objects.create(
            direction=cls.direction, code="rl", name="Сверка"
        )
        cls.kind = DocumentKind.objects.create(code="rl", name="СЗ")
        cls.org = Organization.objects.create(name="Организация")
        cls.site = Department.objects.create(name="Участок")
        cls.doc = cls.document("original")
        cls.other = cls.document("other")
        cls.revision = cls.document("revision", supersedes=cls.doc)
        cls.current = cls.work()
        cls.historical = cls.work(status=WorkStatus.COMPLETED)
        cls.both = cls.work(status=WorkStatus.CANCELLED)
        cls.unrelated = cls.work()
        cls.revision_only = cls.work()
        cls.attach(cls.current, cls.doc, Purpose.BASIS)
        cls.attach(cls.both, cls.doc, Purpose.MATERIAL)
        cls.attach(cls.both, cls.doc, Purpose.RESULT)
        cls.attach(cls.unrelated, cls.other, Purpose.BASIS)
        cls.attach(cls.revision_only, cls.revision, Purpose.BASIS)
        prior = cls.fact(cls.historical, cls.doc)
        cls.fact(cls.historical, cls.doc, corrects=prior, kind=WorkKind.CORRECTION)
        cls.fact(cls.both, cls.doc)
        cls.fact(cls.both, cls.doc)
        cls.fact(cls.unrelated, cls.other)
        cls.expected = [cls.both.pk, cls.historical.pk, cls.current.pk]
        DocumentEntry.objects.bulk_create(
            [
                DocumentEntry(
                    document=cls.doc,
                    actor=cls.user,
                    kind=DocumentKindOfEntry.CORRECTED,
                    text=f"Уточнение {i}",
                )
                for i in range(25)
            ]
        )

    @classmethod
    def document(cls, name, **kwargs):
        return Document.objects.create(
            direction=cls.direction,
            operation_kind=cls.operation,
            document_kind=cls.kind,
            registrar=cls.user,
            number=name,
            file=f"synthetic/reverse/{name}",
            original_name=f"{name}.pdf",
            size_bytes=1,
            sha256="0" * 64,
            **kwargs,
        )

    @classmethod
    def work(cls, **kwargs):
        work = Work.objects.create(
            direction=cls.direction,
            operation_kind=cls.operation,
            creator=cls.user,
            assignee=cls.user,
            **kwargs,
        )
        work.organizations.add(cls.org)
        work.departments.add(cls.site)
        return work

    @staticmethod
    def attach(work, doc, purpose):
        WorkDocument.objects.create(work=work, document=doc, purpose=purpose)

    @classmethod
    def fact(cls, work, doc, *, kind=WorkKind.ATTACHED, corrects=None):
        entry = WorkEntry.objects.create(
            work=work, actor=cls.user, kind=kind, corrects=corrects
        )
        entry.documents.add(doc)
        return entry

    def test_exact_reverse_links_and_display_names(self):
        with self.assertNumQueries(3):
            rows = [(w.pk, w.display_name) for w in related_works(self.doc)]
        self.assertEqual([pk for pk, _ in rows], self.expected)
        self.assertEqual(
            [w.pk for w in related_works(self.revision)], [self.revision_only.pk]
        )
        self.assertEqual([w.pk for w in related_works(self.other)], [self.unrelated.pk])
        self.assertFalse(related_works(self.document("empty")).exists())

    def test_card_matches_previous_query_with_history_and_safe_return(self):
        self.client.force_login(self.user)
        url = route("document_detail", self.doc.pk)
        origin = route("work_list") + "?scope=all"
        query = {"return": origin, "page": 2}
        response = self.client.get(url, query)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([w.pk for w in response.context["works"]], self.expected)
        self.assertEqual(response.context["page"].number, 2)
        self.assertEqual(response.context["back"], origin)
        self.assertContains(response, route("document_detail", self.revision.pk))
        self.assertNotContains(response, route("work_detail", self.unrelated.pk))
        self.assertNotContains(response, route("work_detail", self.revision_only.pk))

        def previous(doc):
            return (
                work_queryset()
                .filter(Q(attachments__document=doc) | Q(entries__documents=doc))
                .distinct()
                .order_by("-pk")
            )

        with patch("activity.views.related_works", side_effect=previous):
            reference = self.client.get(url, query)
        mask = rb'(name="csrfmiddlewaretoken" value=")[^"]+(")'
        self.assertEqual(
            re.sub(mask, rb"\1TOKEN\2", response.content),
            re.sub(mask, rb"\1TOKEN\2", reference.content),
        )

    def test_document_only_does_not_evaluate_reverse_query(self):
        url = route("document_detail", self.doc.pk)
        self.client.force_login(actor("reverse-doc-only", "view_document"))
        with patch("activity.views.related_works") as reverse_query:
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        reverse_query.assert_not_called()
        self.assertEqual(response.context["works"], ())
        self.assertNotContains(response, route("work_detail", self.both.pk))
        self.client.force_login(
            actor("reverse-change-work", "view_document", "change_work")
        )
        self.assertEqual(
            [w.pk for w in self.client.get(url).context["works"]], self.expected
        )
        self.client.force_login(actor("reverse-work-only", "view_work"))
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(url)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            any('FROM "activity_work"' in query["sql"] for query in queries)
        )
