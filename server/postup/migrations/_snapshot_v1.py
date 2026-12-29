"""Frozen witness for the 0008 -> 0010 transition. No raw records leave PostgreSQL."""
import hashlib
import os

from django.conf import settings


def fingerprint(conn, *, lock=False):
    if conn.vendor != "postgresql" or not conn.in_atomic_block:
        raise RuntimeError("The backup comparison requires a PostgreSQL transaction")
    with conn.cursor() as cursor:
        cursor.execute("SET LOCAL TIME ZONE 'UTC'")
        cursor.execute("SET LOCAL DateStyle TO 'ISO, YMD'")
        cursor.execute("SET LOCAL bytea_output TO 'hex'")
        cursor.execute("SET LOCAL lock_timeout TO '10s'")
        cursor.execute("""
            SELECT tablename FROM pg_tables
            WHERE schemaname = 'public'
              AND (left(tablename, 7) = 'postup_' OR left(tablename, 5) = 'auth_'
                   OR tablename IN ('django_admin_log', 'django_content_type'))
              AND tablename <> 'postup_ratebucket'
            ORDER BY tablename COLLATE "C"
        """)
        tables = [name for name, in cursor.fetchall()]
        if not {"postup_user", "postup_attachmentcontent", "postup_opportunity"}.issubset(tables):
            raise RuntimeError("Missing source tables")
        if "postup_vaultprobe" in tables:
            raise RuntimeError("Expected a pre-encryption snapshot")
        if any(not name.isascii() or not name.replace("_", "").isalnum() for name in tables):
            raise RuntimeError("Unexpected table name")
        names = [f'public."{name}"' for name in tables]
        if lock:
            cursor.execute("LOCK TABLE " + ", ".join(names) + " IN SHARE ROW EXCLUSIVE MODE")
        digest = hashlib.sha256(b"postup-snapshot-v1")
        for name in names:
            digest.update(name.encode() + b"\0")
            cursor.execute(f"""
                SELECT count(*), sha256(string_agg(h, ''::bytea ORDER BY h))
                FROM (SELECT sha256(convert_to(row_to_json(t)::text, 'UTF8')) AS h FROM {name} t) hashes
            """)
            count, total = cursor.fetchone()
            digest.update(count.to_bytes(8, "big"))
            digest.update(bytes(total or b""))
        return digest.hexdigest()

def authorize_transition(apps, editor):
    conn = editor.connection
    cfg = conn.settings_dict
    if not settings.PRODUCTION:
        if conn.vendor == "postgresql" and cfg["HOST"] not in ("127.0.0.1", "::1", "localhost", ""):
            raise RuntimeError("Use production safeguards for a remote database")
        return
    if "-pooler." in cfg["HOST"]:
        raise RuntimeError("Use the direct migration endpoint")
    expected = "verified-restore:" + cfg["HOST"] + ":" + cfg["NAME"]
    if os.getenv("POSTUP_MIGRATION_APPROVAL") != expected:
        raise RuntimeError("Restore rehearsal and maintenance window required")
    if os.getenv("POSTUP_RESTORE_WITNESS") != fingerprint(conn, lock=True):
        raise RuntimeError("Restored snapshot is missing or stale. Freeze writes and repeat backup and restore.")
