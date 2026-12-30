from django.db import migrations

# Неизменяемый снимок согласованного владельцем контракта P0 для этой миграции.
DIRECTIONS = (
    ("pl_fuel", "ПЛ и ГСМ", (("operational_accounting", "Оперативный учёт"), ("routes_norms", "Маршруты и нормы"))),
    ("timesheet", "Табельный учёт", (("timesheet_operations", "Оперативный табельный учёт"), ("admission_suspension", "Допуски и отстранения"), ("mstroi_support", "Сопровождение МСтрой"))),
    ("personnel", "Кадровый учёт и обращения", (("personnel_operations", "Кадровые операции"), ("employee_requests", "Обращения сотрудников"))),
    ("incidents", "Происшествия", ()),
    ("gates_shipments", "Рамки и отгрузки", (("passages_shipments", "Проезды и отгрузки"), ("gate_support", "Эксплуатационное сопровождение рамок"))),
    ("analytics", "Производственная аналитика", ()),
    ("organization", "Организационная деятельность", ()),
)
DOCUMENT_KINDS = (
    ("memo", "Служебная записка"), ("application", "Заявление"), ("act", "Акт"),
    ("statement", "Ведомость"), ("timesheet", "Табель"), ("sick_leave", "Лист нетрудоспособности"),
    ("certificate", "Справка"), ("letter", "Письмо"), ("report", "Отчёт"), ("register", "Реестр / список"),
    ("waybill", "Путевой лист"),
)


def seed(apps, schema_editor):
    alias = schema_editor.connection.alias
    roots = apps.get_model("catalogs", "Direction").objects.using(alias)
    operations = apps.get_model("catalogs", "OperationKind").objects.using(alias)
    kinds = apps.get_model("catalogs", "DocumentKind").objects.using(alias)

    def ensure(qs, code, **values):
        row, created = qs.get_or_create(code=code, defaults=values)
        if not created and any(getattr(row, key) != value for key, value in values.items()):
            raise RuntimeError(f"P1 classification seed conflict: {code}")
        return row

    for qs, expected in (
        (roots, {x[0] for x in DIRECTIONS}),
        (operations, {code for _, _, children in DIRECTIONS for code, _ in children}),
        (kinds, {x[0] for x in DOCUMENT_KINDS}),
    ):
        if qs.exclude(code__in=expected).exists():
            raise RuntimeError("P1 seed: unexpected catalog rows")
    for code, name, children in DIRECTIONS:
        root = ensure(roots, code, name=name, is_active=True, allows_direct=not children)
        for child_code, child_name in children:
            ensure(operations, child_code, name=child_name, is_active=True, direction_id=root.pk)
    for code, name in DOCUMENT_KINDS:
        ensure(kinds, code, name=name, is_active=True)


class Migration(migrations.Migration):
    dependencies = [("catalogs", "0006_pilot_classification")]
    operations = [migrations.RunPython(seed)]
