# Generated for V6 RC4 Lot 2 — C23 Final :
# 1. Supprimer toute mention HT/TTC sur les tarifs Hôtes particuliers (y compris sur les lignes mixtes hôte + conciergerie)
# 2. Conserver explicitement DH HT sur les tarifs Conciergeries / professionnels
# 3. Retirer la mention interne "(grille A13)" du titre public
# 4. Clarifier le sous-titre Casablanca/Rabat pour éviter toute contradiction avec la grille Marrakech
import re
from django.db import migrations


HOST_PRICE_TAX_RE = re.compile(
    r"(\b\d[\d\s\u00a0]*\s*DH)\s+(?:HT|TTC)\b(\s*(?:pour\s+un\s+h[ôo]te|h[ôo]te|particulier))",
    re.IGNORECASE,
)
CONCIERGE_PRICE_NO_HT_RE = re.compile(
    r"(\b\d[\d\s\u00a0]*\s*DH)\b(?!\s*(?:HT|TTC)\b)(\s*(?:en\s+tarif\s+conciergerie|conciergerie))",
    re.IGNORECASE,
)
INTERNAL_GRILLE_LABEL_RE = re.compile(r"\s*\(\s*grille\s+a13\s*\)", re.IGNORECASE)


def fix_airbnb_guide_c23_final(content: str) -> str:
    if not content:
        return content

    updated = content

    # 1. Retirer HT/TTC sur les montants Hôtes sur lignes mixtes ("180 DH HT pour un hôte · 130 DH HT en tarif conciergerie")
    updated = HOST_PRICE_TAX_RE.sub(r"\1\2", updated)

    # 2. Garantir DH HT sur les montants Conciergeries
    updated = CONCIERGE_PRICE_NO_HT_RE.sub(r"\1 HT\2", updated)

    # 3. Supprimer la référence interne "(grille A13)" des titres et textes publics
    updated = INTERNAL_GRILLE_LABEL_RE.sub("", updated)

    # 4. Clarifier le titre de la grille de base (Casablanca et Rabat) pour lever toute ambiguïté avec Marrakech
    updated = updated.replace(
        "<h2>Les tarifs par rotation selon la taille du logement</h2>",
        "<h2>Les tarifs par rotation à Casablanca et Rabat selon la taille du logement</h2>",
    )
    updated = updated.replace(
        "<h3>Tarifs ménage Airbnb à Marrakech</h3>",
        "<h2>Tarifs ménage Airbnb à Marrakech</h2>",
    )

    return updated


def apply_c23_final(apps, schema_editor):
    Post = apps.get_model("blog", "Post")
    candidates = Post.objects.filter(slug__icontains="airbnb") | Post.objects.filter(
        title__icontains="airbnb"
    )
    for post in candidates.distinct():
        original = post.content or ""
        updated = fix_airbnb_guide_c23_final(original)
        if updated != original:
            post.content = updated
            post.save(update_fields=["content"])


class Migration(migrations.Migration):

    dependencies = [
        ("blog", "0007_fix_airbnb_guide_ht_and_marrakech_a13"),
    ]

    operations = [
        migrations.RunPython(apply_c23_final, migrations.RunPython.noop),
    ]
