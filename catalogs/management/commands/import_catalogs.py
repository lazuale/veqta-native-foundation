import csv
import json
from datetime import date

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from catalogs.imports import accept, confirmation_digest, parse


class Command(BaseCommand):
    help = "Проверка/приём полного комплекта справочников 1С."

    def add_arguments(self, parser):
        parser.add_argument("directory")
        parser.add_argument("--source-date", required=True, type=date.fromisoformat)
        parser.add_argument("--apply", action="store_true")
        parser.add_argument(
            "--confirm", help="Хеш предварительно проверенного полного комплекта."
        )

    def handle(self, *args, **options):
        try:
            package = parse(options["directory"])
            source_date = options["source_date"]
            report = accept(
                package,
                source_date,
                apply=options["apply"],
                expected=options["confirm"],
            )
            digest = confirmation_digest(package, source_date, report)
        except (ValidationError, OSError, UnicodeError, csv.Error) as exc:
            message = (
                "; ".join(exc.messages)
                if isinstance(exc, ValidationError)
                else "Ошибка чтения выгрузки."
            )
            raise CommandError(message) from exc
        self.stdout.write("ПРИЁМ" if options["apply"] else "ПРОВЕРКА БЕЗ ЗАПИСИ")
        self.stdout.write(
            json.dumps(
                {key: value for key, value in report.items() if key != "details"},
                ensure_ascii=False,
            )
        )
        if not options["apply"]:
            self.stdout.write(f"CONFIRM={digest}")
