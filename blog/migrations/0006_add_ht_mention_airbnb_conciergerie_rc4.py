# Generated for V6 RC4 — C23 : mention HT explicite sur les grilles conciergerie du guide Airbnb
import re
from django.db import migrations


def ensure_conciergerie_ht_in_content(content: str) -> str:
    """
    Ajoute la mention explicite « HT » aux tarifs professionnels / conciergeries dans les
    articles Airbnb sans jamais modifier les montants validés ni les tarifs particuliers.
    Idempotent : ne duplique pas « HT ».
    """
    if not content or "conciergerie" not in content.lower():
        return content

    lines = content.splitlines()
    updated_lines = []
    in_conciergerie_section = False

    dh_without_tax_re = re.compile(r"(\b\d[\d\s\u00a0]*\s*DH)\b(?!\s*(?:HT|TTC)\b)", re.IGNORECASE)

    for line in lines:
        low = line.lower()
        stripped = line.strip()
        # Détection d'entrée/sortie de section conciergerie (Markdown ou HTML)
        is_heading = (
            stripped.startswith("#")
            or bool(re.match(r"^<h[1-6]\b", low))
            or (stripped.startswith("**") and stripped.endswith("**"))
        )
        if is_heading:
            if "conciergerie" in low or "professionnel" in low or "b2b" in low:
                in_conciergerie_section = True
            elif any(k in low for k in ("particulier", "hôte", "hote", "faq", "question", "conclusion")):
                in_conciergerie_section = False

        if in_conciergerie_section or "conciergerie" in low:
            # Ne remplace que les occurrences DH sans HT/TTC dans une ligne/section conciergerie
            new_line = dh_without_tax_re.sub(r"\1 HT", line)
            updated_lines.append(new_line)
        else:
            updated_lines.append(line)

    result = "\n".join(updated_lines)
    if "tarifs professionnels" not in result.lower() and "dh ht" not in result.lower():
        result = (
            result.rstrip()
            + "\n\n*Note : les tarifs professionnels et conciergeries sont exprimés en DH HT.*"
        )
    return result


def add_ht_to_airbnb_conciergerie_articles(apps, schema_editor):
    Post = apps.get_model("blog", "Post")
    candidates = Post.objects.filter(slug__icontains="airbnb") | Post.objects.filter(
        title__icontains="airbnb"
    )
    for post in candidates.distinct():
        original = post.content or ""
        updated = ensure_conciergerie_ht_in_content(original)
        if updated != original:
            post.content = updated
            post.save(update_fields=["content"])


class Migration(migrations.Migration):

    dependencies = [
        ("blog", "0005_author_display_seo_and_slug_rc4"),
    ]

    operations = [
        migrations.RunPython(add_ht_to_airbnb_conciergerie_articles, migrations.RunPython.noop),
    ]
