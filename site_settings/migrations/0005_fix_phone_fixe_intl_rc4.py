# Generated for V6 RC4 — C08 (fixe phone_fixe_intl +212522200177 -> +212522200239)
from django.db import migrations, models

OFFICIAL_FIXE_INTL = "+212522200239"


def fix_siteconfig_fixe_intl(apps, schema_editor):
    SiteConfig = apps.get_model("site_settings", "SiteConfig")
    for cfg in SiteConfig.objects.all():
        current = (cfg.phone_fixe_intl or "").replace(" ", "").strip()
        if not current or "522200177" in current:
            cfg.phone_fixe_intl = OFFICIAL_FIXE_INTL
            cfg.save(update_fields=["phone_fixe_intl"])


class Migration(migrations.Migration):

    dependencies = [
        ("site_settings", "0004_harmonize_address_rc4"),
    ]

    operations = [
        migrations.AlterField(
            model_name="siteconfig",
            name="phone_fixe_intl",
            field=models.CharField(
                blank=True,
                default=OFFICIAL_FIXE_INTL,
                max_length=50,
                verbose_name="Téléphone fixe (format appel tel:+212...)",
            ),
        ),
        migrations.RunPython(fix_siteconfig_fixe_intl, migrations.RunPython.noop),
    ]
