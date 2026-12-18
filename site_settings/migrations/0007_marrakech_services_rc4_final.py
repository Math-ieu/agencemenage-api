# Generated for V6 RC4 Final — CRM-W02 / A13 : alignement des services Marrakech ouverts & retrait garde_malade
from django.db import migrations


OPEN_MARRAKECH_DEFAULTS = {
    "menage_standard": True,
    "grand_menage": True,
    "menage_airbnb": True,
    "fin_chantier": False,
    "post_sinistre": False,
    "entreprises": True,
    "airbnb_linge": False,
}


def align_marrakech_services(apps, schema_editor):
    SiteConfig = apps.get_model("site_settings", "SiteConfig")
    for cfg in SiteConfig.objects.all():
        raw = cfg.marrakech_services if isinstance(cfg.marrakech_services, dict) else {}
        cleaned = {k: bool(v) for k, v in raw.items() if k != "garde_malade"}

        # Si Marrakech est active et que toutes les cases étaient décochées par défaut, activer les services réellement ouverts
        if cfg.marrakech_status == "active" and not any(cleaned.values()):
            updated_services = dict(OPEN_MARRAKECH_DEFAULTS)
        else:
            updated_services = {k: cleaned.get(k, default_val) for k, default_val in OPEN_MARRAKECH_DEFAULTS.items()}
            updated_services["airbnb_linge"] = False

        if updated_services != raw:
            cfg.marrakech_services = updated_services
            cfg.save(update_fields=["marrakech_services"])


class Migration(migrations.Migration):

    dependencies = [
        ("site_settings", "0006_key_figures_and_marrakech_active_rc4"),
    ]

    operations = [
        migrations.RunPython(align_marrakech_services, migrations.RunPython.noop),
    ]
