import uuid
from datetime import timedelta
from django.db import models
from django.conf import settings
from django.utils import timezone
from clients.models import Client


class Demande(models.Model):
    # Source
    SITE = 'site'
    BACKOFFICE = 'backoffice'
    SOURCE_CHOICES = [
        (SITE, 'Site web'),
        (BACKOFFICE, 'Back-office'),
    ]

    # Statuts
    EN_ATTENTE = 'en_attente'
    ENCOURS = 'en_cours'
    ANNULE = 'annule'
    TERMINE = 'termine'
    PRES_CONFIRMEE = 'pres_confirmee'
    PRES_EN_COURS = 'pres_en_cours'
    PRES_A_CONFIRMER = 'pres_a_confirmer'
    PRES_TERMINEE = 'pres_terminee'
    RESILIE = 'resilie'
    PLANIFIE = PRES_CONFIRMEE  # Alias pour compatibilité
    STATUT_CHOICES = [
        (EN_ATTENTE, 'En attente'),
        (ENCOURS, 'En cours'),
        (ANNULE, 'Annulé'),
        (TERMINE, 'Terminé'),
        (PRES_CONFIRMEE, 'Prestation confirmée'),
        (PRES_EN_COURS, 'Pres. en cours'),
        (PRES_A_CONFIRMER, 'Pres. à confirmer'),
        (PRES_TERMINEE, 'Pres. terminée'),
        (RESILIE, 'Résilié'),
    ]

    # Statuts du devis (workflow brief — indépendant de Demande.statut)
    DEVIS_BROUILLON = 'brouillon'
    DEVIS_EN_ATTENTE_VALIDATION = 'en_attente_validation'
    DEVIS_VALIDE = 'valide'
    DEVIS_ENVOYE = 'envoye'
    DEVIS_ACCEPTE = 'accepte'
    DEVIS_REFUSE = 'refuse'
    DEVIS_STATUT_CHOICES = [
        (DEVIS_BROUILLON, 'Brouillon'),
        (DEVIS_EN_ATTENTE_VALIDATION, 'En attente validation'),
        (DEVIS_VALIDE, 'Validé'),
        (DEVIS_ENVOYE, 'Envoyé'),
        (DEVIS_ACCEPTE, 'Accepté'),
        (DEVIS_REFUSE, 'Refusé / Expiré'),
    ]

    # Fréquences
    ONCE = 'oneshot'
    ABONNEMENT = 'abonnement'
    FREQUENCY_CHOICES = [
        (ONCE, 'Une fois'),
        (ABONNEMENT, 'Abonnement'),
    ]

    # Segments
    PARTICULIER = 'particulier'
    ENTREPRISE = 'entreprise'
    SEGMENT_CHOICES = [
        (PARTICULIER, 'Particulier'),
        (ENTREPRISE, 'Entreprise'),
    ]

    # Modes de paiement
    VIREMENT_AG = 'virement_ag'
    VIREMENT_COM = 'virement_com'
    VIREMENT = 'virement'
    CHEQUE = 'cheque'
    AGENCE = 'agence'
    SUR_PLACE = 'sur_place'
    ESPECES = 'especes'
    CARTE = 'carte'
    VIREMENT_ESPECES = 'virement_especes'
    PAIEMENT_CHOICES = [
        (VIREMENT_AG, 'Virement Ag'),
        (VIREMENT_COM, 'Virement Com'),
        (VIREMENT_ESPECES, 'Virement / Espèces'),
        (ESPECES, 'Espèces'),
        (CARTE, 'Carte bancaire'),
        (VIREMENT, 'Par virement'),
        (CHEQUE, 'Par chèque'),
        (AGENCE, 'À l\'agence'),
        (SUR_PLACE, 'Sur place'),
    ]

    @classmethod
    def get_initial_statut_for_mode(cls, mode_paiement):
        """
        Retourne (statut_paiement_ui, statut_paiement_db) selon la matrice de correspondance métier :
        - Espèces -> Profil payé / Client ('profil_paye_client', PARTIEL)
        - Virement / Espèces -> Paiement partiel ('paiement_partiel', PARTIEL)
        - Virement Ag -> Agence payé / Client ('agence_payee_client', PARTIEL)
        - Virement Com -> Commercial payé / Client ('commercial_paye_client', PARTIEL)
        - Carte bancaire -> Agence payé / Client ('agence_payee_client', PARTIEL)
        """
        mode = (mode_paiement or '').strip().lower()
        if mode in [cls.ESPECES, 'espece', 'espèces']:
            return 'profil_paye_client', cls.PARTIEL
        elif mode in [cls.VIREMENT_ESPECES, 'virement_especes', 'virement / espèce', 'virement / espèces']:
            return 'paiement_partiel', cls.PARTIEL
        elif mode in [cls.VIREMENT_AG, 'virement_ag', cls.VIREMENT, 'virement', cls.CARTE, 'carte', cls.CHEQUE, 'cheque', cls.AGENCE, 'agence']:
            return 'agence_payee_client', cls.PARTIEL
        elif mode in [cls.VIREMENT_COM, 'virement_com']:
            return 'commercial_paye_client', cls.PARTIEL
        return 'non_confirme', cls.NON_PAYE

    NON_PAYE = 'non_paye'
    ACOMPTE = 'acompte'
    PARTIEL = 'partiel'
    INTEGRAL = 'integral'
    PAYE = INTEGRAL  # Alias used by views.py endpoints
    EN_ATTENTE = 'en_attente'
    INTERVENTION_GRATUITE = 'intervention_gratuite'
    FACTURATION_ANNULEE = 'facturation_annulee'
    PAIEMENT_STATUT_CHOICES = [
        (NON_PAYE, 'Non payé'),
        (ACOMPTE, 'Acompte versé'),
        (PARTIEL, 'Paiement partiel'),
        (INTEGRAL, 'Payé'),
        (EN_ATTENTE, 'Paiement en attente'),
        (INTERVENTION_GRATUITE, 'Intervention gratuite'),
        (FACTURATION_ANNULEE, 'Annulé'),
    ]

    # Core fields
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='demandes', null=True, blank=True)
    promo_code = models.ForeignKey('marketing.PromoCode', on_delete=models.SET_NULL, null=True, blank=True, related_name='demandes')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='demandes_creees',
        verbose_name="Créateur de la demande"
    )
    service = models.CharField(max_length=200)
    segment = models.CharField(max_length=20, choices=SEGMENT_CHOICES, default=PARTICULIER)
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default=SITE)
    statut = models.CharField(max_length=20, choices=STATUT_CHOICES, default=EN_ATTENTE)
    frequency = models.CharField(max_length=20, choices=FREQUENCY_CHOICES, default=ONCE)
    frequency_label = models.CharField(max_length=100, blank=True)

    # Scheduling
    date_intervention = models.DateField(null=True, blank=True)
    heure_intervention = models.CharField(max_length=50, blank=True)
    preference_horaire = models.CharField(max_length=50, blank=True, verbose_name="Préférence horaire")
    secteur_activite = models.CharField(max_length=120, blank=True, default='', db_index=True, verbose_name="Secteur d'activité")
    mode_contact_prefere = models.CharField(max_length=40, blank=True, default='', db_index=True, verbose_name="Mode de contact préféré")

    # Pricing
    prix = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Prix")
    montant_devis = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Montant du devis")
    montant_facture = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Montant de facture")
    is_devis = models.BooleanField(default=False, verbose_name="Sur devis")
    devis_statut = models.CharField(
        max_length=30, choices=DEVIS_STATUT_CHOICES, default=DEVIS_BROUILLON,
        verbose_name="Statut du devis"
    )
    mode_paiement = models.CharField(max_length=30, choices=PAIEMENT_CHOICES, blank=True)
    statut_paiement = models.CharField(max_length=30, choices=PAIEMENT_STATUT_CHOICES, default=NON_PAYE)
    avance_paiement = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    # Assignment
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='demandes_assignees',
        verbose_name="Commercial assigné"
    )
    assigned_to_operations = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='demandes_operations',
        verbose_name="Chargé des opérations assigné"
    )
    parent_demande = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='interventions_generees',
        verbose_name="Demande d'abonnement parente"
    )

    # Identification & Matching Logic
    ID_NOUVELLE = 'nouvelle'
    ID_EXISTANT = 'existant_valide'
    ID_VERIF_REQUISE = 'verification_requise'
    ID_STATUT_CHOICES = [
        (ID_NOUVELLE, 'Nouvelle'),
        (ID_EXISTANT, 'Client existe déjà'),
        (ID_VERIF_REQUISE, 'Vérification requise'),
    ]
    identification_statut = models.CharField(
        max_length=30, 
        choices=ID_STATUT_CHOICES, 
        default=ID_NOUVELLE,
        verbose_name="Statut d'identification"
    )
    potential_duplicate_client = models.ForeignKey(
        Client, 
        on_delete=models.SET_NULL, 
        null=True, blank=True, 
        related_name='demandes_suspectes',
        verbose_name="Client potentiel (doublon)"
    )

    # Raw form data from website (JSON)
    formulaire_data = models.JSONField(default=dict, blank=True)

    # Confirmation avant opération
    cao = models.CharField(
        max_length=20,
        default='non',
        choices=[('non', 'Non'), ('oui', 'Oui'), ('reporte', 'Reporté')],
        verbose_name="Confirmation avant opération"
    )
    
    # Gestion des parts
    part_agence = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Part agence")
    parts_repartition = models.JSONField(default=list, blank=True, verbose_name="Répartition des parts")

    # Profils envoyés pour cette demande
    profils_envoyes = models.ManyToManyField(
        'agents.Agent',
        blank=True,
        related_name='demandes_proposees',
        verbose_name='Profils envoyés'
    )

    # Notes
    note_commercial = models.TextField(blank=True)
    note_operationnel = models.TextField(blank=True)
    avis_annulation = models.TextField(blank=True)

    # Clé d'idempotence (V6 RC3 — empêche tout doublon en cas de double-clic ou relance)
    idempotency_key = models.CharField(
        max_length=128,
        null=True,
        blank=True,
        unique=True,
        db_index=True,
        verbose_name="Clé d'idempotence",
    )
    idempotency_payload_hash = models.CharField(
        max_length=64,
        blank=True,
        default='',
        verbose_name="Empreinte payload idempotence",
    )
    request_id = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        unique=True,
        db_index=True,
        verbose_name="Identifiant requête opaque",
    )
    event_id = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        unique=True,
        db_index=True,
        verbose_name="Identifiant événement tracking",
    )

    # Provenance marketing (tracking.md — source classifiée, campagne, 1re/dernière source, IDs techniques non publics)
    marketing_attribution = models.JSONField(
        default=dict,
        blank=True,
        verbose_name="Provenance marketing",
    )

    # Meta
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def reste_a_payer(self):
        """Calcule automatiquement le reste à payer."""
        if not self.prix:
            return 0
        if self.mode_paiement == self.VIREMENT_ESPECES:
            if isinstance(self.formulaire_data, dict):
                me = self.formulaire_data.get('montant_especes')
                if me is None:
                    me = (self.formulaire_data.get('facturation') or {}).get('montant_especes')
                if me is not None and me != '':
                    try:
                        from decimal import Decimal
                        return Decimal(str(me))
                    except Exception:
                        pass
            avance = self.avance_paiement or 0
            return max(0, self.prix - avance)
        if self.statut_paiement == self.NON_PAYE:
            return self.prix
        if self.statut_paiement == self.INTEGRAL:
            return 0
        if self.statut_paiement in [self.ACOMPTE, self.PARTIEL]:
            avance = self.avance_paiement or 0
            return max(0, self.prix - avance)
        return self.prix

    def devis_numero(self):
        """Numéro de devis officiel, aligné sur le PDF (buildDevisNumber côté frontend) :
        DEV-{année}-{id sur 4 chiffres}."""
        from django.utils import timezone
        return f"DEV-{timezone.now().year}-{self.id:04d}"

    def requires_devis_validation(self):
        """Déclencheurs « En attente validation » (brief) : fin de chantier > 5 000 DH,
        post-sinistre grave, remise manuelle, déchets > 500 kg."""
        form = self.formulaire_data or {}
        service = (self.service or '').lower()

        def _num(*keys):
            for k in keys:
                v = form.get(k)
                if v not in (None, ''):
                    try:
                        return float(str(v).replace(' ', '').replace(',', '.'))
                    except (ValueError, TypeError):
                        continue
            return 0

        total = float(self.prix) if self.prix else _num('total', 'total_ht', 'montant_total', 'montant', 'prix')

        if ('fin de chantier' in service or 'fin chantier' in service) and total > 5000:
            return True
        if 'sinistre' in service:
            niveau = str(form.get('niveau') or form.get('gravite') or '').lower()
            if 'grave' in niveau:
                return True
        if _num('reduction', 'reduction_montant') > 0:
            return True
        if _num('poids_dechets', 'dechets_kg') > 500:
            return True
        return False

    def apply_devis_auto_validation(self):
        """Escalade brouillon -> en_attente_validation si un déclencheur s'applique.
        N'altère jamais un statut déjà avancé (validé / envoyé / accepté / refusé)."""
        if (self.is_devis
                and self.devis_statut == self.DEVIS_BROUILLON
                and self.requires_devis_validation()):
            self.devis_statut = self.DEVIS_EN_ATTENTE_VALIDATION
            return True
        return False

    def save(self, *args, **kwargs):
        if self.cao is True or self.cao == 'True':
            self.cao = 'oui'
        elif self.cao is False or self.cao == 'False' or not self.cao:
            self.cao = 'non'

        if isinstance(self.formulaire_data, dict):
            form = self.formulaire_data
            dev_val = form.get('montant_devis') or form.get('montant_devis_base') or form.get('devis_total_base') or form.get('mensuel_base')
            if self.montant_devis is None and dev_val is not None:
                try:
                    self.montant_devis = float(str(dev_val).replace(' ', '').replace(',', '.'))
                except (ValueError, TypeError):
                    pass
            fac_val = form.get('montant_facture') or form.get('total_ttc') or form.get('montant_ttc')
            if self.montant_facture is None and fac_val is not None:
                try:
                    self.montant_facture = float(str(fac_val).replace(' ', '').replace(',', '.'))
                except (ValueError, TypeError):
                    pass

        if self.montant_devis is None and self.prix is not None:
            self.montant_devis = self.prix

        from .tracking_v6 import generate_event_id, generate_opaque_request_id
        if not self.request_id:
            self.request_id = generate_opaque_request_id("dem")
        if not self.event_id:
            self.event_id = generate_event_id()

        super().save(*args, **kwargs)

    class Meta:
        verbose_name = 'Demande'
        verbose_name_plural = 'Demandes'
        ordering = ['-created_at']

    def __str__(self):
        client_name = self.client.display_name if self.client else "Sans client"
        return f"[{self.get_statut_display()}] {self.service} — {client_name}"


class SubscriptionPlanning(models.Model):
    STATUS_CHOICES = [
        ('en_cours', 'En cours'),
        ('termine', 'Terminé'),
    ]
    
    demande = models.OneToOneField(Demande, on_delete=models.CASCADE, related_name='planning')
    jours_intervention = models.JSONField(default=list)  # ["lundi", "mercredi", "vendredi"]
    semaines = models.JSONField(default=list, blank=True)  # Detailed list of weeks with days and times
    heure_debut = models.TimeField(null=True, blank=True)
    heure_fin = models.TimeField(null=True, blank=True)
    date_debut = models.DateField()
    date_fin = models.DateField(null=True, blank=True)
    statut = models.CharField(max_length=20, choices=STATUS_CHOICES, default='en_cours')
    notes = models.TextField(blank=True)
    notification_sent_dates = models.JSONField(default=list)  # Track sent notifications (dates as YYYY-MM-DD)
    nombre_passages_mois = models.IntegerField(default=0, help_text="Nombre de passages planifiés pour le mois en cours (calculé côté frontend)")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Planning d'abonnement"
        verbose_name_plural = "Plannings d'abonnement"

    def __str__(self):
        return f"Planning — {self.demande}"


class AppNotification(models.Model):
    TYPE_CHOICES = [
        ('rappel_intervention', 'Rappel intervention'),
        ('info', 'Information'),
        ('airbnb_commande', 'Airbnb — Commande'),
        ('airbnb_tdb', 'Airbnb — Tableau de bord'),
        ('airbnb_ecart_linge', 'Airbnb — Écart linge'),
        ('airbnb_incident', 'Airbnb — Incident / Objet trouvé'),
        ('airbnb_facture', 'Airbnb — Facturation'),
        ('airbnb_suspension', 'Airbnb — Suspension'),
        ('airbnb_tarif', 'Airbnb — Grille tarifaire'),
        ('airbnb_seuil', 'Airbnb — Seuil conciergerie'),
    ]
    type = models.CharField(max_length=50, choices=TYPE_CHOICES)
    title = models.CharField(max_length=255)
    message = models.TextField()
    demande = models.ForeignKey(Demande, on_delete=models.CASCADE, null=True, blank=True)
    commande_airbnb = models.ForeignKey(
        'airbnb.CommandeAirbnb',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='notifications',
    )
    target_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='app_notifications',
    )
    lien_url = models.CharField(max_length=255, blank=True, default='')
    is_read = models.BooleanField(default=False)
    target_roles = models.JSONField(default=list)  # ["operations", "admin"]
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Notification'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.title} ({self.created_at.strftime('%d/%m/%Y')})"


class NRPLog(models.Model):
    """Log des appels sans réponse du client."""
    demande = models.ForeignKey(Demande, on_delete=models.CASCADE, related_name='nrp_logs')
    commercial = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True
    )
    date = models.DateTimeField(auto_now_add=True)
    notes = models.TextField(blank=True)

    class Meta:
        verbose_name = 'NRP'
        verbose_name_plural = 'NRPs'
        ordering = ['-date']

    def __str__(self):
        return f"NRP — {self.demande} ({self.date.strftime('%d/%m/%Y')})"


class Document(models.Model):
    DEVIS = 'devis'
    PNG = 'png'
    FACTURE = 'facture'
    AUTRE = 'autre'
    TYPE_CHOICES = [
        (DEVIS, 'Devis PDF'),
        (PNG, 'Récapitulatif PNG'),
        (FACTURE, 'Facture'),
        (AUTRE, 'Autre'),
    ]

    demande = models.ForeignKey(Demande, on_delete=models.CASCADE, related_name='documents')
    type_document = models.CharField(max_length=20, choices=TYPE_CHOICES, default=AUTRE)
    fichier = models.FileField(upload_to='documents/%Y/%m/')
    nom = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True
    )

    class Meta:
        verbose_name = 'Document'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.get_type_document_display()} — {self.demande}"


class AuditLog(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True
    )
    action = models.CharField(max_length=200)
    model_name = models.CharField(max_length=100)
    object_id = models.PositiveBigIntegerField(null=True, blank=True)
    extra_data = models.JSONField(default=dict, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Journal d\'audit'
        verbose_name_plural = 'Journal d\'audit'
        ordering = ['-timestamp']

    def __str__(self):
        return f"{self.action} — {self.model_name} #{self.object_id}"


class ProfilShare(models.Model):
    """Lien unique généré pour partager une fiche de mission minimale pour une demande (CNDP-08)."""
    import uuid
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True, editable=False)
    demande = models.ForeignKey(Demande, on_delete=models.CASCADE, related_name='shares')
    agent = models.ForeignKey('agents.Agent', on_delete=models.CASCADE, related_name='shares')
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    revoked_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    ENDED_DEMANDE_STATUTS = frozenset({'terminee', 'termine', 'annulee', 'annule', 'refusee', 'refuse'})

    class Meta:
        verbose_name = 'Partage de profil'
        ordering = ['-created_at']

    def is_active(self) -> bool:
        """Retourne False dès fin/annulation de mission, expiration, révocation ou désactivation de l'agent."""
        now = timezone.now()
        if self.revoked_at is not None:
            return False
        if self.expires_at is not None and now >= self.expires_at:
            return False
        if self.agent.is_archived or self.agent.statut == 'desactive':
            return False
        demande_statut = (getattr(self.demande, 'statut', '') or '').strip().lower()
        if demande_statut in self.ENDED_DEMANDE_STATUTS:
            return False
        return True

    def revoke(self):
        if self.revoked_at is None:
            self.revoked_at = timezone.now()
            self.save(update_fields=['revoked_at'])

    def __str__(self):
        return f"Partage {self.agent} pour {self.demande}"


from django.db.models.signals import pre_save, post_save
from django.dispatch import receiver
from config.middleware import get_current_user

@receiver(pre_save, sender=Demande)
def log_demande_changes(sender, instance, **kwargs):
    if not instance.pk:
        return

    try:
        old_instance = Demande.objects.get(pk=instance.pk)
    except Demande.DoesNotExist:
        return

    client = instance.client or old_instance.client
    if not client:
        return

    from clients.models import ClientActionLog
    current_user = get_current_user()

    # Check for changes in facturation
    old_fact = (old_instance.formulaire_data or {}).get('facturation', {}) if isinstance(old_instance.formulaire_data, dict) else {}
    new_fact = (instance.formulaire_data or {}).get('facturation', {}) if isinstance(instance.formulaire_data, dict) else {}

    old_statut_ui = old_fact.get('statut_paiement_ui') or old_instance.formulaire_data.get('statut_paiement_ui') if isinstance(old_instance.formulaire_data, dict) else None
    new_statut_ui = new_fact.get('statut_paiement_ui') or instance.formulaire_data.get('statut_paiement_ui') if isinstance(instance.formulaire_data, dict) else None

    if not old_statut_ui:
        old_statut_ui = getattr(old_instance, 'statut_paiement_ui', None)
    if not new_statut_ui:
        new_statut_ui = getattr(instance, 'statut_paiement_ui', None)

    old_annule = old_fact.get('facturation_annulee', False)
    new_annule = new_fact.get('facturation_annulee', False)

    paiement_ui_map = {
        'non_confirme': 'Non confirmé',
        'paiement_en_attente': 'Paiement en attente',
        'agence_payee_client': 'Agence payé / Client',
        'profil_paye_client': 'Profil payé / Client',
        'commercial_paye_client': 'Commercial payé / client',
        'paye': 'Payé',
        'paiement_partiel': 'Paiement partiel',
        'facturation_annulee': 'Annulé',
    }

    # 1. Facturation annulée
    if new_annule and not old_annule:
        raison = new_fact.get('annulation_raison') or instance.formulaire_data.get('annulation_raison') or 'Non spécifiée'
        profil_paye = new_fact.get('profil_sera_paye') or instance.formulaire_data.get('profil_sera_paye') or False
        montant_profil = new_fact.get('montant_profil_annulation') or instance.formulaire_data.get('montant_profil_annulation') or 0
        
        details_str = f"Raison : {raison} | "
        if profil_paye:
            details_str += f"Profil payé : {montant_profil} MAD"
        else:
            details_str += "Profil non payé"
            
        ClientActionLog.objects.create(
            client=client,
            action="Facturation annulée",
            details=details_str,
            user=current_user
        )
    # 2. Modification du statut paiement
    elif new_statut_ui != old_statut_ui and new_statut_ui:
        old_lbl = paiement_ui_map.get(old_statut_ui, old_statut_ui or 'Non défini')
        new_lbl = paiement_ui_map.get(new_statut_ui, new_statut_ui)
        ClientActionLog.objects.create(
            client=client,
            action="Modification du besoin",
            details=f"Statut paiement : {old_lbl} → {new_lbl}",
            user=current_user
        )
    # 3. Modification du statut de la demande
    elif instance.statut != old_instance.statut:
        status_label_map = {
            'en_attente': 'Nouveau besoin',
            'en_cours': 'Client à appeler',
            'pres_confirmee': 'Prestation confirmée',
            'pres_en_cours': 'Prestation en cours',
            'pres_a_confirmer': 'Prestation terminée (À confirmer)',
            'pres_terminee': 'Prestation terminée',
            'termine': 'Terminé',
            'annule': 'Annulé',
        }
        old_lbl = status_label_map.get(old_instance.statut, old_instance.statut)
        new_lbl = status_label_map.get(instance.statut, instance.statut)
        
        ClientActionLog.objects.create(
            client=client,
            action=f"Statut passé à « {new_lbl} »",
            details=f"Statut demande : {old_lbl} → {new_lbl}",
            user=current_user
        )

        from django.utils import timezone
        if not isinstance(instance.formulaire_data, dict):
            instance.formulaire_data = {}
        history = instance.formulaire_data.setdefault('workflow_history', [])
        user_display = (
            getattr(current_user, 'full_name', '') or 
            getattr(current_user, 'username', '') or 
            'Système'
        ) if current_user else 'Système'
        history.append({
            'from_statut': old_instance.statut,
            'to_statut': instance.statut,
            'label': new_lbl,
            'user': user_display,
            'timestamp': timezone.localtime(timezone.now()).isoformat(),
        })

@receiver(post_save, sender=Demande)
def log_demande_creation(sender, instance, created, **kwargs):
    if created and instance.client:
        from clients.models import ClientActionLog
        ClientActionLog.objects.create(
            client=instance.client,
            action="Nouveau besoin créé",
            details=f"Service : {instance.service} | Tarif : {instance.prix or 'À définir'} MAD",
            user=get_current_user()
        )


@receiver(pre_save, sender=Demande)
def handle_demande_cancellation(sender, instance, **kwargs):
    if getattr(instance, '_only_cancel_intervention', False):
        return

    is_cancelled = False
    if not instance.pk:
        if instance.statut == Demande.ANNULE:
            is_cancelled = True
    else:
        try:
            old_instance = Demande.objects.get(pk=instance.pk)
            if instance.statut == Demande.ANNULE and old_instance.statut != Demande.ANNULE:
                is_cancelled = True
        except Demande.DoesNotExist:
            pass

    if is_cancelled:
        new_fact = instance.formulaire_data.get('facturation', {}) if isinstance(instance.formulaire_data, dict) else {}
        is_explicit_fact_cancel = isinstance(new_fact, dict) and new_fact.get('facturation_annulee') is True

        instance.prix = 0
        instance.part_agence = 0
        instance.parts_repartition = []
        instance.statut_paiement = Demande.FACTURATION_ANNULEE

        if not isinstance(instance.formulaire_data, dict):
            instance.formulaire_data = {}

        fact = instance.formulaire_data.get('facturation', {})
        if not isinstance(fact, dict):
            fact = {}

        fact['montant_ht'] = 0
        fact['total'] = 0
        fact['total_ht'] = 0
        fact['total_ttc'] = 0
        fact['montant_verse'] = 0
        fact['part_agence'] = 0
        fact['montant_agence_doit_profil'] = 0
        fact['montant_profil_doit_agence'] = 0
        fact['parts_repartition'] = []
        
        if is_explicit_fact_cancel:
            fact['statut_paiement_ui'] = 'facturation_annulee'
            fact['facturation_annulee'] = True
        else:
            fact['statut_paiement_ui'] = 'annule'
            fact['facturation_annulee'] = False
            fact['profil_sera_paye'] = False
            fact['montant_profil_annulation'] = 0

        instance.formulaire_data['facturation'] = fact
        instance.formulaire_data['statut_paiement_ui'] = fact['statut_paiement_ui']


@receiver(post_save, sender=Demande)
def cancel_related_missions(sender, instance, **kwargs):
    if instance.statut == Demande.ANNULE:
        from missions.models import Mission
        if getattr(instance, '_only_cancel_intervention', False):
            Mission.objects.filter(demande=instance).update(
                statut=Mission.ANNULEE
            )
        else:
            Mission.objects.filter(demande=instance).update(
                statut=Mission.ANNULEE,
                montant_paye=0,
                montant_encaisse_profil=0,
                paiement_client_statut=Mission.PAIEMENT_ANNULE,
                part_profil_versee=False,
                part_agence_reversee=False,
                profil_sera_paye=False,
                montant_profil_annulation=0,
                montant_agence_doit_profil=0,
                montant_profil_doit_agence=0
            )




class FeteReligieuse(models.Model):
    """Calendrier des fêtes religieuses — saisie annuelle par l'admin (Section 4.2 du brief).

    Les dates des fêtes islamiques varient chaque année (calendrier hégirien).
    Règle de suspension : `jours_avant` avant + `jours_apres` après la date.
    Impact : passages annulés/reportés + notification automatique client & chargée de clientèle.
    """
    AID_KEBIR = 'aid_kebir'
    AID_FITR = 'aid_fitr'
    MAWLID = 'mawlid'
    TYPE_CHOICES = [
        (AID_KEBIR, 'Aïd el Kébir'),
        (AID_FITR, 'Aïd el Fitr'),
        (MAWLID, 'Mawlid Ennabawi'),
    ]

    type = models.CharField(max_length=100, verbose_name="Fête")
    date = models.DateField(verbose_name="Date de la fête")
    annee = models.IntegerField(verbose_name="Année")
    jours_avant = models.PositiveIntegerField(default=1, verbose_name="Jours suspendus avant")
    jours_apres = models.PositiveIntegerField(default=2, verbose_name="Jours suspendus après")
    majoration_pourcentage = models.PositiveIntegerField(default=0, verbose_name="Majoration (%)", help_text="Pourcentage de majoration appliqué lors d'une réservation sur cette date")
    actif = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Fête religieuse"
        verbose_name_plural = "Fêtes religieuses"
        unique_together = ('type', 'annee')
        ordering = ['date']

    def __str__(self):
        return f"{self.get_type_display()} — {self.date}"

    def get_type_display(self):
        mapping = dict(self.TYPE_CHOICES)
        return mapping.get(self.type, self.type)

    @property
    def debut_suspension(self):
        return self.date - timedelta(days=self.jours_avant)

    @property
    def fin_suspension(self):
        return self.date + timedelta(days=self.jours_apres)

    def couvre(self, d):
        """La période de suspension (avant/après) couvre-t-elle la date d ?"""
        return self.debut_suspension <= d <= self.fin_suspension

    @classmethod
    def suspension_pour(cls, d):
        """Renvoie la fête dont la période de suspension couvre la date d, sinon None.
        Gère le chevauchement d'année (fête en tout début / toute fin d'année)."""
        for annee in (d.year, d.year - 1, d.year + 1):
            for f in cls.objects.filter(actif=True, annee=annee):
                if f.couvre(d):
                    return f
        return None


class ContactLead(models.Model):
    """Prise de contact / demande de devis rapide issue du site web, séparée des Demandes qualifiées."""
    NOUVEAU = 'nouveau'
    CONTACTE = 'contacte'
    QUALIFIE = 'qualifie'
    CONVERTI = 'converti'
    ARCHIVE = 'archive'
    STATUT_CHOICES = [
        (NOUVEAU, 'Nouveau'),
        (CONTACTE, 'Contacté'),
        (QUALIFIE, 'Qualifié'),
        (CONVERTI, 'Converti en demande'),
        (ARCHIVE, 'Archivé / Sans suite'),
    ]

    ENTREPRISE = 'entreprise'
    PARTICULIER = 'particulier'
    SAV = 'sav'
    CANDIDAT = 'candidat'
    SEGMENT_CHOICES = [
        (ENTREPRISE, 'Entreprise'),
        (PARTICULIER, 'Particulier'),
        (SAV, 'Client existant / SAV'),
        (CANDIDAT, 'Candidat / Recrutement'),
    ]

    CHANNEL_B2B_MODAL = 'b2b_quote_modal'
    CHANNEL_CONTACT_FORM = 'contact_form'
    CHANNEL_SAV = 'sav_form'
    CHANNEL_RECRUITMENT = 'recruitment_form'
    CHANNEL_AIRBNB = 'airbnb_form'
    CHANNEL_OTHER = 'other'
    CHANNEL_CHOICES = [
        (CHANNEL_B2B_MODAL, 'Modale Devis Entreprise'),
        (CHANNEL_CONTACT_FORM, 'Formulaire Contact'),
        (CHANNEL_SAV, 'Service Client / SAV'),
        (CHANNEL_RECRUITMENT, 'Candidature Recrutement'),
        (CHANNEL_AIRBNB, 'Demande Airbnb'),
        (CHANNEL_OTHER, 'Autre'),
    ]

    segment = models.CharField(max_length=20, choices=SEGMENT_CHOICES, default=ENTREPRISE)
    channel = models.CharField(max_length=40, choices=CHANNEL_CHOICES, default=CHANNEL_B2B_MODAL)
    entity_name = models.CharField(max_length=255)
    contact_name = models.CharField(max_length=255, blank=True, default='')
    phone = models.CharField(max_length=50)
    email = models.EmailField(blank=True, default='')
    city = models.CharField(max_length=150, blank=True, default='')
    service = models.CharField(max_length=150, blank=True, default='')
    secteur_activite = models.CharField(
        max_length=120,
        blank=True,
        default='',
        db_index=True,
        verbose_name="Secteur d'activité",
    )
    mode_contact_prefere = models.CharField(
        max_length=40,
        blank=True,
        default='',
        db_index=True,
        verbose_name="Mode de contact préféré",
    )
    booking_reference = models.CharField(
        max_length=80,
        blank=True,
        default='',
        verbose_name="Référence de réservation (SAV)",
    )
    notes = models.TextField(blank=True, default='')
    idempotency_key = models.CharField(
        max_length=128,
        null=True,
        blank=True,
        unique=True,
        db_index=True,
        verbose_name="Clé d'idempotence",
    )
    idempotency_payload_hash = models.CharField(
        max_length=64,
        blank=True,
        default='',
        verbose_name="Empreinte payload idempotence",
    )
    request_id = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        unique=True,
        db_index=True,
        verbose_name="Identifiant requête opaque",
    )
    event_id = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        unique=True,
        db_index=True,
        verbose_name="Identifiant événement tracking",
    )

    statut = models.CharField(max_length=30, choices=STATUT_CHOICES, default=NOUVEAU, db_index=True)
    commercial_notes = models.TextField(blank=True, default='')

    source_page = models.CharField(max_length=150, blank=True, default='')
    landing_url = models.CharField(max_length=500, blank=True, default='')
    referrer = models.CharField(max_length=500, blank=True, default='')
    utm_source = models.CharField(max_length=150, blank=True, default='')
    utm_medium = models.CharField(max_length=150, blank=True, default='')
    utm_campaign = models.CharField(max_length=150, blank=True, default='')
    utm_content = models.CharField(max_length=150, blank=True, default='')
    utm_term = models.CharField(max_length=150, blank=True, default='')
    gclid = models.CharField(max_length=255, blank=True, default='')
    gbraid = models.CharField(max_length=255, blank=True, default='')
    wbraid = models.CharField(max_length=255, blank=True, default='')
    fbclid = models.CharField(max_length=255, blank=True, default='')
    marketing_attribution = models.JSONField(default=dict, blank=True, verbose_name="Provenance marketing")

    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='assigned_contact_leads',
    )
    converted_demande = models.ForeignKey(
        Demande,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='source_leads',
    )
    converted_at = models.DateTimeField(null=True, blank=True)
    converted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='converted_contact_leads',
    )

    # CNDP-05 / CNDP-06 / CNDP-07 : preuves de consentement recrutement & échéance de conservation fixe (sans redémarrage auto)
    consent_application = models.BooleanField(default=False, verbose_name="Accord traitement candidature")
    consent_future_missions = models.BooleanField(default=False, verbose_name="Accord futures missions (2 ans max hors CV)")
    consent_language = models.CharField(max_length=16, blank=True, default='', verbose_name="Langue du consentement (fr/ary)")
    consent_policy_version = models.CharField(max_length=64, blank=True, default='', verbose_name="Version texte consentement")
    consent_captured_at = models.DateTimeField(null=True, blank=True, verbose_name="Horodatage consentement")
    consent_withdrawn_at = models.DateTimeField(null=True, blank=True, verbose_name="Horodatage retrait consentement")
    closed_at = models.DateTimeField(null=True, blank=True, verbose_name="Date de clôture du dossier")
    retention_delete_after = models.DateTimeField(null=True, blank=True, db_index=True, verbose_name="Échéance suppression CNDP")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Lead / Contact'
        verbose_name_plural = 'Leads & Contacts'

    @property
    def is_commercial_lead(self) -> bool:
        """Retourne False pour les candidatures recrutement et demandes SAV (hors acquisition commerciale)."""
        return (
            self.segment not in (self.CANDIDAT, self.SAV)
            and self.channel not in (self.CHANNEL_RECRUITMENT, self.CHANNEL_SAV)
        )

    def save(self, *args, **kwargs):
        from datetime import timedelta
        from .tracking_v6 import generate_event_id, generate_opaque_request_id
        if not self.request_id:
            self.request_id = generate_opaque_request_id("lead")
        if self.is_commercial_lead and not self.event_id:
            self.event_id = generate_event_id()
        elif not self.is_commercial_lead:
            # CNDP-05 / CNDP-12 : aucune donnée publicitaire sur candidatures RH ni SAV
            self.event_id = None
            self.gclid = ''
            self.gbraid = ''
            self.wbraid = ''
            self.fbclid = ''
            self.marketing_attribution = {}

        # CNDP-07 : borne fixe 2 ans (730 j) à compter du dépôt pour candidatures avec accord futur (0 redémarrage auto)
        if self.segment == self.CANDIDAT:
            if self.statut == self.ARCHIVE and self.closed_at is None:
                self.closed_at = timezone.now()
            base_dt = self.created_at or self.consent_captured_at or timezone.now()
            if self.consent_future_missions and self.consent_withdrawn_at is None:
                max_deadline = base_dt + timedelta(days=730)
                if self.retention_delete_after is None or self.retention_delete_after > max_deadline:
                    self.retention_delete_after = max_deadline
            elif self.closed_at is not None or self.consent_withdrawn_at is not None:
                self.retention_delete_after = self.closed_at or self.consent_withdrawn_at or timezone.now()

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.entity_name} — {self.service or self.get_channel_display()} ({self.get_statut_display()})"


class PrivateAttachment(models.Model):
    """
    Pièce jointe privée soumise via un formulaire (Chantier, Post-sinistre, CV Recrutement, Contact).
    Stockage strictement privé sous `private_uploads/...` (aucune URL publique),
    nommage aléatoire UUID, contrôle MIME réel, scan antivirus et date d'expiration.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    form_type = models.CharField(max_length=40, db_index=True)
    storage_backend = models.CharField(
        max_length=40,
        default='default',
        db_index=True,
        help_text="Backend de stockage effectif ('default' ou 'vercel_blob_cdg1').",
    )
    storage_path = models.CharField(max_length=500, unique=True)
    original_name = models.CharField(max_length=200)
    mime_type = models.CharField(max_length=120)
    size_bytes = models.PositiveIntegerField()
    scan_status = models.CharField(max_length=30, default='clean')
    scan_engine = models.CharField(max_length=60, blank=True, default='')

    demande = models.ForeignKey(
        Demande,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='private_attachments',
    )
    contact_lead = models.ForeignKey(
        ContactLead,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='private_attachments',
    )

    litigation_hold = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="Gel litige isolé (exception purge 90 j / 180 j)",
    )
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Pièce jointe privée'
        verbose_name_plural = 'Pièces jointes privées'

    def save(self, *args, **kwargs):
        from datetime import timedelta
        # CNDP-07 / CNDP-10 : plafond strict sans prolongation automatique (CV <= 180 j, devis/SAV <= 90 j)
        base_dt = self.created_at or timezone.now()
        max_days = 180 if self.form_type == 'recrutement' else 90
        ceiling = base_dt + timedelta(days=max_days)
        if not self.expires_at or self.expires_at > ceiling:
            self.expires_at = ceiling
        super().save(*args, **kwargs)

    def __str__(self):
        return f"[{self.form_type}] {self.original_name} ({self.id})"


class DataErasureRegistry(models.Model):
    """
    Registre non nominatif (0 PII) des suppressions CNDP (CNDP-14) :
    permet de vérifier et d'empêcher la réapparition d'un dossier effacé après restauration d'une sauvegarde.
    """
    entity_type = models.CharField(max_length=40, db_index=True)
    entity_id = models.CharField(max_length=64, db_index=True)
    subject_hash = models.CharField(max_length=64, blank=True, default='', db_index=True)
    reason = models.CharField(max_length=64, default='cndp_erasure_request')
    erased_at = models.DateTimeField(auto_now_add=True, db_index=True)
    notes = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['-erased_at']
        verbose_name = 'Registre de suppression CNDP'
        verbose_name_plural = 'Registre de suppressions CNDP'
        unique_together = [('entity_type', 'entity_id')]

    def __str__(self):
        return f"{self.entity_type}#{self.entity_id} ({self.reason})"


class BusinessEvent(models.Model):
    """
    Événement métier durable et immuable (Avenant RC3 Tracking V1.0 — TR-20).
    Créé dans la même transaction atomique que l'entité source (Demande, ContactLead, etc.).
    Ne stocke jamais de PII brute ni de secrets.
    """
    event_id = models.CharField(max_length=64, primary_key=True)
    event_type = models.CharField(max_length=64, db_index=True)
    entity_namespace = models.CharField(max_length=32)
    entity_id = models.CharField(max_length=64)
    transition_key = models.CharField(max_length=64)
    occurred_at = models.DateTimeField(db_index=True)
    request_id = models.CharField(max_length=64, blank=True, default='', db_index=True)
    schema_version = models.CharField(max_length=16, default='1.0')
    attribution_snapshot = models.JSONField(default=dict, blank=True)
    eligibility = models.BooleanField(default=True)
    consent_granted = models.BooleanField(default=False)
    consent_reference = models.CharField(max_length=128, blank=True, default='', db_index=True)
    consent_revoked_at = models.DateTimeField(null=True, blank=True)
    environment = models.CharField(max_length=16, default='test')
    payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-occurred_at']
        verbose_name = 'Événement métier (Tracking)'
        verbose_name_plural = 'Événements métier (Tracking)'
        constraints = [
            models.UniqueConstraint(
                fields=['entity_namespace', 'entity_id', 'transition_key'],
                name='uniq_business_event_entity_transition',
            ),
        ]

    def __str__(self):
        return f"{self.event_type} [{self.entity_namespace}:{self.entity_id}] ({self.event_id})"


class OutboxDelivery(models.Model):
    """
    File de livraison transactionnelle Outbox vers les régies CAPI (TR-20 à TR-23).
    Une livraison par (event_id, destination, destination_action) avec routage figé.
    """
    DEST_GOOGLE = 'google'
    DEST_META = 'meta'
    DEST_OPENAI = 'openai'
    DESTINATION_CHOICES = [
        (DEST_GOOGLE, 'Google Data Manager'),
        (DEST_META, 'Meta CAPI'),
        (DEST_OPENAI, 'OpenAI CAPI'),
    ]

    STATUS_PENDING = 'pending'
    STATUS_PROCESSING = 'processing'
    STATUS_RETRY = 'retry'
    STATUS_ACCEPTED = 'accepted'
    STATUS_CONFIRMED = 'confirmed'
    STATUS_BLOCKED = 'blocked'
    STATUS_FAILED = 'failed'
    STATUS_EXPIRED = 'expired'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'En attente'),
        (STATUS_PROCESSING, 'En cours (lease)'),
        (STATUS_RETRY, 'Nouvelle tentative planifiée'),
        (STATUS_ACCEPTED, 'Accepté par la régie'),
        (STATUS_CONFIRMED, 'Confirmé (diagnostics)'),
        (STATUS_BLOCKED, 'Bloqué (consentement/flag)'),
        (STATUS_FAILED, 'Échec définitif'),
        (STATUS_EXPIRED, 'Fenêtre expirée'),
    ]

    delivery_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(
        BusinessEvent,
        on_delete=models.CASCADE,
        related_name='deliveries',
    )
    destination = models.CharField(max_length=32, choices=DESTINATION_CHOICES, db_index=True)
    destination_action = models.CharField(max_length=128)
    routing_mode = models.CharField(max_length=32, default='hybrid')
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
        db_index=True,
    )
    attempt_count = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=8)
    next_retry_at = models.DateTimeField(db_index=True)
    lease_until = models.DateTimeField(null=True, blank=True, db_index=True)
    worker_id = models.CharField(max_length=64, blank=True, default='')
    last_error_code = models.CharField(max_length=64, blank=True, default='')
    last_error_message = models.CharField(max_length=255, blank=True, default='')
    provider_request_id = models.CharField(max_length=128, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ['next_retry_at', 'created_at']
        verbose_name = 'Livraison Outbox CAPI'
        verbose_name_plural = 'Livraisons Outbox CAPI'
        constraints = [
            models.UniqueConstraint(
                fields=['event', 'destination', 'destination_action'],
                name='uniq_outbox_event_dest_action',
            ),
        ]
        indexes = [
            models.Index(fields=['status', 'next_retry_at'], name='idx_outbox_status_retry'),
        ]

    def __str__(self):
        return f"{self.destination}:{self.destination_action} [{self.status}] ({self.delivery_id})"


@receiver(pre_save, sender=Demande)
def sync_commercial_on_demande_update(sender, instance, **kwargs):
    if not instance.pk:
        return
    try:
        old_instance = Demande.objects.get(pk=instance.pk)
    except Demande.DoesNotExist:
        return
    
    if instance.assigned_to != old_instance.assigned_to:
        client = instance.client
        if client:
            client.assigned_commercial = instance.assigned_to
            client.save(update_fields=['assigned_commercial'])
            client.demandes.exclude(pk=instance.pk).update(assigned_to=instance.assigned_to)


@receiver(post_save, sender=Demande)
def sync_commercial_on_demande_creation(sender, instance, created, **kwargs):
    if created and instance.created_by and instance.client:
        client = instance.client
        client.assigned_commercial = instance.created_by
        client.save(update_fields=['assigned_commercial'])
        client.demandes.exclude(pk=instance.pk).update(assigned_to=instance.created_by)
