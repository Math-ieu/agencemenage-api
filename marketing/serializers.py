import re
from rest_framework import serializers
from .models import PromoCode, CommercialGesture, Campaign, AdSpendEntry

FORBIDDEN_DEMO_PROMO_CODES = {"DEMO", "DEMO10", "DEMO-BF26", "DEMO-NY27"}


def is_forbidden_demo_promo_code(code: str) -> bool:
    normalized = (code or "").strip().upper()
    return bool(normalized) and (
        normalized in FORBIDDEN_DEMO_PROMO_CODES or normalized.startswith("DEMO")
    )


class PromoCodeSerializer(serializers.ModelSerializer):
    class Meta:
        model = PromoCode
        fields = '__all__'

    def validate_code(self, value):
        cleaned = (value or "").strip()
        if is_forbidden_demo_promo_code(cleaned):
            raise serializers.ValidationError(
                "Ce code ne peut pas être enregistré : les codes d'essai commençant par DEMO ne sont pas autorisés."
            )
        return cleaned

    def validate_villes(self, value):
        if value is None:
            return []
        if not isinstance(value, list):
            raise serializers.ValidationError("Le champ villes doit être une liste.")
        return value

    def validate_modes_reservation(self, value):
        if value is None:
            return []
        if not isinstance(value, list):
            raise serializers.ValidationError("Le champ modes_reservation doit être une liste.")
        return value

    def validate_minimum_commande(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError(
                "Le montant minimum de commande ne peut pas être négatif."
            )
        return value

    def validate_plafond_reduction(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError(
                "Le plafond de réduction ne peut pas être négatif."
            )
        return value

    def validate_min_passages_per_month(self, value):
        if value is not None and value < 1:
            raise serializers.ValidationError(
                "Le nombre minimum de passages au démarrage doit être au moins égal à 1."
            )
        return value

    def validate_pricing_rules(self, value):
        if value is None or value == "":
            return {}
        if not isinstance(value, dict):
            raise serializers.ValidationError("Le champ pricing_rules doit être un objet JSON.")
        if not value:
            return {}

        strategy = str(value.get("strategy") or "standard").strip()
        allowed_strategies = {"standard", "best_of_fixed_or_percent"}
        if strategy not in allowed_strategies:
            raise serializers.ValidationError(
                f"Stratégie promotionnelle inconnue : {strategy}."
            )

        rounding_step = value.get("rounding_step")
        if rounding_step is not None:
            try:
                step_val = int(rounding_step)
                if step_val < 1 or step_val > 100:
                    raise ValueError
            except (TypeError, ValueError):
                raise serializers.ValidationError(
                    "Le pas d'arrondi (rounding_step) doit être un entier entre 1 et 100."
                )

        fixed_packages = value.get("fixed_packages")
        if fixed_packages is not None:
            if not isinstance(fixed_packages, list):
                raise serializers.ValidationError("fixed_packages doit être une liste.")
            for idx, pkg in enumerate(fixed_packages):
                if not isinstance(pkg, dict):
                    raise serializers.ValidationError(f"Forfait fixe #{idx + 1} invalide.")
                for num_key in (
                    "frequency_per_week",
                    "people",
                    "hours",
                    "base_passages",
                    "fixed_price_4",
                    "extra_standard_passage_price",
                ):
                    raw_num = pkg.get(num_key)
                    if raw_num is None or isinstance(raw_num, bool):
                        raise serializers.ValidationError(
                            f"Forfait fixe #{idx + 1} : le champ '{num_key}' est requis."
                        )
                    try:
                        if float(raw_num) < 0:
                            raise ValueError
                    except (TypeError, ValueError):
                        raise serializers.ValidationError(
                            f"Forfait fixe #{idx + 1} : '{num_key}' doit être un nombre positif."
                        )
        return value

    def validate(self, attrs):
        code = attrs.get("code", getattr(self.instance, "code", ""))
        cleaned_code = (code or "").strip()
        if is_forbidden_demo_promo_code(cleaned_code):
            raise serializers.ValidationError({
                "code": (
                    "Ce code ne peut pas être enregistré : les codes d'essai "
                    "commençant par DEMO ne sont pas autorisés."
                )
            })
        valid_from = attrs.get("valid_from", getattr(self.instance, "valid_from", None))
        valid_until = attrs.get("valid_until", getattr(self.instance, "valid_until", None))
        if valid_from and valid_until and valid_until < valid_from:
            raise serializers.ValidationError({
                "valid_until": "La date de fin doit être postérieure ou égale à la date de début."
            })
        return attrs


class CommercialGestureSerializer(serializers.ModelSerializer):
    commercial_name = serializers.CharField(source='cree_par.full_name', read_only=True)
    client_name = serializers.CharField(source='client.display_name', read_only=True)

    class Meta:
        model = CommercialGesture
        fields = '__all__'
        read_only_fields = ['cree_par']

    def validate_part_profil(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("La part profil ne peut pas être négative.")
        return value

    def validate(self, attrs):
        reduction_type = attrs.get('reduction_type', getattr(self.instance, 'reduction_type', None))
        reduction_value = attrs.get('reduction_value', getattr(self.instance, 'reduction_value', None))
        if reduction_value is not None:
            if reduction_value < 0:
                raise serializers.ValidationError({'reduction_value': "La réduction ne peut pas être négative."})
            if reduction_type == 'pourcentage' and reduction_value > 100:
                raise serializers.ValidationError({'reduction_value': "Une réduction en pourcentage ne peut pas dépasser 100 %."})
        return attrs


class CampaignSerializer(serializers.ModelSerializer):
    class Meta:
        model = Campaign
        fields = '__all__'


class AdSpendEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = AdSpendEntry
        fields = '__all__'
        read_only_fields = ['created_by', 'currency', 'created_at', 'updated_at']

    def validate_month(self, value):
        cleaned = str(value or '').strip()
        if not re.match(r'^\d{4}-\d{2}$', cleaned):
            raise serializers.ValidationError("Le mois doit être au format YYYY-MM.")
        return cleaned

    def validate_channel(self, value):
        cleaned = str(value or '').strip()
        if not cleaned:
            raise serializers.ValidationError("Le canal est requis.")
        return cleaned

    def validate_spend_mad(self, value):
        if value is None or value < 0:
            raise serializers.ValidationError("La dépense publicitaire ne peut pas être négative.")
        return value
