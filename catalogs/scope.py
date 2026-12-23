"""Фактическая принадлежность и навигация по единственному дереву подразделений."""

from collections import defaultdict

from django.db.models import Exists, OuterRef, Q

from .models import Department, Employee, Organization, current_equipment


def actual_pairs():
    """Один запрос; NULL сохраняется, принадлежность не выводится из родителя."""
    employees = (
        Employee.objects.filter(is_active=True)
        .order_by()
        .values_list("organization_id", "department_id")
    )
    equipment = (
        current_equipment().order_by().values_list("organization_id", "department_id")
    )
    return employees.union(equipment).order_by()


def current_organizations():
    """Фактическое закрепление, независимо от членства в дереве."""
    employees = Employee.objects.filter(is_active=True, organization_id=OuterRef("pk"))
    equipment = current_equipment().filter(organization_id=OuterRef("pk"))
    return Organization.objects.filter(Q(Exists(employees)) | Q(Exists(equipment)))


def department_organizations():
    result = defaultdict(set)
    for organization, department in actual_pairs():
        if department is not None:
            result[department].add(organization)
    return result


def department_tree():
    return dict(Department.objects.values_list("pk", "parent_id"))


def descendants(department_id, *, exact=False):
    """При фильтрации используется текущая иерархия, включая исторические узлы."""
    if exact:
        return {department_id}
    children = defaultdict(list)
    for child, parent in department_tree().items():
        children[parent].append(child)
    result = set()
    stack = [department_id]
    while stack:
        current = stack.pop()
        if current in result:
            continue
        result.add(current)
        stack.extend(children[current])
    return result


def used_tree_ids(direct_ids):
    parents = department_tree()
    required = set()
    for department in direct_ids:
        while department is not None and department not in required:
            required.add(department)
            department = parents.get(department)
    return required
