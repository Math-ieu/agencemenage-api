"""
Préréglages réutilisables pour campagnes promotionnelles d'abonnement (ex. AM2027).
Ces préréglages servent uniquement à préremplir la configuration depuis le CRM ou une commande
d'administration — aucune règle métier n'est codée en dur sur le nom d'un code promo.
"""
from __future__ import annotations


def build_am2027_default_pricing_rules() -> dict:
    """
    Configuration de référence validée par la Direction (AM2027 — 26/12/2026) :
    - Forfaits fermes 4 passages (Appartement / Villa × Casa, Rabat, Marrakech)
    - Prorata Option A (2 à 5 passages, un seul Grand Ménage au dernier passage)
    - Autres configurations éligibles : -23 % avant remise arrondi au multiple de 5 DH,
      comparé au tarif abonnement habituel (10/15/15/20/20/25/25 %) sans cumul.
    - Transport Marrakech inclus dans les forfaits fixes Marrakech (zéro double facturation).
    - Suppléments de zone Casa/Rabat (ex. Almaz) et options ajoutés sans remise.
    - Maintien de l'avantage au renouvellement tant que l'abonnement reste actif sans interruption.
    """
    return {
        "strategy": "best_of_fixed_or_percent",
        "rounding_step": 5,
        "compare_with_standard_subscription": True,
        "no_cumulative_discount": True,
        "apply_on": "prestations_before_discount",
        "min_start_passages": 2,
        "preserve_on_renewal": True,
        "fixed_packages": [
            {
                "code": "appartement_casa_rabat",
                "label": "Forfait Appartement (Casa / Rabat)",
                "cities": ["Casablanca", "Rabat"],
                "frequency_per_week": 1,
                "people": 1,
                "hours": 4,
                "grand_enabled": True,
                "grand_people": 2,
                "grand_hours": 4,
                "base_passages": 4,
                "fixed_price_4": 990,
                "extra_standard_passage_price": 185,
                "min_passages": 2,
                "max_passages": 5,
                "includes_city_base_transport": False,
            },
            {
                "code": "appartement_marrakech",
                "label": "Forfait Appartement (Marrakech)",
                "cities": ["Marrakech"],
                "frequency_per_week": 1,
                "people": 1,
                "hours": 4,
                "grand_enabled": True,
                "grand_people": 2,
                "grand_hours": 4,
                "base_passages": 4,
                "fixed_price_4": 1240,
                "extra_standard_passage_price": 235,
                "min_passages": 2,
                "max_passages": 5,
                "includes_city_base_transport": True,
            },
            {
                "code": "villa_casa_rabat",
                "label": "Forfait Villa (Casa / Rabat)",
                "cities": ["Casablanca", "Rabat"],
                "frequency_per_week": 1,
                "people": 2,
                "hours": 4,
                "grand_enabled": True,
                "grand_people": 2,
                "grand_hours": 4,
                "base_passages": 4,
                "fixed_price_4": 1490,
                "extra_standard_passage_price": 370,
                "min_passages": 2,
                "max_passages": 5,
                "includes_city_base_transport": False,
            },
            {
                "code": "villa_marrakech",
                "label": "Forfait Villa (Marrakech)",
                "cities": ["Marrakech"],
                "frequency_per_week": 1,
                "people": 2,
                "hours": 4,
                "grand_enabled": True,
                "grand_people": 2,
                "grand_hours": 4,
                "base_passages": 4,
                "fixed_price_4": 1890,
                "extra_standard_passage_price": 470,
                "min_passages": 2,
                "max_passages": 5,
                "includes_city_base_transport": True,
            },
        ],
    }
