"""Run the registered LMS Django test suites against an isolated SQLite database."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.apps import apps
from django.conf import settings
from django.core.management import call_command


def main():
    os.environ["DJANGO_SETTINGS_MODULE"] = "lms.settings"
    settings.DATABASES["default"] = {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
        "TEST": {"MIGRATE": False},
    }
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    }
    import django

    with TemporaryDirectory(prefix="lms-test-media-") as media:
        settings.MEDIA_ROOT = media
        # An existing validation helper opens a PostgreSQL connection during import.
        # The test suite exercises Django's ORM against the isolated SQLite connection.
        with patch("psycopg2.connect"):
            django.setup()
            backend = Path(__file__).parent / "backend"
            labels = [
                config.name for config in apps.get_app_configs()
                if Path(config.path).parent == backend and any(Path(config.path).glob("test*.py"))
            ]
            if not labels:
                raise RuntimeError("No Django test modules were discovered.")
            print("Testing Django apps:", ", ".join(labels), flush=True)
            call_command("test", *labels, verbosity=1, interactive=False)


if __name__ == "__main__":
    main()
