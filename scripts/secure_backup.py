"""Stream an independent Postgres archive to an age recipient. No plaintext dump files."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from pyrage import encrypt_io, decrypt_io, x25519


def environment(parameters):
    # Ignore inherited service names, passwords, SSL overrides and client options.
    env = {k: v for k, v in os.environ.items() if k.upper() in
           ("PATH", "SYSTEMROOT", "TEMP", "TMP", "LANG", "LC_ALL", "HOME")}
    for key in ("host", "port", "user", "password", "dbname", "sslmode", "sslrootcert", "channel_binding"):
        if key in parameters:
            env["PG" + ("DATABASE" if key == "dbname" else key.upper())] = parameters[key]
    env["PGCONNECT_TIMEOUT"] = "10"
    return env


def local(params):
    return params.get("host") in ("127.0.0.1", "::1") and not set(params) - {
        "host", "port", "user", "password", "dbname", "sslmode"}


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


SESSIONS = {"django_session", "postup_loginsession"}


def validate_reader(db):
    unsafe, = db.execute("""
        SELECT session_user <> current_user OR rolsuper OR rolcreatedb OR rolcreaterole
          OR rolreplication OR rolbypassrls OR current_setting('default_transaction_read_only') <> 'on'
          OR has_database_privilege(current_database(), 'CREATE') OR has_schema_privilege('public','CREATE')
          OR EXISTS (SELECT FROM pg_auth_members WHERE member=r.oid)
          OR EXISTS (SELECT FROM pg_class c WHERE c.relnamespace='public'::regnamespace AND (
              c.relowner=r.oid OR (relkind='S' AND has_sequence_privilege(c.oid,'USAGE,UPDATE'))
              OR (relkind IN ('r','p','v','f','m') AND (
                  has_any_column_privilege(c.oid,'INSERT,UPDATE,REFERENCES')
                  OR has_table_privilege(c.oid,'DELETE,TRUNCATE,TRIGGER')))))
        FROM pg_roles r WHERE rolname=current_user
    """).fetchone()
    if unsafe:
        raise ValueError("Dedicated read-only backup login required")
    if db.execute("SELECT to_regclass('public.postup_loginsession') IS NOT NULL").fetchone()[0]:
        for table in SESSIONS:
            relation = "public." + table
            if not db.execute("SELECT row_security_active(%s::regclass)", (relation,)).fetchone()[0]:
                raise ValueError("Missing session isolation")
            if db.execute(sql.SQL("SELECT 1 FROM public.{} LIMIT 1").format(sql.Identifier(table))).fetchone():
                raise ValueError("Backup role can see sessions")


def database_digest(db, *, restored=False, before_dump=None):
    # Hash inside PostgreSQL. Never write names, record contents or per-table totals to the receipt.
    db.execute("SET LOCAL TIME ZONE 'UTC'")
    db.execute("SET LOCAL DateStyle TO 'ISO, YMD'")
    db.execute("SET LOCAL bytea_output TO 'hex'")
    tables = [row[0] for row in db.execute(
        """SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename COLLATE "C" """)]
    if not {"django_migrations", "postup_user", "django_session", "postup_attachmentcontent",
            "postup_achievement", "postup_membership"}.issubset(tables):
        raise ValueError("Incomplete Postup schema")
    migration = db.execute("SELECT max(name) FROM public.django_migrations WHERE app='postup'").fetchone()[0]
    if migration not in ("0008_activity_labels", "0010_vault"):
        raise ValueError("Unrecognized schema version")
    if migration == "0010_vault" and not {"postup_loginsession", "postup_vaultprobe",
                                          "postup_secondfactor", "postup_accessevent"}.issubset(tables):
        raise ValueError("Missing security tables")
    digest = hashlib.sha256(b"postup-archive-v1")
    text_bytes = 0
    for table in tables:
        digest.update(table.encode() + b"\0")
        if table in SESSIONS:
            if restored and db.execute(sql.SQL("SELECT 1 FROM public.{} LIMIT 1").format(
                    sql.Identifier(table))).fetchone():
                raise ValueError("Sessions unexpectedly restored")
            continue
        count, combined, size = db.execute(sql.SQL("""
            SELECT count(*), sha256(string_agg(sha256(encoded), ''::bytea ORDER BY sha256(encoded))),
                   coalesce(sum(octet_length(encoded)),0)
            FROM (SELECT convert_to(row_to_json(t)::text, 'UTF8') AS encoded FROM public.{} t OFFSET 0) s
        """).format(sql.Identifier(table))).fetchone()
        text_bytes += size
        digest.update(count.to_bytes(8, "big"))
        digest.update(bytes(combined or b""))
    if before_dump is not None:
        before_dump(text_bytes)
    return digest.hexdigest()


def receipt_path(archive):
    return archive.with_suffix(".receipt")


def check(archive, trusted_receipt, *, max_hours=None):
    path = receipt_path(archive)
    if archive.is_symlink() or path.is_symlink() or path.stat().st_size > 1024:
        raise ValueError("Invalid archive pair")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != trusted_receipt:
        raise ValueError("Untrusted receipt")
    info = json.loads(raw)
    if info["version"] != 1 or info["file"] != archive.name or info["sha256"] != checksum(archive):
        raise ValueError("Archive mismatch")
    if max_hours is not None:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(info["started"])
        if not 1 <= max_hours <= 168 or not timedelta() <= age <= timedelta(hours=max_hours):
            raise ValueError("Archive outside permitted window")
    return info


def backup(url, recipient, directory, *, before_dump=None):
    params = conninfo_to_dict(url)
    if any(os.getenv(k) for k in ("PGHOSTADDR", "PGSERVICE", "PGOPTIONS", "PGSERVICEFILE")):
        raise ValueError("No implicit connection overrides")
    if not local(params):
        if (params.get("sslmode") != "verify-full" or not params.get("host", "").endswith(".neon.tech")
                or "-pooler" in params["host"] or "," in params["host"] or params.get("user") != "postup_backup"
                or set(params) - {"host","port","dbname","user","password","sslmode","sslrootcert","channel_binding"}):
            raise ValueError("A direct verified Neon connection is required")
        params.setdefault("sslrootcert", "system")
    if not all(params.get(k) for k in ("user", "host", "dbname")) or not directory.is_dir():
        raise ValueError("Missing destination or database")
    public = x25519.Recipient.from_str(recipient)
    started = datetime.now(timezone.utc)
    basename = started.strftime("postup-%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex
    archive = directory / (basename + ".dump.age")
    partial = archive.with_suffix(".partial")
    with psycopg.connect(**params, connect_timeout=10) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        db.execute("SET LOCAL lock_timeout = '20s'")
        db.execute("SET LOCAL search_path = pg_catalog")
        validate_reader(db)
        snapshot = db.execute("SELECT pg_export_snapshot()").fetchone()[0]
        data_hash = database_digest(db, before_dump=before_dump)
        archive_hash = dump(params, public, partial, snapshot)
    info = {"version": 1, "started": started.isoformat(), "file": archive.name,
            "sha256": archive_hash, "data": data_hash}
    receipt = receipt_path(archive)
    encoded = json.dumps(info, sort_keys=True).encode()
    trusted = hashlib.sha256(encoded).hexdigest()
    with receipt.open("xb") as stream:
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())
    partial.rename(archive)
    check(archive, trusted)
    return archive, trusted


class DigestWriter:
    """Compute provenance before sending ciphertext to independent storage."""
    def __init__(self, target):
        self.target = target
        self.digest = hashlib.sha256()

    def write(self, data):
        count = self.target.write(data)
        self.digest.update(data[:count])
        return count

    def flush(self):
        self.target.flush()


def dump(params, public, partial, snapshot):
    with partial.open("xb") as target:
        with subprocess.Popen(["pg_dump", "--no-password", "--format=custom", "--no-owner", "--no-privileges",
                               "--snapshot=" + snapshot,
                               "--schema=public", "--lock-wait-timeout=20s",
                               "--exclude-table-data=public.django_session",
                               "--exclude-table-data=public.postup_loginsession"],
                              env=environment(params), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            try:
                writer = DigestWriter(target)
                encrypt_io(proc.stdout, writer, [public])
            finally:
                proc.stdout.close()
            if proc.wait():
                raise RuntimeError("Dump failed")
            target.flush()
            os.fsync(target.fileno())
            return writer.digest.hexdigest()


class Discard:
    def write(self, data):
        return len(data)

    def flush(self):
        pass


def restore(url, name, archive, identity, trusted_digest, *, legacy=False):
    params = conninfo_to_dict(url)
    if any(os.getenv(k) for k in ("PGHOSTADDR", "PGSERVICE", "PGOPTIONS", "PGSERVICEFILE")):
        raise ValueError("No implicit connection overrides during restore")
    if not local(params) or params.get("dbname") != "postgres" or not re.fullmatch("restore_[a-z0-9_]{6,46}", name):
        raise ValueError("Restore only to a new local restore_* database")
    if legacy:
        if trusted_digest != checksum(archive):
            raise ValueError("Untrusted digest")
    else:
        info = check(archive, trusted_digest)
    key = x25519.Identity.from_str(identity)
    # Keep the exact verified ciphertext private throughout both decryption passes.
    # The mounted backup store can change independently of the restore host.
    with tempfile.TemporaryFile() as source:
        with archive.open("rb") as stored:
            shutil.copyfileobj(stored, source)
        source.seek(0)
        expected = trusted_digest if legacy else info["sha256"]
        if hashlib.file_digest(source, "sha256").hexdigest() != expected:
            raise ValueError("Archive changed during restore")
        source.seek(0)
        decrypt_io(source, Discard(), [key])
        source.seek(0)
        with psycopg.connect(**params, autocommit=True) as db:
            if not db.execute("SELECT inet_server_addr()::text IN ('127.0.0.1/32','::1/128')").fetchone()[0]:
                raise ValueError("Loopback only")
            db.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
        params["dbname"] = name
        with subprocess.Popen(["pg_restore", "--no-password", "--dbname", name, "--no-owner", "--no-privileges",
                               "--schema=public", "--single-transaction", "--exit-on-error"],
                              env=environment(params), stdin=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            try:
                decrypt_io(source, proc.stdin, [key])
            finally:
                proc.stdin.close()
            if proc.wait():
                raise RuntimeError("Restore failed")
    if not legacy:
        with psycopg.connect(**params) as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            db.execute("SET LOCAL search_path = pg_catalog")
            if database_digest(db, restored=True) != info["data"]:
                raise ValueError("Restored data differ from snapshot")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    create = sub.add_parser("backup")
    create.add_argument("directory", type=Path)
    recover = sub.add_parser("restore")
    recover.add_argument("archive", type=Path)
    recover.add_argument("name")
    recover.add_argument("sha256")
    recover.add_argument("--legacy", action="store_true", help="Old archive without receipt, archive SHA only")
    audit = sub.add_parser("check")
    audit.add_argument("archive", type=Path)
    audit.add_argument("sha256", help="Trusted receipt SHA-256")
    audit.add_argument("--max-hours", type=int, default=26)
    args = parser.parse_args()
    if args.action == "backup":
        if "CREDENTIALS_DIRECTORY" in os.environ:
            creds = Path(os.environ["CREDENTIALS_DIRECTORY"])
            url = (creds / "source").read_text().strip()
            recipient = (creds / "recipient").read_text().strip()
        else:
            url, recipient = os.environ["POSTUP_BACKUP_URL"], os.environ["POSTUP_RECIPIENT"]
        archive, digest = backup(url, recipient, args.directory)
        print("Receipt SHA256:", digest, archive.name)
    elif args.action == "check":
        check(args.archive, args.sha256, max_hours=args.max_hours)
        print("Receipt, archive integrity and freshness OK. Restore drill still required.")
    else:
        from getpass import getpass
        if not sys.stdin.isatty():
            raise ValueError("Interactive restore required")
        restore(os.environ["POSTUP_RESTORE_URL"], args.name, args.archive,
                getpass("Offline age identity: "), args.sha256, legacy=args.legacy)
        if args.legacy:
            print("Legacy archive: no comparison to source snapshot.")
        print("Restored. Verify field keys, data and permissions before use.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.exit(f"Backup operation stopped ({type(exc).__name__}). Check tools, destination, role and keys.")
