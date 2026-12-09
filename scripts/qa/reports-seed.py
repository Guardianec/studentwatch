import os
import re
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction

from postup.models import User
from postup.reports_demo import seed_reports

database = Path(connection.settings_dict["NAME"]).resolve()
qa_directory = (settings.BASE_DIR.parent / ".qa" / "0.6.0").resolve()
if (settings.PRODUCTION or connection.vendor != "sqlite" or database.parent != qa_directory
        or not re.fullmatch(r"reports-[a-f0-9-]+\.sqlite3", database.name)):
    raise RuntimeError("Демо звітів потребує нової локальної бази в .qa/0.6.0.")

with transaction.atomic():
    if User.objects.exists():
        raise RuntimeError("Демонстраційна база вже містить акаунти.")
    seed_reports(os.environ.get("POSTUP_QA_PASSWORD") or "Postup-Demo-060!")
print("Створено локальні штучні дані 0.6.0.")
