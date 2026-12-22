import csv
import json
from datetime import date

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from catalogs.imports import accept, parse


class Command(BaseCommand):
    help = "Проверка/приём полного комплекта справочников 1С."

    def add_arguments(self, parser):
        parser.add_argument("directory")
        parser.add_argument("--source-date", required=True, type=date.fromisoformat)
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        try:
            report = accept(
                parse(options["directory"]),
                options["source_date"],
                apply=options["apply"],
            )
        except (ValidationError, OSError, UnicodeError, csv.Error) as exc:
            message = (
                "; ".join(exc.messages)
                if isinstance(exc, ValidationError)
                else "Ошибка чтения выгрузки."
            )
            raise CommandError(message) from exc
        self.stdout.write("ПРИЁМ" if options["apply"] else "ПРОВЕРКА БЕЗ ЗАПИСИ")
        self.stdout.write(json.dumps(report, ensure_ascii=False))
