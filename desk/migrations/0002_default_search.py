from django.db import migrations


def add_default_search(apps, schema_editor):
    apps.get_model("desk", "SavedSearch").objects.create(
        name="Matched to my Upwork profile", mode="most_recent"
    )


class Migration(migrations.Migration):
    dependencies = [("desk", "0001_initial")]
    operations = [migrations.RunPython(add_default_search, migrations.RunPython.noop)]
