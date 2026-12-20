import csv
from datetime import date

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from personnel.imports import accept, parse


class Command(BaseCommand):
    help = (
        "Проверка/приём полной кадровой выгрузки 1С (Employees, Positions, Units CSV)."
    )

    def add_arguments(self, parser):
        parser.add_argument("directory")
        parser.add_argument("--source-date", required=True, type=date.fromisoformat)
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        try:
            result = accept(
                parse(options["directory"]),
                options["source_date"],
                apply=options["apply"],
            )
        except (ValidationError, OSError, UnicodeError, csv.Error) as exc:
            # В вывод не попадают строки CSV, имена сотрудников и пути экспорта.
            message = (
                "; ".join(exc.messages)
                if isinstance(exc, ValidationError)
                else "Ошибка чтения кадровой выгрузки."
            )
            raise CommandError(message) from exc
        self.stdout.write("ПРИЁМ" if options["apply"] else "ПРОВЕРКА БЕЗ ЗАПИСИ")
        for key, value in result.items():
            self.stdout.write(f"{key}: {value}")
