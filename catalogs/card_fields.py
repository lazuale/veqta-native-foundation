"""Abstract fields shared by the two actual owners; no persistent catalog model."""

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import Q

from shared.constraints import period_constraint

from .card_criteria import SUBJECT_CHOICES, SUBJECT_CODES, Discrepancy, Origin


def discrepancy_field():
    return ArrayField(
        models.CharField(max_length=32, choices=Discrepancy),
        size=4,
        default=list,
        blank=True,
        verbose_name="Характер расхождения",
    )


def discrepancy_constraint(name):
    # For a closed set the array cardinality must equal the number of distinct members.
    from django.db.models import Case, IntegerField, Value, When
    from django.db.models.lookups import Exact

    count = sum(
        (
            Case(
                When(discrepancies__contains=[code], then=Value(1)),
                default=Value(0),
                output_field=IntegerField(),
            )
            for code in Discrepancy.values
        ),
        Value(0),
    )
    return models.CheckConstraint(
        name=name,
        condition=Q(discrepancies__contained_by=Discrepancy.values)
        & Exact(models.F("discrepancies__len"), count),
    )


def choice_constraint(field, choices, name, *, nullable=False):
    condition = Q(**{field + "__in": choices})
    if nullable:
        condition |= Q(**{field + "__isnull": True})
    return models.CheckConstraint(name=name, condition=condition)


class CardSubject(models.Model):
    code = models.CharField(max_length=48, choices=SUBJECT_CHOICES)

    class Meta:
        abstract = True


class CardPeriod(models.Model):
    period_start = models.DateField(null=True, blank=True)
    period_end = models.DateField(null=True, blank=True)

    class Meta:
        abstract = True


class CardAddress(CardPeriod):
    organization_at = models.ForeignKey(
        "catalogs.Organization",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    department_at = models.ForeignKey(
        "catalogs.Department",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    affiliation_on = models.DateField(null=True, blank=True)

    class Meta:
        abstract = True


def address_constraints(prefix, owner, target):
    return [
        models.UniqueConstraint(fields=[owner, target], name=prefix + "_unique"),
        period_constraint(prefix + "_period"),
        models.CheckConstraint(
            name=prefix + "_affiliation",
            condition=Q(affiliation_on__isnull=False)
            | Q(organization_at__isnull=True, department_at__isnull=True),
        ),
    ]


def subject_constraints(prefix, owner):
    return [
        models.UniqueConstraint(fields=[owner, "code"], name=prefix + "_unique"),
        choice_constraint("code", SUBJECT_CODES, prefix + "_code"),
    ]


def mapping_constraints(prefix):
    return [
        models.UniqueConstraint(fields=["link", "subject"], name=prefix + "_unique"),
        period_constraint(prefix + "_period"),
    ]


def origin_field():
    return models.CharField(max_length=12, choices=Origin, default=Origin.CONTEXT)


def origin_constraint(prefix):
    return choice_constraint("origin", Origin.values, prefix + "_origin")
