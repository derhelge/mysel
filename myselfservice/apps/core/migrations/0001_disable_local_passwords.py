from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import migrations


def disable_local_passwords(apps, schema_editor):
    """
    Lokale Passwörter (Reset-Funktion, früherer Superuser) sind mit OIDC-only hinfällig.
    Der geänderte Hash beendet außerdem alle bestehenden Sessions.
    """
    User = apps.get_model(settings.AUTH_USER_MODEL)
    User.objects.using(schema_editor.connection.alias).update(password=make_password(None))


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(disable_local_passwords, migrations.RunPython.noop),
    ]
