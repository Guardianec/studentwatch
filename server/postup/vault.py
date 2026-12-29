"""Authenticated field encryption. Keys never live in PostgreSQL."""
import base64
import json
import os
import re
from functools import lru_cache

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models


class VaultError(RuntimeError):
    pass


@lru_cache(maxsize=4)
def keyring(spec):
    keys = {}
    try:
        for entry in spec.split(","):
            name, encoded = entry.split(":", 1)
            raw = base64.b64decode(encoded, validate=True)
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,24}", name) or name in keys or len(raw) != 32:
                raise ValueError
            keys[name] = AESGCM(raw)
    except (ValueError, TypeError):
        raise ImproperlyConfigured("Invalid POSTUP_FIELD_KEYS") from None
    return keys


def seal(context, raw):
    keys = keyring(settings.FIELD_KEYS)
    name = next(iter(keys))
    header = b"ps1:" + name.encode() + b":"
    nonce = os.urandom(12)
    return header + nonce + keys[name].encrypt(nonce, raw, header + context.encode())


def unseal(context, blob):
    try:
        version, name, data = bytes(blob).split(b":", 2)
        if version != b"ps1" or len(data) < 28:
            raise ValueError
        cipher = keyring(settings.FIELD_KEYS)[name.decode("ascii")]
        return cipher.decrypt(data[:12], data[12:], b"ps1:" + name + b":" + context.encode())
    except (ValueError, KeyError, InvalidTag):
        raise VaultError("Cannot authenticate protected data") from None


class PrivateText(models.TextField):
    def get_prep_value(self, value):
        if value is None:
            return None
        return base64.b64encode(seal(str(self), str(value).encode())).decode()

    def from_db_value(self, value, expression, connection):
        if value is None:
            return None
        try:
            return unseal(str(self), base64.b64decode(value, validate=True)).decode()
        except ValueError:
            raise VaultError("Invalid protected text") from None


class PrivateJSON(models.JSONField):
    def get_db_prep_value(self, value, connection, prepared=False):
        if value is None:
            return None
        blob = seal(str(self), json.dumps(value, ensure_ascii=False, allow_nan=False).encode())
        return connection.ops.adapt_json_value(base64.b64encode(blob).decode(), None)

    def from_db_value(self, value, expression, connection):
        if value is None:
            return None
        try:
            return json.loads(unseal(str(self), base64.b64decode(json.loads(value), validate=True)))
        except (ValueError, TypeError):
            raise VaultError("Invalid protected JSON") from None


def document_context(pk):
    return "postup.AttachmentContent.data:" + str(pk)
