"""Версионированные URL неизменяемых ресурсов, собранных отдельно для релиза."""

from functools import lru_cache
from hashlib import file_digest

from django.contrib.staticfiles.storage import StaticFilesStorage


@lru_cache(maxsize=512)
def _version(path):
    with open(path, "rb") as asset:
        return file_digest(asset, "sha256").hexdigest()[:16]


class VersionedStaticFilesStorage(StaticFilesStorage):
    def __init__(self, *args, **kwargs):
        # Только публичная статика; приватные оригиналы сохраняют 0600/0700.
        kwargs.setdefault("file_permissions_mode", 0o644)
        kwargs.setdefault("directory_permissions_mode", 0o755)
        super().__init__(*args, **kwargs)

    def url(self, name):
        return f"{super().url(name)}?v={_version(self.path(name))}"
