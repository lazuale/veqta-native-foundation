"""Configuration contract without external services or real credentials."""

import os
import runpy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured

from config import settings as cfg


class ProductionProfileTests(TestCase):
    def test_production_requires_explicit_secure_configuration(self):
        with TemporaryDirectory() as directory:
            env = {
                "VEQTA_NF_ENV": "isolated",
                "VEQTA_NF_PROFILE": "production",
                "VEQTA_NF_MODE": "runtime",
                "DB_HOST": "127.0.0.1",
                "DB_NAME": "veqta_dev",
                "DB_USER": "veqta_dev_runtime",
                "DB_PORT": "55440",
                "DB_PASSWORD": "synthetic",
                "DJANGO_SECRET_KEY": "synthetic-" + "x" * 64,
                "VEQTA_NF_HOST": "nf-ci.test",
                "VEQTA_NF_ORIGINALS": directory,
                "VEQTA_NF_HSTS_SECONDS": "300",
            }
            for key, value in (
                ("VEQTA_NF_PROFILE", "unknown"),
                ("VEQTA_NF_HOST", ""),
                ("VEQTA_NF_HOST", "*"),
                ("VEQTA_NF_HOST", "https://nf-ci.test"),
                ("VEQTA_NF_HOST", "localhost"),
                ("VEQTA_NF_HOST", ("a" * 60 + ".") * 5 + "test"),
                ("VEQTA_NF_ORIGINALS", ""),
                ("VEQTA_NF_ORIGINALS", "relative"),
                ("VEQTA_NF_ORIGINALS", directory + "/../" + Path(directory).name),
                ("VEQTA_NF_ORIGINALS", directory + "/missing"),
                ("VEQTA_NF_ORIGINALS", str(cfg.BASE_DIR)),
                ("VEQTA_NF_ORIGINALS", str(cfg.BASE_DIR.parent)),
                ("VEQTA_NF_HSTS_SECONDS", ""),
                ("VEQTA_NF_HSTS_SECONDS", "invalid"),
                ("VEQTA_NF_HSTS_SECONDS", "0"),
                ("VEQTA_NF_HSTS_SECONDS", "31536001"),
                ("DB_PORT", "55439"),
            ):
                with (
                    self.subTest(key=key, value=value),
                    patch.dict(os.environ, {**env, key: value}, clear=False),
                    self.assertRaises(ImproperlyConfigured),
                ):
                    runpy.run_path(cfg.__file__)
            with patch.dict(os.environ, env, clear=False):
                Path(directory).chmod(0o755)
                with self.assertRaises(ImproperlyConfigured):
                    runpy.run_path(cfg.__file__)
                Path(directory).chmod(0o700)
                settings = runpy.run_path(cfg.__file__)
            self.assertEqual(settings["ALLOWED_HOSTS"], ["nf-ci.test"])
            for key in (
                "SECURE_SSL_REDIRECT",
                "SESSION_COOKIE_SECURE",
                "CSRF_COOKIE_SECURE",
            ):
                self.assertIs(settings[key], True)
            self.assertEqual(settings["MEDIA_ROOT"], Path(directory))
            self.assertEqual(settings["SECURE_HSTS_SECONDS"], 300)
            self.assertEqual(settings["FILE_UPLOAD_PERMISSIONS"], 0o600)
            self.assertEqual(settings["FILE_UPLOAD_DIRECTORY_PERMISSIONS"], 0o700)
            self.assertEqual(
                settings["STORAGES"]["staticfiles"]["BACKEND"],
                "shared.staticfiles.VersionedStaticFilesStorage",
            )
