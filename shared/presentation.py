"""Подписи для интерфейса без запросов к БД и подсчётов в шаблонах."""


def work_count_label(count):
    if count % 100 in range(11, 15):
        noun = "работ"
    elif count % 10 == 1:
        noun = "работа"
    elif count % 10 in (2, 3, 4):
        noun = "работы"
    else:
        noun = "работ"
    return f"{count} {noun}"
