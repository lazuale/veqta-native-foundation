"""Сверка закрытого локального архива без изменения файлов и БД."""

from hashlib import file_digest
from pathlib import Path
from stat import S_ISDIR, S_ISREG

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from documents.models import Document


class Command(BaseCommand):
    help = "Сверить оригиналы с реестром по пути, размеру и SHA-256. Только чтение."

    def handle(self, *args, **options):
        root = Path(settings.MEDIA_ROOT)
        if root.is_symlink() or not root.is_dir():
            raise CommandError("Корень локального архива отсутствует или недопустим.")

        expected = {
            name: (size, digest)
            for name, size, digest in Document.objects.values_list(
                "file", "size_bytes", "sha256"
            ).iterator()
        }
        actual = set()
        problems = 0

        def report(kind, name):
            nonlocal problems
            problems += 1
            self.stderr.write(f"{kind}: {name!r}")

        # Path.walk не следует по символьным ссылкам; ошибки обхода не скрываем.
        def fail(error):
            raise CommandError(f"Ошибка обхода архива: {error}") from error

        for folder, dirs, names in root.walk(on_error=fail):
            for name in sorted(dirs + names):
                path = folder / name
                relative = path.relative_to(root).as_posix()
                try:
                    mode = path.lstat().st_mode
                    if S_ISDIR(mode):
                        continue
                    if not S_ISREG(mode):
                        report("Недопустимый объект", relative)
                        continue
                    actual.add(relative)
                    if relative not in expected:
                        report("Без записи в БД", relative)
                        continue
                    size, digest = expected[relative]
                    with path.open("rb") as stream:
                        actual_digest = file_digest(stream, "sha256").hexdigest()
                    if path.stat().st_size != size or actual_digest != digest:
                        report("Размер или SHA-256 не совпадает", relative)
                except OSError:
                    report("Ошибка чтения", relative)

        for name in sorted(expected.keys() - actual):
            report("Оригинал отсутствует", name)
        self.stdout.write(
            f"Записей: {len(expected)}; файлов: {len(actual)}; замечаний: {problems}"
        )
        if problems:
            raise CommandError("Сверка не пройдена. Ничего не изменено.")
        self.stdout.write(self.style.SUCCESS("Сверка пройдена. Ничего не изменено."))
