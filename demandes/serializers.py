import datetime
from django.core.files.uploadedfile import UploadedFile
from rest_framework import serializers
from agencemenage.validators import validate_uploaded_document
from .models import Demande, NRPLog, Document, AuditLog, ProfilShare, SubscriptionPlanning, AppNotification, FeteReligieuse, ContactLead, PrivateAttachment
from django.conf import settings
from .utils.whatsapp import WhatsAppService
from .utils.document_helpers import generate_demande_document
from .constants import get_segment_from_service
from clients.serializers import ClientListSerializer
from accounts.serializers import UserSerializer
from agents.serializers import AgentListSerializer


class CAOField(serializers.Field):
    def to_representation(self, value):
        if value in [True, 'True', 'oui']:
            return True
        if value in [False, 'False', 'non']:
            return False
        return value

    def to_internal_value(self, data):
        if data is True or data == 'true' or data == True:
            return 'oui'
        if data is False or data == 'false' or data == False:
            return 'non'
        return data


class DocumentSerializer(serializers.ModelSerializer):
    # URL sécurisée qui n'expose JAMAIS le chemin réel du fichier
    download_url = serializers.SerializerMethodField()
    # URL publique accessible sans auth (pour WhatsApp, partage externe)
    public_media_url = serializers.SerializerMethodField()

    class Meta:
        model = Document
        fields = ['id', 'demande', 'type_document', 'fichier', 'nom', 'created_at', 'created_by', 'download_url', 'public_media_url']
        read_only_fields = ['created_at', 'created_by', 'download_url', 'public_media_url']

    def validate_fichier(self, value):
        if isinstance(value, UploadedFile):
            return validate_uploaded_document(value)
        return value

    def get_download_url(self, obj):
        """Retourne l'URL de téléchargement sécurisé sans exposer le chemin physique."""
        if not obj.fichier:
            return None
        return f'/api/demandes/{obj.demande_id}/download/{obj.id}/'

    def get_public_media_url(self, obj):
        """Retourne l'URL publique via /api/media/ pour les partages externes (WhatsApp, etc.)."""
        if not obj.fichier or not obj.fichier.name:
            return None
        media_path = obj.fichier.name.lstrip('/')
        return f'{settings.API_BASE_URL}/api/media/{media_path}'


class NRPLogSerializer(serializers.ModelSerializer):
    commercial_name = serializers.CharField(source='commercial.full_name', read_only=True)

    class Meta:
        model = NRPLog
        fields = ['id', 'commercial_name', 'date', 'notes']


class SubscriptionPlanningSerializer(serializers.ModelSerializer):
    class Meta:
        model = SubscriptionPlanning
        fields = '__all__'


class AppNotificationSerializer(serializers.ModelSerializer):
    demande_service = serializers.CharField(source='demande.service', read_only=True)
    demande_client_name = serializers.CharField(source='demande.client.display_name', read_only=True)
    commande_airbnb_numero = serializers.CharField(source='commande_airbnb.numero', read_only=True)

    class Meta:
        model = AppNotification
        fields = '__all__'


class AppNotificationUpdateSerializer(serializers.ModelSerializer):
    """Serializer restreint pour marquer une notification lue sans altérer cible/message."""
    class Meta:
        model = AppNotification
        fields = ['is_read']


class PrivateAttachmentSerializer(serializers.ModelSerializer):
    """Sérialisation lecture seule des pièces jointes privées (sans jamais exposer d'URL publique)."""
    download_path = serializers.SerializerMethodField()

    class Meta:
        model = PrivateAttachment
        fields = [
            'id', 'form_type', 'original_name', 'mime_type',
            'size_bytes', 'scan_status', 'expires_at', 'created_at', 'download_path',
        ]
        read_only_fields = fields

    def get_download_path(self, obj):
        return f'/api/attachments/{obj.id}/download/'


class DemandeSerializer(serializers.ModelSerializer):
    client_name = serializers.CharField(write_only=True, required=False, allow_blank=True)
    client_phone = serializers.CharField(write_only=True, required=False, allow_blank=True)
    client_whatsapp = serializers.CharField(write_only=True, required=False, allow_blank=True)
    # Read-only flattened client fields (mirror DemandeListSerializer)
    client_name_display = serializers.CharField(source='client.display_name', read_only=True)
    client_phone_display = serializers.CharField(source='client.phone', read_only=True)
    client_whatsapp_display = serializers.CharField(source='client.whatsapp', read_only=True)
    client_email = serializers.CharField(source='client.email', read_only=True)
    client_entity = serializers.CharField(source='client.entity_name', read_only=True)
    client_contact = serializers.CharField(source='client.contact_person', read_only=True)
    client_city = serializers.CharField(source='client.city', read_only=True)
    client_neighborhood = serializers.CharField(source='client.neighborhood', read_only=True)
    client_address = serializers.CharField(source='client.address', read_only=True)
    client_detail = ClientListSerializer(source='client', read_only=True)
    potential_duplicate_detail = ClientListSerializer(source='potential_duplicate_client', read_only=True)
    assigned_to_detail = UserSerializer(source='assigned_to', read_only=True)
    assigned_to_operations_name = serializers.CharField(source='assigned_to_operations.full_name', read_only=True)
    assigned_to_operations_detail = UserSerializer(source='assigned_to_operations', read_only=True)
    nrp_count = serializers.SerializerMethodField()
    nrp_logs = NRPLogSerializer(many=True, read_only=True)
    documents = DocumentSerializer(many=True, read_only=True)
    private_attachments = PrivateAttachmentSerializer(many=True, read_only=True)
    regenerer_devis = serializers.BooleanField(write_only=True, required=False, default=False)
    envoyer_whatsapp = serializers.BooleanField(write_only=True, required=False, default=False)
    profils_envoyes = AgentListSerializer(many=True, read_only=True)
    profil_share_link = serializers.SerializerMethodField()
    profil_share_links = serializers.SerializerMethodField()
    geste_commercial = serializers.SerializerMethodField()
    planning = SubscriptionPlanningSerializer(read_only=True)
    nb_heures = serializers.SerializerMethodField()
    nb_intervenants = serializers.SerializerMethodField()
    heures_supplementaires = serializers.SerializerMethodField()
    heure_fin_prevue = serializers.SerializerMethodField()
    duree_totale = serializers.SerializerMethodField()
    cao = CAOField(required=False)
    promo_code_name = serializers.CharField(source='promo_code.name', read_only=True)
    promo_code_code = serializers.CharField(source='promo_code.code', read_only=True)
    montant_virement = serializers.DecimalField(max_digits=10, decimal_places=2, required=False, allow_null=True)
    montant_especes = serializers.DecimalField(max_digits=10, decimal_places=2, required=False, allow_null=True)

    class Meta:
        model = Demande
        fields = '__all__'
        extra_fields = [
            'reste_a_payer', 'geste_commercial', 'nb_heures', 'nb_intervenants',
            'heures_supplementaires', 'heure_fin_prevue', 'duree_totale',
            'promo_code_name', 'promo_code_code', 'profil_share_link', 'profil_share_links',
            'montant_virement', 'montant_especes', 'private_attachments'
        ]

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        fd = instance.formulaire_data if isinstance(instance.formulaire_data, dict) else {}
        fact = fd.get('facturation', {}) if isinstance(fd.get('facturation'), dict) else {}
        mv = fd.get('montant_virement')
        if mv is None:
            mv = fact.get('montant_virement')
        if mv is None and instance.mode_paiement == Demande.VIREMENT_ESPECES and instance.avance_paiement is not None:
            mv = instance.avance_paiement
        ret['montant_virement'] = float(mv) if mv is not None and mv != '' else None

        me = fd.get('montant_especes')
        if me is None:
            me = fact.get('montant_especes')
        if me is None and instance.mode_paiement == Demande.VIREMENT_ESPECES and instance.prix is not None and instance.avance_paiement is not None:
            me = max(0, float(instance.prix) - float(instance.avance_paiement))
        ret['montant_especes'] = float(me) if me is not None and me != '' else None
        return ret

    def get_profil_share_link(self, obj):
        agent = obj.profils_envoyes.order_by('id').last()
        if not agent:
            return ''

        share, _ = ProfilShare.objects.get_or_create(demande=obj, agent=agent)
        return f"https://profil.agencemenage.ma/view/{share.uuid}"

    def get_profil_share_links(self, obj):
        agents = obj.profils_envoyes.order_by('id')
        links = []

        for agent in agents:
            share, _ = ProfilShare.objects.get_or_create(demande=obj, agent=agent)
            links.append({
                'agent_id': agent.id,
                'agent_name': getattr(agent, 'full_name', '') or f"{agent.first_name} {agent.last_name}".strip(),
                'link': f"https://profil.agencemenage.ma/view/{share.uuid}",
            })

        return links

    def get_nb_heures(self, obj):
        fd = obj.formulaire_data or {}
        return fd.get('duree_heures') or fd.get('nb_heures') or fd.get('heures') or fd.get('duration') or fd.get('duree') or 0

    def get_heures_supplementaires(self, obj):
        try:
            from demandes.utils.workflow_engine import get_intervention_overtime
            return get_intervention_overtime(obj)
        except Exception:
            return 0.0

    def get_duree_totale(self, obj):
        try:
            from demandes.utils.workflow_engine import get_intervention_duration
            return get_intervention_duration(obj)
        except Exception:
            return None

    def get_heure_fin_prevue(self, obj):
        try:
            from demandes.utils.workflow_engine import calculate_start_end_datetimes
            _, end_dt, _, _ = calculate_start_end_datetimes(obj)
            return end_dt.strftime('%H:%M')
        except Exception:
            return None

    def get_nb_intervenants(self, obj):
        return (obj.formulaire_data or {}).get('nb_intervenants') or (obj.formulaire_data or {}).get('nb_personnel') or (obj.formulaire_data or {}).get('numberOfPeople') or 1

    def _stamp_parts_repartition(self, instance, validated_data):
        from django.utils import timezone
        
        request = self.context.get('request')
        user = request.user if request else None
        user_name = 'Système'
        if user:
            if getattr(user, 'is_technical_hidden', False):
                user_name = 'Support Technique'
            elif user.first_name:
                user_name = user.first_name
            elif hasattr(user, 'full_name') and user.full_name:
                user_name = user.full_name.split(' ')[0]
            else:
                user_name = user.username

        current_time = timezone.localtime(timezone.now())
        formatted_date = current_time.strftime("%d/%m/%Y à %H:%M")
        
        new_parts = validated_data.get('parts_repartition')
        form_data = validated_data.get('formulaire_data')
        
        if not new_parts and isinstance(form_data, dict):
            new_parts = form_data.get('facturation', {}).get('parts_repartition')
            
        if new_parts is None:
            return
            
        old_parts = instance.parts_repartition if instance else []
        if not old_parts and instance and isinstance(instance.formulaire_data, dict):
            old_parts = instance.formulaire_data.get('facturation', {}).get('parts_repartition', [])
            
        if not isinstance(old_parts, list):
            old_parts = []
            
        old_parts_by_profile = {}
        for part in old_parts:
            p_id = part.get('profile_id')
            if p_id:
                old_parts_by_profile[str(p_id)] = part
                
        updated_parts = []
        for part in new_parts:
            if not isinstance(part, dict):
                continue
            
            p_id = part.get('profile_id')
            p_id_str = str(p_id) if p_id else None
            
            old_part = old_parts_by_profile.get(p_id_str) if p_id_str else None
            
            changed = True
            if old_part:
                # Helper to safely compare float values
                def to_f(v):
                    try:
                        return float(v)
                    except (ValueError, TypeError):
                        return 0.0
                
                changed = (
                    to_f(part.get('amount')) != to_f(old_part.get('amount')) or
                    part.get('hours') != old_part.get('hours') or
                    part.get('days') != old_part.get('days') or
                    part.get('rate_value') != old_part.get('rate_value') or
                    part.get('rate_type') != old_part.get('rate_type') or
                    part.get('is_delegate') != old_part.get('is_delegate')
                )
                
            if old_part:
                part['created_at'] = old_part.get('created_at') or formatted_date
                if changed:
                    part['created_by_name'] = user_name
                else:
                    part['created_by_name'] = old_part.get('created_by_name') or user_name
            else:
                part['created_at'] = formatted_date
                part['created_by_name'] = user_name
                
            updated_parts.append(part)
            
        validated_data['parts_repartition'] = updated_parts
        if 'formulaire_data' in validated_data and isinstance(validated_data['formulaire_data'], dict):
            if 'facturation' not in validated_data['formulaire_data']:
                validated_data['formulaire_data']['facturation'] = {}
            if isinstance(validated_data['formulaire_data']['facturation'], dict):
                validated_data['formulaire_data']['facturation']['parts_repartition'] = updated_parts

    def validate(self, attrs):
        statut = attrs.get('statut')
        if not statut and self.instance:
            statut = self.instance.statut

        statut_paiement = attrs.get('statut_paiement')
        if not statut_paiement and self.instance:
            statut_paiement = self.instance.statut_paiement

        form_data = attrs.get('formulaire_data')
        if form_data is None and self.instance:
            form_data = self.instance.formulaire_data or {}

        facturation = form_data.get('facturation', {}) if isinstance(form_data, dict) else {}
        statut_paiement_ui = facturation.get('statut_paiement_ui')

        frequency = attrs.get('frequency') or (self.instance.frequency if self.instance else None)
        is_paying = (statut_paiement == Demande.INTEGRAL) or (statut_paiement_ui == 'paye')

        if frequency != Demande.ABONNEMENT and statut not in [Demande.RESILIE, Demande.ANNULE, 'resilie', 'annule']:
            if is_paying and statut not in [Demande.PRES_TERMINEE, Demande.TERMINE]:
                raise serializers.ValidationError(
                    "Le statut 'Payé' ne doit être accessible que si le besoin est préalablement passé au statut 'Prestation terminée'."
                )

        return attrs

    def get_field_names(self, declared_fields, info):
        expanded_fields = super(DemandeSerializer, self).get_field_names(declared_fields, info)
        if getattr(self.Meta, 'extra_fields', None):
            # Ajouter les extra_fields qui ne sont pas déjà inclus
            for field in self.Meta.extra_fields:
                if field not in expanded_fields:
                    expanded_fields.append(field)
        return expanded_fields

    def get_nrp_count(self, obj):
        return obj.nrp_logs.count()

    def get_geste_commercial(self, obj):
        geste = obj.gestes_commerciaux.filter(archived=False).first()
        if geste:
            return {
                'id': geste.id,
                'gesture_type': geste.gesture_type,
                'status': geste.status,
                'reduction_type': geste.reduction_type,
                'reduction_value': float(geste.reduction_value),
            }
        return None

    def create(self, validated_data):
        self._stamp_parts_repartition(None, validated_data)
        
        # Synchronize cleaner/personnel count and duration fields inside formulaire_data
        form_data = validated_data.get('formulaire_data')
        if isinstance(form_data, dict):
            cleaner_count = None
            for key in ['nb_intervenants', 'nb_personnel', 'numberOfPeople', 'nb_intervenantes']:
                val = form_data.get(key)
                if val is not None:
                    try:
                        cleaner_count = int(val)
                        break
                    except (ValueError, TypeError):
                        continue
            if cleaner_count is not None:
                form_data['nb_intervenants'] = cleaner_count
                form_data['nb_personnel'] = cleaner_count
                form_data['numberOfPeople'] = cleaner_count
                form_data['nb_intervenantes'] = cleaner_count

            duration_count = None
            for key in ['duree', 'nb_heures', 'duration', 'heures']:
                val = form_data.get(key)
                if val is not None:
                    try:
                        duration_count = int(val)
                        break
                    except (ValueError, TypeError):
                        continue
            if duration_count is not None:
                form_data['duree'] = duration_count
                form_data['nb_heures'] = duration_count
                form_data['duration'] = duration_count
                form_data['heures'] = duration_count

        client_name = validated_data.pop('client_name', '').strip()
        client_phone = validated_data.pop('client_phone', '').strip()
        client_whatsapp = validated_data.pop('client_whatsapp', '').strip()
        
        # Identification Logic
        id_statut = Demande.ID_NOUVELLE
        potential_duplicate = None
        client = None
        
        # Pop non-model fields
        regenerer_devis = validated_data.pop('regenerer_devis', False)
        envoyer_whatsapp = validated_data.pop('envoyer_whatsapp', False)

        if client_phone or client_name:
            from clients.models import Client
            
            defaults = {
                'last_name': client_name if validated_data.get('segment') == Client.PARTICULIER else '',
                'entity_name': client_name if validated_data.get('segment') == Client.ENTREPRISE else '',
            }
            form_data = validated_data.get('formulaire_data', {})
            whatsapp = client_whatsapp or form_data.get('whatsapp_phone', '')
            if whatsapp:
                defaults['whatsapp'] = whatsapp
            email = form_data.get('email', '')
            if email:
                defaults['email'] = email
            if form_data.get('ville'):
                defaults['city'] = form_data.get('ville')
            if form_data.get('quartier'):
                defaults['neighborhood'] = form_data.get('quartier')
            if form_data.get('adresse'):
                defaults['address'] = form_data.get('adresse')
            
            contact_person = form_data.get('contact_person') or form_data.get('contactPerson')
            if contact_person:
                defaults['contact_person'] = contact_person
            entity_name = form_data.get('entity_name') or form_data.get('entityName')
            if entity_name:
                defaults['entity_name'] = entity_name

            if client_phone:
                # 1. Search for existing client by phone
                existing_client = Client.objects.filter(phone=client_phone, is_archived=False).order_by('-created_at').first()
                
                if existing_client:
                    # 2. Check for name consistency
                    existing_name = existing_client.display_name.lower()
                    provided_name = client_name.lower()
                    
                    # Fuzzy match: name contains or is contained in existing name
                    # We also handle case where provided name is empty (site web might send empty if only phone provided)
                    if not provided_name or provided_name in existing_name or existing_name in provided_name:
                        # Confirmed match
                        client = existing_client
                        id_statut = Demande.ID_EXISTANT
                        
                        # Update existing client with new info
                        if client_name:
                            if validated_data.get('segment') == Client.PARTICULIER:
                                client.last_name = client_name
                            else:
                                client.entity_name = client_name
                        if client_whatsapp:
                            client.whatsapp = client_whatsapp
                        if email:
                            client.email = email
                        if form_data.get('ville'):
                            client.city = form_data.get('ville')
                        if form_data.get('quartier'):
                            client.neighborhood = form_data.get('quartier')
                        if form_data.get('adresse'):
                            client.address = form_data.get('adresse')
                        if contact_person:
                            client.contact_person = contact_person
                        if entity_name:
                            client.entity_name = entity_name
                        client.save()
                        
                        # Automatic Ownership / Assignment
                        if existing_client.assigned_commercial:
                            validated_data['assigned_to'] = existing_client.assigned_commercial
                    else:
                        # Potential duplicate / Reassigned number
                        id_statut = Demande.ID_VERIF_REQUISE
                        potential_duplicate = existing_client
                        
                        # We create a new "suspect" client record to store the provided info
                        client = Client.objects.create(phone=client_phone, **defaults)
                else:
                    # Truly new client
                    client = Client.objects.create(phone=client_phone, **defaults)
            else:
                # No phone, just create by name
                client = Client.objects.create(**defaults)
        
        if client:
            validated_data['client'] = client
            
        # Set identification fields
        validated_data['identification_statut'] = id_statut
        validated_data['potential_duplicate_client'] = potential_duplicate

        # Automate segmentation
        service = validated_data.get('service')
        segment_provided = 'segment' in self.initial_data
        
        if service and not segment_provided:
            segment = get_segment_from_service(service)
            validated_data['segment'] = segment
        
        # Always sync client segment with the demand's segment
        if client and 'segment' in validated_data:
            client.segment = validated_data['segment']
            # If no commercial assigned to client yet, assign the one from the demand
            if not client.assigned_commercial and validated_data.get('assigned_to'):
                client.assigned_commercial = validated_data['assigned_to']
            client.save()
            
        # Sync preference_horaire from formulaire_data if present
        form_data = validated_data.get('formulaire_data', {})
        if 'preference_horaire' in form_data:
            validated_data['preference_horaire'] = form_data['preference_horaire']

        # Resolve canonical start date and ensure bidirectional sync on creation
        if isinstance(form_data, dict):
            start_date_val = (
                form_data.get('date_demarrage') or 
                form_data.get('date_debut') or 
                validated_data.get('date_intervention') or 
                form_data.get('date') or 
                form_data.get('schedulingDate')
            )
            if start_date_val:
                try:
                    iso_date_str = str(start_date_val)[:10]
                    valid_date = datetime.date.fromisoformat(iso_date_str)
                    if not validated_data.get('date_intervention'):
                        validated_data['date_intervention'] = valid_date
                    form_data['date_demarrage'] = iso_date_str
                    form_data['date_debut'] = iso_date_str
                    form_data['date'] = iso_date_str
                except (ValueError, TypeError):
                    pass
            validated_data['formulaire_data'] = form_data

        instance = super().create(validated_data)

        # Auto-escalade du statut devis vers « en attente validation » sur cas complexes (brief)
        if instance.apply_devis_auto_validation():
            instance.save(update_fields=['devis_statut'])

        # If subscription ROOT demand, automatically create or sync SubscriptionPlanning record
        if instance.parent_demande is None and instance.frequency == Demande.ABONNEMENT:
            start_d = instance.date_intervention
            if not start_d and isinstance(instance.formulaire_data, dict):
                sd_str = instance.formulaire_data.get('date_demarrage') or instance.formulaire_data.get('date_debut')
                if sd_str:
                    try:
                        start_d = datetime.date.fromisoformat(str(sd_str)[:10])
                    except (ValueError, TypeError):
                        pass
            if not start_d:
                from django.utils import timezone
                start_d = timezone.localdate()

            from .views import extract_jours_intervention_from_demande, sync_subscription_child_demands
            jours = extract_jours_intervention_from_demande(instance)

            planning_obj, _ = SubscriptionPlanning.objects.get_or_create(
                demande=instance,
                defaults={
                    'date_debut': start_d,
                    'jours_intervention': jours,
                    'statut': 'en_cours',
                }
            )
            planning_updated = False
            if planning_obj.date_debut != start_d:
                planning_obj.date_debut = start_d
                planning_updated = True
            if planning_obj.jours_intervention != jours:
                planning_obj.jours_intervention = jours
                planning_updated = True
            if planning_updated:
                planning_obj.save()

            try:
                sync_subscription_child_demands(instance, planning_obj)
            except Exception as e:
                import logging
                logging.getLogger(__name__).error(f"Error syncing child demands on serializer create: {e}", exc_info=True)

        return instance

    def update(self, instance, validated_data):
        self._stamp_parts_repartition(instance, validated_data)

        # Handle montant_virement and montant_especes
        montant_virement = validated_data.pop('montant_virement', None)
        montant_especes = validated_data.pop('montant_especes', None)

        if montant_virement is not None or montant_especes is not None:
            if 'formulaire_data' not in validated_data:
                validated_data['formulaire_data'] = dict(instance.formulaire_data) if isinstance(instance.formulaire_data, dict) else {}
            fd_temp = validated_data['formulaire_data']
            if not isinstance(fd_temp.get('facturation'), dict):
                fd_temp['facturation'] = dict((instance.formulaire_data or {}).get('facturation', {})) if isinstance((instance.formulaire_data or {}).get('facturation'), dict) else {}
            if montant_virement is not None:
                fd_temp['montant_virement'] = float(montant_virement)
                fd_temp['facturation']['montant_virement'] = float(montant_virement)
                fd_temp['facturation']['montant_verse'] = float(montant_virement)
                fd_temp['facturation']['avance_paiement'] = float(montant_virement)
                validated_data['avance_paiement'] = montant_virement
            if montant_especes is not None:
                fd_temp['montant_especes'] = float(montant_especes)
                fd_temp['facturation']['montant_especes'] = float(montant_especes)
                fd_temp['facturation']['reste_a_payer'] = float(montant_especes)
        
        # Safely merge partial updates to formulaire_data with existing dictionary
        if 'formulaire_data' in validated_data and isinstance(validated_data['formulaire_data'], dict):
            existing_fd = dict(instance.formulaire_data) if isinstance(instance.formulaire_data, dict) else {}
            new_fd = validated_data['formulaire_data']
            merged_fd = {**existing_fd, **new_fd}

            is_child_demand = bool(instance.parent_demande or validated_data.get('parent_demande'))

            # Keep nested facturation dict in sync if present
            if isinstance(merged_fd.get('facturation'), dict):
                fact_dict = dict(merged_fd['facturation'])
                explicit_ui = (new_fd.get('facturation') or {}).get('statut_paiement_ui') or new_fd.get('statut_paiement_ui')
                
                if is_child_demand:
                    # Clean up parent contract specific fields from child demand
                    merged_fd.pop('statut_facturation', None)
                    fact_dict.pop('statut_facturation', None)
                    merged_fd.pop('statut_mois_prochain', None)
                    if explicit_ui:
                        fact_dict['statut_paiement_ui'] = explicit_ui
                else:
                    st_fact = merged_fd.get('statut_facturation')
                    if not explicit_ui:
                        if st_fact == 'Payé':
                            fact_dict['statut_facturation'] = 'Payé'
                            fact_dict['statut_paiement_ui'] = 'paye'
                        elif st_fact in ['Non défini', 'Non payé']:
                            fact_dict['statut_facturation'] = st_fact
                            fact_dict['statut_paiement_ui'] = 'non_paye'
                    else:
                        fact_dict['statut_paiement_ui'] = explicit_ui

                merged_fd['facturation'] = fact_dict
                if 'statut_paiement_ui' in fact_dict:
                    merged_fd['statut_paiement_ui'] = fact_dict['statut_paiement_ui']

            mv = merged_fd.get('montant_virement') or (merged_fd.get('facturation') or {}).get('montant_virement')
            me = merged_fd.get('montant_especes') or (merged_fd.get('facturation') or {}).get('montant_especes')
            if mv is not None and 'avance_paiement' not in validated_data:
                validated_data['avance_paiement'] = mv
            if not isinstance(merged_fd.get('facturation'), dict):
                merged_fd['facturation'] = {}
            if mv is not None:
                merged_fd['facturation']['montant_virement'] = float(mv)
                if 'montant_verse' not in merged_fd['facturation']:
                    merged_fd['facturation']['montant_verse'] = float(mv)
                if 'avance_paiement' not in merged_fd['facturation']:
                    merged_fd['facturation']['avance_paiement'] = float(mv)
            if me is not None:
                merged_fd['facturation']['montant_especes'] = float(me)
                if 'reste_a_payer' not in merged_fd['facturation']:
                    merged_fd['facturation']['reste_a_payer'] = float(me)

            validated_data['formulaire_data'] = merged_fd

        # Synchronize cleaner/personnel count and duration fields inside formulaire_data
        form_data = validated_data.get('formulaire_data')
        if isinstance(form_data, dict):
            cleaner_count = None
            for key in ['nb_intervenants', 'nb_personnel', 'numberOfPeople', 'nb_intervenantes']:
                val = form_data.get(key)
                if val is not None:
                    try:
                        cleaner_count = int(val)
                        break
                    except (ValueError, TypeError):
                        continue
            if cleaner_count is not None:
                form_data['nb_intervenants'] = cleaner_count
                form_data['nb_personnel'] = cleaner_count
                form_data['numberOfPeople'] = cleaner_count
                form_data['nb_intervenantes'] = cleaner_count

            duration_count = None
            for key in ['duree', 'nb_heures', 'duration', 'heures']:
                val = form_data.get(key)
                if val is not None:
                    try:
                        duration_count = int(val)
                        break
                    except (ValueError, TypeError):
                        continue
            if duration_count is not None:
                form_data['duree'] = duration_count
                form_data['nb_heures'] = duration_count
                form_data['duration'] = duration_count
                form_data['heures'] = duration_count

        client_name = validated_data.pop('client_name', None)
        client_phone = validated_data.pop('client_phone', None)
        client_whatsapp = validated_data.pop('client_whatsapp', None)
        
        # Pop non-model fields
        regenerer_devis = validated_data.pop('regenerer_devis', False)
        envoyer_whatsapp = validated_data.pop('envoyer_whatsapp', False)
        
        if client_phone is not None or client_name is not None or client_whatsapp is not None:
            if not instance.client:
                from clients.models import Client
                if client_phone:
                    instance.client, _ = Client.objects.get_or_create(phone=client_phone)
                else:
                    instance.client = Client.objects.create()
            
            # Now we are guaranteed to have instance.client
            if client_name is not None:
                instance.client.last_name = client_name
                instance.client.first_name = ""  # Prevent duplication when BO provides full name
            if client_phone is not None:
                instance.client.phone = client_phone
            if client_whatsapp is not None:
                instance.client.whatsapp = client_whatsapp
            
            form_data = validated_data.get('formulaire_data', {})
            email = form_data.get('email', '')
            if email is not None:
                instance.client.email = email
            
            if form_data.get('ville'):
                instance.client.city = form_data.get('ville')
            if form_data.get('quartier'):
                instance.client.neighborhood = form_data.get('quartier')
            if form_data.get('adresse'):
                instance.client.address = form_data.get('adresse')
                
            contact_person = form_data.get('contact_person') or form_data.get('contactPerson')
            if contact_person:
                instance.client.contact_person = contact_person
            entity_name = form_data.get('entity_name') or form_data.get('entityName')
            if entity_name:
                instance.client.entity_name = entity_name
                
            instance.client.save()
        
        if 'formulaire_data' in validated_data:
            if 'preference_horaire' in validated_data['formulaire_data']:
                instance.preference_horaire = validated_data['formulaire_data']['preference_horaire']
        
        # Automate segmentation on update
        service = validated_data.get('service', instance.service)
        segment_provided = 'segment' in self.initial_data
        
        if service and not segment_provided:
            segment = get_segment_from_service(service)
            validated_data['segment'] = segment
            
        # Sync client segment if demand's segment changed or was explicitly set
        target_client = instance.client
        if target_client and 'segment' in validated_data:
            target_client.segment = validated_data['segment']
            target_client.save()

        # Resolve canonical start date and ensure bidirectional sync on update
        if 'formulaire_data' in validated_data and isinstance(validated_data['formulaire_data'], dict):
            form_data = validated_data['formulaire_data']
            start_date_val = (
                form_data.get('date_demarrage') or 
                form_data.get('date_debut') or 
                validated_data.get('date_intervention') or 
                form_data.get('date') or 
                form_data.get('schedulingDate')
            )
            if start_date_val:
                try:
                    iso_date_str = str(start_date_val)[:10]
                    valid_date = datetime.date.fromisoformat(iso_date_str)
                    if 'date_intervention' in validated_data and not validated_data['date_intervention']:
                        validated_data['date_intervention'] = valid_date
                    elif 'date_intervention' not in validated_data and not instance.date_intervention:
                        validated_data['date_intervention'] = valid_date
                    form_data['date_demarrage'] = iso_date_str
                    form_data['date_debut'] = iso_date_str
                    form_data['date'] = iso_date_str
                except (ValueError, TypeError):
                    pass
                    
        instance = super().update(instance, validated_data)

        # Auto-escalade du statut devis vers « en attente validation » sur cas complexes (brief)
        if instance.apply_devis_auto_validation():
            instance.save(update_fields=['devis_statut'])

        # If subscription ROOT demand, automatically sync SubscriptionPlanning record
        if instance.parent_demande is None and instance.frequency == Demande.ABONNEMENT:
            start_d = instance.date_intervention
            if not start_d and isinstance(instance.formulaire_data, dict):
                sd_str = instance.formulaire_data.get('date_demarrage') or instance.formulaire_data.get('date_debut')
                if sd_str:
                    try:
                        start_d = datetime.date.fromisoformat(str(sd_str)[:10])
                    except (ValueError, TypeError):
                        pass
            if not start_d:
                from django.utils import timezone
                start_d = timezone.localdate()

            from .views import extract_jours_intervention_from_demande, sync_subscription_child_demands
            jours = extract_jours_intervention_from_demande(instance)

            planning_obj, _ = SubscriptionPlanning.objects.get_or_create(
                demande=instance,
                defaults={
                    'date_debut': start_d,
                    'jours_intervention': jours,
                    'statut': 'en_cours',
                }
            )
            update_fields = []
            if planning_obj.date_debut != start_d:
                planning_obj.date_debut = start_d
                update_fields.append('date_debut')
            if planning_obj.jours_intervention != jours:
                planning_obj.jours_intervention = jours
                update_fields.append('jours_intervention')
            if update_fields:
                planning_obj.save(update_fields=update_fields)

            try:
                sync_subscription_child_demands(instance, planning_obj)
            except Exception as e:
                import logging
                logging.getLogger(__name__).error(f"Error syncing child demands on serializer update: {e}", exc_info=True)

            # If parent demand status changed (e.g. termine / annule / etc.), sync into date_overrides & matching child
            if instance.date_intervention and isinstance(instance.formulaire_data, dict):
                start_iso = instance.date_intervention.isoformat()
                current_st = instance.statut
                if current_st in ['termine', 'terminee', 'pres_terminee', 'annule', 'annulee', 'reporte', 'reportee']:
                    overrides = instance.formulaire_data.setdefault('date_overrides', {})
                    existing_ov = overrides.get(start_iso) or {}
                    if existing_ov.get('statut') != current_st:
                        overrides[start_iso] = {**existing_ov, 'statut': current_st}
                        instance.save(update_fields=['formulaire_data'])
                    Demande.objects.filter(parent_demande=instance, date_intervention=instance.date_intervention).update(statut=current_st)

        # If child demand status changed, sync into parent's date_overrides and planning.semaines
        elif instance.parent_demande and instance.date_intervention:
            try:
                parent = instance.parent_demande
                child_iso = instance.date_intervention.isoformat()
                if not isinstance(parent.formulaire_data, dict):
                    parent.formulaire_data = {}
                overrides = parent.formulaire_data.setdefault('date_overrides', {})
                existing_ov = overrides.get(child_iso) or {}
                if existing_ov.get('statut') != instance.statut:
                    overrides[child_iso] = {**existing_ov, 'statut': instance.statut}
                    parent.save(update_fields=['formulaire_data'])

                if hasattr(parent, 'planning') and parent.planning and parent.planning.semaines:
                    p_semaines = list(parent.planning.semaines)
                    p_modified = False
                    for week in p_semaines:
                        if isinstance(week, dict) and isinstance(week.get('jours'), dict):
                            for day_k, day_v in week['jours'].items():
                                if isinstance(day_v, dict) and (day_v.get('demande_id') == instance.id or day_k == child_iso):
                                    if day_v.get('statut') != instance.statut:
                                        day_v['statut'] = instance.statut
                                        p_modified = True
                    if p_modified:
                        parent.planning.semaines = p_semaines
                        parent.planning.save(update_fields=['semaines'])
            except Exception:
                pass

        # ─── WhatsApp / Document Integration ───
        if regenerer_devis or envoyer_whatsapp:
            doc_type = 'devis' if (instance.segment == 'entreprise' or instance.is_devis) else 'png'
            
            # Step 1: Handle Document Generation (if requested or needed for WA)
            doc = None
            if regenerer_devis:
                doc = generate_demande_document(instance, doc_type)
            else:
                # Get latest document of that type
                doc = instance.documents.filter(type_document=doc_type).first()
            
            # Step 2: Send WhatsApp (if requested)
            if envoyer_whatsapp:
                from .utils.whatsapp import get_commercial_for_demande
                request_user = self.context.get('request').user if self.context.get('request') else None
                commercial, commercial_phone = get_commercial_for_demande(instance, user=request_user)
                if commercial_phone:
                    # Construct absolute media URL
                    media_url = f"{settings.API_BASE_URL}/api/media/{doc.fichier.name}" if doc and doc.fichier and doc.fichier.name else None
                    
                    if media_url:
                        client_name = instance.client.display_name if instance.client else "Client"
                        
                        # Résoudre le prix depuis formulaire_data ou instance.prix
                        form = instance.formulaire_data or {}
                        prix_display = "Sur devis"
                        for key in ['total', 'total_ht', 'total_ttc', 'prix_total', 'montant_total', 'montant', 'prix']:
                            val = form.get(key)
                            if val is not None:
                                try:
                                    n = float(str(val).replace(' ', '').replace(',', '.'))
                                    if n > 0:
                                        prix_display = f"{n:,.0f}".replace(",", " ") + " MAD"
                                        break
                                except (ValueError, TypeError):
                                    pass
                        if prix_display == "Sur devis" and instance.prix is not None:
                            prix_display = f"{instance.prix:,.0f}".replace(",", " ") + " MAD"
                        
                        # Variables based on the proposed templates
                        if doc_type == 'devis':
                            if getattr(settings, 'BYPASS_NEW_WA_TEMPLATES', False):
                                template = 'envoi_devis_client'
                                vars = [client_name, instance.devis_numero(), instance.service]
                            else:
                                from .utils.devis_templates import get_devis_template
                                template, vars = get_devis_template(instance, client_name)
                            wa_media_type = 'document'
                        else:
                            template = 'envoi_resume_client'
                            vars = [
                                client_name, 
                                instance.service, 
                                instance.date_intervention.strftime('%d/%m/%Y') if instance.date_intervention else "Non définie",
                                instance.heure_intervention or "—",
                                prix_display
                            ]
                            wa_media_type = 'image'
                        
                        WhatsAppService.send_template_message(
                            to=commercial_phone,
                            template_name=template,
                            media_url=media_url,
                            media_type=wa_media_type,
                            variables=vars
                        )

        # Synchronize associated Mission financial fields if present
        try:
            from decimal import Decimal, InvalidOperation
            from missions.models import Mission
            related_missions = instance.missions.all()
            if related_missions.exists():
                fd = instance.formulaire_data if isinstance(instance.formulaire_data, dict) else {}
                fact = fd.get('facturation') if isinstance(fd.get('facturation'), dict) else {}

                def safe_decimal(val, default='0'):
                    if val is None or val == '':
                        return Decimal(default)
                    try:
                        return Decimal(str(val))
                    except (InvalidOperation, TypeError, ValueError):
                        return Decimal(default)

                mission_updates = {}
                if instance.prix is not None:
                    mission_updates['montant_paye'] = instance.prix

                encaisse = fact.get('encaisse_par')
                if encaisse in ['agence', 'profil']:
                    mission_updates['encaisse_par'] = encaisse

                paiement_statut = fact.get('statut_paiement_ui')
                if paiement_statut:
                    mission_updates['paiement_client_statut'] = paiement_statut

                if 'montant_agence_doit_profil' in fact:
                    mission_updates['montant_agence_doit_profil'] = safe_decimal(fact.get('montant_agence_doit_profil'))
                if 'montant_profil_doit_agence' in fact:
                    mission_updates['montant_profil_doit_agence'] = safe_decimal(fact.get('montant_profil_doit_agence'))
                if 'montant_profil_annulation' in fact:
                    mission_updates['montant_profil_annulation'] = safe_decimal(fact.get('montant_profil_annulation'))
                if 'profil_sera_paye' in fact:
                    mission_updates['profil_sera_paye'] = bool(fact.get('profil_sera_paye'))
                if 'annulation_raison' in fact:
                    mission_updates['annulation_raison'] = str(fact.get('annulation_raison') or '')

                if mission_updates:
                    related_missions.update(**mission_updates)
        except Exception:
            pass

        return instance


class DemandeListSerializer(serializers.ModelSerializer):
    client_name = serializers.CharField(source='client.display_name', read_only=True)
    client_phone = serializers.CharField(source='client.phone', read_only=True)
    client_whatsapp = serializers.CharField(source='client.whatsapp', read_only=True)
    client_email = serializers.CharField(source='client.email', read_only=True)
    client_entity = serializers.CharField(source='client.entity_name', read_only=True)
    client_contact = serializers.CharField(source='client.contact_person', read_only=True)
    client_city = serializers.CharField(source='client.city', read_only=True)
    client_neighborhood = serializers.CharField(source='client.neighborhood', read_only=True)
    client_address = serializers.CharField(source='client.address', read_only=True)
    assigned_to_name = serializers.CharField(source='assigned_to.full_name', read_only=True, default=None)
    commercial_name = serializers.SerializerMethodField()
    statut_besoin_label = serializers.SerializerMethodField()
    assigned_to_operations_name = serializers.CharField(source='assigned_to_operations.full_name', read_only=True)
    mode_paiement_label = serializers.CharField(source='get_mode_paiement_display', read_only=True)
    statut_paiement_label = serializers.CharField(source='get_statut_paiement_display', read_only=True)
    nrp_count = serializers.SerializerMethodField()
    profil_share_link = serializers.SerializerMethodField()
    profil_share_links = serializers.SerializerMethodField()
    documents = DocumentSerializer(many=True, read_only=True)
    profils_envoyes = AgentListSerializer(many=True, read_only=True)
    statut_paiement_ui = serializers.SerializerMethodField()
    montant_ht = serializers.SerializerMethodField()
    montant_ttc = serializers.SerializerMethodField()
    montant_verse = serializers.SerializerMethodField()
    montant_agence_doit_profil = serializers.SerializerMethodField()
    montant_profil_doit_agence = serializers.SerializerMethodField()
    annulation_raison = serializers.SerializerMethodField()
    profil_sera_paye = serializers.SerializerMethodField()
    montant_profil_annulation = serializers.SerializerMethodField()
    geste_commercial = serializers.SerializerMethodField()
    planning = SubscriptionPlanningSerializer(read_only=True)
    nb_heures = serializers.SerializerMethodField()
    nb_intervenants = serializers.SerializerMethodField()
    heures_supplementaires = serializers.SerializerMethodField()
    heure_fin_prevue = serializers.SerializerMethodField()
    duree_totale = serializers.SerializerMethodField()
    cao = CAOField(required=False)
    promo_code_name = serializers.CharField(source='promo_code.name', read_only=True)
    promo_code_code = serializers.CharField(source='promo_code.code', read_only=True)
    montant_virement = serializers.SerializerMethodField()
    montant_especes = serializers.SerializerMethodField()

    class Meta:
        model = Demande
        fields = [
            'id', 'client', 'service', 'segment', 'source', 'statut', 'statut_besoin_label', 'frequency',
            'frequency_label', 'date_intervention', 'heure_intervention',
            'prix', 'montant_devis', 'montant_facture', 'is_devis', 'devis_statut', 'mode_paiement', 'statut_paiement',
            'mode_paiement_label', 'statut_paiement_label', 'avance_paiement', 'reste_a_payer', 'cao',
            'part_agence', 'parts_repartition',
            'statut_paiement_ui', 'montant_ht', 'montant_ttc', 'montant_verse',
            'montant_virement', 'montant_especes',
            'montant_agence_doit_profil', 'montant_profil_doit_agence',
            'annulation_raison', 'profil_sera_paye', 'montant_profil_annulation',
            'formulaire_data', 'marketing_attribution', 'created_at', 'preference_horaire',
            'client_name', 'client_phone', 'client_whatsapp', 'client_email', 'client_entity', 'client_contact',
            'client_city', 'client_neighborhood', 'client_address',
            'assigned_to', 'assigned_to_name', 'commercial_name', 'assigned_to_operations', 'assigned_to_operations_name', 'created_by', 'nrp_count', 'profil_share_link', 'profil_share_links', 'documents', 'profils_envoyes',
            'note_commercial', 'note_operationnel', 'geste_commercial', 'planning', 'parent_demande',
            'nb_heures', 'nb_intervenants', 'heures_supplementaires', 'heure_fin_prevue', 'duree_totale', 'promo_code', 'promo_code_name', 'promo_code_code'
        ]

    def get_nb_heures(self, obj):
        fd = obj.formulaire_data or {}
        return fd.get('duree_heures') or fd.get('nb_heures') or fd.get('heures') or fd.get('duration') or fd.get('duree') or 0

    def get_heures_supplementaires(self, obj):
        try:
            from demandes.utils.workflow_engine import get_intervention_overtime
            return get_intervention_overtime(obj)
        except Exception:
            return 0.0

    def get_duree_totale(self, obj):
        try:
            from demandes.utils.workflow_engine import get_intervention_duration
            return get_intervention_duration(obj)
        except Exception:
            return None

    def get_heure_fin_prevue(self, obj):
        try:
            from demandes.utils.workflow_engine import calculate_start_end_datetimes
            _, end_dt, _, _ = calculate_start_end_datetimes(obj)
            return end_dt.strftime('%H:%M')
        except Exception:
            return None

    def get_nb_intervenants(self, obj):
        return (obj.formulaire_data or {}).get('nb_intervenants') or (obj.formulaire_data or {}).get('nb_personnel') or (obj.formulaire_data or {}).get('numberOfPeople') or 1

    def _get_facturation_field(self, obj, field, default=None):
        return (obj.formulaire_data or {}).get('facturation', {}).get(field, default)

    def get_statut_paiement_ui(self, obj):
        fact = (obj.formulaire_data or {}).get('facturation', {})
        val = fact.get('statut_paiement_ui')
        if val == 'facturation_annulee' and obj.statut == 'annule' and not fact.get('annulation_raison'):
            return 'annule'
        return val

    def get_montant_ht(self, obj):
        return self._get_facturation_field(obj, 'montant_ht', 0)

    def get_montant_ttc(self, obj):
        return self._get_facturation_field(obj, 'montant_ttc', obj.prix)

    def get_montant_verse(self, obj):
        verse = self._get_facturation_field(obj, 'montant_verse', None)
        if verse is not None:
            return verse
        if obj.mode_paiement == Demande.VIREMENT_ESPECES:
            fd = obj.formulaire_data if isinstance(obj.formulaire_data, dict) else {}
            mv = fd.get('montant_virement') or (fd.get('facturation') or {}).get('montant_virement') or obj.avance_paiement
            if mv is not None:
                return float(mv)
        if obj.avance_paiement is not None:
            return float(obj.avance_paiement)
        return 0

    def get_montant_virement(self, obj):
        fd = obj.formulaire_data if isinstance(obj.formulaire_data, dict) else {}
        val = fd.get('montant_virement')
        if val is None:
            val = (fd.get('facturation') or {}).get('montant_virement')
        if val is None and obj.mode_paiement == Demande.VIREMENT_ESPECES and obj.avance_paiement is not None:
            val = obj.avance_paiement
        return float(val) if val is not None and val != '' else None

    def get_montant_especes(self, obj):
        fd = obj.formulaire_data if isinstance(obj.formulaire_data, dict) else {}
        val = fd.get('montant_especes')
        if val is None:
            val = (fd.get('facturation') or {}).get('montant_especes')
        if val is None and obj.mode_paiement == Demande.VIREMENT_ESPECES and obj.prix is not None and obj.avance_paiement is not None:
            val = max(0, float(obj.prix) - float(obj.avance_paiement))
        return float(val) if val is not None and val != '' else None

    def get_montant_agence_doit_profil(self, obj):
        return self._get_facturation_field(obj, 'montant_agence_doit_profil', 0)

    def get_montant_profil_doit_agence(self, obj):
        return self._get_facturation_field(obj, 'montant_profil_doit_agence', 0)

    def get_annulation_raison(self, obj):
        return self._get_facturation_field(obj, 'annulation_raison', '')

    def get_profil_sera_paye(self, obj):
        return self._get_facturation_field(obj, 'profil_sera_paye', False)

    def get_montant_profil_annulation(self, obj):
        return self._get_facturation_field(obj, 'montant_profil_annulation', 0)

    def get_nrp_count(self, obj):
        return obj.nrp_logs.count()

    def get_profil_share_link(self, obj):
        agent = obj.profils_envoyes.order_by('id').last()
        if not agent:
            return ''

        share, _ = ProfilShare.objects.get_or_create(demande=obj, agent=agent)
        return f"https://profil.agencemenage.ma/view/{share.uuid}"

    def get_profil_share_links(self, obj):
        agents = obj.profils_envoyes.order_by('id')
        links = []

        for agent in agents:
            share, _ = ProfilShare.objects.get_or_create(demande=obj, agent=agent)
            links.append({
                'agent_id': agent.id,
                'agent_name': getattr(agent, 'full_name', '') or f"{agent.first_name} {agent.last_name}".strip(),
                'link': f"https://profil.agencemenage.ma/view/{share.uuid}",
            })

        return links

    def get_geste_commercial(self, obj):
        geste = obj.gestes_commerciaux.filter(archived=False).first()
        if geste:
            return {
                'id': geste.id,
                'gesture_type': geste.gesture_type,
                'status': geste.status,
                'reduction_type': geste.reduction_type,
                'reduction_value': float(geste.reduction_value),
            }
        return None

    def get_commercial_name(self, obj):
        if obj.assigned_to:
            return obj.assigned_to.full_name
        if obj.client and obj.client.assigned_commercial:
            return obj.client.assigned_commercial.full_name
        return None

    def get_statut_besoin_label(self, obj):
        if obj.statut == Demande.EN_ATTENTE:
            return 'Nouveau besoin'
        if obj.statut == Demande.ENCOURS:
            if obj.cao in ['oui', True, 'true', 'confirmed']:
                return 'Prestation confirmée'
            return 'Client à appeler'
        if obj.statut == Demande.PRES_CONFIRMEE:
            return 'Prestation confirmée'
        if obj.statut == Demande.PRES_EN_COURS:
            return 'Prestation en cours'
        if obj.statut == Demande.PRES_A_CONFIRMER:
            return 'Prestation terminée (À confirmer)'
        if obj.statut == Demande.PRES_TERMINEE:
            return 'Prestation terminée'
        if obj.statut == Demande.TERMINE:
            return 'Paye'
        if obj.statut == Demande.ANNULE:
            return 'Annule'
        return obj.get_statut_display()


class DemandeHistoriqueSerializer(serializers.ModelSerializer):
    client_name = serializers.CharField(source='client.display_name', read_only=True)
    client_phone = serializers.CharField(source='client.phone', read_only=True)
    client_whatsapp = serializers.CharField(source='client.whatsapp', read_only=True)
    client_city = serializers.CharField(source='client.city', read_only=True)
    client_neighborhood = serializers.CharField(source='client.neighborhood', read_only=True)
    client_address = serializers.CharField(source='client.address', read_only=True)
    assigned_to_name = serializers.CharField(source='assigned_to.full_name', read_only=True, default=None)
    commercial_name = serializers.SerializerMethodField()
    profil_name = serializers.SerializerMethodField()
    profil_id = serializers.SerializerMethodField()
    statut_besoin_label = serializers.SerializerMethodField()
    statut_paiement_label = serializers.SerializerMethodField()
    statut_paiement_ui = serializers.SerializerMethodField()
    motif = serializers.SerializerMethodField()
    cao = CAOField(required=False)
    planning = SubscriptionPlanningSerializer(read_only=True)
    promo_code_name = serializers.CharField(source='promo_code.name', read_only=True)
    promo_code_code = serializers.CharField(source='promo_code.code', read_only=True)

    class Meta:
        model = Demande
        fields = [
            'id',
            'client',
            'client_name',
            'client_phone',
            'client_whatsapp',
            'client_city',
            'client_neighborhood',
            'client_address',
            'assigned_to',
            'assigned_to_name',
            'commercial_name',
            'service',
            'segment',
            'statut',
            'statut_besoin_label',
            'statut_paiement',
            'statut_paiement_label',
            'statut_paiement_ui',
            'created_at',
            'profil_name',
            'profil_id',
            'motif',
            'formulaire_data',
            'date_intervention',
            'prix',
            'mode_paiement',
            'part_agence',
            'parts_repartition',
            'cao',
            'parent_demande',
            'frequency',
            'frequency_label',
            'planning',
            'promo_code',
            'promo_code_name',
            'promo_code_code',
        ]


    def get_profil_name(self, obj):
        profile = obj.profils_envoyes.order_by('id').first()
        return profile.full_name if profile else ''

    def get_profil_id(self, obj):
        profile = obj.profils_envoyes.order_by('id').first()
        return profile.id if profile else None

    def get_statut_besoin_label(self, obj):
        if obj.statut == Demande.EN_ATTENTE:
            return 'Nouveau besoin'
        if obj.statut == Demande.ENCOURS:
            if obj.cao in ['oui', True, 'true', 'confirmed']:
                return 'Prestation confirmée'
            return 'Client à appeler'
        if obj.statut == Demande.PRES_CONFIRMEE:
            return 'Prestation confirmée'
        if obj.statut == Demande.PRES_EN_COURS:
            return 'Prestation en cours'
        if obj.statut == Demande.PRES_A_CONFIRMER:
            return 'Prestation terminée (À confirmer)'
        if obj.statut == Demande.PRES_TERMINEE:
            return 'Prestation terminée'
        if obj.statut == Demande.TERMINE:
            return 'Paye'
        if obj.statut == Demande.ANNULE:
            return 'Annule'
        return obj.get_statut_display()

    def get_statut_paiement_label(self, obj):
        ui_value = self.get_statut_paiement_ui(obj)
        ui_map = {
            'non_confirme': 'Non confirmé',
            'paiement_en_attente': 'Paiement en attente',
            'agence_payee_client': 'Agence payé / Client',
            'profil_paye_client': 'Profil payé / Client',
            'commercial_paye_client': 'Commercial payé / client',
            'paye': 'Payé',
            'paiement_partiel': 'Paiement partiel',
            'facturation_annulee': 'Annulé',
        }
        if ui_value in ui_map:
            return ui_map[ui_value]
        return obj.get_statut_paiement_display()

    def get_statut_paiement_ui(self, obj):
        facturation = (obj.formulaire_data or {}).get('facturation', {})
        ui_value = facturation.get('statut_paiement_ui')
        fact_annulee = facturation.get('facturation_annulee', False)
        
        if fact_annulee and obj.statut == Demande.ANNULE and not facturation.get('annulation_raison'):
            fact_annulee = False
            if ui_value == 'facturation_annulee':
                ui_value = 'annule'

        if ui_value:
            return ui_value

        if fact_annulee:
            return 'facturation_annulee'
        if obj.statut_paiement == Demande.INTEGRAL:
            return 'paye'
        if obj.statut_paiement == Demande.ACOMPTE:
            return 'paiement_en_attente'
        if obj.statut_paiement == Demande.PARTIEL:
            return 'paiement_partiel'
        return 'non_confirme'

    def get_motif(self, obj):
        if obj.statut == Demande.ANNULE:
            return obj.avis_annulation or ''
        return ''

    def get_commercial_name(self, obj):
        if obj.assigned_to:
            return obj.assigned_to.full_name
        if obj.client and obj.client.assigned_commercial:
            return obj.client.assigned_commercial.full_name
        return None


class PublicDemandeCreateSerializer(serializers.ModelSerializer):
    """Serializer public (sans auth) pour créer une demande depuis le site web."""
    client_nom = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    client_prenom = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    client_phone = serializers.CharField(write_only=True)
    client_email = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    client_whatsapp = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    client_ville = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    client_quartier = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    client_address = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    client_entity = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    audience = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    idempotency_key = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=128)
    attachment_ids = serializers.ListField(
        child=serializers.UUIDField(),
        write_only=True,
        required=False,
        default=list,
    )

    class Meta:
        model = Demande
        fields = [
            'service', 'segment', 'audience', 'frequency', 'frequency_label',
            'date_intervention', 'heure_intervention', 'preference_horaire',
            'secteur_activite', 'mode_contact_prefere', 'prix', 'is_devis',
            'formulaire_data', 'marketing_attribution', 'idempotency_key', 'attachment_ids',
            'client_nom', 'client_prenom', 'client_phone', 'client_email',
            'client_whatsapp', 'client_ville', 'client_quartier', 'client_address', 'client_entity',
            'promo_code',
        ]

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        self._raw_promo_code_str = ""

        # Allow promo_code passed as raw string code (validated in create via shared validator)
        raw_promo = data.get('promo_code')
        if isinstance(raw_promo, str):
            raw_promo_clean = raw_promo.strip()
            if not raw_promo_clean:
                data['promo_code'] = None
            elif not raw_promo_clean.isdigit():
                self._raw_promo_code_str = raw_promo_clean
                data['promo_code'] = None
        
        # 1. Normalize frequency ('subscription' -> 'abonnement')
        freq = data.get('frequency')
        if freq:
            freq_str = str(freq).strip().lower()
            if freq_str in ['subscription', 'mensuel', 'hebdomadaire', 'abonnement']:
                data['frequency'] = Demande.ABONNEMENT
            elif freq_str in ['oneshot', 'one-shot', 'une fois', 'once']:
                data['frequency'] = Demande.ONCE
                
        # 2. Normalize segment — l'audience réelle choisie dans le formulaire prime sur l'URL source (AM25)
        raw_fd_for_aud = data.get('formulaire_data') if isinstance(data.get('formulaire_data'), dict) else {}
        explicit_audience = (
            data.get('audience')
            or raw_fd_for_aud.get('audience')
            or data.get('segment')
            or ''
        )
        aud_norm = str(explicit_audience).strip().lower()
        if aud_norm in ('candidat', 'job', 'recrutement', 'employe'):
            raise serializers.ValidationError({
                'segment': "Veuillez utiliser l'espace recrutement pour déposer votre candidature."
            })

        if not aud_norm:
            service = data.get('service', '')
            data['segment'] = get_segment_from_service(service)
        elif aud_norm in ('entreprise', 'professionnel', 'pro', 'business', 'b2b'):
            data['segment'] = Demande.ENTREPRISE
        else:
            data['segment'] = Demande.PARTICULIER

        # 2b. Normalisation téléphone marocain / international + chiffres arabes (AM51)
        from .validators_v6 import normalize_and_validate_phone
        if data.get('client_phone') is not None:
            try:
                data['client_phone'] = normalize_and_validate_phone(data.get('client_phone'))
            except ValueError as exc:
                raise serializers.ValidationError({'client_phone': str(exc)})
        if data.get('client_whatsapp'):
            try:
                data['client_whatsapp'] = normalize_and_validate_phone(data.get('client_whatsapp'), allow_blank=True)
            except ValueError as exc:
                raise serializers.ValidationError({'client_whatsapp': str(exc)})

        # Nettoyage idempotency_key vide -> None (pour contrainte UNIQUE)
        if 'idempotency_key' in data and not str(data.get('idempotency_key') or '').strip():
            data['idempotency_key'] = None

        # 3. Clean and sanitize prix
        prix_val = data.get('prix')
        if prix_val is not None:
            if isinstance(prix_val, (int, float)):
                if prix_val < 0:
                    raise serializers.ValidationError({'prix': "Le prix ne peut pas être négatif."})
                data['prix'] = prix_val
            elif isinstance(prix_val, str):
                prix_str = prix_val.strip()
                if not prix_str or 'devis' in prix_str.lower() or 'rappel' in prix_str.lower() or 'gratuit' in prix_str.lower():
                    data['prix'] = None
                    data['is_devis'] = True
                else:
                    cleaned_num = prix_str.upper().replace('MAD', '').replace('DH', '').replace(' ', '').replace(',', '.').strip()
                    try:
                        parsed_prix = float(cleaned_num)
                        if parsed_prix < 0:
                            raise serializers.ValidationError({'prix': "Le prix ne peut pas être négatif."})
                        data['prix'] = parsed_prix
                    except (ValueError, TypeError):
                        data['prix'] = None
                        data['is_devis'] = True

        # Strip privileged internal keys from public formulaire_data
        raw_fd = data.get('formulaire_data')
        if isinstance(raw_fd, dict):
            cleaned_fd = dict(raw_fd)
            for forbidden_key in ('facturation', 'montant_facture', 'montant_devis', 'workflow_history', 'date_overrides', 'server_pricing_v6'):
                cleaned_fd.pop(forbidden_key, None)
            data['formulaire_data'] = cleaned_fd

        # 4. Clean date_intervention & nullable CharFields (C01: heure_intervention optionnelle hors Heure précise)
        date_val = data.get('date_intervention')
        if date_val is not None:
            if isinstance(date_val, str) and not date_val.strip():
                data['date_intervention'] = None

        for nullable_char_field in (
            'heure_intervention',
            'preference_horaire',
            'frequency_label',
            'secteur_activite',
            'mode_contact_prefere',
        ):
            if nullable_char_field in data and data.get(nullable_char_field) is None:
                data[nullable_char_field] = ''

        # R-11 / A11 : auto-remplir secteur_activite et mode_contact_prefere depuis formulaire_data
        fd_crm = data.get('formulaire_data')
        if isinstance(fd_crm, dict):
            if not str(data.get('secteur_activite') or '').strip():
                sec_val = str(fd_crm.get('sector') or fd_crm.get('secteur') or fd_crm.get('secteur_activite') or '').strip()
                if sec_val:
                    data['secteur_activite'] = sec_val[:120]
            if not str(data.get('mode_contact_prefere') or '').strip():
                mc_val = str(fd_crm.get('contact_mode') or fd_crm.get('mode_contact_prefere') or '').strip().lower()
                if mc_val:
                    data['mode_contact_prefere'] = mc_val[:40]

        # 5. Fallback for client_nom / prenom if passed in formulaire_data
        if not data.get('client_nom'):
            fd = data.get('formulaire_data', {})
            if isinstance(fd, dict):
                nom = fd.get('nom') or fd.get('lastName') or fd.get('contactPerson') or fd.get('entityName') or fd.get('fullName') or ''
                if nom:
                    data['client_nom'] = nom

        if not data.get('client_prenom'):
            fd = data.get('formulaire_data', {})
            if isinstance(fd, dict):
                prenom = fd.get('prenom') or fd.get('firstName') or ''
                if prenom:
                    data['client_prenom'] = prenom

        return super().to_internal_value(data)

    def create(self, validated_data):
        from django.db import transaction
        from clients.models import Client
        from marketing.validators import validate_promo_for_booking

        # Capture promo input (PromoCode FK, raw string promo_code, or formulaire_data.promoCodeInput)
        promo_code = validated_data.pop('promo_code', None)
        validated_data.pop('audience', None)
        attachment_ids = validated_data.pop('attachment_ids', []) or []
        form_data = validated_data.get('formulaire_data', {})
        promo_input = promo_code
        if promo_input is None:
            raw_code = getattr(self, '_raw_promo_code_str', '')
            if raw_code:
                promo_input = raw_code
            elif isinstance(form_data, dict):
                candidate = (
                    form_data.get('promoCodeInput')
                    or form_data.get('promoCode')
                    or form_data.get('promo_code')
                )
                if candidate and str(candidate).strip():
                    promo_input = str(candidate).strip()

        # Extract client fields
        client_data = {
            'last_name': validated_data.pop('client_nom', ''),
            'first_name': validated_data.pop('client_prenom', ''),
            'phone': validated_data.pop('client_phone'),
            'email': validated_data.pop('client_email', '') or '',
            'whatsapp': validated_data.pop('client_whatsapp', '') or '',
            'city': validated_data.pop('client_ville', '') or '',
            'neighborhood': validated_data.pop('client_quartier', '') or '',
            'address': validated_data.pop('client_address', '') or '',
            'entity_name': validated_data.pop('client_entity', '') or '',
            'segment': validated_data.get('segment', Client.PARTICULIER),
        }

        phone = client_data.pop('phone').strip()
        client_name = (client_data['entity_name'] or f"{client_data['first_name']} {client_data['last_name']}").strip()

        with transaction.atomic():
            # Identification Logic
            id_statut = Demande.ID_NOUVELLE
            potential_duplicate = None
            client = None

            # 1. Search for existing client by canonical E.164 phone (plus legacy local format)
            from .validators_v6 import get_phone_lookup_variants
            phone_variants = get_phone_lookup_variants(phone)
            existing_client = (
                Client.objects.filter(phone__in=phone_variants, is_archived=False)
                .order_by('-created_at')
                .first()
            )
            if existing_client and existing_client.phone != phone:
                # Normaliser silencieusement l'ancien format stocké vers E.164 canonique (C12)
                if not Client.objects.filter(phone=phone).exclude(pk=existing_client.pk).exists():
                    existing_client.phone = phone
                    existing_client.save(update_fields=['phone'])

            if existing_client:
                # 2. Check for name consistency
                existing_name = existing_client.display_name.lower()
                provided_name = client_name.lower()
                
                if not provided_name or provided_name in existing_name or existing_name in provided_name:
                    # Confirmed match — fill ONLY missing/empty fields; never overwrite existing client PII
                    client = existing_client
                    id_statut = Demande.ID_EXISTANT
                    
                    updated_fields = []
                    for field_key in ('last_name', 'first_name', 'whatsapp', 'email', 'city', 'neighborhood', 'address', 'entity_name', 'contact_person'):
                        incoming_val = (client_data.get(field_key) or '').strip()
                        current_val = (getattr(client, field_key, '') or '').strip()
                        if incoming_val and not current_val:
                            setattr(client, field_key, incoming_val)
                            updated_fields.append(field_key)
                    if updated_fields:
                        client.save(update_fields=updated_fields)
                    
                    # Auto-assign to existing commercial
                    if existing_client.assigned_commercial:
                        validated_data['assigned_to'] = existing_client.assigned_commercial
                else:
                    # Potential duplicate
                    id_statut = Demande.ID_VERIF_REQUISE
                    potential_duplicate = existing_client
                    client = Client.objects.create(phone=phone, **client_data)
            else:
                # New client
                client = Client.objects.create(phone=phone, **client_data)

            # Automate segmentation uniquement si aucune audience/segment n'a été explicitement choisie
            service = validated_data.get('service')
            segment_provided = (
                'segment' in self.initial_data
                or 'audience' in self.initial_data
                or (isinstance(form_data, dict) and bool(form_data.get('audience')))
            )
            
            if service and not segment_provided:
                segment = get_segment_from_service(service)
                validated_data['segment'] = segment

            # Sync client segment & Ownership (only for new/duplicate clients or unassigned commercial)
            if client:
                client_updates = []
                if 'segment' in validated_data and id_statut != Demande.ID_EXISTANT:
                    client.segment = validated_data['segment']
                    client_updates.append('segment')
                if not client.assigned_commercial and validated_data.get('assigned_to'):
                    client.assigned_commercial = validated_data['assigned_to']
                    client_updates.append('assigned_commercial')
                if client_updates:
                    client.save(update_fields=client_updates)

            # V6 RC3 / RC4.1 : Validation calendrier & créneaux Africa/Casablanca (RES-01 / RES-02) + recalcul tarifaire serveur anti-falsification
            from decimal import Decimal
            from .pricing_engine import (
                QUOTE_ONLY_SERVICES,
                SLOT_BOOKING_SERVICES,
                PricingValidationError,
                apply_promo_to_v6_quote,
                build_subscription_promo_entitlement,
                calculate_v6_pricing,
                now_casablanca,
                resolve_service_code,
                validate_schedule_constraints,
            )

            fd_dict = dict(form_data) if isinstance(form_data, dict) else {}
            service_code = resolve_service_code(
                validated_data.get('service', ''),
                segment=validated_data.get('segment', ''),
            )
            is_sub_req = validated_data.get('frequency') == Demande.ABONNEMENT
            sched_type = (
                fd_dict.get('scheduling_type')
                or fd_dict.get('schedulingType')
                or fd_dict.get('timeType')
                or validated_data.get('preference_horaire')
                or ''
            )
            sched_slot = (
                fd_dict.get('scheduling_slot')
                or fd_dict.get('schedulingSlot')
                or ''
            )
            pref_horaire = validated_data.get('preference_horaire') or ''
            fixed_time_val = (
                fd_dict.get('fixed_time')
                or fd_dict.get('fixedTime')
                or validated_data.get('heure_intervention')
                or ''
            )
            req_weekdays = (
                fd_dict.get('weekdays')
                if fd_dict.get('weekdays') is not None
                else fd_dict.get('days')
            )
            server_now_casa = now_casablanca()
            is_slot_service = service_code in SLOT_BOOKING_SERVICES
            has_explicit_time_slot = bool(str(fixed_time_val).strip() or str(pref_horaire).strip() or str(sched_slot).strip())

            # Contrôles calendaires & horaires RES-01 / RES-02 (date/heure passée interdite, clôture demain matin 20h00 Maroc sans réouverture minuit)
            try:
                validate_schedule_constraints(
                    start_date=validated_data.get('date_intervention'),
                    is_subscription=is_sub_req,
                    scheduling_type=sched_type,
                    fixed_time=fixed_time_val,
                    scheduling_slot=sched_slot,
                    preference_horaire=pref_horaire,
                    service_code=service_code,
                    weekdays=req_weekdays,
                    now=server_now_casa,
                    require_date=False,
                    enforce_slot_cutoff=(service_code not in QUOTE_ONLY_SERVICES) and (is_slot_service or has_explicit_time_slot),
                    strict_unspecified_slot=is_slot_service,
                )
            except PricingValidationError as exc:
                raise serializers.ValidationError({exc.field: exc.message})

            # Services sur devis : interdire tout prix automatique imposé par le client
            if service_code in QUOTE_ONLY_SERVICES:
                validated_data['is_devis'] = True
                validated_data['prix'] = None

            v6_people = next(
                (
                    fd_dict.get(k)
                    for k in ('people', 'cleaners', 'nb_intervenantes', 'nb_intervenants', 'nb_personnel', 'numberOfPeople')
                    if fd_dict.get(k) is not None
                ),
                None,
            )
            v6_hours = next(
                (
                    fd_dict.get(k)
                    for k in ('hours', 'duration', 'duree', 'nb_heures', 'heures')
                    if fd_dict.get(k) is not None
                ),
                None,
            )
            v6_weekdays = (
                req_weekdays
                if req_weekdays is not None
                else fd_dict.get('jours_semaine')
            )
            v6_sched_slot = sched_slot or fd_dict.get('creneau') or ''

            has_v6_config = (
                service_code in ('menage_standard', 'grand_menage', 'menage_bureaux')
                and (
                    fd_dict.get('pricing_engine') == 'v6_rc3'
                    or (v6_people is not None and v6_hours is not None)
                    or promo_input is not None
                )
            )

            server_quote = None
            if has_v6_config:
                booking_city_v6 = (
                    client_data.get('city')
                    or fd_dict.get('city')
                    or fd_dict.get('ville')
                    or ''
                )
                booking_zone_v6 = (
                    fd_dict.get('zone_id')
                    or fd_dict.get('locationChoice')
                    or client_data.get('neighborhood')
                    or fd_dict.get('quartier')
                    or fd_dict.get('zone')
                    or ''
                )
                try:
                    server_quote = calculate_v6_pricing(
                        service=validated_data.get('service', ''),
                        mode='subscription' if is_sub_req else (fd_dict.get('mode') or fd_dict.get('mode_reservation') or 'once'),
                        city=booking_city_v6,
                        zone_id=booking_zone_v6,
                        people=v6_people,
                        hours=v6_hours,
                        start_date=validated_data.get('date_intervention') or fd_dict.get('date') or fd_dict.get('start_date') or fd_dict.get('date_debut'),
                        scheduling_type=sched_type,
                        fixed_time=fixed_time_val,
                        scheduling_slot=v6_sched_slot,
                        preference_horaire=pref_horaire,
                        frequency_per_week=(
                            fd_dict.get('frequency_per_week')
                            if fd_dict.get('frequency_per_week') is not None
                            else fd_dict.get('frequencyPerWeek')
                        ),
                        weekdays=v6_weekdays,
                        products=bool(fd_dict.get('products', fd_dict.get('avec_produits', False))),
                        cloths=bool(fd_dict.get('cloths', fd_dict.get('avec_equipements', False))),
                        grand_enabled=bool(fd_dict.get('grand_enabled', fd_dict.get('grandEnabled', False))),
                        grand_people=(
                            fd_dict.get('grand_people')
                            if fd_dict.get('grand_people') is not None
                            else fd_dict.get('grandPeople')
                        ),
                        grand_hours=(
                            fd_dict.get('grand_hours')
                            if fd_dict.get('grand_hours') is not None
                            else fd_dict.get('grandHours')
                        ),
                        grand_months=fd_dict.get('grand_months') or fd_dict.get('grandMonths') or 'recurring',
                        segment=validated_data.get('segment', ''),
                        now=server_now_casa,
                        enforce_slot_cutoff=True,
                        strict_unspecified_slot=is_slot_service,
                    )
                except PricingValidationError as exc:
                    raise serializers.ValidationError({exc.field: exc.message})

            # Enforce full server-side validation on promo_code if provided
            resolved_promo = None
            if promo_input is not None:
                booking_city = client_data.get('city') or ''
                if not booking_city and isinstance(form_data, dict):
                    booking_city = form_data.get('ville') or form_data.get('city') or ''

                if server_quote is not None:
                    # V6 RC3 : promotion appliquée uniquement sur main-d'œuvre éligible (hors transport)
                    booking_amount = server_quote.get('labor_eligible_for_promo')
                else:
                    booking_amount = None
                    if isinstance(form_data, dict):
                        for amount_key in ('originalPrice', 'montant_avant_remise', 'subtotal'):
                            if form_data.get(amount_key) not in (None, ''):
                                booking_amount = form_data.get(amount_key)
                                break
                    if booking_amount is None and not validated_data.get('is_devis'):
                        booking_amount = validated_data.get('prix')

                promo_result = validate_promo_for_booking(
                    promo_input,
                    segment=validated_data.get('segment', ''),
                    service=validated_data.get('service', ''),
                    phone=phone,
                    city=booking_city,
                    booking_mode=validated_data.get('frequency', ''),
                    order_amount=booking_amount,
                    client=client,
                )
                if not promo_result["valid"]:
                    raise serializers.ValidationError({
                        "promo_code": promo_result["message"]
                    })
                resolved_promo = promo_result["promo"]

            if server_quote is not None:
                if resolved_promo is not None:
                    try:
                        server_quote = apply_promo_to_v6_quote(
                            server_quote,
                            resolved_promo,
                            property_type=str(fd_dict.get('property_type') or fd_dict.get('house') or ''),
                            today=server_now_casa.date(),
                        )
                    except PricingValidationError as exc:
                        raise serializers.ValidationError({exc.field: exc.message})

                    if server_quote.get('mode') == 'subscription':
                        entitlement = build_subscription_promo_entitlement(
                            resolved_promo,
                            subscribed_at=server_now_casa,
                        )
                        if entitlement is not None:
                            fd_dict['promo_entitlement'] = entitlement

                submitted_prix = validated_data.get('prix')
                expected_total = server_quote.get('total')
                if submitted_prix is not None and expected_total is not None:
                    if abs(Decimal(str(submitted_prix)) - Decimal(str(expected_total))) > Decimal("1.00"):
                        raise serializers.ValidationError({
                            "prix": "Le tarif affiché ne correspond plus au calcul actualisé. Veuillez vérifier le récapitulatif avant de confirmer votre demande."
                        })

                validated_data['prix'] = expected_total
                validated_data['is_devis'] = bool(server_quote.get('is_devis', False))
                fd_dict['server_pricing_v6'] = server_quote
                if server_quote.get('price_excludes_travel'):
                    fd_dict['zone_requires_review'] = True
                    fd_dict['price_excludes_travel'] = True
                validated_data['formulaire_data'] = fd_dict

            # Normalisation provenance marketing (tracking.md — associée à l'ID unique de réservation)
            from .attribution import normalize_marketing_attribution
            raw_attr = validated_data.get('marketing_attribution')
            fallback_attr = fd_dict if isinstance(fd_dict, dict) else {}
            if raw_attr or any(
                fallback_attr.get(k)
                for k in ('utm_source', 'utm_medium', 'utm_campaign', 'gclid', 'gbraid', 'wbraid', 'fbclid', 'landing_url', 'referrer')
            ):
                validated_data['marketing_attribution'] = normalize_marketing_attribution(raw_attr, fallback_fields=fallback_attr)
            else:
                validated_data['marketing_attribution'] = normalize_marketing_attribution({})

            demande = Demande.objects.create(
                client=client,
                promo_code=resolved_promo,
                source=Demande.SITE,
                mode_paiement=Demande.VIREMENT,
                statut=Demande.EN_ATTENTE,
                identification_statut=id_statut,
                potential_duplicate_client=potential_duplicate,
                **validated_data
            )
            if attachment_ids:
                from .models import PrivateAttachment
                PrivateAttachment.objects.filter(
                    id__in=attachment_ids,
                    demande__isnull=True,
                    contact_lead__isnull=True,
                ).update(demande=demande)
            return demande


class AuditLogSerializer(serializers.ModelSerializer):
    user_name = serializers.CharField(source='user.full_name', read_only=True)

    class Meta:
        model = AuditLog
        fields = '__all__'


class FeteReligieuseSerializer(serializers.ModelSerializer):
    type_display = serializers.CharField(source='get_type_display', read_only=True)
    debut_suspension = serializers.DateField(read_only=True)
    fin_suspension = serializers.DateField(read_only=True)

    class Meta:
        model = FeteReligieuse
        fields = [
            'id', 'type', 'type_display', 'date', 'annee',
            'jours_avant', 'jours_apres', 'actif',
            'majoration_pourcentage',
            'debut_suspension', 'fin_suspension',
        ]


class PublicContactLeadCreateSerializer(serializers.ModelSerializer):
    """Serializer public (sans auth) pour enregistrer un lead / contact / SAV / candidature depuis le site web."""
    idempotency_key = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=128)
    attachment_ids = serializers.ListField(
        child=serializers.UUIDField(),
        write_only=True,
        required=False,
        default=list,
    )

    class Meta:
        model = ContactLead
        fields = [
            'segment', 'channel', 'entity_name', 'contact_name',
            'phone', 'email', 'city', 'service', 'secteur_activite', 'mode_contact_prefere',
            'booking_reference', 'notes',
            'source_page', 'landing_url', 'referrer', 'idempotency_key', 'attachment_ids',
            'utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term',
            'gclid', 'gbraid', 'wbraid', 'fbclid', 'marketing_attribution',
            'consent_application', 'consent_future_missions', 'consent_language',
            'consent_policy_version', 'consent_captured_at',
        ]

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        max_len_caps = {
            'source_page': 150,
            'landing_url': 500,
            'referrer': 500,
            'booking_reference': 80,
            'secteur_activite': 120,
            'mode_contact_prefere': 40,
            'utm_source': 150,
            'utm_medium': 150,
            'utm_campaign': 150,
            'utm_content': 150,
            'utm_term': 150,
            'gclid': 255,
            'gbraid': 255,
            'wbraid': 255,
            'fbclid': 255,
        }
        for nullable_str in ('secteur_activite', 'mode_contact_prefere'):
            if nullable_str in data and data.get(nullable_str) is None:
                data[nullable_str] = ''

        # R-11 / A11 : extraire secteur & mode de contact si transmis dans notes par un client existant
        notes_raw = str(data.get('notes') or '')
        if notes_raw:
            import re as _re
            if not str(data.get('secteur_activite') or '').strip():
                m_sec = _re.search(r'(?im)^Secteur(?:\s+d[\'’]activit[ée])?\s*:\s*(.+)$', notes_raw)
                if m_sec:
                    data['secteur_activite'] = m_sec.group(1).strip()[:120]
            if not str(data.get('mode_contact_prefere') or '').strip():
                m_mc = _re.search(r'(?im)^Mode\s+de\s+contact(?:\s+(?:souhait[ée]|pr[ée]f[ée]r[ée]))?\s*:\s*(.+)$', notes_raw)
                if m_mc:
                    data['mode_contact_prefere'] = m_mc.group(1).strip().lower()[:40]
        for field_name, max_len in max_len_caps.items():
            val = data.get(field_name)
            if isinstance(val, str) and len(val) > max_len:
                data[field_name] = val[:max_len]

        # Normalisation des alias de profil Contact (?profil=private|business|existing|job)
        seg_raw = str(data.get('segment') or '').strip().lower()
        seg_aliases = {
            'private': ContactLead.PARTICULIER,
            'b2c': ContactLead.PARTICULIER,
            'business': ContactLead.ENTREPRISE,
            'pro': ContactLead.ENTREPRISE,
            'b2b': ContactLead.ENTREPRISE,
            'existing': ContactLead.SAV,
            'client': ContactLead.SAV,
            'job': ContactLead.CANDIDAT,
            'recrutement': ContactLead.CANDIDAT,
        }
        if seg_raw in seg_aliases:
            data['segment'] = seg_aliases[seg_raw]

        if 'idempotency_key' in data and not str(data.get('idempotency_key') or '').strip():
            data['idempotency_key'] = None

        return super().to_internal_value(data)

    def validate(self, attrs):
        from .validators_v6 import normalize_and_validate_phone

        for key, value in list(attrs.items()):
            if isinstance(value, str):
                attrs[key] = value.strip()

        if not attrs.get('entity_name'):
            raise serializers.ValidationError({'entity_name': 'Veuillez renseigner votre nom ou le nom de votre entreprise.'})

        try:
            attrs['phone'] = normalize_and_validate_phone(attrs.get('phone', ''))
        except ValueError as exc:
            raise serializers.ValidationError({'phone': str(exc)})

        channel = attrs.get('channel') or ContactLead.CHANNEL_B2B_MODAL
        segment = attrs.get('segment') or ContactLead.ENTREPRISE

        # Aligner strictement segment et channel pour SAV et Recrutement (séparation CRM V6 RC3)
        if channel == ContactLead.CHANNEL_RECRUITMENT or segment == ContactLead.CANDIDAT:
            attrs['segment'] = ContactLead.CANDIDAT
            attrs['channel'] = ContactLead.CHANNEL_RECRUITMENT
        elif channel == ContactLead.CHANNEL_SAV or segment == ContactLead.SAV:
            attrs['segment'] = ContactLead.SAV
            attrs['channel'] = ContactLead.CHANNEL_SAV
        else:
            attrs['channel'] = channel
            attrs['segment'] = segment

        if attrs['channel'] == ContactLead.CHANNEL_B2B_MODAL and not attrs.get('city'):
            raise serializers.ValidationError({'city': 'Veuillez indiquer votre ville ou vos sites.'})

        return attrs

    def create(self, validated_data):
        from .attribution import normalize_marketing_attribution
        attachment_ids = validated_data.pop('attachment_ids', []) or []

        norm_attr = normalize_marketing_attribution(
            validated_data.get('marketing_attribution'),
            fallback_fields=validated_data,
        )
        validated_data['marketing_attribution'] = norm_attr
        if not norm_attr.get('consent_granted'):
            for tech_field in ('gclid', 'gbraid', 'wbraid', 'fbclid'):
                validated_data[tech_field] = ''

        lead = ContactLead.objects.create(**validated_data)

        if attachment_ids:
            from .models import PrivateAttachment
            PrivateAttachment.objects.filter(
                id__in=attachment_ids,
                demande__isnull=True,
                contact_lead__isnull=True,
            ).update(contact_lead=lead)

        try:
            if lead.segment == ContactLead.CANDIDAT or lead.channel == ContactLead.CHANNEL_RECRUITMENT:
                title = f"Nouvelle candidature : {lead.entity_name}"
                roles = ['admin', 'moderateur', 'rh', 'charge_recrutement']
                lien_url = '/leads?channel=recruitment_form'
            elif lead.segment == ContactLead.SAV or lead.channel == ContactLead.CHANNEL_SAV:
                ref_part = f" (Réf. {lead.booking_reference})" if lead.booking_reference else ""
                title = f"Nouvelle demande SAV : {lead.entity_name}{ref_part}"
                roles = ['admin', 'moderateur', 'responsable_operations', 'charge_operations']
                lien_url = '/leads?channel=sav_form'
            else:
                title = f"Nouveau lead : {lead.entity_name}"
                roles = ['admin', 'moderateur', 'responsable_commercial', 'commercial']
                lien_url = '/leads'

            AppNotification.objects.create(
                type='info',
                title=title,
                message=f"{lead.service or lead.get_channel_display()} — {lead.city or 'Ville non précisée'} ({lead.phone})",
                lien_url=lien_url,
                target_roles=roles,
            )
        except Exception:
            pass
        return lead


class ContactLeadSerializer(serializers.ModelSerializer):
    """Serializer complet back-office pour la gestion des Leads & Contacts."""
    assigned_to_name = serializers.SerializerMethodField()
    converted_by_name = serializers.SerializerMethodField()
    converted_demande_statut = serializers.SerializerMethodField()
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)
    channel_display = serializers.CharField(source='get_channel_display', read_only=True)
    is_commercial_lead = serializers.BooleanField(read_only=True)
    private_attachments = PrivateAttachmentSerializer(many=True, read_only=True)

    class Meta:
        model = ContactLead
        fields = [
            'id', 'segment', 'channel', 'channel_display', 'is_commercial_lead',
            'entity_name', 'contact_name', 'phone', 'email', 'city', 'service',
            'secteur_activite', 'mode_contact_prefere', 'booking_reference', 'notes',
            'statut', 'statut_display', 'commercial_notes',
            'source_page', 'landing_url', 'referrer', 'idempotency_key',
            'utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term',
            'gclid', 'gbraid', 'wbraid', 'fbclid', 'marketing_attribution',
            'private_attachments',
            'consent_application', 'consent_future_missions', 'consent_language',
            'consent_policy_version', 'consent_captured_at', 'consent_withdrawn_at',
            'closed_at', 'retention_delete_after',
            'assigned_to', 'assigned_to_name',
            'converted_demande', 'converted_demande_statut',
            'converted_at', 'converted_by', 'converted_by_name',
            'created_at', 'updated_at',
        ]
        read_only_fields = [
            'id', 'is_commercial_lead', 'private_attachments', 'converted_demande', 'converted_at', 'converted_by', 'created_at', 'updated_at',
        ]

    def get_assigned_to_name(self, obj):
        return getattr(obj.assigned_to, 'full_name', None) if obj.assigned_to else None

    def get_converted_by_name(self, obj):
        return getattr(obj.converted_by, 'full_name', None) if obj.converted_by else None

    def get_converted_demande_statut(self, obj):
        return obj.converted_demande.statut if obj.converted_demande else None

    def validate_statut(self, value):
        if value == ContactLead.CONVERTI:
            if not (self.instance and self.instance.converted_demande_id):
                raise serializers.ValidationError(
                    "Utilisez l'action de conversion pour passer un lead au statut « Converti en demande »."
                )
        return value
