from django.apps import AppConfig
from django.db.backends.signals import connection_created


def _sqlite_pragmas(sender, connection, **kwargs):
    """WAL lets readers and one writer work concurrently (worker threads + runserver)."""
    if connection.vendor == "sqlite":
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA busy_timeout=30000;")


class GearConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.gear"
    verbose_name = "FLIPPY v2 — Snow Gear"

    def ready(self):
        connection_created.connect(_sqlite_pragmas, dispatch_uid="gear_sqlite_pragmas")
