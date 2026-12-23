"""Штатные счётчики Django без пустых и бессмысленных вариантов."""

from django.contrib import admin


class NonemptyFacets:
    template = "admin/catalogs/filter.html"

    def has_output(self):
        return bool(self.used_parameters) or super().has_output()

    def get_facet_queryset(self, changelist):
        self.counts = super().get_facet_queryset(changelist)
        return self.counts

    def choices(self, changelist):
        choices = list(super().choices(changelist))
        active = any(value is not None for value in self.used_parameters.values())
        visible = [
            choice
            for key, choice in zip(self.facet_keys(), choices[1:], strict=True)
            if self.counts[key] > 0
        ]
        if (
            active
            or len(visible) > 1
            or (visible and max(self.counts.values()) < changelist.result_count)
        ):
            choices[0]["expand"] = active or len(visible) <= 12
            yield choices[0]
            yield from visible


class ActiveFilter(NonemptyFacets, admin.BooleanFieldListFilter):
    def facet_keys(self):
        yield "true__c"
        yield "false__c"


class RelatedFilter(NonemptyFacets, admin.RelatedOnlyFieldListFilter):
    def facet_keys(self):
        for key, _ in self.lookup_choices:
            yield f"{key}__c"
        if self.include_empty_choice:
            yield "__c"


class ValueFilter(NonemptyFacets, admin.AllValuesFieldListFilter):
    def facet_keys(self):
        # Только непустой SQL-тип CharField (вид техники).
        for index, _ in enumerate(self.lookup_choices):
            yield f"{index}__c"


class SimpleFilter(NonemptyFacets, admin.SimpleListFilter):
    def facet_keys(self):
        for index, _ in enumerate(self.lookup_choices):
            yield f"{index}__c"
