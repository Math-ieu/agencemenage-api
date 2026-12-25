# Generated for STAB-03 (§3):
# 1. Reconcile the 5 validated RC4 articles present in preprod (26 -> 31 URLs) if missing by slug.
# 2. Harmonize Gestion RH replacement delay to 48 h (mise-a-disposition-personnel-nettoyage).
# 3. Remove obsolete Placement & Gestion / unaccented service labels from related_services.

from django.db import migrations
from django.utils import timezone
from django.utils.text import slugify


MISSING_RC4_ARTICLES = [{'slug': 'gestion-rh-ou-gestion-360-entreprise',
  'title': 'Externalisation du nettoyage : Gestion RH ou Gestion 360° ?',
  'excerpt': 'Répartition des responsabilités, produits, encadrement et remplacement sous 48 h : comment '
             'choisir la bonne formule B2B au Maroc.',
  'content': '<p>Lorsque le besoin dépasse l’entretien ponctuel de bureaux (notamment à partir de 40 '
             'heures-personnes par semaine), deux modèles d’externalisation permettent de fiabiliser la '
             'propreté de vos locaux partout au Maroc sur étude.</p>\n'
             '<h2>Gestion RH : personnel dédié sous votre pilotage opérationnel</h2>\n'
             '<p>À partir d’un agent dédié sur devis HT, Agence Ménage prend en charge le sourcing, le '
             'recrutement, la paie, la gestion administrative et le remplacement sous 48 h selon contrat. '
             'Votre entreprise garde la main sur les consignes quotidiennes, les produits et le '
             'matériel.</p>\n'
             '<h2>Gestion intégrale 360° : pilotage complet clés en main</h2>\n'
             '<p>La formule 360° ajoute au portage RH la fourniture des consommables et machines convenus, '
             'les tenues incluses, la supervision fixe ou tournante, les contrôles qualité et un reporting '
             'hebdomadaire structuré.</p>\n'
             '<p>Une étude personnalisée permet de dimensionner les effectifs, les horaires décalés et les '
             'éventuelles contraintes multi-sites avant toute proposition tarifaire HT.</p>',
  'category_slug': 'gestion-du-personnel-de-nettoyage',
  'meta_title': '',
  'meta_description': '',
  'is_featured': False,
  'related_services': [{'url': '/services/entreprise/gestion-rh',
                        'name': 'Gestion RH dédiée',
                        'ctaLabel': 'Découvrir la Gestion RH'},
                       {'url': '/services/entreprise/gestion-360',
                        'name': 'Gestion intégrale 360°',
                        'ctaLabel': 'Découvrir la Gestion 360°'}],
  'tags': ['Entreprises', 'Gestion 360', 'Gestion RH']},
 {'slug': 'menage-ponctuel-ou-abonnement-choisir',
  'title': 'Ménage ponctuel ou abonnement : quelle formule choisir ?',
  'excerpt': 'Comparez le ménage standard ponctuel dès 240 DH et l’abonnement mensuel sans engagement avec '
             'remises de 10 % à 25 % selon la fréquence.',
  'content': '<p>Selon le rythme de votre foyer et la superficie de votre logement, il peut être plus '
             'avantageux de réserver à la demande ou de planifier un passage régulier chaque semaine.</p>\n'
             '<h2>Le ménage standard ponctuel : souplesse immédiate</h2>\n'
             '<p>Le tarif de base est de <strong>60 DH/h par intervenante</strong> (1 à 8 intervenantes, de '
             '4 h à 8 h), soit à partir de <strong>240 DH</strong> pour 4 heures hors options (kit produits '
             '+90 DH, textiles +40 DH) et éventuels frais de déplacement selon votre quartier. Le règlement '
             's’effectue après l’intervention.</p>\n'
             '<h2>L’abonnement mensuel : jusqu’à −25 % sur la main-d’œuvre</h2>\n'
             '<ul>\n'
             '  <li><strong>1 passage / semaine :</strong> −10 % de remise sur la main-d’œuvre.</li>\n'
             '  <li><strong>2 à 3 passages / semaine :</strong> −15 % de remise.</li>\n'
             '  <li><strong>4 à 5 passages / semaine :</strong> −20 % de remise.</li>\n'
             '  <li><strong>6 à 7 passages / semaine :</strong> −25 % de remise.</li>\n'
             '</ul>\n'
             '<p>L’abonnement reste <strong>sans engagement au-delà du mois souscrit</strong>, privilégie '
             'votre intervenante habituelle et permet d’intégrer un grand ménage en remplacement du dernier '
             'passage du mois.</p>',
  'category_slug': 'menage-a-domicile',
  'meta_title': '',
  'meta_description': '',
  'is_featured': False,
  'related_services': [{'url': '/services/particulier/menage-standard',
                        'name': 'Ménage standard ponctuel',
                        'ctaLabel': 'Configurer un ménage'},
                       {'url': '/services/particulier/menage-standard?mode=abonnement',
                        'name': 'Abonnement ménage',
                        'ctaLabel': 'Simuler un abonnement'}],
  'tags': ['Abonnement', 'Ménage standard', 'Tarifs']},
 {'slug': 'menage-standard-ou-grand-menage',
  'title': 'Quelle différence entre ménage standard et grand ménage ?',
  'excerpt': 'Le ménage standard entretient régulièrement un logement ; le grand ménage répond à un besoin '
             'de nettoyage plus approfondi, selon l’état des lieux et les tâches convenues.',
  'content': '## Le ménage standard : pour l’entretien courant\n'
             '\n'
             'Il convient aux logements entretenus régulièrement : aspiration et lavage des sols, '
             'dépoussiérage des surfaces accessibles, entretien courant de la cuisine et des sanitaires. Les '
             'priorités sont à préciser selon le temps réservé.\n'
             '\n'
             'Chez Agence Ménage, une intervention standard d’une intervenante pendant quatre heures est '
             'proposée à partir de 240 DH, hors éventuels suppléments applicables. Des abonnements sont '
             'également disponibles.\n'
             '\n'
             '## Le grand ménage : pour un besoin plus approfondi\n'
             '\n'
             'Le grand ménage convient notamment à un logement ayant besoin d’un entretien approfondi. Le '
             'périmètre doit être défini selon les surfaces, l’état des lieux, l’accessibilité et le temps '
             'réservé. Il ne remplace pas un nettoyage technique après travaux ou sinistre.\n'
             '\n'
             'Notre formule ponctuelle débute avec deux intervenantes pendant quatre heures, soit 560 DH '
             'hors éventuels suppléments applicables. Le prix dépend du nombre d’intervenantes et de la '
             'durée.\n'
             '\n'
             '## Comment choisir ?\n'
             '\n'
             'Si vous souhaitez maintenir la propreté de votre logement, privilégiez l’entretien courant. Si '
             'le logement a accumulé de la poussière ou nécessite davantage de temps et de tâches '
             'approfondies, échangez avec notre équipe sur un grand ménage. Pour des résidus de travaux ou '
             'des dégâts liés à un sinistre, demandez une étude spécifique.\n'
             '\n'
             '## Dans quelles villes ?\n'
             '\n'
             'Les deux prestations sont proposées à Casablanca, Rabat et Marrakech. Les frais applicables et '
             'les disponibilités sont précisés lors de votre demande.',
  'category_slug': 'grand-menage-et-entretien',
  'meta_title': 'Ménage standard ou grand ménage ? | Agence Ménage',
  'meta_description': 'Comparez le ménage courant et le grand ménage pour choisir une prestation adaptée à '
                      'votre logement.',
  'is_featured': True,
  'related_services': [{'url': '/services/particulier/menage-standard', 'name': 'Ménage standard'},
                       {'url': '/services/particulier/grand-menage', 'name': 'Grand ménage'}],
  'tags': ['Conseils', 'Grand ménage', 'Ménage standard']},
 {'slug': 'prix-nettoyage-fin-de-chantier-maroc',
  'title': 'Quel est le prix d’un nettoyage de fin de chantier au Maroc ?',
  'excerpt': 'Critères pris en compte dans un devis après travaux (particuliers dès 20 DH/m² et entreprises '
             'sur étude) et prérequis avant intervention.',
  'content': '<p>Le nettoyage après construction ou rénovation demande des équipes équipées et une méthode '
             'précise pour retirer poussières fines, traces de peinture, résidus de colle et voiles de '
             'ciment sans abîmer les surfaces neuves.</p>\n'
             '<h2>Repères tarifaires particuliers vs entreprises</h2>\n'
             '<ul>\n'
             '  <li><strong>Particuliers (logements) :</strong> à partir de <strong>20 DH/m²</strong> avec '
             'un minimum de <strong>1 500 DH</strong>, exclusivement sur devis après étude de l’état du '
             'bien.</li>\n'
             '  <li><strong>Entreprises, promoteurs et chantiers B2B :</strong> forfait au m² établi '
             'uniquement sur devis HT, adapté aux phases de livraison sur tout le Maroc sur étude.</li>\n'
             '</ul>\n'
             '<h2>Prérequis indispensables avant l’arrivée des équipes</h2>\n'
             '<p>Les travaux doivent être terminés, les gravats évacués, les accès sécurisés et le site '
             'alimenté en eau et en électricité. Des traitements spécifiques ou accès en hauteur font '
             'l’objet d’un chiffrage accepté avant intervention.</p>',
  'category_slug': 'nettoyage-apres-travaux',
  'meta_title': '',
  'meta_description': '',
  'is_featured': False,
  'related_services': [{'url': '/services/particulier/menage-fin-chantier',
                        'name': 'Fin de chantier particuliers',
                        'ctaLabel': 'Demander un devis B2C'},
                       {'url': '/services/entreprise/menage-fin-chantier',
                        'name': 'Fin de chantier entreprises',
                        'ctaLabel': 'Demander un devis B2B'}],
  'tags': ['Devis', 'Fin de chantier', 'Travaux']},
 {'slug': 'tarif-menage-airbnb-maroc',
  'title': 'Combien coûte le ménage d’un Airbnb au Maroc ?',
  'excerpt': 'Grille transparente pour hôtes particuliers (1 à 2 biens) et conciergeries (3+ biens) à '
             'Casablanca, Rabat et Marrakech, avec options linge et réassort.',
  'content': '<p>La gestion du ménage entre deux voyageurs détermine directement vos évaluations et le temps '
             'consacré à votre location courte durée. Chez <strong>Agence Ménage</strong>, la tarification '
             'distingue les <strong>hôtes individuels (1 à 2 logements)</strong> des <strong>conciergeries '
             'et gestionnaires (3 biens et plus)</strong>.</p>\n'
             '<h2>Les tarifs par rotation à Casablanca et Rabat selon la taille du logement</h2>\n'
             '<ul>\n'
             '  <li><strong>Studio / 1 chambre :</strong> 180 DH pour un hôte · 130 DH HT en tarif '
             'conciergerie.</li>\n'
             '  <li><strong>Appartement 2 chambres :</strong> 210 DH pour un hôte · 160 DH HT en tarif '
             'conciergerie.</li>\n'
             '  <li><strong>Appartement 3 chambres :</strong> 240 DH pour un hôte · 190 DH HT en tarif '
             'conciergerie.</li>\n'
             '  <li><strong>Appartement 4 chambres :</strong> 270 DH pour un hôte · 220 DH HT en tarif '
             'conciergerie.</li>\n'
             '  <li><strong>Appartement 5 chambres :</strong> 300 DH pour un hôte · 250 DH HT en tarif '
             'conciergerie.</li>\n'
             '  <li><strong>Villa ou riad (2 intervenantes) :</strong> 400 DH pour un hôte · 300 DH HT en '
             'tarif conciergerie.</li>\n'
             '</ul>\n'
             '<h2>Options disponibles selon la ville</h2>\n'
             '<p>À <strong>Casablanca</strong>, les services complémentaires incluent la gestion du linge '
             '(50 DH par set de 8 pièces, +5 DH par pièce supplémentaire) et les packs de réassort (49 DH ou '
             '79 DH). Les options vidéo de contrôle (10 DH) et matériel sur place (29 DH) sont proposées à '
             'Casablanca et Rabat.</p>\n'
             '<h2>Organisation multi-villes et garantie 24 h</h2>\n'
             '<p>Chaque prestation comprend l’envoi de photos de fin de passage et bénéficie d’une '
             'intervention corrective sous 24 h selon les conditions convenues. Un chargé de compte confirme '
             'vos disponibilités et tarifs finaux sans panier automatique.</p>\n'
             '\n'
             '<h2>Tarifs ménage Airbnb à Marrakech</h2>\n'
             '<table>\n'
             '  <thead>\n'
             '    <tr><th>Typologie</th><th>Hôte (1 à 2 biens)</th><th>Conciergerie (3 biens et '
             '+)</th></tr>\n'
             '  </thead>\n'
             '  <tbody>\n'
             '    <tr><td>Studio / 1 chambre</td><td>230 DH</td><td>180 DH HT</td></tr>\n'
             '    <tr><td>2 chambres</td><td>260 DH</td><td>210 DH HT</td></tr>\n'
             '    <tr><td>3 chambres</td><td>290 DH</td><td>240 DH HT</td></tr>\n'
             '    <tr><td>4 chambres</td><td>320 DH</td><td>270 DH HT</td></tr>\n'
             '    <tr><td>5 chambres</td><td>350 DH</td><td>300 DH HT</td></tr>\n'
             '    <tr><td>Villa / Riad (2 intervenantes)</td><td>500 DH</td><td>400 DH HT</td></tr>\n'
             '  </tbody>\n'
             '</table>\n'
             '<p><em>À Marrakech, 50 DH par intervenante et par passage sont inclus dans la grille ci-dessus '
             '(soit +100 DH inclus pour les villas et riads avec 2 intervenantes). Service linge et packs '
             'réassort non disponibles à Marrakech. Les tarifs conciergeries sont exprimés en DH '
             'HT.</em></p>\n',
  'category_slug': 'airbnb-et-conciergeries',
  'meta_title': '',
  'meta_description': '',
  'is_featured': False,
  'related_services': [{'url': '/services/menage-airbnb',
                        'name': 'Ménage Airbnb et conciergeries',
                        'ctaLabel': 'Consulter l’offre Airbnb'},
                       {'url': '/services/particulier/grand-menage',
                        'name': 'Grand ménage à domicile',
                        'ctaLabel': 'Voir le grand ménage'}],
  'tags': ['Airbnb', 'Casablanca', 'Conciergerie', 'Marrakech', 'Rabat']}]


def apply_stab03_blog_reconciliation(apps, schema_editor):
    Post = apps.get_model("blog", "Post")
    Category = apps.get_model("blog", "Category")
    Tag = apps.get_model("blog", "Tag")

    cats_by_slug = {c.slug: c for c in Category.objects.all()}
    default_cat = cats_by_slug.get("menage-a-domicile") or Category.objects.first()

    # 1. Créer uniquement les articles RC4 manquants (sans écraser un article existant)
    now = timezone.now()
    for art in MISSING_RC4_ARTICLES:
        if Post.objects.filter(slug=art["slug"]).exists():
            continue
        cat = cats_by_slug.get(art["category_slug"]) or default_cat
        post = Post.objects.create(
            slug=art["slug"],
            title=art["title"],
            excerpt=art["excerpt"],
            content=art["content"],
            category=cat,
            status="published",
            is_featured=art["is_featured"],
            meta_title=art["meta_title"],
            meta_description=art["meta_description"],
            related_services=art["related_services"],
            author_display_name="Équipe Agence Ménage",
            published_at=now,
        )
        for tname in art.get("tags") or []:
            tslug = slugify(tname)[:70]
            if not tslug:
                continue
            tag, _ = Tag.objects.get_or_create(slug=tslug, defaults={"name": tname[:50]})
            post.tags.add(tag)

    # 2. Harmoniser mise-a-disposition-personnel-nettoyage : délai remplacement 48 h + Gestion RH
    rh_post = Post.objects.filter(slug="mise-a-disposition-personnel-nettoyage").first()
    if rh_post:
        updated_fields = []
        new_content = (rh_post.content or "").replace(
            "Remplacement garanti sous 24h",
            "Remplacement sous 48 h selon les conditions contractuelles",
        ).replace(
            "Remplacement garanti sous 24 h",
            "Remplacement sous 48 h selon les conditions contractuelles",
        )
        if new_content != rh_post.content:
            rh_post.content = new_content
            updated_fields.append("content")
        rh_post.related_services = [
            {
                "url": "/services/entreprise/gestion-rh",
                "name": "Gestion RH",
                "ctaLabel": "Découvrir la Gestion RH",
            },
            {
                "url": "/services/entreprise/gestion-360",
                "name": "Gestion 360°",
                "ctaLabel": "Découvrir la Gestion 360°",
            },
        ]
        updated_fields.append("related_services")
        rh_cat = cats_by_slug.get("gestion-du-personnel-de-nettoyage")
        if rh_cat and rh_post.category_id != rh_cat.id:
            rh_post.category = rh_cat
            updated_fields.append("category")
        rh_post.save(update_fields=updated_fields)

    # 3. Nettoyer related_services obsolètes / sans accents sur les anciens articles
    degat_post = Post.objects.filter(
        slug="que-faire-si-un-degat-des-eaux-survient-apres-des-travaux-de-plomberie"
    ).first()
    if degat_post:
        degat_post.related_services = [
            {
                "url": "/services/particulier/menage-post-sinistre",
                "name": "Ménage post-sinistre",
                "ctaLabel": "Demander une évaluation",
            },
            {
                "url": "/services/particulier/menage-fin-chantier",
                "name": "Ménage fin de chantier",
                "ctaLabel": "Demander un devis",
            },
            {
                "url": "/services/particulier/grand-menage",
                "name": "Grand ménage",
                "ctaLabel": "Simuler mon Grand Ménage",
            },
        ]
        degat_post.save(update_fields=["related_services"])

    chantier_b2b = Post.objects.filter(slug="nettoyage-fin-chantier-entreprise").first()
    if chantier_b2b:
        chantier_b2b.related_services = [
            {
                "url": "/services/entreprise/menage-fin-chantier",
                "name": "Ménage fin de chantier (Entreprise)",
                "ctaLabel": "Demander un devis",
            }
        ]
        chantier_b2b.save(update_fields=["related_services"])


class Migration(migrations.Migration):
    dependencies = [
        ("blog", "0008_fix_airbnb_guide_c23_final"),
    ]

    operations = [
        migrations.RunPython(apply_stab03_blog_reconciliation, migrations.RunPython.noop),
    ]
