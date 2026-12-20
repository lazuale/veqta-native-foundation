from django.core.paginator import Paginator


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
