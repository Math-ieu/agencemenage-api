# Generated for V6 RC4 — R-11 / A11 Option B (secteur_activite & mode_contact_prefere CRM fields)
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("demandes", "0039_businessevent_outboxdelivery"),
    ]

    operations = [
        migrations.AddField(
            model_name="demande",
            name="secteur_activite",
            field=models.CharField(
                blank=True,
                db_index=True,
                default="",
                max_length=120,
                verbose_name="Secteur d'activité",
            ),
        ),
        migrations.AddField(
            model_name="demande",
            name="mode_contact_prefere",
            field=models.CharField(
                blank=True,
                db_index=True,
                default="",
                max_length=40,
                verbose_name="Mode de contact préféré",
            ),
        ),
        migrations.AddField(
            model_name="contactlead",
            name="secteur_activite",
            field=models.CharField(
                blank=True,
                db_index=True,
                default="",
                max_length=120,
                verbose_name="Secteur d'activité",
            ),
        ),
        migrations.AddField(
            model_name="contactlead",
            name="mode_contact_prefere",
            field=models.CharField(
                blank=True,
                db_index=True,
                default="",
                max_length=40,
                verbose_name="Mode de contact préféré",
            ),
        ),
    ]
