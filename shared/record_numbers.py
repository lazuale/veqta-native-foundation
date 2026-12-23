"""Пользовательские номера записей — существующие положительные BigAutoField PK."""

import re


def parse_record_number(term):
    """(вид, PK): None — голые цифры, '' — явный №, иначе название объекта.

    Ноль обозначает недопустимый/переполненный PK и никогда не совпадает
    с выданным номером. В PostgreSQL не передаётся значение вне int64.
    """
    match = re.fullmatch(
        r"(?:(работа|документ|заявка)\s+)?№\s*([0-9]+)", term.strip().lower()
    )
    if match:
        kind, digits = match.group(1) or "", match.group(2)
    elif re.fullmatch(r"[0-9]+", term.strip()):
        kind, digits = None, term.strip()
    else:
        return None
    digits = digits.lstrip("0")
    pk = int(digits) if 0 < len(digits) <= 19 else 0
    return kind, pk if pk <= 2**63 - 1 else 0
