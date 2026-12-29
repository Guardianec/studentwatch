from django.db import migrations, models
from ._snapshot_v1 import authorize_transition


class Migration(migrations.Migration):
    dependencies = [("postup", "0008_activity_labels")]
    operations = [
        migrations.RunPython(authorize_transition, migrations.RunPython.noop),
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.RenameField("attachmentcontent", "data", "payload"),
            migrations.AlterField("attachmentcontent", "payload", models.BinaryField(db_column="data")),
        ]),
    ]
