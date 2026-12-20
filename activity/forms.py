from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from .access import can_read_document, eligible_assignees, require
from .models import (
    Direction,
    Document,
    DocumentKind,
    OperationKind,
    Organization,
    Priority,
    Request,
    Site,
    Work,
    WorkStatus,
)


class StyledForm:
    """Только оформление обычных полей Django средствами Bootstrap."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field, forms.ModelMultipleChoiceField) and (
                field.queryset is not None and field.queryset.model is Document
            ):
                field.widget = forms.CheckboxSelectMultiple(choices=field.choices)
            if isinstance(field.widget, forms.HiddenInput):
                continue
            if isinstance(
                field.widget, (forms.CheckboxInput, forms.CheckboxSelectMultiple)
            ):
                field.widget.attrs.setdefault("class", "form-check-input")
            elif isinstance(field.widget, forms.Select):
                field.widget.attrs.setdefault("class", "form-select")
                if isinstance(field, forms.ModelChoiceField) and (
                    field.queryset is None or field.queryset.model is not Document
                ):
                    field.widget.attrs["data-searchable-select"] = "true"
            else:
                field.widget.attrs.setdefault("class", "form-control")
            if isinstance(field.widget, forms.Textarea):
                field.widget.attrs["rows"] = 3


def date_widget():
    return forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "lang": "ru-RU"})


def datetime_widget():
    return forms.DateTimeInput(
        format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local", "lang": "ru-RU"}
    )


def catalog_choices(form, field, model):
    """Активные значения справочника и уже выбранные значения существующего объекта."""
    if field not in form.fields:
        return
    current = []
    if form.instance.pk:
        value = getattr(form.instance, field)
        current = (
            list(value.values_list("pk", flat=True))
            if hasattr(value, "all")
            else [value.pk]
        )
    form.fields[field].queryset = model.objects.filter(
        Q(is_active=True) | Q(pk__in=current)
    ).order_by("name", "pk")


def future_occurrence(data, on, at):
    """Проверка фактического времени, а не планового срока или контроля."""
    if data.get(on) and data.get(at):
        raise ValidationError("Укажите дату или точный момент, не оба значения.")
    if (data.get(on) and data[on] > timezone.localdate()) or (
        data.get(at) and data[at] > timezone.now()
    ):
        raise ValidationError("Фактическое действие не может быть в будущем.")


class OccurrenceForm(StyledForm, forms.Form):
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


class WorkForm(StyledForm, forms.ModelForm):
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
            "sites",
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
            ("sites", Site),
        ):
            catalog_choices(self, name, model)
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
            if can_read_document(user) and user.has_perm("activity.change_work"):
                self.fields["basis"].queryset = documents_for_choice()
            else:
                self.fields.pop("basis")


def documents_for_choice():
    """Полный набор допустимых ID для проверки форм; не страница выбора."""
    return (
        Document.objects.select_related("direction", "document_kind")
        .prefetch_related("organizations", "sites")
        .order_by("-pk")
    )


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
        label="Подтверждённые оригиналы",
        queryset=Document.objects.none(),
        required=False,
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        # Фиксируется собственная завершённая работа, а не назначение другого сотрудника.
        self.fields.pop("assignee")
        if can_read_document(user) and user.has_perm("activity.change_work"):
            self.fields["result_documents"].queryset = documents_for_choice()
        else:
            self.fields.pop("result_documents")

    def clean(self):
        data = super().clean()
        future_occurrence(data, "occurred_on", "occurred_at")
        if (
            not data.get("result")
            and not data.get("result_documents")
            and not inline_has_file(self, "result_documents")
        ):
            raise ValidationError(
                "Укажите результат или выберите подтверждённые оригиналы."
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
        if can_read_document(user):
            self.fields["documents"].queryset = documents_for_choice()
        else:
            self.fields.pop("documents")


class DocumentOrTextForm(NoteForm):
    """Содержание обязательно хотя бы в одном виде: текст или оригинал."""

    text = forms.CharField(label="Содержание", required=False, widget=forms.Textarea)

    def clean(self):
        data = super().clean()
        if (
            not data.get("text")
            and not data.get("documents")
            and not inline_has_file(self, "documents")
        ):
            raise ValidationError(
                "Укажите содержание или выберите подтверждённые оригиналы."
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
        label="Оригиналы", queryset=Document.objects.none(), required=False
    )
    anchor = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, *args, user, late=False, **kwargs):
        super().__init__(*args, **kwargs)
        if late:
            self.fields.pop("assessment")
        if can_read_document(user):
            self.fields["documents"].queryset = documents_for_choice()
        else:
            self.fields.pop("documents")

    def clean(self):
        data = super().clean()
        if (
            not data.get("text")
            and not data.get("documents")
            and not inline_has_file(self, "documents")
        ):
            raise ValidationError(
                "Укажите содержание ответа или подтверждённый оригинал."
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


class DocumentForm(StyledForm, forms.ModelForm):
    """При исправлении исключает поле файла, сохраняя исходные байты."""

    reason = forms.CharField(
        label="Причина исправления", widget=forms.Textarea, required=False
    )

    class Meta:
        model = Document
        fields = [
            "file",
            "direction",
            "document_kind",
            "number",
            "document_date",
            "organizations",
            "sites",
            "period_start",
            "period_end",
            "context_note",
        ]
        widgets = {
            "document_date": date_widget(),
            "period_start": date_widget(),
            "period_end": date_widget(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, model in (
            ("direction", Direction),
            ("document_kind", DocumentKind),
            ("organizations", Organization),
            ("sites", Site),
        ):
            catalog_choices(self, name, model)
        if self.instance.pk:
            self.fields.pop("file")
            self.fields["reason"].required = True
        else:
            self.fields.pop("reason")

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if upload.size > settings.MAX_ORIGINAL_BYTES:
            raise ValidationError(
                "Размер оригинала превышает допустимый предел (%(size)s байт).",
                params={"size": settings.MAX_ORIGINAL_BYTES},
            )
        return upload


class ContextOriginalForm(DocumentForm):
    """Форма оригинала, контекст которой наследуется от работы."""

    class Meta(DocumentForm.Meta):
        fields = ["file", "document_kind", "number", "document_date", "context_note"]
        widgets = {"document_date": date_widget()}


def configure_inline_uploads(form, user, slots):
    """Подключает штатные формы оригинала только к разрешённым полям действия."""
    form.inline_uploads = {}
    allowed = set()
    for slot in slots:
        prefix = f"new_{slot}"
        if slot not in form.fields or not user.has_perm("activity.add_document"):
            continue
        allowed.add(prefix)
        if slot == "basis":
            form.fields[slot].label = "Основание"
        selected = form.is_bound and (
            form.files.get(f"{prefix}-file") is not None
            or any(
                form.data.get(f"{prefix}-{name}")
                for name in ("document_kind", "number", "document_date", "context_note")
            )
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


def inline_has_file(form, slot):
    """Проверяет наличие переданного файла; его валидация выполняется формой оригинала."""
    child = getattr(form, "inline_uploads", {}).get(slot)
    return bool(child and child.files.get(child.add_prefix("file")) is not None)


class AttachmentForm(StyledForm, forms.Form):
    """Выбор существующей регистрации; право чтения проверяет представление."""

    document = forms.ModelChoiceField(
        label="Оригинал", queryset=Document.objects.none()
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["document"].queryset = documents_for_choice()


class CorrectEntryForm(StyledForm, forms.Form):
    """Текст уточнения; ссылка на исправляемый объект берётся из URL."""

    text = forms.CharField(label="Исправление и причина", widget=forms.Textarea)


class FilterForm(StyledForm, forms.Form):
    """Общие GET-фильтры реестров; новые записи через эту форму не создаются."""

    q = forms.CharField(label="Поиск", required=False, max_length=200)
    direction = forms.ModelChoiceField(
        label="Направление", queryset=Direction.objects.order_by("name"), required=False
    )
    organization = forms.ModelChoiceField(
        label="Организация",
        queryset=Organization.objects.order_by("name"),
        required=False,
    )
    site = forms.ModelChoiceField(
        label="Участок", queryset=Site.objects.order_by("name"), required=False
    )
    period_start = forms.DateField(
        label="Период с", required=False, widget=date_widget()
    )
    period_end = forms.DateField(
        label="Период по", required=False, widget=date_widget()
    )

    def clean(self):
        data = super().clean()
        start, end = data.get("period_start"), data.get("period_end")
        if start and end and start > end:
            self.add_error(
                "period_end", "Окончание периода не может быть раньше начала."
            )
        return data


class WorkFilter(FilterForm):
    """Фильтры списка работ, включая вычисляемые ожидание и контроль."""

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
        label="Работы", choices=[("mine", "Мои"), ("all", "Все")], required=False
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
            ("unassigned", "Неназначенные"),
            ("overdue", "Просроченные"),
            ("today", "Срок сегодня"),
            ("waiting", "Ожидают ответ"),
            ("attention", "Требуют внимания"),
            ("no_due", "Без срока"),
        ],
        required=False,
    )


class DocumentFilter(FilterForm):
    """Фильтры реквизитов и даты самого документа, а не момента регистрации."""

    sort = forms.ChoiceField(
        label="Сортировка",
        required=False,
        choices=[
            ("", "Новые регистрации"),
            ("old", "Старые регистрации"),
            ("date_desc", "Дата оригинала: новые"),
            ("date_asc", "Дата оригинала: старые"),
        ],
    )
    document_kind = forms.ModelChoiceField(
        label="Вид документа",
        queryset=DocumentKind.objects.order_by("name"),
        required=False,
    )
    number = forms.CharField(label="Номер", required=False, max_length=255)
    document_date = forms.DateField(
        label="Дата документа", required=False, widget=date_widget()
    )


class ControlFilter(StyledForm, forms.Form):
    """Три общих фильтра для счётчиков работ и ожидающих запросов."""

    direction = forms.ModelChoiceField(
        label="Направление", queryset=Direction.objects.order_by("name"), required=False
    )
    organization = forms.ModelChoiceField(
        label="Организация",
        queryset=Organization.objects.order_by("name"),
        required=False,
    )
    assignee = EmployeeChoiceField(
        label="Ответственный",
        queryset=get_user_model().objects.order_by("username"),
        required=False,
    )
