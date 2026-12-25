# Migration blog.0010 : alignement exact sur les 12 articles de la maquette 15_Blog_V1.html.
# - Conserve intacts les 5 articles déjà rédigés et validés (#2, #3, #4, #6, #7).
# - Crée (si absents) les 7 articles manquants de la maquette (#1, #5, #8, #9, #10, #11, #12)
#   avec un contenu éditorial proposé cohérent avec la grille V6 RC4 (à relire/réécrire par la Direction).
# - Passe en brouillon (`status='draft'`, sans suppression destructive) les anciens articles hors maquette
#   (leurs anciennes URLs bénéficient déjà d'une redirection 301 dans LEGACY_BLOG_REDIRECT_MAP).

from django.db import migrations
from django.utils import timezone
from django.utils.text import slugify


MOCKUP_12_SLUGS = {
    "combien-coute-femme-de-menage-maroc",
    "menage-standard-ou-grand-menage",
    "prix-nettoyage-fin-de-chantier-maroc",
    "tarif-menage-airbnb-maroc",
    "combien-coute-nettoyage-bureaux-maroc",
    "gestion-rh-ou-gestion-360-entreprise",
    "menage-ponctuel-ou-abonnement-choisir",
    "que-comprend-nettoyage-apres-travaux",
    "organiser-menage-entre-deux-voyageurs-airbnb",
    "rediger-cahier-des-charges-nettoyage-professionnel",
    "organiser-nettoyage-cabinet-medical",
    "externaliser-nettoyage-plusieurs-sites-maroc",
}

EXISTING_5_CATEGORY_MAP = {
    "menage-standard-ou-grand-menage": "grand-menage-et-entretien",
    "prix-nettoyage-fin-de-chantier-maroc": "nettoyage-apres-travaux",
    "tarif-menage-airbnb-maroc": "airbnb-et-conciergeries",
    "gestion-rh-ou-gestion-360-entreprise": "gestion-du-personnel-de-nettoyage",
    "menage-ponctuel-ou-abonnement-choisir": "menage-a-domicile",
}

PROPOSED_7_ARTICLES = [
    {
        "slug": "combien-coute-femme-de-menage-maroc",
        "title": "Combien coûte une femme de ménage au Maroc ?",
        "category_slug": "menage-a-domicile",
        "excerpt": "Repères tarifaires transparents pour un ménage ponctuel, un abonnement régulier ou un grand ménage à Casablanca, Rabat et Marrakech.",
        "meta_title": "Combien coûte une femme de ménage au Maroc ? | Agence Ménage",
        "meta_description": "Découvrez les tarifs horaires, les remises abonnement et les critères qui influencent le prix d’une prestation de ménage à domicile au Maroc.",
        "tags": ["Tarifs", "Ménage à domicile", "Abonnement"],
        "related_services": [
            {
                "url": "/services/particulier/menage-standard",
                "name": "Ménage standard",
                "ctaLabel": "Estimer mon ménage",
            },
            {
                "url": "/services/particulier/menage-standard?mode=abonnement",
                "name": "Abonnement ménage",
                "ctaLabel": "Simuler un abonnement",
            },
        ],
        "content": (
            "<p>Le coût d’une prestation de ménage à domicile au Maroc dépend principalement de la formule retenue "
            "(ponctuelle ou abonnement), du niveau d’entretien demandé, de la durée d’intervention et de la zone géographique.</p>"
            "<h2>1. Tarif horaire du ménage standard ponctuel</h2>"
            "<p>Pour un entretien courant du logement (sols, pièces de vie, cuisine, sanitaires, dépoussiérage), "
            "le tarif de référence est de <strong>60 DH/heure par intervenante</strong>, avec un minimum de <strong>4 heures</strong> "
            "par intervention, soit à partir de <strong>240 DH</strong> hors options et éventuels frais de déplacement.</p>"
            "<h2>2. Économiser grâce à l’abonnement régulier</h2>"
            "<p>Lorsque le besoin est récurrent (1 à 7 passages par semaine), l’abonnement applique une remise dégressive "
            "sur la main-d’œuvre pouvant aller de <strong>−10 % à −20 %</strong> selon la fréquence choisie, tout en privilégiant "
            "votre intervenante habituelle. Si vous démarrez en cours de mois, seul le prorata des passages restants est comptabilisé "
            "sur le premier mois avant le tarif mensuel complet dès le mois suivant.</p>"
            "<h2>3. Grand ménage, options et frais de déplacement</h2>"
            "<ul>"
            "<li><strong>Grand ménage approfondi :</strong> tarifé à <strong>70 DH/heure par intervenante</strong> (minimum 2 intervenantes × 4 heures, soit dès 560 DH hors options et déplacement).</li>"
            "<li><strong>Options facultatives :</strong> kit 5 produits ménagers (+90 DH) et lot de torchons et serpillières (+40 DH), facturés une seule fois au démarrage en abonnement.</li>"
            "<li><strong>Frais de déplacement :</strong> inclus dans les zones urbaines centrales de Casablanca et Rabat ; +50 DH par intervenante pour certaines zones périphériques ainsi que sur les zones tarifées de Marrakech.</li>"
            "</ul>"
            "<h2>Comment estimer votre budget exact ?</h2>"
            "<p>Notre simulateur en ligne vous permet de choisir votre ville, votre quartier, la durée et la fréquence "
            "afin d’obtenir immédiatement un total transparent avant toute confirmation.</p>"
        ),
    },
    {
        "slug": "combien-coute-nettoyage-bureaux-maroc",
        "title": "Combien coûte le nettoyage de bureaux au Maroc ?",
        "category_slug": "nettoyage-professionnel",
        "excerpt": "Tarifs HT par heure, formules ponctuelles ou abonnements hebdomadaires et critères de dimensionnement pour vos locaux professionnels.",
        "meta_title": "Combien coûte le nettoyage de bureaux au Maroc ? | Agence Ménage",
        "meta_description": "Repères de prix HT pour le nettoyage de bureaux à Casablanca, Rabat et Marrakech : ponctuel, abonnement multi-passages et options produits.",
        "tags": ["Bureaux", "Entreprise", "Tarifs HT"],
        "related_services": [
            {
                "url": "/services/entreprise/menage-bureaux",
                "name": "Ménage de bureaux",
                "ctaLabel": "Estimer mon ménage de bureaux",
            },
            {
                "url": "/services/entreprise/gestion-rh",
                "name": "Gestion RH",
                "ctaLabel": "Découvrir la Gestion RH",
            },
        ],
        "content": (
            "<p>Pour une entreprise, le budget consacré à la propreté des bureaux dépend de la surface des locaux, "
            "du nombre de collaborateurs, de la fréquence hebdomadaire et du niveau d’équipement souhaité. "
            "Les prestations B2B sont exprimées en <strong>DH HT</strong> (TVA applicable de 20 %).</p>"
            "<h2>1. Tarif horaire HT du ménage de bureaux</h2>"
            "<p>Le tarif horaire de base est de <strong>60 DH HT par heure et par intervenante</strong> en prestation ponctuelle "
            "(minimum 4 heures, soit dès <strong>240 DH HT</strong> hors produits et éventuel déplacement). "
            "En abonnement régulier, le minimum descend à <strong>2 heures par passage</strong> avec une remise dégressive "
            "sur la main-d’œuvre selon le nombre de passages par semaine (−10 % dès 1 passage/semaine, jusqu’à −20 %).</p>"
            "<h2>2. Options produits et déplacements professionnels</h2>"
            "<ul>"
            "<li><strong>Produits et matériel courant :</strong> option à <strong>+90 DH HT par passage</strong> lorsque l’entreprise ne fournit pas les produits.</li>"
            "<li><strong>Frais de déplacement :</strong> 0 DH HT dans les zones centrales de Casablanca et Rabat ; +50 DH HT par intervenante et par passage en zone périphérique ou à Marrakech.</li>"
            "</ul>"
            "<h2>3. Quand passer à une offre Gestion RH ou Gestion 360° ?</h2>"
            "<p>Dès que votre besoin atteint un volume important (par exemple à partir de 40 heures-agents par semaine "
            "ou pour une présence quotidienne continue), une formule dédiée en <strong>Gestion RH</strong> ou en "
            "<strong>Gestion intégrale 360°</strong> devient généralement plus avantageuse et mieux structurée sur devis personnalisé.</p>"
        ),
    },
    {
        "slug": "que-comprend-nettoyage-apres-travaux",
        "title": "Que comprend réellement un nettoyage après travaux ?",
        "category_slug": "nettoyage-apres-travaux",
        "excerpt": "Dépoussiérage fin, résidus de peinture ou de ciment, vitrerie et sanitaires : le périmètre précis d’une remise en état après chantier.",
        "meta_title": "Que comprend réellement un nettoyage après travaux ? | Agence Ménage",
        "meta_description": "Liste détaillée des tâches incluses, des points à préparer avant intervention et des limites d’un nettoyage de fin de chantier au Maroc.",
        "tags": ["Fin de chantier", "Après travaux", "Remise en état"],
        "related_services": [
            {
                "url": "/services/particulier/menage-fin-chantier",
                "name": "Ménage fin de chantier",
                "ctaLabel": "Demander un devis particuliers",
            },
            {
                "url": "/services/entreprise/menage-fin-chantier",
                "name": "Ménage fin de chantier (Entreprise)",
                "ctaLabel": "Demander un devis entreprises",
            },
        ],
        "content": (
            "<p>Un nettoyage de fin de chantier est une intervention technique bien distincte d’un ménage courant. "
            "Il intervient une fois les travaux achevés pour rendre un logement ou un local professionnel prêt à être habité ou livré.</p>"
            "<h2>1. Les opérations incluses dans une remise en état après travaux</h2>"
            "<ul>"
            "<li><strong>Dépoussiérage complet :</strong> aspiration et essuyage minutieux des poussières fines de plâtre, ponçage et sciure sur les sols, plinthes, portes, rebords et placards vides.</li>"
            "<li><strong>Nettoyage des sols :</strong> élimination des traces légères de peinture, colle ou laitance de ciment adaptées au revêtement (carrelage, marbre, parquet).</li>"
            "<li><strong>Vitrerie et menuiseries accessibles :</strong> nettoyage des vitres, encadrements, rails et baies vitrées accessibles en sécurité.</li>"
            "<li><strong>Cuisine et sanitaires :</strong> nettoyage approfondi des faïences, robinetteries, éviers, sanitaires et surfaces neuves.</li>"
            "</ul>"
            "<h2>2. Ce qui reste hors périmètre standard</h2>"
            "<p>L’évacuation de gravats lourds, les déchets de chantier volumineux, les travaux en hauteur nécessitant "
            "un échafaudage ou une nacelle, ainsi que la reprise de malfaçons relèvent des corps de métier du bâtiment "
            "et doivent être réglés avant le passage de l’équipe de nettoyage.</p>"
            "<h2>3. Pourquoi cette prestation se fait uniquement sur devis ?</h2>"
            "<p>Chaque chantier présente un degré de salissure, une surface et des contraintes d’accès propres (eau, électricité, "
            "revêtements fragiles). Une qualification préalable — appuyée si possible par quelques photos — permet de mobiliser "
            "le bon effectif, le matériel adapté et un devis clair sans mauvaise surprise.</p>"
        ),
    },
    {
        "slug": "organiser-menage-entre-deux-voyageurs-airbnb",
        "title": "Comment organiser le ménage entre deux voyageurs Airbnb ?",
        "category_slug": "airbnb-et-conciergeries",
        "excerpt": "Créneaux check-out / check-in, check-list par pièce, gestion du linge et preuves photo : la méthode pour réussir chaque rotation.",
        "meta_title": "Organiser le ménage entre deux voyageurs Airbnb | Agence Ménage",
        "meta_description": "Conseils pratiques pour hôtes et conciergeries à Casablanca, Rabat et Marrakech : planification des rotations, contrôle photo et garantie 24 h.",
        "tags": ["Airbnb", "Conciergerie", "Rotations"],
        "related_services": [
            {
                "url": "/services/menage-airbnb",
                "name": "Ménage Airbnb",
                "ctaLabel": "Découvrir l’offre Airbnb",
            },
            {
                "url": "/services/particulier/grand-menage",
                "name": "Grand ménage",
                "ctaLabel": "Prévoir un Grand Ménage",
            },
        ],
        "content": (
            "<p>Dans la location courte durée, la propreté est l’un des premiers critères évalués par les voyageurs. "
            "Entre un départ en fin de matinée et une arrivée l’après-midi, la régularité de l’organisation fait toute la différence.</p>"
            "<h2>1. Caler un rétroplanning réaliste entre check-out et check-in</h2>"
            "<p>Prévoyez idéalement une fenêtre de <strong>3 à 4 heures</strong> entre le départ des voyageurs et le check-in suivant "
            "(par exemple 11 h – 15 h), et prévoyez systématiquement deux intervenantes pour les villas, riads ou grands appartements "
            "afin de tenir les délais sans compromis sur les finitions.</p>"
            "<h2>2. Standardiser une check-list de contrôle par pièce</h2>"
            "<ul>"
            "<li><strong>Chambres :</strong> aération, changement complet de la literie, vérification sous le lit et dans les tiroirs (objets oubliés).</li>"
            "<li><strong>Salle de bain :</strong> désinfection complète, miroirs sans traces, évacuations propres et serviettes disposées.</li>"
            "<li><strong>Cuisine et salon :</strong> vaisselle contrôlée, réfrigérateur vidé et essuyé, plan de travail et poubelles propres.</li>"
            "</ul>"
            "<h2>3. Sécuriser chaque passage avec un contrôle photo et un suivi dédié</h2>"
            "<p>Les <strong>photos de contrôle après rotation</strong> vous permettent de vérifier l’état du logement à distance "
            "avant l’arrivée du voyageur et de signaler immédiatement tout dégât ou objet oublié. Chez Agence Ménage, "
            "les offres sont adaptées aux hôtes (1 à 2 biens, dès 180 DH à Casablanca/Rabat et dès 230 DH à Marrakech) "
            "comme aux conciergeries (3 biens et +, dès 130 DH HT à Casablanca/Rabat et dès 180 DH HT à Marrakech), "
            "avec une <strong>garantie corrective sous 24 h</strong> en cas de non-conformité.</p>"
        ),
    },
    {
        "slug": "rediger-cahier-des-charges-nettoyage-professionnel",
        "title": "Comment rédiger un cahier des charges de nettoyage professionnel ?",
        "category_slug": "nettoyage-professionnel",
        "excerpt": "Zones à traiter, fréquences, horaires, matériel et indicateurs qualité : les rubriques essentielles pour cadrer votre prestataire.",
        "meta_title": "Rédiger un cahier des charges de nettoyage professionnel | Agence Ménage",
        "meta_description": "Guide structuré pour bâtir un cahier des charges clair de propreté B2B : périmètre, fréquences, fournitures, contrôle qualité et SLA.",
        "tags": ["Cahier des charges", "Entreprise", "Qualité"],
        "related_services": [
            {
                "url": "/services/entreprise/gestion-360",
                "name": "Gestion 360°",
                "ctaLabel": "Découvrir la Gestion 360°",
            },
            {
                "url": "/services/entreprise/menage-bureaux",
                "name": "Ménage de bureaux",
                "ctaLabel": "Estimer un ménage de bureaux",
            },
        ],
        "content": (
            "<p>Un cahier des charges précis est le meilleur moyen de comparer des offres de nettoyage sur une base objective "
            "et d’assurer une qualité constante dès le démarrage du contrat.</p>"
            "<h2>1. Décrire les locaux et leurs spécificités</h2>"
            "<p>Indiquez la surface approximative, le nombre d’étages ou de sites, la typologie des espaces "
            "(bureaux ouverts, salles de réunion, accueil, sanitaires, cuisine, vitrerie, zones techniques) "
            "ainsi que les revêtements sensibles (marbre, moquette, parquet, inox).</p>"
            "<h2>2. Définir la fréquence par zone</h2>"
            "<ul>"
            "<li><strong>Quotidien ou à chaque passage :</strong> sanitaires, vidage des corbeilles, points de contact, sols des zones de passage, espace café.</li>"
            "<li><strong>Hebdomadaire :</strong> dépoussiérage complet des postes, plinthes, portes vitrées intérieures et zones peu fréquentées.</li>"
            "<li><strong>Mensuel ou trimestriel :</strong> vitrerie étendue, détartrage approfondi et remise en état ponctuelle.</li>"
            "</ul>"
            "<h2>3. Clarifier les responsabilités : RH, produits, matériel et supervision</h2>"
            "<p>Précisez les plages horaires autorisées (hors ou pendant les heures de bureau), qui fournit les produits "
            "et machines (le client en <strong>Gestion RH</strong>, le prestataire sur périmètre convenu en <strong>Gestion 360°</strong>), "
            "ainsi que les engagements de continuité : délai de remplacement en cas d’absence (sous <strong>48 h selon contrat</strong>) "
            "et modalités de contrôle qualité.</p>"
        ),
    },
    {
        "slug": "organiser-nettoyage-cabinet-medical",
        "title": "Comment organiser le nettoyage d’un cabinet médical ?",
        "category_slug": "nettoyage-professionnel",
        "excerpt": "Protocole d’hygiène, gestion des zones d’accueil et salles de consultation, planification hors patientèle et suivi rigoureux.",
        "meta_title": "Organiser le nettoyage d’un cabinet médical au Maroc | Agence Ménage",
        "meta_description": "Bonnes pratiques pour structurer l’entretien d’un cabinet médical ou dentaire : organisation par zones, horaires adaptés et continuité du personnel.",
        "tags": ["Santé", "Hygiène", "Entreprise"],
        "related_services": [
            {
                "url": "/services/entreprise/gestion-360",
                "name": "Gestion 360°",
                "ctaLabel": "Découvrir la Gestion 360°",
            },
            {
                "url": "/services/entreprise/gestion-rh",
                "name": "Gestion RH",
                "ctaLabel": "Découvrir la Gestion RH",
            },
        ],
        "content": (
            "<p>Dans un cabinet médical, dentaire ou paramédical, la propreté participe directement à la sécurité des patients, "
            "à l’image du praticien et au confort de travail de l’équipe soignante.</p>"
            "<h2>1. Distinguer les zones selon leur niveau d’exigence</h2>"
            "<ul>"
            "<li><strong>Salle d’attente et accueil :</strong> nettoyage soigné des sols, assises, comptoir d’accueil, poignées de porte et sanitaires patients.</li>"
            "<li><strong>Salles de consultation et d’examen :</strong> entretien rigoureux des surfaces accessibles et des sols en respectant strictement les consignes du praticien concernant les équipements médicaux.</li>"
            "<li><strong>Espaces annexes :</strong> secrétariat, vestiaires et local technique.</li>"
            "</ul>"
            "<h2>2. Intervenir en horaires décalés avec un personnel stable</h2>"
            "<p>Les passages sont idéalement programmés avant l’ouverture ou après la fermeture du cabinet afin de ne jamais "
            "perturber les consultations. Travailler avec une équipe dédiée et formée aux consignes du site évite les oublis "
            "et garantit la confidentialité des lieux.</p>"
            "<h2>3. Prévoir un cadrage préalable pour les besoins spécifiques</h2>"
            "<p>Pour les cliniques, laboratoires ou besoins relevant du bionettoyage spécifique, une étude préalable permet "
            "de valider les protocoles, les produits homologués et le dispositif d’encadrement (Gestion RH ou Gestion 360°), "
            "avec remplacement encadré sous 48 h selon les dispositions contractuelles.</p>"
        ),
    },
    {
        "slug": "externaliser-nettoyage-plusieurs-sites-maroc",
        "title": "Comment externaliser le nettoyage de plusieurs sites au Maroc ?",
        "category_slug": "gestion-du-personnel-de-nettoyage",
        "excerpt": "Interlocuteur unique, homogénéité qualité, gestion sociale et déploiement national : les clés pour piloter un dispositif multi-sites.",
        "meta_title": "Externaliser le nettoyage multi-sites au Maroc | Agence Ménage",
        "meta_description": "Comment structurer la propreté de plusieurs agences, bureaux ou points de vente au Maroc grâce à la Gestion RH et à la Gestion intégrale 360°.",
        "tags": ["Multi-sites", "Gestion RH", "Gestion 360°"],
        "related_services": [
            {
                "url": "/services/entreprise/gestion-360",
                "name": "Gestion 360°",
                "ctaLabel": "Découvrir la Gestion 360°",
            },
            {
                "url": "/services/entreprise/gestion-rh",
                "name": "Gestion RH",
                "ctaLabel": "Découvrir la Gestion RH",
            },
        ],
        "content": (
            "<p>Gérer en interne le recrutement, les absences, la paie et le contrôle qualité d’agents de nettoyage répartis "
            "sur plusieurs agences, bureaux ou entrepôts mobilise rapidement un temps précieux pour vos équipes RH et moyens généraux.</p>"
            "<h2>1. Centraliser le pilotage auprès d’un interlocuteur unique</h2>"
            "<p>L’externalisation multi-sites permet de regrouper l’ensemble de vos implantations sous un même cadre contractuel, "
            "une facturation consolidée et un chargé de compte dédié capable de coordonner les équipes dans plusieurs villes du Maroc "
            "(Casablanca, Rabat, Marrakech et déploiement national sur étude de projet).</p>"
            "<h2>2. Choisir le bon modèle : Gestion RH ou Gestion 360°</h2>"
            "<ul>"
            "<li><strong>Gestion RH :</strong> vous gardez le pilotage opérationnel quotidien sur chaque site ; Agence Ménage prend en charge le recrutement, les contrats, la paie, les déclarations sociales et le remplacement sous <strong>48 h selon les conditions contractuelles</strong>.</li>"
            "<li><strong>Gestion intégrale 360° :</strong> en plus de toute la gestion RH, nous assurons la supervision terrain, le contrôle qualité, le reporting hebdomadaire et, selon le périmètre convenu, les tenues, produits et équipements.</li>"
            "</ul>"
            "<h2>3. Réussir la phase de déploiement</h2>"
            "<p>Une étude préalable recense les effectifs, horaires et priorités de chaque site, puis un calendrier de démarrage "
            "progressif sécurise la transition sans rupture de service. Des points de suivi réguliers permettent ensuite d’ajuster "
            "les effectifs en fonction de votre activité.</p>"
        ),
    },
]


def align_12_mockup_articles(apps, schema_editor):
    Post = apps.get_model("blog", "Post")
    Category = apps.get_model("blog", "Category")
    Tag = apps.get_model("blog", "Tag")

    cats_by_slug = {c.slug: c for c in Category.objects.all()}
    default_cat = cats_by_slug.get("menage-a-domicile") or Category.objects.first()

    # 1. Dépublier proprement (draft, sans suppression) les articles hors maquette 15_Blog_V1.html
    Post.objects.exclude(slug__in=MOCKUP_12_SLUGS).filter(status="published").update(
        status="draft",
        is_featured=False,
    )

    # 2. Garantir le statut publié et la catégorie exacte pour les 5 articles déjà validés
    now = timezone.now()
    for slug, cat_slug in EXISTING_5_CATEGORY_MAP.items():
        post = Post.objects.filter(slug=slug).first()
        if not post:
            continue
        cat = cats_by_slug.get(cat_slug) or default_cat
        post.status = "published"
        post.category = cat
        post.is_featured = slug == "menage-standard-ou-grand-menage"
        if not post.published_at:
            post.published_at = now
        post.save(update_fields=["status", "category", "is_featured", "published_at"])

    # 3. Créer les 7 articles manquants de la maquette (strictement idempotent par slug)
    for art in PROPOSED_7_ARTICLES:
        existing = Post.objects.filter(slug=art["slug"]).first()
        cat = cats_by_slug.get(art["category_slug"]) or default_cat
        if existing:
            if existing.status != "published":
                existing.status = "published"
                existing.category = cat
                if not existing.published_at:
                    existing.published_at = now
                existing.save(update_fields=["status", "category", "published_at"])
            continue

        post = Post.objects.create(
            slug=art["slug"],
            title=art["title"],
            excerpt=art["excerpt"],
            content=art["content"],
            category=cat,
            status="published",
            is_featured=False,
            meta_title=art["meta_title"],
            meta_description=art["meta_description"],
            related_services=art["related_services"],
            author_display_name="Équipe Agence Ménage",
            published_at=now,
        )
        for tname in art["tags"]:
            tslug = slugify(tname)[:70]
            if not tslug:
                continue
            tag, _ = Tag.objects.get_or_create(slug=tslug, defaults={"name": tname[:50]})
            post.tags.add(tag)


class Migration(migrations.Migration):
    dependencies = [
        ("blog", "0009_stab03_reconcile_articles_and_rh48h"),
    ]

    operations = [
        migrations.RunPython(align_12_mockup_articles, migrations.RunPython.noop),
    ]
