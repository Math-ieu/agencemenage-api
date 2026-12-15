# Generated for V6 RC4 — C16 (Marrakech active) & R-02 / A09 (editable key_figures)
from django.db import migrations, models
import site_settings.models


def activate_marrakech_and_seed_key_figures(apps, schema_editor):
    SiteConfig = apps.get_model("site_settings", "SiteConfig")
    for cfg in SiteConfig.objects.all():
        updated = []
        if cfg.marrakech_status == "coming_soon":
            cfg.marrakech_status = "active"
            updated.append("marrakech_status")
        if not cfg.key_figures:
            cfg.key_figures = site_settings.models.default_key_figures()
            updated.append("key_figures")
        if not cfg.key_figures_period:
            cfg.key_figures_period = "Novembre 2026"
            updated.append("key_figures_period")
        if updated:
            cfg.save(update_fields=updated)


class Migration(migrations.Migration):

    dependencies = [
        ("site_settings", "0005_fix_phone_fixe_intl_rc4"),
    ]

    operations = [
        migrations.AlterField(
            model_name="siteconfig",
            name="marrakech_status",
            field=models.CharField(
                choices=[
                    ("coming_soon", "Ouverture en préparation"),
                    ("active", "Service ouvert"),
                    ("hidden", "Masqué"),
                ],
                default="active",
                max_length=20,
                verbose_name="Statut déploiement Marrakech",
            ),
        ),
        migrations.AddField(
            model_name="siteconfig",
            name="key_figures_period",
            field=models.CharField(
                blank=True,
                default="Novembre 2026",
                max_length=80,
                verbose_name="Période de référence des chiffres clés (ex. Novembre 2026)",
            ),
        ),
        migrations.AddField(
            model_name="siteconfig",
            name="key_figures",
            field=models.JSONField(
                blank=True,
                default=site_settings.models.default_key_figures,
                verbose_name="Chiffres clés affichés sur le site",
            ),
        ),
        migrations.RunPython(activate_marrakech_and_seed_key_figures, migrations.RunPython.noop),
    ]
