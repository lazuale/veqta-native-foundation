"""Разрешаем просмотр поддерживаемых оригиналов, но не исполняемого веб-содержимого."""

from pathlib import PurePath


def preview_type(filename):
    """Разрешённые расширения для inline; остальные только скачиваются."""
    return {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
    }.get(PurePath(filename).suffix.lower())


def matches_signature(content_type, header):
    """Сверка начала файла с ожидаемым типом, не полноценный анализ содержимого."""
    if content_type == "image/webp":
        return header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    signatures = {
        "application/pdf": (b"%PDF-",),
        "image/png": (b"\x89PNG\r\n\x1a\n",),
        "image/jpeg": (b"\xff\xd8\xff",),
        "image/gif": (b"GIF87a", b"GIF89a"),
    }
    return header.startswith(signatures.get(content_type, ()))
