from functools import wraps
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db import transaction
from django.shortcuts import render
from django.urls import reverse
from django.utils.cache import patch_vary_headers

from .access import can_view_or_change


def atomic_post(view):
    """Весь обработчик POST атомарен; GET только читает данные и формирует ответ."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if request.method == "POST":
            with transaction.atomic():
                return view(request, *args, **kwargs)
        return view(request, *args, **kwargs)

    return wrapped


def page_context(request, qs, size=25):
    """Штатная пагинация; ссылки формирует тег querystring в шаблоне."""
    page = Paginator(qs, size).get_page(request.GET.get("page"))
    return {
        "page": page,
        "page_numbers": list(
            page.paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1)
        ),
    }


def fragment(request):
    """Обычный GET и восстановление истории браузера возвращают полную страницу."""
    return (
        request.headers.get("HX-Request") == "true"
        and request.headers.get("HX-History-Restore-Request") != "true"
    )


def hx_target(request):
    """История браузера требует полной страницы, даже при наличии HX-Request."""
    if not fragment(request):
        return ""
    # HTMX 4 передаёт селектор, например div#action-panel-content.
    return request.headers.get("HX-Target", "").rsplit("#", 1)[-1]


def action_shell(request):
    """Разрешены только два контейнера действий; произвольный ID не создаёт панель."""
    target = hx_target(request)
    return (
        target.removesuffix("-content")
        if target in {"action-panel-content", "action-modal-content"}
        else ""
    )


def variant(response):
    """Разделяет варианты ответа в HTTP-кешах по заголовкам HTMX."""
    patch_vary_headers(
        response, ("HX-Request", "HX-Target", "HX-History-Restore-Request")
    )
    return response


def safe_list_return(request, list_name):
    """Принимает только локальный адрес доступного пользователю реестра."""
    allowed = reverse(list_name)
    target = request.GET.get("return", "")
    registries = []
    if can_view_or_change(request.user, "activity", "work"):
        registries.append(reverse("activity:work_list"))
    if can_view_or_change(request.user, "documents", "document"):
        registries.append(reverse("documents:document_list"))
    return (
        target
        if any(target == path or target.startswith(path + "?") for path in registries)
        else allowed
    )


def detail_back(request, detail_name, list_name, pk):
    """Локальный адрес карточки с проверенным адресом возврата."""
    path = reverse(detail_name, args=[pk])
    return path + "?" + urlencode({"return": safe_list_return(request, list_name)})


def form_response(request, title, form, *, back, **context):
    """Общая страница или Bootstrap-панель формы; предметный ввод готовит вызывающее представление."""
    shell = action_shell(request)
    return variant(
        render(
            request,
            "components/action_fragment.html" if shell else "components/form.html",
            {"title": title, "form": form, "back": back, "shell": shell, **context},
        )
    )


def preview_response(request, value):
    response = render(request, "components/name_preview.html", {"preview": value})
    response["Cache-Control"] = "private, no-store"
    return variant(response)


def conflict_response(request, *, back, text):
    """Общий HTTP 409: актуальная карточка вместо повторного исполнения действия."""
    shell = action_shell(request)
    return variant(
        render(
            request,
            "components/action_conflict.html" if shell else "components/conflict.html",
            {"text": text, "back": back, "shell": shell},
            status=409,
        )
    )
