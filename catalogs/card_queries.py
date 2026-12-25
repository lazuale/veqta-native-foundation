"""Read-only address predicate. The reverse relation is chosen by the owner."""

from django.db.models import Exists, OuterRef, Q


def address_match(
    link_model,
    owner_field,
    target,
    *,
    object_id,
    subject=None,
    start=None,
    end=None,
    organization=None,
    department=None,
    confirmed=False,
):
    links = link_model.objects.filter(
        **{owner_field + "_id": OuterRef("pk"), target + "_id": object_id}
    )
    if confirmed:
        links = links.filter(origin="confirmed")
    if organization:
        links = links.filter(organization_at_id=organization)
    if department:
        links = links.filter(department_at_id=department)
    if subject:
        # A single mapping proves both subject and identity; date is not inferred.
        terms = Q(
            subject_links__subject__code=subject,
            **{"subject_links__subject__" + owner_field + "_id": OuterRef("pk")},
        )
        if confirmed:
            terms &= Q(
                subject_links__origin="confirmed",
                subject_links__subject__origin="confirmed",
            )
        if start:
            terms &= Q(subject_links__period_end__gte=start)
        if end:
            terms &= Q(subject_links__period_start__lte=end)
        links = links.filter(terms)
    else:
        if start:
            links = links.filter(period_end__gte=start)
        if end:
            links = links.filter(period_start__lte=end)
    return Exists(links)


def historical_address(
    entry_model,
    owner_field,
    target,
    *,
    object_id,
    subject=None,
    start=None,
    end=None,
    organization=None,
    department=None,
):
    """One snapshot, one object and one mapping; variables are bound JSON, not SQL."""
    from django.db.models import BooleanField, F, Func, JSONField, Value

    collection = "employees" if target == "employee" else "equipment"
    variables = {"object": object_id}
    terms = ["@.object_id == $object"]
    for key, value in (
        ("organization_at_id", organization),
        ("department_at_id", department),
    ):
        if value:
            variables[key] = value
            terms.append(f"@.{key} == ${key}")
    period_terms = []
    if start:
        variables["start"] = str(start)
        period_terms.append("@.period_end >= $start")
    if end:
        variables["end"] = str(end)
        period_terms.append("@.period_start <= $end")
    if subject:
        variables["subject"] = subject
        mapping = " && ".join(["@.code == $subject", *period_terms])
        terms.append(f"exists(@.subjects[*] ? ({mapping}))")
    else:
        terms.extend(period_terms)
    path = f"$.card_context_v2.*.{collection}[*] ? ({' && '.join(terms)})"
    predicate = Func(
        F("changes"),
        Func(Value(path), template="(%(expressions)s)::jsonpath"),
        Value(variables, output_field=JSONField()),
        function="jsonb_path_exists",
        output_field=BooleanField(),
    )
    return Exists(
        entry_model.objects.filter(**{owner_field + "_id": OuterRef("pk")}).filter(
            predicate
        )
    )


def related_address(
    link_model,
    owner_field,
    target,
    *,
    object_id,
    subject=None,
    start=None,
    end=None,
    organization=None,
    department=None,
    confirmed=False,
):
    """Related candidates without a contradictory explicit mapping."""
    links = link_model.objects.filter(
        **{owner_field + "_id": OuterRef("pk"), target + "_id": object_id}
    )
    if organization:
        links = links.filter(organization_at_id=organization)
    if department:
        links = links.filter(department_at_id=department)
    terms = Q()
    if subject:
        # A different explicit mapping is not a match even if the card has the subject.
        terms &= Q(subject_links__isnull=True) | Q(subject_links__subject__code=subject)
    # Known dates must intersect; unknown dates remain contextual only.
    prefix = "subject_links__" if subject else ""
    if start:
        terms &= Q(**{prefix + "period_end__gte": start}) | Q(
            **{prefix + "period_end__isnull": True}
        )
    if end:
        terms &= Q(**{prefix + "period_start__lte": end}) | Q(
            **{prefix + "period_start__isnull": True}
        )
    links = links.filter(terms)
    return Q(Exists(links)) & ~Q(
        address_match(
            link_model,
            owner_field,
            target,
            object_id=object_id,
            subject=subject,
            start=start,
            end=end,
            organization=organization,
            department=department,
            confirmed=confirmed,
        )
    )


def filter_card_context(
    qs, data, *, owner, subject_model, entry_model, targets, confirmed
):
    """One predicate policy for work and document cards; owner supplies its models."""
    subject = data.get("subject_code")
    addressed = False
    for target, model in targets:
        object_id = data.get(target + "_id")
        if not object_id:
            continue
        addressed = True
        mode = data.get("address_mode")
        kwargs = {
            "object_id": object_id,
            "subject": subject,
            "start": data.get("period_start"),
            "end": data.get("period_end"),
            "organization": getattr(data.get("address_organization"), "pk", None),
            "department": getattr(data.get("address_department"), "pk", None),
        }
        if mode == "historical":
            qs = qs.filter(historical_address(entry_model, owner, target, **kwargs))
        else:
            matcher = related_address if mode == "related" else address_match
            qs = qs.filter(matcher(model, owner, target, confirmed=confirmed, **kwargs))
    if subject and (not addressed or data.get("address_mode") == "related"):
        qs = qs.filter(
            Exists(
                subject_model.objects.filter(
                    **{owner + "_id": OuterRef("pk")}, code=subject
                )
            )
        )
    if data.get("systems"):
        values = [data["systems"], "both"] if data["systems"] != "both" else ["both"]
        qs = qs.filter(systems__in=values)
    if data.get("discrepancy"):
        qs = qs.filter(discrepancies__contains=[data["discrepancy"]])
    if not addressed and data.get("period_start"):
        qs = qs.filter(period_end__gte=data["period_start"])
    if not addressed and data.get("period_end"):
        qs = qs.filter(period_start__lte=data["period_end"])
    return qs
