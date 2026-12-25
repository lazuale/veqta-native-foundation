from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.utils import timezone

from catalogs.card_criteria import SUBJECT_CHOICES
from catalogs.card_forms import (
    clean_card,
    configure_card,
    configure_card_filters,
    validate_affiliation_filters,
)
from catalogs.forms import (
    FilterForm,
    catalog_choices,
    classification_choices,
    context_choices,
    validate_classification,
    validate_context,
)
from catalogs.models import Direction, OperationKind, Organization
from documents.access import can_read_document
from documents.forms import ContextOriginalForm
from documents.models import Document
from documents.queries import documents_for_choice
from shared.access import require
from shared.forms import StyledForm, date_widget, datetime_widget

from .access import eligible_assignees
from .models import Priority, Request, Work, WorkStatus


class ArchiveAwareForm(StyledForm):
    """Поля выбора архива не передают полный справочник Tom Select."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field, forms.ModelChoiceField) and (
                field.queryset is not None and field.queryset.model is Document
            ):
                if isinstance(field, forms.ModelMultipleChoiceField):
                    field.widget = forms.CheckboxSelectMultiple(
                        choices=field.choices, attrs={"class": "form-check-input"}
                    )
                else:
                    field.widget.attrs.pop("data-searchable-select", None)


def configure_archive_choice(form, name, allowed):
    """Одна политика настройки поля: передать разрешённый queryset или убрать поле."""
    if allowed:
        form.fields[name].queryset = documents_for_choice()
    else:
        form.fields.pop(name)


def require_content(form, data, text, slot, message):
    """Текст, существующая регистрация либо файл; сам файл проверяет дочерняя форма."""
    if not data.get(text) and not data.get(slot) and not inline_has_file(form, slot):
        raise ValidationError(message)


def future_occurrence(data, on, at):
    """Проверка фактического времени, а не планового срока или контроля."""
    if data.get(on) and data.get(at):
        raise ValidationError("Укажите дату или точный момент, не оба значения.")
    if (data.get(on) and data[on] > timezone.localdate()) or (
        data.get(at) and data[at] > timezone.now()
    ):
        raise ValidationError("Фактическое действие не может быть в будущем.")


class OccurrenceForm(ArchiveAwareForm, forms.Form):
    """Общая форма фактической даты или момента записываемого действия."""

    occurred_on = forms.DateField(
        label="Фактическая дата", required=False, widget=date_widget()
    )
    occurred_at = forms.DateTimeField(
        label="Фактический момент", required=False, widget=datetime_widget()
    )

    def clean(self):
        data = super().clean()
        future_occurrence(data, "occurred_on", "occurred_at")
        return data


class EmployeeChoiceField(forms.ModelChoiceField):
    """Показывает ФИО сотрудника, сохраняя значение обычного ModelChoiceField."""

    def label_from_instance(self, obj):
        return obj.get_full_name() or obj.get_username()


class WorkForm(ArchiveAwareForm, forms.ModelForm):
    """Обычная ModelForm: создание и редактирование имеют разные допустимые поля."""

    assignee = EmployeeChoiceField(
        label="Ответственный", queryset=None, required=False, empty_label="Не назначен"
    )
    basis = forms.ModelChoiceField(
        label="Основание из архива", queryset=Document.objects.none(), required=False
    )
    reason = forms.CharField(
        label="Причина исправления", widget=forms.Textarea, required=False
    )

    class Meta:
        model = Work
        fields = [
            "direction",
            "operation_kind",
            "organizations",
            "departments",
            "period_start",
            "period_end",
            "description",
            "due_date",
            "priority",
            "assignee",
        ]
        widgets = {
            "period_start": date_widget(),
            "period_end": date_widget(),
            "due_date": date_widget(),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        for name, model in (
            ("direction", Direction),
            ("operation_kind", OperationKind),
            ("organizations", Organization),
        ):
            catalog_choices(self, name, model)
        classification_choices(self)
        context_choices(self)
        configure_card(self, user)
        # Назначение изменяет отдельное действие, а не произвольный POST реквизитов.
        if self.instance.pk:
            self.fields.pop("assignee")
            self.fields.pop("basis")
            if self.instance.status == WorkStatus.OPEN:
                self.fields.pop("reason")
            else:
                self.fields.pop("due_date")
                self.fields.pop("priority")
                self.fields["reason"].required = True
        else:
            self.fields.pop("reason")
            allowed = eligible_assignees()
            if not user.has_perm("activity.manage_work"):
                allowed = allowed.filter(pk=user.pk)
            self.fields["assignee"].queryset = allowed
            self.fields["assignee"].initial = (
                user.pk if user.has_perm("activity.change_work") else None
            )
            self.initial["assignee"] = self.fields["assignee"].initial
            configure_archive_choice(
                self,
                "basis",
                can_read_document(user) and user.has_perm("activity.change_work"),
            )

    def clean(self):
        data = super().clean()
        validate_context(self, data)
        validate_classification(self, data)
        clean_card(self, data, completed=isinstance(self, CompletedWorkForm))
        return data


class CompletedWorkForm(WorkForm):
    """Регистрация уже выполненного действия без искусственной стадии открытия."""

    result = forms.CharField(label="Результат", required=False, widget=forms.Textarea)
    occurred_on = forms.DateField(
        label="Фактическая дата", required=False, widget=date_widget()
    )
    occurred_at = forms.DateTimeField(
        label="Фактический момент", required=False, widget=datetime_widget()
    )
    result_documents = forms.ModelMultipleChoiceField(
        label="Подтверждающие документы",
        queryset=Document.objects.none(),
        required=False,
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        # Фиксируется собственная завершённая работа, а не назначение другого сотрудника.
        self.fields.pop("assignee")
        self.fields.pop("due_date")
        self.fields.pop("priority")
        configure_archive_choice(
            self,
            "result_documents",
            can_read_document(user) and user.has_perm("activity.change_work"),
        )

    def clean(self):
        data = super().clean()
        future_occurrence(data, "occurred_on", "occurred_at")
        require_content(
            self,
            data,
            "result",
            "result_documents",
            "Укажите результат или добавьте подтверждающие документы.",
        )
        return data


class AssignmentForm(StyledForm, forms.Form):
    """Передача работы с прежним anchor и необязательной заметкой о состоянии."""

    assignee = EmployeeChoiceField(
        label="Ответственный", queryset=None, required=False, empty_label="Не назначен"
    )
    text = forms.CharField(
        label="Что сделано / осталось", required=False, widget=forms.Textarea
    )
    anchor = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assignee"].queryset = eligible_assignees()


class NoteForm(OccurrenceForm):
    """Текст обязателен; оригиналы доступны только при праве чтения архива."""

    text = forms.CharField(label="Содержание", widget=forms.Textarea)
    documents = forms.ModelMultipleChoiceField(
        label="Материалы", queryset=Document.objects.none(), required=False
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        configure_archive_choice(self, "documents", can_read_document(user))


class DocumentOrTextForm(NoteForm):
    """Содержание обязательно хотя бы в одном виде: текст или оригинал."""

    text = forms.CharField(label="Содержание", required=False, widget=forms.Textarea)

    def clean(self):
        data = super().clean()
        require_content(
            self,
            data,
            "text",
            "documents",
            "Укажите содержание или добавьте подтверждающие документы.",
        )
        return data


class ResultForm(DocumentOrTextForm):
    """Результат завершения работы с проверкой актуальности перехода."""

    text = forms.CharField(label="Результат", required=False, widget=forms.Textarea)
    anchor = forms.IntegerField(widget=forms.HiddenInput)


class ReasonForm(StyledForm, forms.Form):
    """Обязательная причина перехода состояния и его прежний anchor."""

    text = forms.CharField(label="Причина", widget=forms.Textarea)
    anchor = forms.IntegerField(widget=forms.HiddenInput)


class RequestForm(StyledForm, forms.ModelForm):
    """Регистрирует уже отправленный запрос; отправки сообщений здесь нет."""

    class Meta:
        model = Request
        fields = [
            "recipient",
            "subject",
            "sent_on",
            "sent_at",
            "due_date",
            "next_check_at",
        ]
        widgets = {
            "sent_on": date_widget(),
            "sent_at": datetime_widget(),
            "due_date": date_widget(),
            "next_check_at": datetime_widget(),
        }

    def clean(self):
        data = super().clean()
        future_occurrence(data, "sent_on", "sent_at")
        return data


class AnswerForm(OccurrenceForm):
    """Оценка достаточности доступна только для незакрытого запроса."""

    assessment = forms.ChoiceField(
        label="Ответ", choices=[("partial", "Частичный"), ("fulfilled", "Достаточный")]
    )
    text = forms.CharField(label="Содержание", required=False, widget=forms.Textarea)
    documents = forms.ModelMultipleChoiceField(
        label="Документы", queryset=Document.objects.none(), required=False
    )
    anchor = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, *args, user, late=False, **kwargs):
        super().__init__(*args, **kwargs)
        if late:
            self.fields.pop("assessment")
        configure_archive_choice(self, "documents", can_read_document(user))

    def clean(self):
        data = super().clean()
        require_content(
            self,
            data,
            "text",
            "documents",
            "Укажите содержание ответа или добавьте подтверждающий документ.",
        )
        return data


class AttentionForm(StyledForm, forms.Form):
    """Первичный контроль без причины; перенос и прекращение требуют причины."""

    next_check_at = forms.DateTimeField(
        label="Следующий контроль", required=False, widget=datetime_widget()
    )
    text = forms.CharField(
        label="Причина изменения", widget=forms.Textarea, required=False
    )

    def __init__(self, *args, current=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.current = current

    def clean(self):
        data = super().clean()
        if (
            self.current
            and data.get("next_check_at") != self.current
            and not data.get("text")
        ):
            self.add_error("text", "Укажите причину переноса или прекращения контроля.")
        return data


class RequestControlForm(AttentionForm):
    """Изменение срока ответа также требует основания."""

    due_date = forms.DateField(label="Срок ответа", widget=date_widget())

    def __init__(self, *args, due_date, **kwargs):
        super().__init__(*args, **kwargs)
        self.due_date = due_date

    def clean(self):
        data = super().clean()
        if data.get("due_date") != self.due_date and not data.get("text"):
            self.add_error("text", "Укажите причину изменения срока.")
        return data


def configure_inline_uploads(form, user, slots):
    """Подключает штатные формы оригинала только к разрешённым полям действия."""
    form.inline_uploads = {}
    allowed = set()
    for slot in slots:
        prefix = f"new_{slot}"
        if slot not in form.fields or not user.has_perm("documents.add_document"):
            continue
        allowed.add(prefix)
        if slot == "basis":
            form.fields[slot].label = "Основание"
        selected = form.is_bound and (
            form.files.get(f"{prefix}-file") is not None
            or any(
                form.data.get(f"{prefix}-{name}")
                for name in (
                    "document_kind",
                    "number",
                    "document_date",
                    "context_note",
                )
            )
            or form.data.get(f"{prefix}-address_subset") not in (None, "", "null")
        )
        form.inline_uploads[slot] = ContextOriginalForm(
            form.data if selected else None,
            form.files if selected else None,
            prefix=prefix,
            use_required_attribute=False,
        )
    # Нельзя молча игнорировать подставленный вручную префикс недоступной формы.
    for key in (*form.files.keys(), *form.data.keys()):
        if key.startswith("new_") and key.partition("-")[0] not in allowed:
            require(False)


def validate_action_form(form):
    """Проверяет основную и связанные формы, включая взаимоисключающие основания."""
    valid = form.is_valid()
    for child in getattr(form, "inline_uploads", {}).values():
        if child.is_bound:
            valid = child.is_valid() and valid
    basis = getattr(form, "inline_uploads", {}).get("basis")
    if valid and basis and basis.is_bound and form.cleaned_data.get("basis"):
        form.add_error(
            "basis",
            "Выберите основание из архива или загрузите новое, не оба варианта.",
        )
        return False
    return valid


def inline_has_file(form, slot):
    """Проверяет наличие переданного файла; его валидация выполняется формой оригинала."""
    child = getattr(form, "inline_uploads", {}).get(slot)
    return bool(child and child.files.get(child.add_prefix("file")) is not None)


class AttachmentForm(ArchiveAwareForm, forms.Form):
    """Выбор существующей регистрации; право чтения проверяет представление."""

    document = forms.ModelChoiceField(
        label="Документ", queryset=Document.objects.none()
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["document"].queryset = documents_for_choice()


class CorrectEntryForm(StyledForm, forms.Form):
    """Текст уточнения; ссылка на исправляемый объект берётся из URL."""

    text = forms.CharField(label="Исправление и причина", widget=forms.Textarea)


class WorkFilter(FilterForm):
    """Фильтры списка работ, включая вычисляемые ожидание и контроль."""

    context_model = Work

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        configure_card_filters(self, user)

    def clean(self):
        data = super().clean()
        if getattr(self, "card_forbidden_filter", False):
            raise ValidationError("Нет доступа к выбранному фильтру.")
        validate_affiliation_filters(self, data)
        return data

    q = forms.CharField(
        label="Поиск",
        required=False,
        max_length=200,
        widget=forms.TextInput(
            attrs={
                "type": "search",
                "placeholder": "№ работы, название, организация",
                "class": "form-control border-start-0",
            }
        ),
    )
    sort = forms.ChoiceField(
        label="Сортировка",
        required=False,
        choices=[
            ("", "Важность и срок"),
            ("due", "Срок: ближайшие"),
            ("recent", "Новые сначала"),
            ("old", "Старые сначала"),
            ("priority", "Приоритет"),
        ],
    )
    scope = forms.ChoiceField(
        label="Работы",
        choices=[("mine", "Мои"), ("all", "Все работы")],
        required=False,
    )
    status = forms.ChoiceField(
        label="Состояние",
        choices=[
            ("open", "Открытые"),
            ("completed", "Завершённые"),
            ("cancelled", "Отменённые"),
            ("all", "Все состояния"),
        ],
        required=False,
    )
    operation_kind = forms.ModelChoiceField(
        label="Вид операции",
        queryset=OperationKind.objects.order_by("name"),
        required=False,
    )
    assignee = EmployeeChoiceField(
        label="Ответственный",
        queryset=get_user_model().objects.order_by("username"),
        required=False,
    )
    priority = forms.ChoiceField(
        label="Приоритет", choices=[("", "Все"), *Priority.choices], required=False
    )
    focus = forms.ChoiceField(
        label="Контроль",
        choices=[
            ("", "Все"),
            ("overdue", "Просрочено"),
            ("today", "На сегодня"),
            ("waiting", "Ожидают ответа"),
            ("unassigned", "Не назначены"),
            ("attention", "Требуют внимания"),
            ("no_due", "Без срока"),
        ],
        required=False,
    )


class ControlFilter(StyledForm, forms.Form):
    """Единые фильтры для счётчиков работ и ожидающих запросов."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in (
            "operation_kind",
            "subject_code",
            "completed_from",
            "completed_to",
        ):
            self.fields[name].widget.attrs["form"] = "control-filter-form"

    direction = forms.ModelChoiceField(
        label="Направление",
        queryset=Direction.objects.order_by("name"),
        required=False,
        empty_label="Все направления",
    )
    operation_kind = forms.ModelChoiceField(
        label="Вид операции",
        queryset=OperationKind.objects.order_by("name"),
        empty_label="Все операции",
        required=False,
    )
    subject_code = forms.ChoiceField(
        label="Предмет",
        choices=[("", "Все предметы"), *SUBJECT_CHOICES],
        required=False,
    )

    completed_from = forms.DateField(
        label="Завершения с", required=False, widget=date_widget()
    )
    completed_to = forms.DateField(
        label="Завершения по", required=False, widget=date_widget()
    )

    def clean(self):
        data = super().clean()
        direction, operation = data.get("direction"), data.get("operation_kind")
        if direction and operation and operation.direction_id != direction.pk:
            self.add_error("operation_kind", "Вид операции не относится к направлению.")
        first, last = data.get("completed_from"), data.get("completed_to")
        if bool(first) != bool(last) or (first and last and first > last):
            self.add_error(
                "completed_to", "Укажите корректные границы периода завершения."
            )
        return data

    organization = forms.ModelChoiceField(
        label="Организация",
        queryset=Organization.objects.order_by("name"),
        empty_label="Все организации",
        required=False,
    )
    assignee = EmployeeChoiceField(
        label="Ответственный",
        queryset=get_user_model().objects.order_by("username"),
        empty_label="Все сотрудники",
        required=False,
    )
