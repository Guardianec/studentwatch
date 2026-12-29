import os

from django.core.wsgi import get_wsgi_application
from django.conf import settings
from django.core.management import call_command
from django.db import connections

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "postup.settings")
application = get_wsgi_application()

if settings.PRODUCTION:
    # Guard direct WSGI launches too, even if the container CMD was overridden.
    if any(os.getenv(key) for key in (
        "POSTUP_MIGRATION_APPROVAL", "POSTUP_ROTATION_APPROVAL", "POSTUP_RESTORE_WITNESS",
        "POSTUP_BACKUP_URL", "POSTUP_RESTORE_URL",
    )):
        raise RuntimeError("Web service cannot use maintenance credentials or approvals")
    try:
        call_command("security_gate", runtime=True)
    finally:
        connections.close_all()
