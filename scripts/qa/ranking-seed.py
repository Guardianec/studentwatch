import os
import re
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction

from postup.models import User
from postup.ranking_demo import seed_ranking

database = Path(connection.settings_dict["NAME"]).resolve()
qa_directory = (settings.BASE_DIR.parent / ".qa" / "0.5.0").resolve()
if (settings.PRODUCTION or connection.vendor != "sqlite" or database.parent != qa_directory
        or not re.fullmatch(r"acceptance-[a-f0-9-]+\.sqlite3", database.name)):
    raise RuntimeError("Демо потребує нової локальної бази в .qa/0.5.0.")
with transaction.atomic():
    if User.objects.exists():
        raise RuntimeError("Демонстраційна база вже містить акаунти.")
    seed_ranking(os.environ.get("POSTUP_QA_PASSWORD") or "Postup-Demo-050!")
print("Створено локальні штучні дані 0.5.0.")
