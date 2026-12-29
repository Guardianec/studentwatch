"""Print a digest only from an isolated, restored pre-migration database."""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from postup.migrations._snapshot_v1 import fingerprint


class Command(BaseCommand):
    help = "Create a 1.0.0 backup witness in an isolated restore_* PostgreSQL database."
    requires_system_checks = []

    @transaction.atomic
    def handle(self, *args, **options):
        cfg = connection.settings_dict
        if (connection.vendor != "postgresql" or cfg["HOST"] not in ("127.0.0.1", "::1")
                or not cfg["NAME"].startswith("restore_")):
            raise CommandError("Use a newly restored loopback database")
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cursor.execute("SELECT host(inet_server_addr()), current_database()")
            address, name = cursor.fetchone()
            if address not in ("127.0.0.1", "::1") or name != cfg["NAME"]:
                raise CommandError("Unexpected restore destination")
            cursor.execute("SELECT name FROM django_migrations WHERE app='postup' ORDER BY name DESC LIMIT 1")
            if cursor.fetchone() != ("0008_activity_labels",):
                raise CommandError("Restore a 1.0.0 snapshot first")
        self.stdout.write(fingerprint(connection))
