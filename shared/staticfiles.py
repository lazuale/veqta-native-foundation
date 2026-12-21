"""Versioned URLs for immutable, separately collected release assets."""

from functools import lru_cache
from hashlib import file_digest

from django.contrib.staticfiles.storage import StaticFilesStorage


@lru_cache(maxsize=512)
def _version(path):
    with open(path, "rb") as asset:
        return file_digest(asset, "sha256").hexdigest()[:16]


class VersionedStaticFilesStorage(StaticFilesStorage):
    def url(self, name):
        return f"{super().url(name)}?v={_version(self.path(name))}"
