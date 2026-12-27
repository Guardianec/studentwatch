from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("postup", "0007_opportunity_grades")]
    operations = [
        migrations.AlterModelOptions(
            name="opportunity",
            options={"verbose_name": "активність", "verbose_name_plural": "активності"},
        ),
    ]
