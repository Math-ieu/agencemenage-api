# Generated for RC4.1 — TRANS-01 : Almaz (Casablanca) intégré aux zones éloignées (+50 DH)
from django.db import migrations


def _set_almaz_fee(apps, fee_value):
    SiteConfig = apps.get_model("site_settings", "SiteConfig")
    for cfg in SiteConfig.objects.all():
        ref = cfg.zones_referentiel
        if not isinstance(ref, dict):
            continue
        casa = ref.get("Casablanca")
        if not isinstance(casa, list):
            continue
        changed = False
        updated_casa = []
        for entry in casa:
            if isinstance(entry, dict) and (
                str(entry.get("id", "")).strip().lower() == "almaz"
                or str(entry.get("label", "")).strip().lower() == "almaz"
            ):
                if entry.get("fee") != fee_value:
                    entry = {**entry, "fee": fee_value}
                    changed = True
            updated_casa.append(entry)
        if changed:
            cfg.zones_referentiel = {**ref, "Casablanca": updated_casa}
            cfg.save(update_fields=["zones_referentiel"])


def set_almaz_50(apps, schema_editor):
    _set_almaz_fee(apps, 50)


def revert_almaz_0(apps, schema_editor):
    _set_almaz_fee(apps, 0)


class Migration(migrations.Migration):

    dependencies = [
        ("site_settings", "0007_marrakech_services_rc4_final"),
    ]

    operations = [
        migrations.RunPython(set_almaz_50, revert_almaz_0),
    ]
