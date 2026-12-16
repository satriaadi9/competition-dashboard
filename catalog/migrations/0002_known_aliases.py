from django.db import migrations

# Found by comparing the same students (NIM) between the May 2026 and November 2026 files.
KNOWN = [
    ("program", "IBM", "IBM-RC"),
    ("program", "BMI", "IBM-IC"),
    ("faculty", "Fakultas Pariwisata", "Fakultas Kuliner, Teknologi Pangan, dan Pariwisata"),
]


def add(apps, schema_editor):
    Alias = apps.get_model("catalog", "Alias")
    for kind, source, target in KNOWN:
        Alias.objects.get_or_create(kind=kind, source=source, defaults={"target": target})


class Migration(migrations.Migration):
    dependencies = [("catalog", "0001_initial")]
    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
