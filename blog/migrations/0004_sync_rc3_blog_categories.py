from django.db import migrations


OFFICIAL_CATEGORIES = [
    ("menage-a-domicile", "Ménage à domicile"),
    ("grand-menage-et-entretien", "Grand ménage et entretien"),
    ("nettoyage-apres-travaux", "Nettoyage après travaux"),
    ("airbnb-et-conciergeries", "Airbnb et conciergeries"),
    ("nettoyage-professionnel", "Nettoyage professionnel"),
    ("gestion-du-personnel-de-nettoyage", "Gestion du personnel de nettoyage"),
]

LEGACY_SLUG_MAP = {
    "particuliers": "menage-a-domicile",
    "menage": "menage-a-domicile",
    "entreprises": "nettoyage-professionnel",
    "entreprises-bureaux": "nettoyage-professionnel",
    "bureaux": "nettoyage-professionnel",
    "airbnb": "airbnb-et-conciergeries",
    "airbnb-conciergeries": "airbnb-et-conciergeries",
    "fin-de-chantier": "nettoyage-apres-travaux",
    "chantier": "nettoyage-apres-travaux",
    "grand-menage": "grand-menage-et-entretien",
    "rh": "gestion-du-personnel-de-nettoyage",
}


def sync_categories(apps, schema_editor):
    Category = apps.get_model("blog", "Category")
    Post = apps.get_model("blog", "Post")

    official_by_slug = {}
    for slug, name in OFFICIAL_CATEGORIES:
        cat, _ = Category.objects.update_or_create(
            slug=slug,
            defaults={"name": name},
        )
        official_by_slug[slug] = cat

    default_cat = official_by_slug["menage-a-domicile"]
    official_slugs = set(official_by_slug.keys())

    for legacy in Category.objects.exclude(slug__in=official_slugs):
        target_slug = LEGACY_SLUG_MAP.get((legacy.slug or "").lower())
        if not target_slug:
            lname = (legacy.name or "").lower()
            if "airbnb" in lname or "concierg" in lname:
                target_slug = "airbnb-et-conciergeries"
            elif "chantier" in lname or "travaux" in lname:
                target_slug = "nettoyage-apres-travaux"
            elif "grand" in lname:
                target_slug = "grand-menage-et-entretien"
            elif "rh" in lname or "personnel" in lname:
                target_slug = "gestion-du-personnel-de-nettoyage"
            elif "entreprise" in lname or "bureau" in lname or "pro" in lname:
                target_slug = "nettoyage-professionnel"
            else:
                target_slug = "menage-a-domicile"
        target_cat = official_by_slug.get(target_slug, default_cat)
        Post.objects.filter(category=legacy).update(category=target_cat)
        legacy.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("blog", "0003_post_is_featured"),
    ]

    operations = [
        migrations.RunPython(sync_categories, migrations.RunPython.noop),
    ]
