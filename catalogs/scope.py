"""Фактическая принадлежность и навигация по единственному дереву подразделений."""

from collections import defaultdict

from .models import Department, Employee, current_equipment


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


def department_labels():
    """Путь для поиска по иерархии без запросов на каждый вариант."""
    rows = {
        pk: (name, parent)
        for pk, name, parent in Department.objects.values_list(
            "pk", "name", "parent_id"
        )
    }
    labels = {}
    for pk in rows:
        names = []
        seen = set()
        node = pk
        while node in rows and node not in seen:
            seen.add(node)
            name, node = rows[node]
            names.append(name)
        labels[pk] = " / ".join(reversed(names))
    return labels
