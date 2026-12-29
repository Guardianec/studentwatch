from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction, connection

from postup.models import AttachmentContent, VaultProbe
from postup.vault import PrivateText, PrivateJSON, VaultError, keyring


def verify_role(cursor, *, tls=True):
    # A SET ROLE from the owner is not an isolated application login.
    cursor.execute("""
        SELECT current_user <> session_user OR NOT rolcanlogin
          OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls
          OR has_schema_privilege('public','CREATE')
          OR has_database_privilege(current_database(),'CREATE')
          OR EXISTS (SELECT FROM pg_auth_members WHERE member = r.oid)
          OR EXISTS (SELECT FROM pg_class c WHERE c.relnamespace='public'::regnamespace
                     AND (c.relowner=r.oid OR (c.relkind='S' AND (has_sequence_privilege(c.oid,'UPDATE')
                         OR NOT has_sequence_privilege(c.oid,'USAGE')))))
        FROM pg_roles r WHERE rolname=current_user
    """)
    if cursor.fetchone()[0]:
        raise CommandError("Unsafe application database role")
    read_only = {"django_migrations", "postup_vaultprobe", "django_content_type", "auth_permission"}
    append_only = {"postup_accessevent", "django_admin_log"}
    required = {m._meta.db_table for m in apps.get_models(include_auto_created=True)
                if m._meta.managed and not m._meta.proxy} | read_only | append_only
    cursor.execute("""
        SELECT relname, has_table_privilege(oid, 'SELECT'),
               has_table_privilege(oid, 'INSERT'), has_table_privilege(oid, 'UPDATE'),
               has_table_privilege(oid, 'DELETE'), has_any_column_privilege(oid, 'INSERT'),
               has_any_column_privilege(oid, 'UPDATE'), has_any_column_privilege(oid, 'SELECT'),
               has_table_privilege(oid, 'TRUNCATE,TRIGGER') OR has_any_column_privilege(oid, 'REFERENCES'),
               pg_table_is_visible(oid)
        FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind IN ('r','p','v','f','m')
    """)
    for name, read, insert, update, delete, col_insert, col_update, col_read, elevated, visible in cursor.fetchall():
        if elevated or (name not in required and (col_read or col_update or col_insert or delete)):
            raise CommandError("Unexpected table access")
        if name in required:
            writable = name not in read_only | append_only
            insertable = name not in read_only
            if (not visible or not read or insert != insertable or col_insert != insertable
                    or update != writable or col_update != writable or delete != writable):
                raise CommandError("Incorrect application table permissions")
            required.remove(name)
    if required:
        raise CommandError("Missing application tables")
    cursor.execute("""
        SELECT count(*), bool_and(p.polname='postup_sessions_v1' AND row_security_active(p.polrelid)
            AND p.polcmd='*' AND p.polpermissive
            AND pg_get_expr(p.polqual,p.polrelid) = format('(CURRENT_USER = %L::name)', current_user)
            AND pg_get_expr(p.polwithcheck,p.polrelid) = pg_get_expr(p.polqual,p.polrelid))
        FROM pg_policy p
        WHERE p.polrelid IN ('public.django_session'::regclass, 'public.postup_loginsession'::regclass)
    """)
    if cursor.fetchone() != (2, True):
        raise CommandError("Missing session isolation")
    if tls and connection.settings_dict["OPTIONS"].get("sslmode") != "verify-full":
        raise CommandError("TLS server verification required")


class Command(BaseCommand):
    help = "Verify protected fields, or re-encrypt under the first key during maintenance."

    def add_arguments(self, parser):
        parser.add_argument("--runtime", action="store_true")
        parser.add_argument("--rotate", action="store_true")

    @transaction.atomic
    def handle(self, *args, **options):
        runtime, rotate = options["runtime"], options["rotate"]
        keys = keyring(settings.FIELD_KEYS)
        if rotate and (runtime or len(keys) < 2):
            raise CommandError("Rotation requires new and previous keys, outside runtime")
        if rotate and settings.PRODUCTION:
            import os
            cfg = connection.settings_dict
            expected = "rotate:" + cfg["HOST"] + ":" + cfg["NAME"] + ":" + next(iter(keys))
            if os.getenv("POSTUP_ROTATION_APPROVAL") != expected:
                raise CommandError("Maintenance window and rotation approval required")
        if runtime and settings.PRODUCTION:
            with connection.cursor() as cursor:
                verify_role(cursor)
        try:
            if VaultProbe.objects.get(pk=1).marker != "postup-v1":
                raise CommandError("Key verification failed")
            if runtime:
                return
            count = 0
            for model in apps.get_app_config("postup").get_models():
                fields = [f.name for f in model._meta.fields if isinstance(f, (PrivateText, PrivateJSON))]
                binary = model is AttachmentContent
                if not fields and not binary:
                    continue
                if rotate and connection.vendor == "postgresql":
                    with connection.cursor() as cursor:
                        cursor.execute(f'LOCK TABLE "{model._meta.db_table}" IN ACCESS EXCLUSIVE MODE')
                for row in model.objects.iterator(chunk_size=1 if binary else 128):
                    before = row.data if binary else [getattr(row, field) for field in fields]
                    if rotate:
                        if binary:
                            row.data = before
                        values = {field: getattr(row, field) for field in (["payload"] if binary else fields)}
                        model.objects.filter(pk=row.pk).update(**values)
                        row.refresh_from_db()
                        if (row.data if binary else [getattr(row, field) for field in fields]) != before:
                            raise CommandError("Rotation verification failed")
                    count += 1
        except (VaultError, VaultProbe.DoesNotExist):
            raise CommandError("Missing key or corrupt protected data. No changes committed.") from None
        self.stdout.write(f"Verified rows: {count}, rotated: {rotate}")
