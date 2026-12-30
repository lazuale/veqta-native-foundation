"""Закрытый набор значений P2; действующие коды направлений и операций не меняются."""

from django.core.exceptions import ValidationError
from django.db import models


class Action(models.TextChoices):
    INSERT = "insert", "Внесение"
    CORRECT = "correct", "Корректировка"
    POST = "post", "Проведение/перепроведение"
    REMOVE = "remove", "Удаление"
    VERIFY = "verify", "Проверка/сверка"
    REPORT = "report", "Подготовка отчёта"
    PROCESS_BASIS = "process_basis", "Обработка основания"
    CLOSE_PERIOD = "close_period", "Закрытие периода"


class System(models.TextChoices):
    ONE_C = "one_c", "1С"
    MSTROI = "mstroi", "МСтрой"
    BOTH = "both", "1С и МСтрой"


class Origin(models.TextChoices):
    CONTEXT = "context", "Контекст работы"
    CONFIRMED = "confirmed", "Подтверждённая адресность"


class Discrepancy(models.TextChoices):
    MISSING = "missing_record", "Отсутствие записи"
    DUPLICATE = "duplicate_record", "Дублирование"
    INCORRECT = "incorrect_data", "Некорректные данные"
    IDENTIFICATION = "identification_error", "Ошибка идентификации"


SUBJECTS = {
    "operational_accounting": (
        ("pl_general", "ПЛ в целом"),
        ("pl_fuel", "ГСМ"),
        ("pl_assignment", "Задание"),
        ("pl_crew", "Водитель/экипаж"),
        ("pl_shift", "Смена"),
        ("pl_department", "Подразделение"),
        ("pl_mileage", "Пробег/наработка"),
        ("pl_idle", "Простой"),
        ("fuel_refuel", "Заправка"),
        ("fuel_drain_return", "Слив/сдача топлива"),
    ),
    "routes_norms": (
        ("route_distance_act", "Акт замера расстояния"),
        ("fuel_norm_act", "Акт нормирования"),
    ),
    "timesheet_operations": (
        ("ts_hours", "Отработанные часы"),
        ("ts_shift", "Смена"),
        ("ts_schedule", "График/вахта"),
        ("ts_extra_shift", "Подработка"),
        ("ts_overtime", "Переработка"),
        ("ts_undertime", "Недоработка"),
        ("ts_extra_work", "Дополнительные работы"),
        ("ts_idle", "Простой"),
        ("ts_trip", "Командировка"),
        ("ts_work_kind", "Вид работ"),
        ("ts_unpaid_leave", "ДО"),
        ("ts_sick", "Больничный"),
        ("ts_vacation", "Отпуск"),
        ("ts_no_show", "Невыход"),
        ("ts_rest", "Выходной/день отдыха"),
        ("ts_summons", "Повестка"),
    ),
    "admission_suspension": (
        ("admission_check", "Проверка допуска"),
        ("suspension_check", "Проверка отстранения"),
        ("admission_timesheet_mismatch", "Расхождение с табелем"),
    ),
    "mstroi_support": (
        ("ms_technical", "Техническое сопровождение"),
        ("ms_access", "Доступ"),
        ("ms_employees", "Сотрудники"),
        ("ms_data", "Данные"),
    ),
    "personnel_operations": (
        ("hr_hire", "Приём"),
        ("hr_dismiss", "Увольнение"),
        ("hr_transfer", "Перевод"),
        ("hr_temporary_transfer", "Временный перевод"),
        ("hr_data", "Кадровые данные"),
    ),
    "employee_requests": (
        ("er_salary", "Заработная плата"),
        ("er_hours", "Отработанные часы в начислении"),
        ("er_bonus", "Премии"),
        ("er_deduction", "Удержания"),
        ("er_sick_pay", "Оплата больничных"),
        ("er_other_financial", "Прочие финансовые вопросы"),
        ("er_income_certificate", "Справка о доходах"),
        ("er_employment_certificate", "Справка с места работы"),
        ("er_other_certificate", "Прочие справки"),
    ),
    "passages_shipments": (("gate_passage", "Проезды"), ("gate_shipment", "Отгрузки")),
    "gate_support": (
        ("gate_fault", "Неисправность"),
        ("gate_repair", "Ремонт"),
        ("gate_calibration", "Тарировка"),
        ("gate_verification", "Поверка"),
        ("gate_relocation", "Перемещение"),
        ("gate_maintenance", "Обслуживание"),
    ),
}
SUBJECT_CHOICES = tuple(item for values in SUBJECTS.values() for item in values)
SUBJECT_CODES = tuple(code for code, _ in SUBJECT_CHOICES)
ACTIONS = {
    "operational_accounting": (
        Action.INSERT,
        Action.CORRECT,
        Action.POST,
        Action.REMOVE,
        Action.VERIFY,
        Action.REPORT,
    ),
    "timesheet_operations": (
        Action.PROCESS_BASIS,
        Action.CORRECT,
        Action.VERIFY,
        Action.CLOSE_PERIOD,
        Action.REPORT,
    ),
    "personnel_operations": (Action.INSERT, Action.CORRECT),
}
DIRECT = {"incidents", "analytics", "organization"}
MULTI = {"operational_accounting", "timesheet_operations", "personnel_operations"}


def leaf_code(direction, operation):
    return operation.code if operation else direction.code


def validate_criteria(
    leaf,
    subjects,
    *,
    action=None,
    systems=None,
    discrepancies=(),
    personnel_effective_on=None,
    work=False,
    required=False,
):
    """Проверяет применимость независимо от интерфейса и моделей-владельцев."""
    allowed = {code for code, _ in SUBJECTS.get(leaf, ())}
    subjects = list(subjects)
    if len(subjects) != len(set(subjects)) or set(subjects) - allowed:
        raise ValidationError("Недопустимый предмет для выбранной категории.")
    if leaf not in MULTI and work and len(subjects) > 1:
        raise ValidationError("Выберите один основной предмет.")
    if "pl_general" in subjects and any(
        code.startswith("pl_") and code != "pl_general" for code in subjects
    ):
        raise ValidationError("ПЛ в целом несовместим с отдельными реквизитами ПЛ.")
    if action and (not work or action not in ACTIONS.get(leaf, ())):
        raise ValidationError("Действие не применяется в данной категории.")
    if systems and (leaf != "timesheet_operations" or systems not in System.values):
        raise ValidationError("Система не применяется в данной категории.")
    if discrepancies and (
        leaf != "passages_shipments"
        or set(discrepancies) - set(Discrepancy.values)
        or len(discrepancies) != len(set(discrepancies))
    ):
        raise ValidationError("Недопустимые расхождения.")
    if personnel_effective_on and (not work or leaf != "personnel_operations"):
        raise ValidationError("Дата кадрового действия не применяется.")
    if required and work:
        if leaf in ACTIONS and not action:
            raise ValidationError("Укажите действие.")
        if (
            allowed
            and not subjects
            and not (
                leaf == "timesheet_operations"
                and action in (Action.VERIFY, Action.REPORT, Action.CLOSE_PERIOD)
            )
        ):
            raise ValidationError("Укажите предмет работы.")
