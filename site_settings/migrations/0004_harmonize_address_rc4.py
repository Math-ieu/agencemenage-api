# Generated for V6 RC4 — C21 (A01 official Casablanca address harmonization)
from django.db import migrations, models

OFFICIAL_CASA_ADDRESS = "36, boulevard d’Anfa, Résidence Anafee A, n°78, 7e étage, Casablanca"


def harmonize_siteconfig_address(apps, schema_editor):
    SiteConfig = apps.get_model("site_settings", "SiteConfig")
    for cfg in SiteConfig.objects.all():
        current = (cfg.bureau_casa_address or "").strip().lower()
        if (
            not current
            or "anafe" in current
            or "anafee" in current
            or "etage 7" in current
            or "num 78" in current
        ):
            cfg.bureau_casa_address = OFFICIAL_CASA_ADDRESS
            cfg.save(update_fields=["bureau_casa_address"])


class Migration(migrations.Migration):

    dependencies = [
        ("site_settings", "0003_siteconfig_zones_referentiel"),
    ]

    operations = [
        migrations.AlterField(
            model_name="siteconfig",
            name="bureau_casa_address",
            field=models.TextField(
                blank=True,
                default=OFFICIAL_CASA_ADDRESS,
                verbose_name="Adresse Bureau Casablanca",
            ),
        ),
        migrations.RunPython(harmonize_siteconfig_address, migrations.RunPython.noop),
    ]
