from rest_framework import viewsets, status, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny, BasePermission
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from django_filters.rest_framework import DjangoFilterBackend
from django.core.files.base import ContentFile
from django.http import FileResponse, Http404
from django.db.models import Model
from django.db.models import Q
from .models import Demande, NRPLog, Document, AuditLog, ProfilShare, SubscriptionPlanning, AppNotification, FeteReligieuse, ContactLead
from .utils.document_generators import generate_devis_pdf, generate_recap_png
import datetime
from django.utils import timezone
import mimetypes
import os
from decimal import Decimal
from django.conf import settings
from .utils.whatsapp import WhatsAppService
from .serializers import (
    DemandeSerializer, DemandeListSerializer,
    NRPLogSerializer, DocumentSerializer,
    PublicDemandeCreateSerializer, AuditLogSerializer, DemandeHistoriqueSerializer,
    SubscriptionPlanningSerializer, AppNotificationSerializer, FeteReligieuseSerializer,
    PublicContactLeadCreateSerializer, ContactLeadSerializer
)
from accounts.serializers import UserSerializer
from accounts.permissions import RoleBasedPermission
from agencemenage.search_filters import CanonicalPhoneSearchFilter
from .filters import DemandeFilter
from .utils.profile_card import generate_profile_card


def calculate_statut_mois_prochain_py(today_day=None, statut_facturation=None, statut_paiement=None, explicit_override=None):
    if today_day is None:
        today_day = datetime.date.today().day

    if explicit_override in ['Stand-by', 'Résilié']:
        return explicit_override

    is_paid = (statut_facturation == 'Payé') or (statut_paiement in [Demande.INTEGRAL, 'integral', 'paye', 'payee'])
    if is_paid or explicit_override == 'Actif':
        return 'Actif'

    if today_day < 15:
        if explicit_override and explicit_override not in ['Suspendu', 'En attente', 'Actif', 'Non défini']:
            return explicit_override
        return 'Non défini'

    if 15 <= today_day <= 17:
        if explicit_override in ['Facture envoyée', 'Actif']:
            return explicit_override
        return 'Facture envoyée'

    if 18 <= today_day <= 22:
        if explicit_override in ['1er rappel', 'Actif']:
            return explicit_override
        return '1er rappel'

    if 23 <= today_day <= 26:
        if explicit_override in ['2e rappel', 'Actif']:
            return explicit_override
        return '2e rappel'

    if today_day >= 27:
        if explicit_override in ['Suspendu', 'Actif']:
            return explicit_override
        return 'Suspendu'

    return 'Non défini'


class DemandeViewSet(viewsets.ModelViewSet):
    queryset = Demande.objects.select_related('client', 'assigned_to').prefetch_related('nrp_logs', 'documents', 'private_attachments')
    filter_backends = [DjangoFilterBackend, CanonicalPhoneSearchFilter, filters.OrderingFilter]
    filterset_class = DemandeFilter
    search_fields = ['client__first_name', 'client__last_name', 'client__phone',
                     'client__whatsapp', 'client__entity_name', 'service']
    ordering_fields = ['created_at', 'date_intervention', 'statut']
    ordering = ['-created_at']
    
    def get_permissions(self):
        from accounts.permissions import RoleBasedPermission
        from rest_framework.permissions import IsAuthenticated
        return [IsAuthenticated(), RoleBasedPermission()]
    
    def get_queryset(self):
        return super().get_queryset()


    def list(self, request, *args, **kwargs):
        try:
            sync_all_active_subscriptions()
        except Exception as e:
            pass
        return super().list(request, *args, **kwargs)

    def get_serializer_class(self):
        if self.action == 'list':
            return DemandeListSerializer
        return DemandeSerializer

    @action(detail=False, methods=['get'], url_path='export-csv')
    def export_provenance_csv(self, request):
        """
        Exporte les réservations filtrées en CSV avec leur provenance marketing
        (ID unique, Source, Campagne, Support, Première & Dernière source, IDs techniques non publics).
        """
        import csv
        import io
        from django.http import HttpResponse
        from accounts.permissions import AIRBNB_ONLY_ROLES

        role = getattr(request.user, 'role', None)
        if role in AIRBNB_ONLY_ROLES:
            return Response(
                {'detail': "Vous n'avez pas l'autorisation d'exporter les réservations."},
                status=status.HTTP_403_FORBIDDEN,
            )

        qs = self.filter_queryset(self.get_queryset()).select_related('client')[:5000]

        def _safe_csv_cell(val) -> str:
            text = '' if val is None else str(val)
            # Protection contre l'injection de formules CSV (Excel/Sheets)
            if text and text[0] in ('=', '+', '-', '@', '\t', '\r'):
                return "'" + text
            return text

        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=';')
        writer.writerow([
            'ID réservation',
            'Date création',
            'Client',
            'Téléphone',
            'Ville',
            'Service',
            'Segment',
            'Statut',
            'Montant (MAD)',
            'Source marketing',
            'Campagne',
            'Support publicitaire',
            'Première source',
            'Dernière source',
            "Page d'arrivée",
            'Site référent',
            'GCLID',
            'GBRAID',
            'WBRAID',
            'FBCLID',
        ])

        for d in qs:
            attr = d.marketing_attribution if isinstance(d.marketing_attribution, dict) else {}
            tech = attr.get('technical_ids') if isinstance(attr.get('technical_ids'), dict) else {}
            client_name = d.client.display_name if d.client else ''
            client_phone = d.client.phone if d.client else ''
            client_city = d.client.city if d.client else ''
            writer.writerow([
                _safe_csv_cell(d.pk),
                _safe_csv_cell(d.created_at.strftime('%Y-%m-%d %H:%M') if d.created_at else ''),
                _safe_csv_cell(client_name),
                _safe_csv_cell(client_phone),
                _safe_csv_cell(client_city),
                _safe_csv_cell(d.service),
                _safe_csv_cell(d.segment),
                _safe_csv_cell(d.statut),
                _safe_csv_cell(d.prix if d.prix is not None else 'Sur devis'),
                _safe_csv_cell(attr.get('source_label') or 'Inconnue'),
                _safe_csv_cell(attr.get('campaign') or attr.get('utm_campaign') or ''),
                _safe_csv_cell(attr.get('medium') or attr.get('utm_medium') or ''),
                _safe_csv_cell(attr.get('first_source_label') or ''),
                _safe_csv_cell(attr.get('last_source_label') or ''),
                _safe_csv_cell(attr.get('landing_url') or ''),
                _safe_csv_cell(attr.get('referrer') or ''),
                _safe_csv_cell(tech.get('gclid') or ''),
                _safe_csv_cell(tech.get('gbraid') or ''),
                _safe_csv_cell(tech.get('wbraid') or ''),
                _safe_csv_cell(tech.get('fbclid') or ''),
            ])

        content = '\ufeff' + buf.getvalue()
        response = HttpResponse(content, content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="reservations_provenance_marketing.csv"'
        response['Cache-Control'] = 'private, no-store'
        return response

    def perform_create(self, serializer):
        serializer.save(assigned_to=self.request.user, created_by=self.request.user)

    def perform_update(self, serializer):
        instance = serializer.instance
        validated_data = serializer.validated_data

        # Auto-assign commercial if demand has none and is being updated/validated by an authenticated user
        if not instance.assigned_to and not validated_data.get('assigned_to') and self.request.user and self.request.user.is_authenticated:
            active_statuts = [
                Demande.ENCOURS,
                Demande.PRES_CONFIRMEE,
                Demande.PRES_EN_COURS,
                Demande.PRES_A_CONFIRMER,
                Demande.PRES_TERMINEE,
                Demande.TERMINE,
            ]
            if validated_data.get('statut') in active_statuts or instance.statut == Demande.EN_ATTENTE:
                serializer.validated_data['assigned_to'] = self.request.user

        changes = {}
        for field_name, new_value in validated_data.items():
            old_value = getattr(instance, field_name, None)
            old_log_value = self._to_log_value(old_value)
            new_log_value = self._to_log_value(new_value)
            if old_log_value != new_log_value:
                changes[field_name] = {
                    'old': old_log_value,
                    'new': new_log_value,
                }

        demande = serializer.save()

        # AM03 : mise à jour du cycle de vie du droit acquis promotionnel sur abonnement parent
        if demande.parent_demande is None and demande.frequency == Demande.ABONNEMENT:
            from .pricing_engine import (
                activate_subscription_promo_entitlement,
                revoke_subscription_promo_entitlement,
            )
            if demande.statut in (Demande.ANNULE, Demande.RESILIE):
                revoke_subscription_promo_entitlement(demande, reason=f"demande_{demande.statut}")
            elif demande.statut != Demande.EN_ATTENTE:
                fd_cur = demande.formulaire_data if isinstance(demande.formulaire_data, dict) else {}
                st_next = str(fd_cur.get('statut_mois_prochain') or '').strip().lower()
                if st_next in ('suspendu', 'stand-by', 'standby', 'résilié', 'resilie'):
                    revoke_subscription_promo_entitlement(demande, reason=f"status_{st_next}")
                else:
                    activate_subscription_promo_entitlement(demande)

        # Synchronize client assigned_commercial if not set
        if demande.assigned_to and demande.client and not demande.client.assigned_commercial:
            demande.client.assigned_commercial = demande.assigned_to
            demande.client.save(update_fields=['assigned_commercial'])

        # AUTOMATION: Sync child demands (ONLY for root parent subscription demands)
        if demande.parent_demande is None and demande.frequency == Demande.ABONNEMENT:
            try:
                if hasattr(demande, 'planning') and demande.planning:
                    sync_subscription_child_demands(demande, demande.planning)
            except Exception:
                pass

        # AUTOMATION: If this is a child demand, sync status change to parent date_overrides & planning.semaines
        if demande.parent_demande and demande.date_intervention:
            try:
                parent = demande.parent_demande
                child_iso = demande.date_intervention.isoformat()
                if not isinstance(parent.formulaire_data, dict):
                    parent.formulaire_data = {}
                overrides = parent.formulaire_data.setdefault('date_overrides', {})
                existing_ov = overrides.get(child_iso) or {}
                if existing_ov.get('statut') != demande.statut:
                    overrides[child_iso] = {**existing_ov, 'statut': demande.statut}
                    parent.save(update_fields=['formulaire_data'])

                if hasattr(parent, 'planning') and parent.planning and parent.planning.semaines:
                    p_semaines = list(parent.planning.semaines)
                    p_modified = False
                    for week in p_semaines:
                        if isinstance(week, dict) and isinstance(week.get('jours'), dict):
                            for day_k, day_v in week['jours'].items():
                                if isinstance(day_v, dict) and (day_v.get('demande_id') == demande.id or day_k == child_iso):
                                    if day_v.get('statut') != demande.statut:
                                        day_v['statut'] = demande.statut
                                        p_modified = True
                    if p_modified:
                        parent.planning.semaines = p_semaines
                        parent.planning.save(update_fields=['semaines'])
            except Exception:
                pass

        # AUTOMATION: Trigger feedback and update payment status if status changed to PRES_TERMINEE
        is_finished = changes.get('statut', {}).get('new') == Demande.PRES_TERMINEE
        if is_finished:
            # Paiement en attente
            demande.statut_paiement = Demande.EN_ATTENTE
            demande.save(update_fields=['statut_paiement'])
            self._trigger_automatic_feedback(demande)

        # AUTOMATION: Désactiver l'alerte et repasser en pres_en_cours si heures supplémentaires repoussent l'heure de fin
        if demande.statut == Demande.PRES_A_CONFIRMER:
            try:
                from demandes.utils.workflow_engine import calculate_start_end_datetimes, sync_child_status_to_parent
                now_local = timezone.localtime(timezone.now())
                _, end_dt, _, _ = calculate_start_end_datetimes(demande)
                if now_local < end_dt:
                    demande.statut = Demande.PRES_EN_COURS
                    if not isinstance(demande.formulaire_data, dict):
                        demande.formulaire_data = {}
                    demande.formulaire_data['derniere_alerte_fin_prestation_at'] = None
                    demande.formulaire_data['alerte_fin_prestation_count'] = 0
                    demande.formulaire_data['alerte_annulee_pour_heures_sup'] = True
                    demande.formulaire_data['derniere_annulation_alerte_at'] = now_local.isoformat()
                    demande.save(update_fields=['statut', 'formulaire_data'])
                    sync_child_status_to_parent(demande)
            except Exception:
                pass


        if changes:
            from .crm_events_v6 import (
                emit_booking_cancelled,
                emit_booking_confirmed,
                emit_quote_accepted,
                emit_quote_sent,
                emit_subscription_created,
            )
            new_devis_statut = changes.get('devis_statut', {}).get('new')
            if new_devis_statut == Demande.DEVIS_ENVOYE:
                emit_quote_sent(demande)
            elif new_devis_statut == Demande.DEVIS_ACCEPTE:
                emit_quote_accepted(demande)

            new_statut = changes.get('statut', {}).get('new')
            if new_statut in (Demande.ENCOURS, Demande.PRES_CONFIRMEE):
                emit_booking_confirmed(demande)
                if demande.frequency == Demande.ABONNEMENT and demande.parent_demande_id is None:
                    emit_subscription_created(demande)
            elif new_statut in (Demande.ANNULE, Demande.RESILIE):
                emit_booking_cancelled(demande, reason_raw=demande.avis_annulation)

            self._log_action(
                self.request.user,
                'update',
                demande,
                extra_data={'changes': changes}
            )

    def _trigger_automatic_feedback(self, demande):
        """Internal helper to send automatic feedback WhatsApp message."""
        client = demande.client
        if client and client.opt_out_feedback:
            # Client has unsubscribed
            self._log_action(None, 'feedback_skip_optout', demande)
            return

        # Check frequency & service type:
        # Skip automatic per-intervention feedback for Abonnements and Airbnb
        is_abonnement = (demande.frequency == Demande.ABONNEMENT) or bool(demande.parent_demande)
        service_lower = (demande.service or '').lower()
        is_airbnb = 'airbnb' in service_lower or 'air bnb' in service_lower

        if is_airbnb:
            self._log_action(None, 'feedback_skip_airbnb', demande)
            return

        if is_abonnement:
            # Check if this is the final child demand of the subscription month
            is_final_sub_demand = False
            if demande.parent_demande:
                sibling_demands = list(Demande.objects.filter(parent_demande=demande.parent_demande).order_by('id'))
                if sibling_demands and sibling_demands[-1].id == demande.id:
                    is_final_sub_demand = True
            
            if not is_final_sub_demand:
                self._log_action(None, 'feedback_skip_subscription_intermediate', demande)
                return

        # Prepare variables for template 'demande_feedback_client_v1'
        client_name = client.display_name if client else demande.formulaire_data.get('nom', 'Client')

        from .utils.whatsapp import WhatsAppService, get_commercial_for_demande
        commercial, commercial_phone = get_commercial_for_demande(demande)
        if not commercial_phone:
            import logging
            logger = logging.getLogger(__name__)
            logger.warning(f"Auto feedback WA skipped: No commercial phone found for demande {demande.id}")
            return

        from agencemenage.utils import generate_feedback_token
        target_id_for_link = demande.parent_demande_id if (is_abonnement and demande.parent_demande_id) else demande.id
        feedback_token = generate_feedback_token(target_id_for_link)
        feedback_link = f"https://feedback.agencemenage.ma/feedback/{feedback_token}"
        vars = [client_name, feedback_link]

        try:
            WhatsAppService.send_template_message(
                to=commercial_phone,
                template_name='demande_feedback_client_v1',
                variables=vars
            )
            self._log_action(None, 'auto_send_wa_feedback', demande, extra_data={'sent_to_commercial_phone': commercial_phone, 'is_abonnement': is_abonnement})
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Error sending auto feedback WA: {str(e)}")

    @action(detail=False, methods=['get'])
    def historique(self, request):
        queryset = Demande.objects.select_related('client', 'assigned_to').prefetch_related('profils_envoyes').order_by('-created_at')

        search = (request.query_params.get('search') or '').strip()
        if search:
            query = (
                Q(client__first_name__icontains=search)
                | Q(client__last_name__icontains=search)
                | Q(client__entity_name__icontains=search)
                | Q(service__icontains=search)
            )

            search_ref = search.lstrip('#').strip()
            if search_ref.isdigit():
                query |= Q(id=int(search_ref))

            queryset = queryset.filter(query)

        date_value = (request.query_params.get('date') or '').strip()
        if date_value:
            queryset = queryset.filter(created_at__date=date_value)

        page = self.paginate_queryset(queryset)
        serializer = DemandeHistoriqueSerializer(page if page is not None else queryset, many=True)

        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='export_csv')
    def export_csv(self, request):
        """Exporte l'historique complet en CSV en respectant les filtres de recherche/date."""
        import csv
        from django.http import HttpResponse

        queryset = Demande.objects.select_related('client').prefetch_related('profils_envoyes').order_by('-created_at')

        search = (request.query_params.get('search') or '').strip()
        if search:
            query = (
                Q(client__first_name__icontains=search)
                | Q(client__last_name__icontains=search)
                | Q(client__entity_name__icontains=search)
                | Q(service__icontains=search)
            )
            search_ref = search.lstrip('#').strip()
            if search_ref.isdigit():
                query |= Q(id=int(search_ref))
            queryset = queryset.filter(query)

        date_value = (request.query_params.get('date') or '').strip()
        if date_value:
            queryset = queryset.filter(created_at__date=date_value)

        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="historique_demandes.csv"'
        response.write('\ufeff')  # BOM for Excel

        writer = csv.writer(response, delimiter=';')
        writer.writerow([
            'Réf',
            'Date création',
            'Nom client',
            'Type de service',
            'Segment',
            'Profil',
            'Statut besoin',
            'Statut paiement',
            'Motif',
            'Source marketing',
            'Campagne',
            'Support publicitaire',
            'Première source',
            'Dernière source',
            'GCLID',
            'GBRAID',
            'WBRAID',
            'FBCLID',
        ])

        statut_display_map = dict(Demande.STATUT_CHOICES)
        paiement_display_map = dict(Demande.PAIEMENT_STATUT_CHOICES)
        segment_display_map = dict(Demande.SEGMENT_CHOICES)

        from agencemenage.utils import sanitize_csv_cell
        for d in queryset:
            client_name = d.client.display_name if d.client else ''
            profile = d.profils_envoyes.order_by('id').first()
            profil_name = profile.full_name if profile else ''
            motif = d.avis_annulation if d.statut == Demande.ANNULE else ''
            attr = d.marketing_attribution if isinstance(d.marketing_attribution, dict) else {}
            tech = attr.get('technical_ids') if isinstance(attr.get('technical_ids'), dict) else {}

            writer.writerow([sanitize_csv_cell(c) for c in [
                f'#{d.id}',
                d.created_at.strftime('%d/%m/%Y') if d.created_at else '',
                client_name,
                d.service or '',
                segment_display_map.get(d.segment, d.segment or ''),
                profil_name,
                statut_display_map.get(d.statut, d.statut or ''),
                paiement_display_map.get(d.statut_paiement, d.statut_paiement or ''),
                motif,
                attr.get('source_label') or 'Inconnue',
                attr.get('campaign') or attr.get('utm_campaign') or '',
                attr.get('medium') or attr.get('utm_medium') or '',
                attr.get('first_source_label') or '',
                attr.get('last_source_label') or '',
                tech.get('gclid') or '',
                tech.get('gbraid') or '',
                tech.get('wbraid') or '',
                tech.get('fbclid') or '',
            ]])

        return response

    @action(detail=False, methods=['get'])
    def notifications_urgentes(self, request):
        from django.utils import timezone
        import datetime
        limit_date = timezone.now() - datetime.timedelta(hours=20)
        
        urgentes = Demande.objects.select_related('client').filter(
            statut=Demande.EN_ATTENTE, 
            created_at__lte=limit_date
        ).order_by('created_at')
        
        data = []
        for d in urgentes:
            diff = timezone.now() - d.created_at
            hours = int(diff.total_seconds() // 3600)
            client_name = d.client.display_name if d.client else d.formulaire_data.get('nom', 'Client')
            data.append({
                'id': d.id,
                'client': client_name,
                'service': d.service,
                'hours_pending': hours,
                'created_at': d.created_at.isoformat()
            })
            
        return Response(data)

    @action(detail=True, methods=['post'])
    def valider(self, request, pk=None):
        """Valider une demande → statut EN_COURS"""
        demande = self.get_object()
        if demande.statut != Demande.EN_ATTENTE:
            return Response({'error': 'Seules les demandes en attente peuvent être validées.'}, status=400)
        if not demande.mode_paiement:
            return Response({'error': 'Veuillez définir le mode de paiement.'}, status=400)
        demande.statut = Demande.ENCOURS

        commercial_id = request.data.get('commercial_id') or request.data.get('assigned_to')
        if commercial_id:
            from accounts.models import User
            try:
                demande.assigned_to = User.objects.get(pk=commercial_id, is_active=True)
            except User.DoesNotExist:
                pass
        elif not demande.assigned_to and request.user and request.user.is_authenticated:
            demande.assigned_to = request.user

        demande.save()

        if demande.assigned_to and demande.client and not demande.client.assigned_commercial:
            demande.client.assigned_commercial = demande.assigned_to
            demande.client.save(update_fields=['assigned_commercial'])

        if demande.mode_paiement:
            init_statut_ui, init_statut_db = Demande.get_initial_statut_for_mode(demande.mode_paiement)
            current_ui = (demande.formulaire_data or {}).get('facturation', {}).get('statut_paiement_ui')
            if not current_ui or current_ui in ['non_confirme', 'Non confirmé']:
                if not isinstance(demande.formulaire_data, dict):
                    demande.formulaire_data = {}
                if 'facturation' not in demande.formulaire_data:
                    demande.formulaire_data['facturation'] = {}
                demande.formulaire_data['facturation']['statut_paiement_ui'] = init_statut_ui
                demande.formulaire_data['statut_paiement_ui'] = init_statut_ui
                demande.statut_paiement = init_statut_db
                demande.save(update_fields=['formulaire_data', 'statut_paiement'])

        # Synchronisation immédiate des interventions de l'abonnement lors de la validation
        if demande.frequency == Demande.ABONNEMENT and demande.parent_demande is None:
            from django.utils import timezone
            start_d = demande.date_intervention
            if not start_d and isinstance(demande.formulaire_data, dict):
                sd_str = demande.formulaire_data.get('date_demarrage') or demande.formulaire_data.get('date_debut')
                if sd_str:
                    try:
                        start_d = datetime.date.fromisoformat(str(sd_str)[:10])
                    except (ValueError, TypeError):
                        pass
            if not start_d:
                start_d = timezone.localdate()

            jours = extract_jours_intervention_from_demande(demande)
            planning_obj, _ = SubscriptionPlanning.objects.get_or_create(
                demande=demande,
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
            if planning_obj.statut != 'en_cours':
                planning_obj.statut = 'en_cours'
                update_fields.append('statut')
            if update_fields:
                planning_obj.save(update_fields=update_fields)

            try:
                sync_subscription_child_demands(demande, planning_obj)
            except Exception as e:
                import logging
                logging.getLogger(__name__).error(f"Error syncing child demands on validate for demande #{demande.id}: {e}", exc_info=True)

        from .crm_events_v6 import emit_booking_confirmed, emit_subscription_created
        emit_booking_confirmed(demande)
        if demande.frequency == Demande.ABONNEMENT and demande.parent_demande_id is None:
            from .pricing_engine import activate_subscription_promo_entitlement
            activate_subscription_promo_entitlement(demande)
            emit_subscription_created(demande)

        self._log_action(request.user, 'valider', demande)
        return Response(DemandeSerializer(demande).data)

    @action(detail=False, methods=['post'], url_path='sync-workflow')
    def sync_workflow(self, request):
        """Synchronise l'état des prestations en fonction des horaires et envoie les alertes."""
        from demandes.utils.workflow_engine import sync_prestation_workflow
        stats = sync_prestation_workflow()
        return Response({'success': True, 'stats': stats})

    @action(detail=True, methods=['post'], url_path='confirmer-fin')
    def confirmer_fin(self, request, pk=None):
        """Confirme qu'une prestation est terminée → statut PRES_TERMINEE"""
        demande = self.get_object()

        # Vérification facturation annulée / intervention gratuite
        facturation = (demande.formulaire_data or {}).get('facturation', {})
        statut_paiement_ui = facturation.get('statut_paiement_ui') or demande.statut_paiement
        is_free_or_cancelled = (
            statut_paiement_ui in ['intervention_gratuite', 'facturation_annulee'] or
            demande.statut_paiement in ['intervention_gratuite', 'facturation_annulee'] or
            facturation.get('facturation_annulee', False)
        )

        if not is_free_or_cancelled:
            # Si c'est un enfant d'abonnement, vérifier également le statut du parent
            effective_statut_ui = statut_paiement_ui
            if demande.parent_demande and (effective_statut_ui in ['non_confirme', 'Non confirmé', Demande.NON_PAYE, None, '']):
                parent_fact = (demande.parent_demande.formulaire_data or {}).get('facturation', {})
                parent_statut_ui = parent_fact.get('statut_paiement_ui') or demande.parent_demande.statut_paiement
                if parent_statut_ui and parent_statut_ui not in ['non_confirme', 'Non confirmé', Demande.NON_PAYE]:
                    effective_statut_ui = parent_statut_ui

            # 1. Vérification du statut de paiement
            if effective_statut_ui in ['non_confirme', 'Non confirmé'] or (demande.statut_paiement == Demande.NON_PAYE and effective_statut_ui in ['non_confirme', 'Non confirmé', None, '']):
                return Response(
                    {'error': "Impossible de valider la prestation comme terminée : le statut de paiement est « Non confirmé »."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # 2. Vérification des parts
            parts = demande.parts_repartition or facturation.get('parts_repartition', [])
            if (not parts or not isinstance(parts, list)) and demande.parent_demande:
                parent_fact = (demande.parent_demande.formulaire_data or {}).get('facturation', {})
                parent_parts = demande.parent_demande.parts_repartition or parent_fact.get('parts_repartition', [])
                if isinstance(parent_parts, list) and len(parent_parts) > 0:
                    parts = parent_parts

            total_parts = sum(float(p.get('amount') or 0) for p in parts) if isinstance(parts, list) else 0
            single_part = float(facturation.get('part_profil') or facturation.get('montant_agence_doit_profil') or 0)

            all_internes = False
            if isinstance(parts, list) and len(parts) > 0:
                if any(not p.get('profile_id') for p in parts):
                    return Response(
                        {'error': "Impossible de valider la prestation comme terminée : un profil n'a pas été sélectionné dans les parts."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                from agents.models import Agent
                profile_ids = [p.get('profile_id') for p in parts if p.get('profile_id')]
                agents = Agent.objects.filter(id__in=profile_ids)
                agent_dict = {a.id: a for a in agents}
                all_internes = len(profile_ids) > 0 and all(agent_dict.get(pid) and agent_dict[pid].categorie == 'interne' for pid in profile_ids)

            parts_valid = (total_parts > 0 or single_part > 0 or all_internes)
            if not parts_valid:
                return Response(
                    {'error': "Impossible de valider la prestation comme terminée : les parts des intervenantes ne sont pas validées."},
                    status=status.HTTP_400_BAD_REQUEST
                )

        demande.statut = Demande.PRES_TERMINEE
        if demande.statut_paiement == Demande.NON_PAYE:
            demande.statut_paiement = Demande.EN_ATTENTE
        demande.save()
        
        self._trigger_automatic_feedback(demande)
        self._log_action(request.user, 'confirmer_fin_prestation', demande, extra_data={
            'confirmed_by': getattr(request.user, 'full_name', '') or getattr(request.user, 'username', '') or 'Système'
        })
        return Response(DemandeSerializer(demande).data)

    @action(detail=True, methods=['post'], url_path='heures-supplementaires')
    def heures_supplementaires(self, request, pk=None):
        """
        Définit ou ajoute des heures supplémentaires pour une prestation.
        Si la prestation est au statut PRES_A_CONFIRMER et que la nouvelle heure de fin
        est dans le futur (now < new_end_dt) :
        - Désactive immédiatement l'alerte initiale et annule les notifications WhatsApp récurrentes.
        - Repasse la prestation au statut PRES_EN_COURS.
        - L'alerte reprendra uniquement à partir de la nouvelle heure de fin calculée.
        """
        from demandes.utils.workflow_engine import calculate_start_end_datetimes, sync_child_status_to_parent
        demande = self.get_object()

        try:
            heures = float(request.data.get('heures', 0))
        except (ValueError, TypeError):
            return Response({'error': "Valeur d'heures supplémentaires invalide."}, status=status.HTTP_400_BAD_REQUEST)

        if heures < 0:
            return Response({'error': "Le nombre d'heures supplémentaires ne peut pas être négatif."}, status=status.HTTP_400_BAD_REQUEST)

        motif = str(request.data.get('motif', '')).strip()

        if not isinstance(demande.formulaire_data, dict):
            demande.formulaire_data = {}

        now = timezone.localtime(timezone.now())

        # Enregistrer les heures supplémentaires
        demande.formulaire_data['heures_supplementaires'] = heures
        if motif:
            demande.formulaire_data['motif_heures_supplementaires'] = motif

        # Recalculer les horaires avec les heures supplémentaires
        start_dt, end_dt, start_time, duration_hours = calculate_start_end_datetimes(demande)

        # Si l'alerte était active (PRES_A_CONFIRMER) et que la nouvelle fin est dans le futur :
        alerte_desactivee = False
        if demande.statut == Demande.PRES_A_CONFIRMER and now < end_dt:
            demande.statut = Demande.PRES_EN_COURS
            # Désactiver l'alerte et annuler les notifications WhatsApp
            demande.formulaire_data['derniere_alerte_fin_prestation_at'] = None
            demande.formulaire_data['alerte_fin_prestation_count'] = 0
            demande.formulaire_data['alerte_annulee_pour_heures_sup'] = True
            demande.formulaire_data['derniere_annulation_alerte_at'] = now.isoformat()
            alerte_desactivee = True

        demande.save(update_fields=['statut', 'formulaire_data'])
        sync_child_status_to_parent(demande)

        self._log_action(request.user, 'ajout_heures_supplementaires', demande, extra_data={
            'heures_supplementaires': heures,
            'nouvelle_fin': end_dt.strftime('%H:%M'),
            'duree_totale': duration_hours,
            'alerte_desactivee': alerte_desactivee,
            'motif': motif,
        })

        return Response({
            'success': True,
            'demande': DemandeSerializer(demande).data,
            'heures_supplementaires': heures,
            'nouvelle_heure_fin': end_dt.strftime('%H:%M'),
            'nouvelle_heure_fin_display': end_dt.strftime('%Hh%M'),
            'duree_totale': duration_hours,
            'alerte_desactivee': alerte_desactivee,
            'message': f"{heures}h supplémentaire(s) enregistrée(s). Nouvelle heure de fin : {end_dt.strftime('%Hh%M')}."
        })

    @action(detail=True, methods=['post'])
    def annuler(self, request, pk=None):
        """Annuler une demande."""
        demande = self.get_object()
        avis = request.data.get('avis_annulation', '')
        cancel_type = request.data.get('cancel_type', 'besoin')
        if cancel_type == 'intervention':
            demande._only_cancel_intervention = True
        demande.statut = Demande.ANNULE
        demande.avis_annulation = avis
        demande.save()
        if demande.frequency == Demande.ABONNEMENT and demande.parent_demande_id is None and cancel_type != 'intervention':
            from .pricing_engine import revoke_subscription_promo_entitlement
            revoke_subscription_promo_entitlement(demande, reason="demande_annulee")
        from .crm_events_v6 import emit_booking_cancelled
        emit_booking_cancelled(demande, reason_raw=avis, cancel_type=cancel_type)
        self._log_action(request.user, 'annuler', demande, extra_data={'cancel_type': cancel_type})
        return Response(DemandeSerializer(demande).data)

    @action(detail=True, methods=['post'])
    def nrp(self, request, pk=None):
        """Marquer un appel sans réponse (NRP)."""
        demande = self.get_object()
        notes = request.data.get('notes', '')
        NRPLog.objects.create(demande=demande, commercial=request.user, notes=notes)
        # On utilise une requête directe pour éviter le cache du prefetch_related
        count = NRPLog.objects.filter(demande=demande).count()
        return Response({'nrp_count': count})

    @action(detail=True, methods=['post'])
    def affecter(self, request, pk=None):
        """Affecter la demande à un commercial."""
        demande = self.get_object()
        commercial_id = request.data.get('commercial_id')
        if not commercial_id:
            return Response({'error': 'commercial_id requis'}, status=400)
        from accounts.models import User
        try:
            commercial = User.objects.get(pk=commercial_id, is_active=True)
        except User.DoesNotExist:
            return Response({'error': 'Commercial introuvable'}, status=404)
        demande.assigned_to = commercial
        demande.save()
        self._log_action(request.user, 'affecter', demande, extra_data={'commercial_id': commercial_id, 'commercial_name': commercial.full_name})
        return Response(DemandeSerializer(demande).data)

    @action(detail=True, methods=['post'])
    def affecter_operations(self, request, pk=None):
        """Affecter la demande à un chargé d'opérations."""
        demande = self.get_object()
        ops_id = request.data.get('operations_id')
        if not ops_id:
            return Response({'error': 'operations_id requis'}, status=400)
        from accounts.models import User
        try:
            ops_user = User.objects.get(pk=ops_id, is_active=True, role='charge_operations')
        except User.DoesNotExist:
            return Response({'error': 'Chargé d\'opérations introuvable'}, status=404)
        demande.assigned_to_operations = ops_user
        demande.save()
        self._log_action(request.user, 'affecter_operations', demande, extra_data={'operations_id': ops_id, 'operations_name': ops_user.full_name})
        return Response(DemandeSerializer(demande).data)

    @action(detail=True, methods=['post'])
    def confirmer_cao(self, request, pk=None):
        """Confirmer avant opération (CAO)."""
        demande = self.get_object()
        demande.cao = True
        demande.save()
        return Response({'cao': True})

    @action(detail=True, methods=['post'])
    def confirmer_client(self, request, pk=None):
        """Confirme que le client suspect est bien le même que potential_duplicate_client."""
        demande = self.get_object()
        if not demande.potential_duplicate_client:
            return Response({'error': 'Aucun doublon potentiel détecté.'}, status=400)
        
        old_client = demande.client
        target_client = demande.potential_duplicate_client
        
        # Link demand to existing client
        demande.client = target_client
        demande.identification_statut = Demande.ID_EXISTANT
        demande.potential_duplicate_client = None
        demande.save()
        
        # Delete temporary client if no other demands
        if old_client and old_client != target_client:
            if old_client.demandes.count() == 0:
                old_client.delete()
        
        self._log_action(request.user, 'confirmer_client_existant', demande, extra_data={'client_id': target_client.id})
        return Response(DemandeSerializer(demande).data)

    @action(detail=True, methods=['post'])
    def nouveau_client(self, request, pk=None):
        """Confirme qu'il s'agit d'un nouveau client (numéro réattribué)."""
        demande = self.get_object()
        if not demande.potential_duplicate_client:
            return Response({'error': 'Aucun doublon potentiel détecté.'}, status=400)
        
        old_client = demande.potential_duplicate_client
        current_client = demande.client
        
        # Dissociate phone from old client
        if old_client.phone == current_client.phone:
            if not old_client.phone_history:
                old_client.phone_history = []
            old_client.phone_history.append({
                'phone': old_client.phone,
                'date_end': datetime.datetime.now().isoformat(),
                'status': 'inactive'
            })
            # Clear or prefix old phone
            old_client.phone = f"OLD_{old_client.id}_{old_client.phone}"
            old_client.save()
            
        demande.identification_statut = Demande.ID_NOUVELLE
        demande.potential_duplicate_client = None
        demande.save()
        
        self._log_action(request.user, 'confirmer_nouveau_client_reattribue', demande)
        return Response(DemandeSerializer(demande).data)

    @action(detail=True, methods=['post'])
    def generate_document(self, request, pk=None):
        """Génère un document (PDF ou PNG) pour cette demande."""
        demande = self.get_object()
        doc_type = request.data.get('type')  # 'devis', 'png' or 'facture'
        
        if doc_type not in ['devis', 'png', 'facture']:
            return Response({'error': 'Type de document invalide (devis, png ou facture requis)'}, status=400)
            
        client = demande.client
        client_nom = client.display_name if client else "Client"
        client_phone = client.phone if client else ""
        client_adresse = demande.formulaire_data.get('adresse', client.neighborhood if client else "")
        
        # Préparation des données pour le générateur
        data = {
            'numero': str(demande.pk),
            'date': datetime.datetime.now().strftime("%d %B %Y"),
            'client_nom': client_nom,
            'client_telephone': client_phone,
            'client_adresse': client_adresse,
            'service_type': demande.service,
            'segment': demande.get_segment_display(),
            'intervenants': demande.formulaire_data.get('nb_intervenants', demande.formulaire_data.get('nb_personnel', 1)),
            'frequence': demande.frequency_label or demande.get_frequency_display(),
            'total': f"{demande.prix}" if demande.prix else "À définir"
        }
        
        try:
            from .utils.document_helpers import generate_demande_document
            month_index = request.data.get('month_index')
            doc = generate_demande_document(demande, doc_type, user=request.user, month_index=month_index)
            self._log_action(request.user, f'generate_{doc_type}', demande)
            return Response(DocumentSerializer(doc).data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': str(e)}, status=500)

    @action(detail=True, methods=['post'])
    def send_whatsapp(self, request, pk=None): 
        """Action manuelle pour envoyer un document spécifique via WhatsApp."""
        demande = self.get_object()
        doc_type = request.data.get('type')  # 'devis', 'png', 'cao_profil', 'feedback'
        profile_agent_id = request.data.get('profile_agent_id')
        # Le frontend peut fournir directement l'URL publique du document uploadé
        frontend_media_url = request.data.get('media_url')
        
        if not doc_type:
            return Response({'error': 'Le type de document est requis.'}, status=400)
            
        if not doc_type:
            return Response({'error': 'Le type de document est requis.'}, status=400)
            
        from .utils.whatsapp import WhatsAppService, get_commercial_for_demande
        
        commercial, commercial_phone = get_commercial_for_demande(demande, user=request.user)
        if not commercial_phone:
            return Response({
                'error': "Aucun commercial avec un numéro WhatsApp valide n'est assigné à cette demande. Veuillez attribuer un commercial ayant un numéro de téléphone."
            }, status=400)
                
        client_name = demande.client.display_name if demande.client else demande.client_name or demande.formulaire_data.get('nom', 'Client')
        commercial_name = getattr(commercial, 'full_name', '') or getattr(commercial, 'first_name', '') or "Commercial"
        
        import logging
        logger = logging.getLogger(__name__)
        
        # Initialisation
        media_url = None
        wa_media_type = None

        # Feature flag "Bypass" : Ne pas envoyer réellement les nouveaux templates s'ils sont instables ou non validés
        BYPASS_NEW_TEMPLATES = getattr(settings, 'BYPASS_NEW_WA_TEMPLATES', False)

        # Pour les types utilisant un document (devis, png, facture)
        if doc_type in ['devis', 'png', 'facture']:
            # Priorité 1 : URL fournie par le frontend (document fraîchement uploadé)
            if frontend_media_url:
                api_base = str(getattr(settings, 'API_BASE_URL', '') or '').rstrip('/')
                allowed_media_prefixes = ('/api/media/',)
                if api_base:
                    allowed_media_prefixes = (f"{api_base}/api/media/", f"{api_base}/media/", '/api/media/')
                if not isinstance(frontend_media_url, str) or not frontend_media_url.strip().startswith(allowed_media_prefixes):
                    return Response({'error': 'URL de média non autorisée.'}, status=400)
                media_url = frontend_media_url.strip()
                logger.info(f"WhatsApp: Using frontend-provided media_url: {media_url}")
            else:
                # Priorité 2 : Construire l'URL depuis le dernier document en base
                month_index = request.data.get('month_index')
                if month_index:
                    doc = demande.documents.filter(type_document=doc_type, nom__icontains=f"M{month_index}").order_by('-created_at').first()
                else:
                    doc = demande.documents.filter(type_document=doc_type).order_by('-created_at').first()

                if not doc:
                    return Response({'error': f'Aucun document de type "{doc_type}" trouvé. Veuillez d\'abord générer le document.'}, status=404)
                
                if not doc.fichier or not doc.fichier.name:
                    return Response({'error': f'Le document existe mais n\'a pas de fichier attaché. Veuillez le re-générer.'}, status=404)
                
                media_url = f"{settings.API_BASE_URL}{doc.fichier.url}"
                logger.info(f"WhatsApp: Constructed media_url from DB: {media_url}")
            
            wa_media_type = 'document' if doc_type in ['devis', 'facture'] else 'image'
            # Définition des templates et variables
        template = None
        vars = []

        # Helper : résoudre le prix depuis formulaire_data (calculateur frontend) ou demande.prix
        def _get_prix_display():
            form = demande.formulaire_data or {}
            if doc_type == 'devis':
                if demande.montant_devis is not None and float(demande.montant_devis) > 0:
                    return f"{demande.montant_devis:,.0f}".replace(",", " ") + " MAD"
                for key in ['montant_devis', 'montant_devis_base', 'devis_total_base', 'mensuel_base', 'prix']:
                    val = form.get(key)
                    if val is not None:
                        try:
                            n = float(str(val).replace(' ', '').replace(',', '.'))
                            if n > 0:
                                return f"{n:,.0f}".replace(",", " ") + " MAD"
                        except (ValueError, TypeError):
                            pass
                if demande.prix is not None:
                    return f"{demande.prix:,.0f}".replace(",", " ") + " MAD"
            elif doc_type == 'facture':
                if demande.montant_facture is not None and float(demande.montant_facture) > 0:
                    return f"{demande.montant_facture:,.0f}".replace(",", " ") + " MAD"
                for key in ['montant_facture', 'total_ttc', 'montant_ttc', 'montant_total', 'total', 'montant']:
                    val = form.get(key)
                    if val is not None:
                        try:
                            n = float(str(val).replace(' ', '').replace(',', '.'))
                            if n > 0:
                                return f"{n:,.0f}".replace(",", " ") + " MAD"
                        except (ValueError, TypeError):
                            pass

            # Fallback général
            for key in ['total', 'total_ht', 'total_ttc', 'prix_total', 'montant_total', 'montant', 'prix']:
                val = form.get(key)
                if val is not None:
                    try:
                        n = float(str(val).replace(' ', '').replace(',', '.'))
                        if n > 0:
                            return f"{n:,.0f}".replace(",", " ") + " MAD"
                    except (ValueError, TypeError):
                        pass
            if demande.prix is not None:
                return f"{demande.prix:,.0f}".replace(",", " ") + " MAD"
            return "Sur devis"

        prix_display = _get_prix_display()

        if doc_type == 'devis':
            if BYPASS_NEW_TEMPLATES:
                # Garde-fou : template générique unique si les templates par service
                # ne sont pas encore validés dans 360dialog.
                template = 'envoi_devis_client'
                vars = [client_name, demande.devis_numero(), demande.service]
            else:
                from .utils.devis_templates import get_devis_template
                template, vars = get_devis_template(demande, client_name)

        elif doc_type == 'png':
            template = 'envoi_resume_client'
            vars = [
                client_name, 
                demande.service, 
                demande.date_intervention.strftime('%d/%m/%Y') if demande.date_intervention else "Non définie",
                demande.heure_intervention or "—",
                prix_display
            ]
            
        elif doc_type == 'facture':
            template = 'facture_client'
            month_index = request.data.get('month_index')
            if month_index:
                weeks = demande.planning.semaines if (demande.planning and demande.planning.semaines) else []
                max_month = 1
                for w in weeks:
                    if isinstance(w, dict) and w.get('mois', 1) > max_month:
                        max_month = w.get('mois', 1)
                
                monthly_price = float(demande.prix) / max_month if (demande.prix and max_month > 0) else 0.0
                formatted_total = f"{monthly_price:,.2f}".replace(",", " ")
                invoice_num = f"AM/F{demande.id:03d}-M{month_index}/{datetime.datetime.now().year}"
                service_display = f"{demande.service} - Mois {month_index}"
            else:
                formatted_total = f"{demande.prix:,.2f}".replace(",", " ") if demande.prix else prix_display
                invoice_num = f"AM/F{demande.id:03d}/{datetime.datetime.now().year}"
                service_display = demande.service
            
            vars = [
                client_name,
                invoice_num,
                datetime.date.today().strftime('%d/%m/%Y'),
                service_display,
                formatted_total
            ]
            
        elif doc_type == 'cao_profil':
            template = 'envoi_profil_candidate_v1'
            profiles = demande.profils_envoyes.order_by('id')

            if profile_agent_id:
                profiles = profiles.filter(pk=profile_agent_id)

            if not profiles.exists():
                return Response({'error': 'Aucun profil assigné pour cet envoi.'}, status=400)

            results = []
            success_count = 0

            for agent in profiles:
                share, _ = ProfilShare.objects.get_or_create(demande=demande, agent=agent)
                profile_link = f"https://profil.agencemenage.ma/view/{share.uuid}"
                vars = [client_name, profile_link]

                # Tenter de trouver la fiche profil PNG correspondante
                media_url = None
                wa_media_type = 'image'
                
                doc = demande.documents.filter(type_document='png', nom__icontains=agent.last_name).order_by('-created_at').first()
                
                # Si manquant, tenter de générer à la volée
                if not doc:
                    doc = self._generate_agent_profile_card(demande, agent, request.user)
                
                if doc and doc.fichier:
                    media_url = f"{settings.API_BASE_URL}{doc.fichier.url}"
                else:
                    # FALLBACK CRITIQUE : Si aucune fiche ne peut être générée, envoyer le logo par défaut
                    # car WhatsApp exige un média valide pour ce template.
                    # On utilise l'URL du logo du site s'il existe, sinon un placeholder propre.
                    media_url = "https://agencemenage.ma/favicon.ico" # Fallback temporaire valide
                    logger.warning(f"WhatsApp: Fallback logo used for agent {agent.id} because PNG generation failed.")
                    # Optionnel: Essayer de trouver un document 'logo' dans la base
                    logo_doc = Document.objects.filter(type_document='png', nom__icontains='logo').first()
                    if logo_doc and logo_doc.fichier:
                        media_url = f"{settings.API_BASE_URL}{logo_doc.fichier.url}"


                res = WhatsAppService.send_template_message(
                    to=commercial_phone,
                    template_name=template,
                    media_url=media_url,
                    media_type=wa_media_type,
                    variables=vars
                )

                sent = bool(res)
                if sent:
                    success_count += 1
                    self._log_action(
                        request.user,
                        f'send_wa_{doc_type}',
                        demande,
                        extra_data={
                            'agent_id': agent.id,
                            'agent_name': getattr(agent, 'full_name', '') or f"{agent.first_name} {agent.last_name}".strip(),
                            'sent_to_commercial_phone': commercial_phone,
                        }
                    )

                results.append({
                    'agent_id': agent.id,
                    'agent_name': getattr(agent, 'full_name', '') or f"{agent.first_name} {agent.last_name}".strip(),
                    'success': sent,
                })

            if success_count > 0:
                return Response({
                    'success': True,
                    'sent_to_commercial': True,
                    'commercial_name': commercial_name,
                    'commercial_phone': commercial_phone,
                    'message': f"Les fiches profil ont été envoyées sur le WhatsApp du commercial {commercial_name} ({commercial_phone}) pour transfert au client.",
                    'sent_count': success_count,
                    'total': profiles.count(),
                    'results': results,
                })

            return Response({'error': "Échec de l'envoi WhatsApp via l'API (Service tiers indisponible ou bloqué).", 'results': results}, status=502)
            
        elif doc_type == 'feedback':
            template = 'demande_feedback_client_v1'
            from agencemenage.utils import generate_feedback_token
            target_id_for_link = demande.parent_demande_id or demande.id
            feedback_token = generate_feedback_token(target_id_for_link)
            feedback_link = f"https://feedback.agencemenage.ma/feedback/{feedback_token}"
            vars = [client_name, feedback_link]
        else:
            return Response({'error': f"Type non supporté : {doc_type}"}, status=400)
            
        if not template:
            return Response({'error': f"Template non défini pour le type {doc_type}"}, status=500)
            
        # Appel API réel
        res = WhatsAppService.send_template_message(
            to=commercial_phone,
            template_name=template,
            media_url=media_url,
            media_type=wa_media_type,
            variables=vars
        )
        
        if res:
            self._log_action(request.user, f'send_wa_{doc_type}', demande, extra_data={'sent_to_commercial_phone': commercial_phone})
            return Response({
                'success': True,
                'sent_to_commercial': True,
                'commercial_name': commercial_name,
                'commercial_phone': commercial_phone,
                'message': f"Le message WhatsApp a été envoyé sur le WhatsApp du commercial {commercial_name} ({commercial_phone}) pour transfert au client.",
                'wa_response': res
            })
        else:
            return Response({'error': "Échec de l'envoi WhatsApp via l'API (Service tiers indisponible ou bloqué)."}, status=502)

    @action(detail=True, methods=['post'])
    def envoyer_profil(self, request, pk=None):
        """Affecter/envoyer un profil agent à cette demande."""
        demande = self.get_object()
        agent_id = request.data.get('agent_id')
        if not agent_id:
            return Response({'error': 'agent_id requis'}, status=400)
        from agents.models import Agent
        try:
            agent = Agent.objects.get(pk=agent_id)
        except Agent.DoesNotExist:
            return Response({'error': 'Profil introuvable'}, status=404)

        if agent.is_archived or agent.statut == 'desactive':
            return Response({'error': "Impossible d'affecter un profil désactivé."}, status=400)
        
        # Restriction pour le rôle chargé d'opérations
        if request.user.role == 'charge_operations':
            if agent.assigned_to != request.user:
                return Response({'error': "Vous ne pouvez postuler que les profils qui vous sont assignés."}, status=403)

        if not demande.profils_envoyes.filter(pk=agent.pk).exists():
            demande.profils_envoyes.add(agent)

        # Auto-update parts_repartition for automatic validation
        parts = list(demande.parts_repartition) if isinstance(demande.parts_repartition, list) else []
        if not any(str(p.get('profile_id')) == str(agent.pk) for p in parts if isinstance(p, dict)):
            is_interne = (getattr(agent, 'categorie', None) == 'interne')
            fd = demande.formulaire_data if isinstance(demande.formulaire_data, dict) else {}
            nb_h = float(fd.get('duree_heures') or fd.get('nb_heures') or demande.nb_heures or 4)
            rate_val = 0 if is_interne else 30
            amt = 0 if is_interne else round(nb_h * rate_val, 2)
            parts.append({
                'profile_id': agent.pk,
                'hours': nb_h,
                'rate_value': rate_val,
                'rate_type': 'taux_horaire_standard',
                'amount': amt,
                'is_delegate': len(parts) == 0,
            })
            total_parts = sum(p.get('amount', 0) for p in parts)
            prix_val = float(demande.prix or 0)
            part_ag = max(0.0, round(prix_val - total_parts, 2))
            demande.parts_repartition = parts
            demande.part_agence = Decimal(str(part_ag))
            if isinstance(demande.formulaire_data, dict):
                fact = demande.formulaire_data.setdefault('facturation', {})
                fact['parts_repartition'] = parts
                fact['part_agence'] = part_ag
                if fact.get('statut_paiement_ui') == 'agence_payee_client':
                    fact['montant_agence_doit_profil'] = total_parts
                elif fact.get('statut_paiement_ui') == 'profil_paye_client':
                    fact['montant_profil_doit_agence'] = part_ag
                demande.formulaire_data['parts_repartition'] = parts
                demande.formulaire_data['part_agence'] = part_ag
            demande.save(update_fields=['parts_repartition', 'part_agence', 'formulaire_data'])
            
        share = ProfilShare.objects.filter(demande=demande, agent=agent).first()
        if not share:
            share = ProfilShare.objects.create(demande=demande, agent=agent)
        
        # --- GÉNÉRATION FICHE PROFIL PNG ---
        self._generate_agent_profile_card(demande, agent, request.user)

        self._log_action(request.user, 'envoyer_profil', demande, extra_data={
            'agent_id': agent.pk,
            'agent_name': agent.full_name,
            'share_id': str(share.uuid),
            'client_name': demande.client.display_name if demande.client else 'Inconnu'
        })
        share_link = f"https://profil.agencemenage.ma/view/{share.uuid}"
        return Response({
            'success': True,
            'agent_id': agent.pk,
            'demande_id': demande.pk,
            'share_id': str(share.uuid),
            'share_link': share_link,
            'agent_name': getattr(agent, 'full_name', '') or f"{agent.first_name} {agent.last_name}".strip(),
        })

    @action(detail=True, methods=['post'])
    def retirer_profil(self, request, pk=None):
        """Retirer un profil agent de cette demande."""
        demande = self.get_object()
        agent_id = request.data.get('agent_id')
        if not agent_id:
            return Response({'error': 'agent_id requis'}, status=400)
        from agents.models import Agent
        try:
            agent = Agent.objects.get(pk=agent_id)
        except Agent.DoesNotExist:
            return Response({'error': 'Profil introuvable'}, status=404)

        if demande.profils_envoyes.filter(pk=agent.pk).exists():
            demande.profils_envoyes.remove(agent)
            parts = [p for p in (demande.parts_repartition or []) if isinstance(p, dict) and str(p.get('profile_id')) != str(agent.pk)]
            if len(parts) == 1:
                parts[0]['is_delegate'] = True
            total_parts = sum(p.get('amount', 0) for p in parts)
            prix_val = float(demande.prix or 0)
            part_ag = max(0.0, round(prix_val - total_parts, 2))
            demande.parts_repartition = parts
            demande.part_agence = Decimal(str(part_ag))
            if isinstance(demande.formulaire_data, dict):
                fact = demande.formulaire_data.setdefault('facturation', {})
                fact['parts_repartition'] = parts
                fact['part_agence'] = part_ag
                if fact.get('statut_paiement_ui') == 'agence_payee_client':
                    fact['montant_agence_doit_profil'] = total_parts
                elif fact.get('statut_paiement_ui') == 'profil_paye_client':
                    fact['montant_profil_doit_agence'] = part_ag
                demande.formulaire_data['parts_repartition'] = parts
                demande.formulaire_data['part_agence'] = part_ag
            demande.save(update_fields=['parts_repartition', 'part_agence', 'formulaire_data'])
            self._log_action(request.user, 'retirer_profil', demande, extra_data={
                'agent_id': agent.pk,
                'agent_name': agent.full_name,
            })
        return Response({'success': True, 'agent_id': agent.pk, 'demande_id': demande.pk})

    def _generate_agent_profile_card(self, demande, agent, request_user):
        """Helper to generate and save the profile card PNG."""
        try:
            from io import BytesIO
            from django.core.files.base import ContentFile
            import os
            
            # Calcul de l'âge
            age = "—"
            if agent.birth_date:
                today = datetime.date.today()
                age = today.year - agent.birth_date.year - ((today.month, today.day) < (agent.birth_date.month, agent.birth_date.day))
            
            # Logo path
            logo_path = os.path.join(settings.BASE_DIR, 'assets', 'logo.png')
            
            # On génère la fiche
            photo_input = None
            if agent.photo:
                try:
                    photo_input = agent.photo.open('rb')
                except Exception as photo_err:
                    logger.warning(f"Impossible d'ouvrir la photo de l'agent {agent.id}: {photo_err}")

            img = generate_profile_card(
                nom=agent.last_name,
                prenom=agent.first_name,
                age=age if isinstance(age, int) else 30,
                adresse=f"{agent.neighborhood} - {agent.city}",
                nationality=getattr(agent, 'nationality', None) or 'Marocaine',
                logo_path=logo_path if os.path.exists(logo_path) else None,
                profile_photo_path=photo_input,
                output_path=None # Return PIL object
            )

            if photo_input:
                photo_input.close()
            
            # Sauvegarde en mémoire
            buffer = BytesIO()
            img.save(buffer, format='PNG', optimize=True)
            content = buffer.getvalue()
            
            # Enregistrement en tant que Document
            filename = f"FICHE_{agent.first_name}_{agent.last_name}_{demande.id}.png".replace(' ', '_')
            doc_obj = Document.objects.create(
                demande=demande,
                type_document='png',
                nom=f"Fiche Profil {agent.full_name}",
                created_by=request_user
            )
            doc_obj.fichier.save(filename, ContentFile(content))
            return doc_obj
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Erreur lors de la génération de la fiche profil avec photo : {str(e)}")
            
            # DEUXIÈME TENTATIVE : Sans la photo (juste logo et texte)
            try:
                img = generate_profile_card(
                    nom=agent.last_name,
                    prenom=agent.first_name,
                    age=age if isinstance(age, int) else 30,
                    adresse=f"{agent.neighborhood} - {agent.city}",
                    nationality=getattr(agent, 'nationality', None) or 'Marocaine',
                    logo_path=logo_path if os.path.exists(logo_path) else None,
                    profile_photo_path=None, # On force None pour éviter l'erreur de format
                    output_path=None
                )
                
                buffer = BytesIO()
                img.save(buffer, format='PNG', optimize=True)
                content = buffer.getvalue()
                
                filename = f"FICHE_SAFE_{agent.first_name}_{agent.last_name}_{demande.id}.png".replace(' ', '_')
                doc_obj = Document.objects.create(
                    demande=demande,
                    type_document='png',
                    nom=f"Fiche Profil (Sans Photo) {agent.full_name}",
                    created_by=request_user
                )
                doc_obj.fichier.save(filename, ContentFile(content))
                return doc_obj
            except Exception as e2:
                logger.error(f"Échec total de la génération de fiche profil (même sans photo) : {str(e2)}")
                return None

    def _log_action(self, user, action, demande, extra_data=None):
        data = {'statut': demande.statut}
        if extra_data:
            data.update(extra_data)
            
        AuditLog.objects.create(
            user=user,
            action=action,
            model_name='Demande',
            object_id=demande.pk,
            extra_data=data
        )

    def _to_log_value(self, value):
        if isinstance(value, Model):
            return value.pk
        if isinstance(value, Decimal):
            return float(value)
        if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
            return value.isoformat()
        if isinstance(value, dict):
            return {k: self._to_log_value(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._to_log_value(item) for item in value]
        return value

    @action(detail=True, methods=['get'], url_path=r'download/(?P<doc_id>\d+)')
    def download_document(self, request, pk=None, doc_id=None):
        """Endpoint sécurisé qui streame un document via l'authentification JWT.
        Ne révèle jamais le chemin réel du fichier sur le serveur."""
        demande = self.get_object()  # vérifie que l'utilisateur a accès
        try:
            doc = Document.objects.get(pk=doc_id, demande=demande)
        except Document.DoesNotExist:
            raise Http404('Document introuvable.')

        if not doc.fichier or not doc.fichier.name:
            raise Http404('Fichier non disponible.')

        try:
            file_handle = doc.fichier.open('rb')
        except (FileNotFoundError, IOError, ValueError):
            if doc.type_document in ['devis', 'facture', 'png']:
                from .utils.document_helpers import generate_demande_document
                month_idx = None
                if doc.nom and '_M' in doc.nom:
                    import re
                    m = re.search(r'_M(\d+)', doc.nom)
                    if m:
                        month_idx = int(m.group(1))
                new_doc = generate_demande_document(demande, doc.type_document, user=request.user, month_index=month_idx)
                doc.fichier = new_doc.fichier
                doc.save(update_fields=['fichier'])
                file_handle = doc.fichier.open('rb')
            else:
                raise Http404('Fichier introuvable sur le serveur.')

        mime_type, _ = mimetypes.guess_type(doc.fichier.name)
        mime_type = mime_type or 'application/octet-stream'
        filename = os.path.basename(doc.fichier.name)
        safe_name = doc.nom or filename

        response = FileResponse(file_handle, content_type=mime_type)
        response['Content-Disposition'] = f'attachment; filename="{safe_name}"'
        response['X-Content-Type-Options'] = 'nosniff'
        # Empêche tout cache et cache de proxy pour les fichiers privés
        response['Cache-Control'] = 'no-store, no-cache, must-revalidate, private'
        return response

    @action(detail=True, methods=['get', 'post', 'patch'])
    def planning(self, request, pk=None):
        demande = self.get_object()
        
        if request.method == 'GET':
            try:
                planning = demande.planning
                serializer = SubscriptionPlanningSerializer(planning)
                return Response(serializer.data)
            except SubscriptionPlanning.DoesNotExist:
                return Response({'detail': 'No planning found for this demand.'}, status=status.HTTP_404_NOT_FOUND)
                
        elif request.method == 'POST':
            data = request.data.copy()
            data['demande'] = demande.id
            
            try:
                planning = demande.planning
                serializer = SubscriptionPlanningSerializer(planning, data=data)
            except SubscriptionPlanning.DoesNotExist:
                serializer = SubscriptionPlanningSerializer(data=data)
                
            if serializer.is_valid():
                planning_obj = serializer.save()
                sync_subscription_child_demands(demande, planning_obj)
                
                self._log_action(
                    request.user,
                    'create_planning' if not hasattr(demande, 'planning') else 'update_planning',
                    demande,
                    extra_data={'planning_id': planning_obj.id}
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        elif request.method == 'PATCH':
            try:
                planning = demande.planning
            except SubscriptionPlanning.DoesNotExist:
                return Response({'detail': 'No planning found to patch.'}, status=status.HTTP_404_NOT_FOUND)
                
            serializer = SubscriptionPlanningSerializer(planning, data=request.data, partial=True)
            if serializer.is_valid():
                planning_obj = serializer.save()
                sync_subscription_child_demands(demande, planning_obj)
                
                if 'statut' in request.data:
                    from clients.models import ClientActionLog
                    from config.middleware import get_current_user
                    
                    status_label_map = {
                        'en_cours': 'En cours',
                        'termine': 'Terminé',
                    }
                    new_lbl = status_label_map.get(planning_obj.statut, planning_obj.statut)
                    if demande.client:
                        ClientActionLog.objects.create(
                            client=demande.client,
                            action=f"Statut planning passé à « {new_lbl} »",
                            details=f"Planning ID {planning_obj.id} : statut={new_lbl}",
                            user=get_current_user()
                        )
                
                self._log_action(
                    request.user,
                    'patch_planning',
                    demande,
                    extra_data={'planning_id': planning_obj.id, 'patched_fields': list(request.data.keys())}
                )
                return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'])
    def create_planning_intervention(self, request, pk=None):
        demande = self.get_object()
        date_str = request.data.get('date')
        time_str = request.data.get('time', '')
        week_id = request.data.get('week_id')
        day_key = request.data.get('day_key')
        
        if not date_str or not week_id or not day_key:
            return Response({'error': 'date, week_id et day_key sont requis'}, status=400)
            
        try:
            date_val = datetime.date.fromisoformat(date_str)
        except ValueError:
            return Response({'error': 'Format de date invalide (YYYY-MM-DD)'}, status=400)
            
        try:
            planning = demande.planning
        except SubscriptionPlanning.DoesNotExist:
            # Create a default planning dynamically
            date_debut = demande.date_intervention or datetime.date.today()
            date_fin = date_debut + datetime.timedelta(days=30)
            
            nb_heures = 2
            if isinstance(demande.formulaire_data, dict):
                nb_heures = demande.formulaire_data.get('duree') or demande.formulaire_data.get('nb_heures') or 2
                try:
                    nb_heures = float(nb_heures)
                except (ValueError, TypeError):
                    nb_heures = 2
            
            freq_label = demande.frequency_label or '2/sem'
            
            # Parse start time if present
            h_debut = None
            if demande.heure_intervention:
                try:
                    parts = demande.heure_intervention.split(':')
                    h_debut = datetime.time(int(parts[0]), int(parts[1]))
                except (ValueError, IndexError):
                    pass
            
            # Local helper imports/definitions
            def get_monday_helper(d_val):
                return d_val - datetime.timedelta(days=d_val.weekday())

            def get_day_of_week_key_helper(day_idx):
                keys = ['lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi', 'dimanche']
                return keys[day_idx]

            def is_monthly_frequency_helper(flabel):
                if not flabel:
                    return False
                val = str(flabel).lower().replace(' ', '').replace('_', '')
                return 'mois' in val or 'month' in val or 'bihebdomadaire' in val

            def get_frequency_count_helper(flabel):
                if not flabel:
                    return 1
                if is_monthly_frequency_helper(flabel):
                    val = str(flabel).lower().replace(' ', '').replace('_', '')
                    return 2 if ('2' in val or 'bi' in val or '15' in val) else 1
                import re
                match = re.match(r'^(\d+)/sem', flabel, re.IGNORECASE)
                if match:
                    return int(match.group(1))
                if flabel.lower().strip() == 'quotidien':
                    return 7
                return 1

            def get_selected_days_for_frequency_helper(jours_interv, fcount, start_dayk):
                days_order = ['lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi', 'dimanche']
                sel = [d for d in jours_interv if d in days_order]
                if len(sel) >= fcount:
                    return sel[:fcount]
                try:
                    start_index = days_order.index(start_dayk)
                except ValueError:
                    start_index = 0
                for idx_offset in range(7):
                    idx = (start_index + idx_offset) % 7
                    day = days_order[idx]
                    if day not in sel:
                        sel.append(day)
                    if len(sel) == fcount:
                        break
                return sel

            def calculate_end_time_helper(s_str, dur_h):
                if not s_str:
                    return ''
                try:
                    parts = s_str.split(':')
                    h, m = int(parts[0]), int(parts[1])
                except (ValueError, IndexError):
                    return ''
                import math
                end_h = h + math.floor(dur_h)
                end_m = m + round((dur_h % 1) * 60)
                if end_m >= 60:
                    end_h += end_m // 60
                    end_m = end_m % 60
                end_h = end_h % 24
                return f"{end_h:02d}:{end_m:02d}"

            def generate_default_weeks_helper(start_date, end_date, jours_intervention, heure_debut, nb_heures, frequency_label, parent_demande_id):
                if not start_date or not end_date:
                    return []
                start_dayk = get_day_of_week_key_helper(start_date.weekday())
                fcount = get_frequency_count_helper(frequency_label)
                is_monthly = is_monthly_frequency_helper(frequency_label)
                selected_days = get_selected_days_for_frequency_helper(jours_intervention, fcount, start_dayk)
                if is_monthly:
                    selected_days = selected_days[:1]
                
                duration = nb_heures or 2
                start_hour = heure_debut or '09:00'
                end_hour = calculate_end_time_helper(start_hour, duration)
                
                weeks_list = []
                current_monday = get_monday_helper(start_date)
                w_index = 1
                
                import random
                import string
                
                monthly_passages_placed = 0
                while current_monday <= end_date:
                    week_debut_str = current_monday.isoformat()
                    sunday = current_monday + datetime.timedelta(days=6)
                    week_fin_str = sunday.isoformat()
                    
                    jours_dict = {}
                    days_order = ['lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi', 'dimanche']
                    
                    for offset, day_key in enumerate(days_order):
                        day_date = current_monday + datetime.timedelta(days=offset)
                        day_date_str = day_date.isoformat()
                        
                        is_parent_day = parent_demande_id and day_date_str == start_date.isoformat()
                        is_selected = False
                        if is_parent_day:
                            is_selected = True
                            if is_monthly:
                                monthly_passages_placed += 1
                        elif day_key in selected_days and start_date <= day_date <= end_date:
                            if is_monthly:
                                if fcount == 1:
                                    if monthly_passages_placed == 0:
                                        is_selected = True
                                        monthly_passages_placed += 1
                                else:
                                    # 2 fois par mois : espacé de 14 jours
                                    week_no = (day_date - start_date).days // 7
                                    if week_no % 2 == 0 and monthly_passages_placed < 2:
                                        is_selected = True
                                        monthly_passages_placed += 1
                            else:
                                is_selected = True
                        
                        jours_dict[day_key] = {
                            'selected': is_selected,
                            'heure_debut': start_hour if is_selected else '',
                            'heure_fin': end_hour if is_selected else '',
                            'demande_id': parent_demande_id if is_parent_day else None
                        }
                        
                    w_id = ''.join(random.choices(string.ascii_lowercase + string.digits, k=9))
                    weeks_list.append({
                        'id': w_id,
                        'label': f"Semaine {w_index}",
                        'date_debut': week_debut_str,
                        'date_fin': week_fin_str,
                        'termine': False,
                        'jours': jours_dict
                    })
                    w_index += 1
                    current_monday += datetime.timedelta(days=7)
                return weeks_list

            default_weeks = generate_default_weeks_helper(
                start_date=date_debut,
                end_date=date_fin,
                jours_intervention=[],
                heure_debut=demande.heure_intervention or '09:00',
                nb_heures=nb_heures,
                frequency_label=freq_label,
                parent_demande_id=demande.id
            )
            
            planning = SubscriptionPlanning.objects.create(
                demande=demande,
                jours_intervention=[],
                heure_debut=h_debut or datetime.time(9, 0),
                heure_fin=None,
                date_debut=date_debut,
                date_fin=date_fin,
                statut='en_cours',
                semaines=default_weeks
            )
            
        today = datetime.date.today()
        tomorrow = today + datetime.timedelta(days=1)

        new_demande = None
        if date_val <= tomorrow:
            new_demande = clone_demand_for_date_time(demande, date_val, time_str)
        
        # Update the semaines JSON to set the demande_id
        semaines = planning.semaines or []
        updated = False
        for week in semaines:
            is_matching_week = False
            if week.get('id') == week_id:
                is_matching_week = True
            elif week.get('date_debut') and week.get('date_fin'):
                try:
                    w_start = datetime.date.fromisoformat(week['date_debut'])
                    w_end = datetime.date.fromisoformat(week['date_fin'])
                    if w_start <= date_val <= w_end:
                        is_matching_week = True
                except (ValueError, TypeError):
                    pass
            
            if is_matching_week:
                # Sync week ID if it differs
                if week.get('id') != week_id:
                    week['id'] = week_id
                jours = week.get('jours', {})
                if day_key in jours:
                    if not isinstance(jours[day_key], dict):
                        jours[day_key] = {'selected': True, 'heure_debut': time_str, 'heure_fin': ''}
                    else:
                        jours[day_key]['selected'] = True
                        if not jours[day_key].get('heure_debut'):
                            jours[day_key]['heure_debut'] = time_str
                    jours[day_key]['demande_id'] = new_demande.id if new_demande else None
                    updated = True
                    break
        
        if updated:
            planning.semaines = semaines
            planning.save()
            
        return Response({
            'success': True,
            'demande_id': new_demande.id if new_demande else None,
            'planning': SubscriptionPlanningSerializer(planning).data
        })

    @action(detail=False, methods=['get'], url_path='abonnements/vue-ensemble')
    def abonnements_vue_ensemble(self, request):
        # CRM-A02 / A03 : une demande non validée (en_attente) ne constitue jamais un abonnement actif.
        # On ne liste que les abonnements parents réellement validés (hors occurrences filles).
        qs = self.get_queryset().filter(
            parent_demande__isnull=True,
        ).filter(
            Q(frequency=Demande.ABONNEMENT) | Q(planning__isnull=False)
        ).exclude(
            statut=Demande.EN_ATTENTE
        ).distinct()

        search = request.query_params.get('search')
        service = request.query_params.get('service')
        commercial = request.query_params.get('commercial')
        ville = request.query_params.get('ville')
        statut_en_cours = request.query_params.get('statut_en_cours')
        statut_prochain = request.query_params.get('statut_prochain')

        if search:
            qs = qs.filter(
                Q(client__first_name__icontains=search) |
                Q(client__last_name__icontains=search) |
                Q(client__entity_name__icontains=search)
            )

        if service and service != 'tous':
            qs = qs.filter(service=service)

        if commercial and commercial != 'tous':
            qs = qs.filter(
                Q(assigned_to__first_name__icontains=commercial) |
                Q(assigned_to__last_name__icontains=commercial)
            )

        if ville and ville != 'tous':
            qs = qs.filter(
                Q(client__city__icontains=ville) |
                Q(client__neighborhood__icontains=ville)
            )

        results = []
        for d in qs:
            planning = getattr(d, 'planning', None)
            form_data = d.formulaire_data if isinstance(d.formulaire_data, dict) else {}
            
            # Read jours from planning first, then formulaire_data, then fallback
            if planning and planning.jours_intervention:
                jours = planning.jours_intervention
            elif isinstance(form_data.get('jours_intervention'), list) and form_data['jours_intervention']:
                jours = form_data['jours_intervention']
            else:
                jours = ['lundi', 'jeudi']
            
            # Read start date from formulaire_data first, then planning, then date_intervention, then today
            date_debut_str = form_data.get('date_demarrage') or form_data.get('date_debut')
            if date_debut_str:
                try:
                    date_debut = datetime.date.fromisoformat(str(date_debut_str)[:10])
                except (ValueError, TypeError):
                    date_debut = None
            else:
                date_debut = None
            
            if not date_debut:
                if planning and planning.date_debut:
                    date_debut = planning.date_debut
                elif d.date_intervention:
                    date_debut = d.date_intervention
                else:
                    date_debut = datetime.date.today()
            
            date_fin = planning.date_fin if planning else None

            is_mid_month = date_debut.day > 1 if date_debut else False
            tarif_mensuel = float(d.prix) if d.prix else 3200.0

            import calendar
            last_day_of_month = calendar.monthrange(date_debut.year, date_debut.month)[1]
            remaining_dates = []
            if is_mid_month:
                day_name_map = {0: 'lundi', 1: 'mardi', 2: 'mercredi', 3: 'jeudi', 4: 'vendredi', 5: 'samedi', 6: 'dimanche'}
                curr = date_debut
                end_m = datetime.date(date_debut.year, date_debut.month, last_day_of_month)
                norm_jours = [j.lower().strip() for j in jours]
                while curr <= end_m:
                    if day_name_map[curr.weekday()] in norm_jours:
                        remaining_dates.append(curr.isoformat())
                    curr += datetime.timedelta(days=1)

            actual_passages = len(remaining_dates) if is_mid_month else (len(jours) * 4)
            full_passages = len(jours) * 4 if len(jours) > 0 else 4
            unit_price = tarif_mensuel / full_passages if full_passages > 0 else tarif_mensuel
            prorated_price = round(unit_price * actual_passages) if is_mid_month else round(tarif_mensuel)

            client_name = d.client.display_name if d.client else "Client Inconnu"
            client_ville = (
                (d.client.city or d.client.neighborhood) if d.client else ""
            ) or form_data.get('ville') or form_data.get('city') or "Casablanca"
            com_name = (
                f"{d.assigned_to.first_name} {d.assigned_to.last_name}".strip()
                if d.assigned_to
                else "Non assigné"
            ) or "Non assigné"

            form_data = d.formulaire_data if isinstance(d.formulaire_data, dict) else {}
            raw_override = form_data.get('statut_mois_prochain')
            st_fact = form_data.get('statut_facturation')
            st_prochain = calculate_statut_mois_prochain_py(datetime.date.today().day, st_fact, d.statut_paiement, raw_override)
            st_en_cours = 'Terminé' if d.statut in (Demande.ANNULE, Demande.TERMINE, Demande.RESILIE) else 'Actif'

            if statut_en_cours and statut_en_cours != 'tous' and st_en_cours.lower() != statut_en_cours.lower():
                continue
            if statut_prochain and statut_prochain != 'tous' and st_prochain.lower() != statut_prochain.lower():
                continue

            server_v6 = form_data.get('server_pricing_v6') if isinstance(form_data.get('server_pricing_v6'), dict) else {}
            promo_v6 = server_v6.get('promo') if isinstance(server_v6.get('promo'), dict) else {}
            promo_ent = form_data.get('promo_entitlement') if isinstance(form_data.get('promo_entitlement'), dict) else {}

            results.append({
                'id': d.id,
                'demande_id': d.id,
                'commercial': com_name,
                'commercial_initials': com_name[0].upper() if com_name else 'C',
                'client_name': client_name,
                'client_ville': client_ville,
                'service_type': d.service,
                'frequence_label': d.frequency_label or f"{len(jours)}×/semaine",
                'heures_par_passage': form_data.get('duree_heures') or form_data.get('duree') or form_data.get('hours') or 4,
                'jours_choice': jours,
                'interventions_completed': 0,
                'interventions_total': actual_passages,
                'next_intervention_date': d.date_intervention.isoformat() if d.date_intervention else '',
                'statut_mois_en_cours': st_en_cours,
                'statut_mois_prochain': st_prochain,
                'date_debut': date_debut.isoformat() if date_debut else '',
                'date_fin': date_fin.isoformat() if date_fin else '',
                'tarif_mensuel': tarif_mensuel,
                'prorated_price': prorated_price,
                'actual_count': actual_passages,
                'is_mid_month_start': is_mid_month,
                'code_promo_used': bool(getattr(d, 'promo_code', None) or form_data.get('promo_code')),
                'promo_code_code': (d.promo_code.code if getattr(d, 'promo_code', None) else None) or promo_v6.get('code') or form_data.get('promo_code') or None,
                'promo_entitlement_status': promo_ent.get('status') or None,
                'promo_preserve_on_renewal': bool(promo_ent.get('preserve_on_renewal', False)),
                'promo_comparable_total': promo_v6.get('comparable_standard_total'),
                'promo_real_discount': promo_v6.get('discount_amount'),
            })

        return Response(results)

    @action(detail=False, methods=['get'], url_path='abonnements/planning-stats')
    def abonnements_planning_stats(self, request):
        try:
            month = int(request.query_params.get('month', datetime.date.today().month))
            year = int(request.query_params.get('year', datetime.date.today().year))
        except (ValueError, TypeError):
            month = datetime.date.today().month
            year = datetime.date.today().year

        import calendar
        num_days = calendar.monthrange(year, month)[1]

        # Query real Demande records in DB for the specified month & year
        demandes_in_month = Demande.objects.filter(
            date_intervention__year=year,
            date_intervention__month=month
        )

        service = request.query_params.get('service')
        commercial = request.query_params.get('commercial')
        ville = request.query_params.get('ville')

        if service and service != 'tous':
            demandes_in_month = demandes_in_month.filter(service=service)

        if commercial and commercial != 'tous':
            demandes_in_month = demandes_in_month.filter(
                Q(assigned_to__first_name__icontains=commercial) |
                Q(assigned_to__last_name__icontains=commercial)
            )

        if ville and ville != 'tous':
            demandes_in_month = demandes_in_month.filter(
                Q(client__city__icontains=ville) |
                Q(client__neighborhood__icontains=ville)
            )

        day_stats = {}
        for d in demandes_in_month:
            if not d.date_intervention:
                continue
            day_num = d.date_intervention.day
            if day_num not in day_stats:
                day_stats[day_num] = {'interventions': 0, 'termine': 0, 'reporte': 0, 'annule': 0}

            day_stats[day_num]['interventions'] += 1

            st = (d.statut or '').lower()
            if st in [Demande.TERMINE, 'termine', 'terminee']:
                day_stats[day_num]['termine'] += 1
            elif d.cao == 'reporte' or st in ['reporte', 'reportee']:
                day_stats[day_num]['reporte'] += 1
            elif st in [Demande.ANNULE, 'annule', 'annulee']:
                day_stats[day_num]['annule'] += 1

        total_interventions = sum(s['interventions'] for s in day_stats.values())

        return Response({
            'month': month,
            'year': year,
            'days_in_month': num_days,
            'total_interventions': total_interventions,
            'day_stats': day_stats
        })

    @action(detail=False, methods=['get'], url_path='abonnements/facturation')
    def abonnements_facturation(self, request):
        """
        CRM-A02 / A03 : retourne uniquement les factures réellement persistées (Facture ou Document FACTURE)
        rattachées à un abonnement validé. Une demande non validée (en_attente) ne crée jamais de facture,
        et aucune facture factice/hardcodée (ex. AM/F118..F124) n'est jamais synthétisée.
        """
        from finance.models import Facture

        MOIS_FR = [
            '', 'Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin',
            'Juillet', 'Août', 'Septembre', 'Octobre', 'Novembre', 'Décembre',
        ]

        validated_sub_ids = list(
            self.get_queryset()
            .filter(parent_demande__isnull=True)
            .filter(Q(frequency=Demande.ABONNEMENT) | Q(planning__isnull=False))
            .exclude(statut=Demande.EN_ATTENTE)
            .values_list('id', flat=True)
        )

        if not validated_sub_ids:
            return Response([])

        results = []
        factures_qs = (
            Facture.objects.select_related('client', 'demande')
            .filter(demande_id__in=validated_sub_ids)
            .exclude(statut=Facture.ANNULE)
            .order_by('-date_emission', '-id')
        )

        demande_ids_with_facture = set()
        for f in factures_qs:
            d = f.demande
            if d:
                demande_ids_with_facture.add(d.id)
            client_name = f.client.display_name if f.client else (d.client.display_name if d and d.client else "Client Inconnu")
            ville = (
                (f.client.city or f.client.neighborhood) if f.client
                else ((d.client.city or d.client.neighborhood) if (d and d.client) else "")
            )
            form_data = d.formulaire_data if (d and isinstance(d.formulaire_data, dict)) else {}
            raw_override = form_data.get('statut_mois_prochain')
            st_fact = form_data.get('statut_facturation')
            next_statut = calculate_statut_mois_prochain_py(
                datetime.date.today().day, st_fact, d.statut_paiement if d else None, raw_override
            )
            ref_date = f.periode_debut or f.date_emission
            periode = f"{MOIS_FR[ref_date.month]} {ref_date.year}" if ref_date else "—"
            statut_label = "Payé" if f.statut == Facture.PAYE else ("Partiel" if f.statut == Facture.PARTIEL else "Non payé")
            montant = float(f.montant_total or 0)
            results.append({
                'id': f.id,
                'demande_id': d.id if d else None,
                'client_id': f.client_id,
                'num': f.numero,
                'client': client_name,
                'ville': ville or "—",
                'periode': periode,
                'montant_val': montant,
                'montant': f"{round(montant):,} DH".replace(',', ' '),
                'statut': statut_label,
                'next_statut': next_statut,
                'source': 'facture_db',
            })

        # Inclure également les documents de type FACTURE réellement générés sur des abonnements validés
        # sans doublonner une Facture déjà listée.
        remaining_ids = [did for did in validated_sub_ids if did not in demande_ids_with_facture]
        if remaining_ids:
            doc_factures = (
                Document.objects.select_related('demande', 'demande__client')
                .filter(demande_id__in=remaining_ids, type_document=Document.FACTURE)
                .order_by('-created_at', '-id')
            )
            for doc in doc_factures:
                d = doc.demande
                client_name = d.client.display_name if d.client else "Client Inconnu"
                ville = (
                    (d.client.city or d.client.neighborhood) if d.client else ""
                ) or (d.formulaire_data.get('ville') if isinstance(d.formulaire_data, dict) else "") or "—"
                form_data = d.formulaire_data if isinstance(d.formulaire_data, dict) else {}
                raw_override = form_data.get('statut_mois_prochain')
                st_fact = form_data.get('statut_facturation')
                next_statut = calculate_statut_mois_prochain_py(
                    datetime.date.today().day, st_fact, d.statut_paiement, raw_override
                )
                statut_label = "Payé" if d.statut_paiement == Demande.PAYE else "Non payé"
                montant = float(d.prix or 0)
                created_dt = doc.created_at
                periode = f"{MOIS_FR[created_dt.month]} {created_dt.year}" if created_dt else "—"
                num = (doc.nom or f"AM/F{d.id:03d}/{created_dt.year if created_dt else datetime.date.today().year}").replace('.pdf', '')
                results.append({
                    'id': doc.id,
                    'demande_id': d.id,
                    'client_id': d.client_id,
                    'num': num,
                    'client': client_name,
                    'ville': ville,
                    'periode': periode,
                    'montant_val': montant,
                    'montant': f"{round(montant):,} DH".replace(',', ' '),
                    'statut': statut_label,
                    'next_statut': next_statut,
                    'source': 'document_facture',
                })

        return Response(results)

    @action(detail=True, methods=['post'], url_path='abonnements/toggle-suspend')
    def abonnements_toggle_suspend(self, request, pk=None):
        demande = self.get_object()
        form_data = dict(demande.formulaire_data) if isinstance(demande.formulaire_data, dict) else {}
        raw_override = form_data.get('statut_mois_prochain')
        st_fact = form_data.get('statut_facturation')
        current = calculate_statut_mois_prochain_py(datetime.date.today().day, st_fact, demande.statut_paiement, raw_override)
        new_statut = request.data.get('statut_mois_prochain')
        if not new_statut:
            new_statut = 'Suspendu' if current == 'Actif' else 'Actif'

        form_data['statut_mois_prochain'] = new_statut
        
        if new_statut == 'Actif':
            demande.statut_paiement = Demande.PAYE
            form_data['statut_facturation'] = 'Payé'
            if isinstance(form_data.get('facturation'), dict):
                form_data['facturation']['statut_facturation'] = 'Payé'
                form_data['facturation']['statut_paiement_ui'] = 'paye'
        elif new_statut in ['Suspendu', 'Stand-by', 'Résilié', 'Non défini']:
            if form_data.get('statut_facturation') == 'Payé':
                form_data['statut_facturation'] = 'Non défini'
            if isinstance(form_data.get('facturation'), dict) and form_data['facturation'].get('statut_facturation') == 'Payé':
                form_data['facturation']['statut_facturation'] = 'Non défini'
                form_data['facturation']['statut_paiement_ui'] = 'non_paye'
            if demande.statut_paiement == Demande.PAYE:
                demande.statut_paiement = Demande.NON_PAYE

        demande.formulaire_data = form_data
        demande.save()

        if new_statut in ['Suspendu', 'Stand-by', 'Résilié']:
            from .pricing_engine import revoke_subscription_promo_entitlement
            revoke_subscription_promo_entitlement(
                demande,
                reason=f"abonnements_toggle_{new_statut.lower()}",
            )

        from clients.models import ClientActionLog
        from config.middleware import get_current_user
        if demande.client:
            ClientActionLog.objects.create(
                client=demande.client,
                action=f"Statut abonnement mois suivant modifié : {new_statut}",
                details=f"Demande ID {demande.id}",
                user=get_current_user()
            )

        return Response({'id': demande.id, 'statut_mois_prochain': new_statut, 'statut_paiement': demande.statut_paiement})

    @action(detail=True, methods=['post'], url_path='abonnements/confirm-paiement')
    def abonnements_confirm_paiement(self, request, pk=None):
        demande = self.get_object()
        demande.statut_paiement = Demande.PAYE
        form_data = dict(demande.formulaire_data) if isinstance(demande.formulaire_data, dict) else {}
        form_data['statut_mois_prochain'] = 'Actif'
        form_data['statut_facturation'] = 'Payé'
        if isinstance(form_data.get('facturation'), dict):
            form_data['facturation']['statut_facturation'] = 'Payé'
            form_data['facturation']['statut_paiement_ui'] = 'paye'
        demande.formulaire_data = form_data
        demande.save()

        if demande.statut != Demande.EN_ATTENTE:
            from .pricing_engine import activate_subscription_promo_entitlement
            activate_subscription_promo_entitlement(demande)

        from clients.models import ClientActionLog
        from config.middleware import get_current_user
        if demande.client:
            ClientActionLog.objects.create(
                client=demande.client,
                action="Paiement de facture d'abonnement confirmé",
                details=f"Demande ID {demande.id} — Statut mois prochain activé",
                user=get_current_user()
            )

        return Response({'id': demande.id, 'statut_paiement': Demande.PAYE, 'statut_mois_prochain': 'Actif'})

    @action(detail=True, methods=['get', 'post'], url_path='abonnements/simulate-renewal')
    def abonnements_simulate_renewal(self, request, pk=None):
        """
        Simulation en lecture seule du renouvellement d'un mois cible (ex. 2027-02, 2027-03) — AM03.
        Ne modifie aucune donnée ni aucun document historique.
        """
        from .pricing_engine import PricingValidationError, calculate_subscription_renewal_quote, today_casablanca

        demande = self.get_object()
        src = request.data if request.method == 'POST' and isinstance(request.data, dict) else request.query_params
        today_casa = today_casablanca()
        default_month = (today_casa.month % 12) + 1
        default_year = today_casa.year + (1 if today_casa.month == 12 else 0)
        try:
            year = int(src.get('year') or default_year)
            month = int(src.get('month') or default_month)
            if month < 1 or month > 12 or year < 2025 or year > 2100:
                raise ValueError
        except (TypeError, ValueError):
            return Response({'detail': 'Paramètres year/month invalides.'}, status=400)

        as_of_raw = src.get('as_of_date')
        as_of = None
        if as_of_raw:
            try:
                as_of = datetime.date.fromisoformat(str(as_of_raw)[:10])
            except ValueError:
                return Response({'detail': 'Format as_of_date invalide (attendu YYYY-MM-DD).'}, status=400)

        try:
            result = calculate_subscription_renewal_quote(
                demande,
                year,
                month,
                as_of_date=as_of,
            )
        except PricingValidationError as exc:
            return Response({'detail': exc.message, 'field': exc.field}, status=400)
        return Response(result, status=200)


class PublicDemandeCreateView(viewsets.GenericViewSet):
    """Endpoint public pour créer une demande depuis le site web (avec idempotence atomique)."""
    permission_classes = [AllowAny]
    serializer_class = PublicDemandeCreateSerializer
    throttle_scope = 'public_write'

    def create(self, request):
        from django.conf import settings
        from django.db import IntegrityError, transaction
        from .notifications_v6 import dispatch_public_demande_notifications
        from .tracking_v6 import (
            build_demande_tracking_event,
            compute_idempotency_payload_hash,
        )
        from .validators_v6 import extract_idempotency_key

        payload = request.data.copy() if hasattr(request.data, 'copy') else (dict(request.data) if isinstance(request.data, dict) else {})
        try:
            idem_key = extract_idempotency_key(request, payload)
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if getattr(settings, 'REQUIRE_PUBLIC_IDEMPOTENCY_KEY', False) and not idem_key:
            return Response(
                {'idempotency_key': "La clé d'idempotence est obligatoire pour enregistrer votre demande."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        payload_hash = compute_idempotency_payload_hash(payload, "demande")

        if idem_key:
            existing = Demande.objects.filter(idempotency_key=idem_key).first()
            if existing:
                if existing.idempotency_payload_hash and existing.idempotency_payload_hash != payload_hash:
                    return Response(
                        {
                            'detail': "Cette clé d'idempotence a déjà été utilisée pour une demande différente.",
                            'code': 'idempotency_conflict',
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
                return Response(
                    {
                        'id': existing.pk,
                        'statut': existing.statut,
                        'request_id': existing.request_id,
                        'event_id': existing.event_id,
                        'idempotent_replay': True,
                    },
                    status=status.HTTP_200_OK,
                )
            payload['idempotency_key'] = idem_key

        serializer = self.get_serializer(data=payload)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                demande = serializer.save(idempotency_payload_hash=payload_hash)
                tracking_event = build_demande_tracking_event(demande)
                if tracking_event is not None:
                    from .outbox import record_business_event_and_outbox_atomic
                    attr_with_ua = dict(demande.marketing_attribution or {})
                    if attr_with_ua.get("consent_granted") and request.META.get("HTTP_USER_AGENT"):
                        attr_with_ua["client_user_agent"] = str(request.META.get("HTTP_USER_AGENT"))[:300]
                    record_business_event_and_outbox_atomic(
                        event_id=demande.event_id,
                        event_type="generate_lead",
                        entity_namespace="demande",
                        entity_id=demande.pk,
                        transition_key="generate_lead",
                        occurred_at=demande.created_at,
                        request_id=demande.request_id,
                        attribution=attr_with_ua,
                        payload=tracking_event,
                        eligibility=True,
                    )
        except IntegrityError:
            if idem_key:
                existing = Demande.objects.filter(idempotency_key=idem_key).first()
                if existing:
                    if existing.idempotency_payload_hash and existing.idempotency_payload_hash != payload_hash:
                        return Response(
                            {
                                'detail': "Cette clé d'idempotence a déjà été utilisée pour une demande différente.",
                                'code': 'idempotency_conflict',
                            },
                            status=status.HTTP_409_CONFLICT,
                        )
                    return Response(
                        {
                            'id': existing.pk,
                            'statut': existing.statut,
                            'request_id': existing.request_id,
                            'event_id': existing.event_id,
                            'idempotent_replay': True,
                        },
                        status=status.HTTP_200_OK,
                    )
            raise

        demande_id = demande.pk
        transaction.on_commit(lambda: dispatch_public_demande_notifications(demande_id))

        body = {
            'id': demande.pk,
            'statut': demande.statut,
            'request_id': demande.request_id,
            'event_id': demande.event_id,
            'idempotent_replay': False,
        }
        if tracking_event is not None:
            body['tracking_event'] = tracking_event

        return Response(body, status=status.HTTP_201_CREATED)


class DocumentViewSet(viewsets.ModelViewSet):
    queryset = Document.objects.all()
    serializer_class = DocumentSerializer
    permission_classes = [IsAuthenticated, RoleBasedPermission]

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AuditLog.objects.select_related('user').all()
    serializer_class = AuditLogSerializer
    permission_classes = [IsAuthenticated, RoleBasedPermission]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['model_name', 'action', 'object_id']
    ordering = ['-timestamp']


class AppNotificationViewSet(viewsets.ModelViewSet):
    queryset = AppNotification.objects.all()
    serializer_class = AppNotificationSerializer
    permission_classes = [IsAuthenticated, RoleBasedPermission]

    def get_serializer_class(self):
        from .serializers import AppNotificationUpdateSerializer
        if self.action in ('update', 'partial_update'):
            user = getattr(self.request, 'user', None)
            if not user or getattr(user, 'role', None) != 'admin':
                return AppNotificationUpdateSerializer
        return AppNotificationSerializer

    def get_queryset(self):
        user = self.request.user
        if not user.is_authenticated:
            return AppNotification.objects.none()
        
        if user.is_staff or user.role == 'admin':
            return AppNotification.objects.all()

        user_role = str(user.role or '').lower()
        matching_roles = {user_role}
        if user_role in {'charge_operations', 'responsable_operations', 'operationnel'}:
            matching_roles.add('operations')

        notifications = AppNotification.objects.only('id', 'target_roles', 'target_user_id')
        allowed_ids = []
        for n in notifications:
            if n.target_user_id is not None:
                if n.target_user_id == user.id:
                    allowed_ids.append(n.id)
                continue

            roles = [str(r).lower() for r in (n.target_roles or [])]
            if roles:
                if any(r in matching_roles for r in roles):
                    allowed_ids.append(n.id)
            elif user_role not in {'client_conciergerie', 'runner', 'responsable_linge', 'responsable_facturation'}:
                allowed_ids.append(n.id)
        return AppNotification.objects.filter(id__in=allowed_ids)

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        # Bypasse la pagination par défaut pour renvoyer une liste propre au widget NotificationBell
        queryset = queryset[:100]
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)


def get_monday_py(d):
    return d - datetime.timedelta(days=d.weekday())

def calculate_end_time_py(s_str, dur_h):
    if not s_str:
        return ''
    try:
        parts = s_str.split(':')
        h, m = int(parts[0]), int(parts[1])
    except (ValueError, IndexError, TypeError):
        return ''
    import math
    dur_float = float(dur_h) if dur_h else 2.0
    end_h = h + math.floor(dur_float)
    end_m = m + round((dur_float % 1) * 60)
    if end_m >= 60:
        end_h += end_m // 60
        end_m = end_m % 60
    end_h = end_h % 24
    return f"{end_h:02d}:{end_m:02d}"

def is_monthly_frequency_py(flabel):
    if not flabel:
        return False
    val = str(flabel).lower().replace(' ', '').replace('_', '')
    return 'mois' in val or 'month' in val or 'bihebdomadaire' in val

def get_monthly_frequency_count_py(flabel):
    if not flabel:
        return 1
    val = str(flabel).lower().replace(' ', '').replace('_', '')
    if '2' in val or 'bi' in val or '15' in val:
        return 2
    return 1

def get_frequency_count_py(flabel):
    if not flabel:
        return 1
    if is_monthly_frequency_py(flabel):
        return get_monthly_frequency_count_py(flabel)
    import re
    match = re.match(r'^(\d+)/sem', str(flabel), re.IGNORECASE)
    if match:
        return int(match.group(1))
    if str(flabel).lower().strip() in ['quotidien', '7/sem']:
        return 7
    return 1

def get_selected_days_for_frequency_py(jours_interv, fcount, start_dayk):
    days_order = ['lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi', 'dimanche']
    sel = [d for d in (jours_interv or []) if d in days_order]
    if len(sel) >= fcount:
        return sel[:fcount]
    try:
        start_index = days_order.index(start_dayk)
    except ValueError:
        start_index = 0
    for idx_offset in range(7):
        idx = (start_index + idx_offset) % 7
        day = days_order[idx]
        if day not in sel:
            sel.append(day)
        if len(sel) == fcount:
            break
    return sel

def extract_jours_intervention_from_demande(demande, planning=None):
    days_order = ['lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi', 'dimanche']
    found = []

    if planning and planning.jours_intervention:
        if isinstance(planning.jours_intervention, list):
            for j in planning.jours_intervention:
                clean = str(j).lower().strip()
                if clean in days_order and clean not in found:
                    found.append(clean)

    if isinstance(demande.formulaire_data, dict):
        fd = demande.formulaire_data
        
        raw_ji = fd.get('jours_intervention')
        if isinstance(raw_ji, list):
            for j in raw_ji:
                clean = str(j).lower().strip()
                if clean in days_order and clean not in found:
                    found.append(clean)
        elif isinstance(raw_ji, str):
            for d in days_order:
                if d in raw_ji.lower() and d not in found:
                    found.append(d)

        raw_jp = fd.get('jours_passage')
        if isinstance(raw_jp, list):
            for j in raw_jp:
                clean = str(j).lower().strip()
                if clean in days_order and clean not in found:
                    found.append(clean)
        elif isinstance(raw_jp, str):
            for d in days_order:
                if d in raw_jp.lower() and d not in found:
                    found.append(d)

        raw_jid = fd.get('jours_intervention_detail')
        if isinstance(raw_jid, list):
            for item in raw_jid:
                if isinstance(item, dict):
                    j = item.get('jour')
                    if j:
                        clean = str(j).lower().strip()
                        if clean in days_order and clean not in found:
                            found.append(clean)

    freq_label = getattr(demande, 'frequency_label', None)
    if not freq_label and isinstance(getattr(demande, 'formulaire_data', None), dict):
        freq_label = demande.formulaire_data.get('frequence')
    if is_monthly_frequency_py(freq_label):
        found = found[:1]

    if not found:
        fcount = get_frequency_count_py(freq_label)
        start_day_key = 'lundi'
        if demande.date_intervention:
            start_day_key = days_order[demande.date_intervention.weekday()]
        found = get_selected_days_for_frequency_py([], fcount, start_day_key)
        if is_monthly_frequency_py(freq_label):
            found = found[:1]

    return found

def build_default_semaines_for_planning(demande, planning=None, start_date=None, end_date=None):
    days_order = ['lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi', 'dimanche']
    
    if not start_date:
        if planning and planning.date_debut:
            start_date = planning.date_debut
        elif demande.date_intervention:
            start_date = demande.date_intervention
        elif isinstance(demande.formulaire_data, dict):
            sd_str = demande.formulaire_data.get('date_demarrage') or demande.formulaire_data.get('date_debut') or demande.formulaire_data.get('date')
            if sd_str:
                try:
                    start_date = datetime.date.fromisoformat(str(sd_str)[:10])
                except (ValueError, TypeError):
                    pass
        if not start_date:
            from django.utils import timezone
            start_date = timezone.localdate()

    if not end_date:
        if planning and planning.date_fin:
            end_date = planning.date_fin
        else:
            end_date = start_date + datetime.timedelta(days=29)

    jours_intervention = extract_jours_intervention_from_demande(demande, planning)
    
    start_hour = '09:00'
    if planning and planning.heure_debut:
        start_hour = planning.heure_debut.strftime('%H:%M')
    elif demande.heure_intervention:
        start_hour = demande.heure_intervention[:5]
    elif isinstance(demande.formulaire_data, dict) and demande.formulaire_data.get('heure'):
        start_hour = str(demande.formulaire_data.get('heure'))[:5]

    nb_heures = 2.0
    if isinstance(demande.formulaire_data, dict):
        raw_h = demande.formulaire_data.get('duree_heures') or demande.formulaire_data.get('nb_heures') or demande.formulaire_data.get('duree')
        try:
            nb_heures = float(raw_h)
        except (ValueError, TypeError):
            nb_heures = 2.0

    end_hour = calculate_end_time_py(start_hour, nb_heures)

    weeks_list = []
    current_monday = get_monday_py(start_date)
    w_index = 1

    import random
    import string

    freq_label = getattr(demande, 'frequency_label', None)
    if not freq_label and isinstance(getattr(demande, 'formulaire_data', None), dict):
        freq_label = demande.formulaire_data.get('frequence')

    is_monthly = is_monthly_frequency_py(freq_label)
    monthly_count = get_monthly_frequency_count_py(freq_label) if is_monthly else 0
    monthly_passages_placed = 0

    while current_monday <= end_date:
        week_debut_str = current_monday.isoformat()
        sunday = current_monday + datetime.timedelta(days=6)
        week_fin_str = sunday.isoformat()

        jours_dict = {}
        for offset, day_key in enumerate(days_order):
            day_date = current_monday + datetime.timedelta(days=offset)
            day_date_str = day_date.isoformat()

            is_selected = False
            if day_key in jours_intervention and start_date <= day_date <= end_date:
                if is_monthly:
                    if monthly_count == 1:
                        if monthly_passages_placed == 0:
                            is_selected = True
                            monthly_passages_placed += 1
                    else:
                        # 2 fois par mois : espacé de 14 jours
                        week_no = (day_date - start_date).days // 7
                        if week_no % 2 == 0 and monthly_passages_placed < 2:
                            is_selected = True
                            monthly_passages_placed += 1
                else:
                    is_selected = True

            jours_dict[day_key] = {
                'selected': is_selected,
                'heure_debut': start_hour if is_selected else '',
                'heure_fin': end_hour if is_selected else '',
                'demande_id': None
            }

        w_id = ''.join(random.choices(string.ascii_lowercase + string.digits, k=9))
        weeks_list.append({
            'id': w_id,
            'label': f"Semaine {w_index}",
            'date_debut': week_debut_str,
            'date_fin': week_fin_str,
            'termine': False,
            'mois': 1,
            'jours': jours_dict
        })
        w_index += 1
        current_monday += datetime.timedelta(days=7)

    return weeks_list

def clone_demand_for_date_time(parent_demande, date_val, time_val):
    if not parent_demande or parent_demande.parent_demande is not None:
        return None

    existing = Demande.objects.filter(parent_demande=parent_demande, date_intervention=date_val).first()
    if existing:
        return existing
    
    total_price = float(parent_demande.prix) if parent_demande.prix else 0.0
    
    # Calculate session price per passage (Section 4.2 / 4.5 of subscription_memory.md)
    unit_price = 0.0
    if isinstance(parent_demande.formulaire_data, dict):
        if parent_demande.formulaire_data.get('prix_unitaire'):
            try:
                unit_price = float(parent_demande.formulaire_data['prix_unitaire'])
            except (ValueError, TypeError):
                unit_price = 0.0
        elif parent_demande.formulaire_data.get('nombre_passages'):
            try:
                nb_p = float(parent_demande.formulaire_data['nombre_passages'])
                if nb_p > 0:
                    unit_price = round(total_price / nb_p, 2)
            except (ValueError, TypeError):
                unit_price = 0.0

    if unit_price <= 0 and parent_demande.planning:
        nb_p = getattr(parent_demande.planning, 'nombre_passages_mois', 0)
        if nb_p and nb_p > 0:
            unit_price = round(total_price / nb_p, 2)

    if unit_price <= 0:
        freq_label = parent_demande.frequency_label or ''
        import re
        match = re.match(r'^(\d+)/sem', freq_label, re.IGNORECASE)
        passages_count = int(match.group(1)) * 4 if match else 4
        unit_price = round(total_price / passages_count, 2) if passages_count > 0 else total_price

    session_price = unit_price
    
    tva_active = parent_demande.formulaire_data.get('facturation', {}).get('tva_active', False) if isinstance(parent_demande.formulaire_data, dict) else False
    session_price_ht = round(session_price / 1.2, 2) if tva_active else session_price
    
    new_formulaire_data = dict(parent_demande.formulaire_data) if isinstance(parent_demande.formulaire_data, dict) else {}
    new_formulaire_data.pop('statut_facturation', None)
    new_formulaire_data.pop('statut_mois_prochain', None)
    new_formulaire_data.pop('mois_data', None)
    
    subscription_month = 1
    try:
        if parent_demande.planning:
            for week in parent_demande.planning.semaines or []:
                if not isinstance(week, dict):
                    continue
                w_start = week.get('date_debut')
                w_end = week.get('date_fin')
                if w_start and w_end:
                    try:
                        d_start = datetime.date.fromisoformat(w_start)
                        d_end = datetime.date.fromisoformat(w_end)
                        if d_start <= date_val <= d_end:
                            subscription_month = week.get('mois', 1)
                            break
                    except (ValueError, TypeError):
                        pass
    except Exception:
        pass

    nb_h = 4
    if isinstance(parent_demande.formulaire_data, dict):
        nb_h = parent_demande.formulaire_data.get('duree_heures') or parent_demande.formulaire_data.get('nb_heures') or getattr(parent_demande, 'nb_heures', None) or 4
    try:
        nb_h_val = float(nb_h)
    except (ValueError, TypeError):
        nb_h_val = 4.0

    child_parts = []
    if parent_demande.profils_envoyes.exists():
        profiles = list(parent_demande.profils_envoyes.all())
        for idx, p in enumerate(profiles):
            is_interne = (getattr(p, 'categorie', None) == 'interne')
            rate_val = 0 if is_interne else 30
            amt = 0 if is_interne else round(nb_h_val * rate_val, 2)
            child_parts.append({
                'profile_id': p.id,
                'hours': nb_h_val,
                'rate_value': rate_val,
                'rate_type': 'taux_horaire_standard',
                'amount': amt,
                'is_delegate': (idx == 0),
            })

    total_parts_amt = sum(p['amount'] for p in child_parts)
    agency_share = max(0.0, round(session_price - total_parts_amt, 2))

    parent_fact = parent_demande.formulaire_data.get('facturation', {}) if isinstance(parent_demande.formulaire_data, dict) else {}
    mode_to_use = parent_demande.mode_paiement or parent_fact.get('mode_paiement') or Demande.VIREMENT_AG
    default_statut_ui, default_statut_paiement = Demande.get_initial_statut_for_mode(mode_to_use)
    default_encaisse_par = 'profil' if default_statut_ui == 'profil_paye_client' else 'agence'

    # Calcul spécifique des montants pour Virement / Espèces
    child_vir = None
    child_esp = None
    child_doit_agence = 0
    child_agence_doit = 0
    if mode_to_use == Demande.VIREMENT_ESPECES:
        ratio = (session_price / total_price) if total_price > 0 else 1.0
        p_vir = float(parent_fact.get('montant_virement') or parent_demande.avance_paiement or 0)
        child_vir = round(p_vir * ratio, 2)
        child_esp = max(0.0, round(session_price - child_vir, 2))
        if child_esp > total_parts_amt:
            child_doit_agence = round(child_esp - total_parts_amt, 2)
        elif child_esp < total_parts_amt:
            child_agence_doit = round(total_parts_amt - child_esp, 2)

    new_formulaire_data['duree_heures'] = nb_h_val
    new_formulaire_data['nb_heures'] = nb_h_val
    new_formulaire_data['subscription_month'] = subscription_month
    new_formulaire_data['frequence'] = parent_demande.frequency_label or 'Abonnement'
    new_formulaire_data['frequency'] = 'abonnement'
    new_formulaire_data['date'] = date_val.isoformat()
    new_formulaire_data['date_intervention'] = date_val.isoformat()
    new_formulaire_data['date_demarrage'] = date_val.isoformat()
    new_formulaire_data['date_debut'] = date_val.isoformat()
    new_formulaire_data['schedulingDate'] = date_val.isoformat()
    new_formulaire_data['heure'] = time_val or parent_demande.heure_intervention or '09:00'
    new_formulaire_data['montant'] = session_price
    new_formulaire_data['total'] = session_price
    new_formulaire_data['facturation'] = {
        'montant_ht': session_price_ht,
        'tva_active': tva_active,
        'montant_ttc': session_price,
        'montant_verse': child_vir if mode_to_use == Demande.VIREMENT_ESPECES else (session_price if default_statut_ui == 'agence_payee_client' else 0),
        'montant_virement': child_vir if mode_to_use == Demande.VIREMENT_ESPECES else None,
        'montant_especes': child_esp if mode_to_use == Demande.VIREMENT_ESPECES else None,
        'facturation_annulee': False,
        'statut_paiement_ui': default_statut_ui,
        'mode_paiement': mode_to_use,
        'encaisse_par': default_encaisse_par,
        'part_agence': agency_share,
        'parts_repartition': child_parts,
        'montant_agence_doit_profil': child_agence_doit if mode_to_use == Demande.VIREMENT_ESPECES else (total_parts_amt if default_statut_ui == 'agence_payee_client' else 0),
        'montant_profil_doit_agence': child_doit_agence if mode_to_use == Demande.VIREMENT_ESPECES else (agency_share if default_statut_ui == 'profil_paye_client' else 0),
    }
    new_formulaire_data['statut_paiement_ui'] = default_statut_ui
    new_formulaire_data['part_agence'] = agency_share
    new_formulaire_data['parts_repartition'] = child_parts
    if mode_to_use == Demande.VIREMENT_ESPECES:
        new_formulaire_data['montant_virement'] = child_vir
        new_formulaire_data['montant_especes'] = child_esp
    
    initial_statut = Demande.ENCOURS
    initial_statut_paiement = default_statut_paiement
    if isinstance(parent_demande.formulaire_data, dict):
        date_overrides = parent_demande.formulaire_data.get('date_overrides', {})
        if isinstance(date_overrides, dict):
            ov = date_overrides.get(date_val.isoformat(), {})
            if isinstance(ov, dict):
                ov_st = ov.get('statut')
                if ov_st in [Demande.PRES_TERMINEE, 'pres_terminee', Demande.TERMINE, 'termine']:
                    initial_statut = ov_st
                    initial_statut_paiement = Demande.EN_ATTENTE

    child_demande = Demande.objects.create(
        client=parent_demande.client,
        service=parent_demande.service,
        segment=parent_demande.segment,
        source=parent_demande.source or Demande.BACKOFFICE,
        statut=initial_statut,
        frequency=Demande.ABONNEMENT,
        frequency_label=parent_demande.frequency_label or "Abonnement",
        date_intervention=date_val,
        heure_intervention=time_val or parent_demande.heure_intervention or '09:00',
        prix=Decimal(str(session_price)),
        part_agence=Decimal(str(agency_share)),
        parts_repartition=child_parts,
        mode_paiement=parent_demande.mode_paiement,
        statut_paiement=initial_statut_paiement,
        note_commercial=parent_demande.note_commercial,
        note_operationnel=parent_demande.note_operationnel,
        preference_horaire=parent_demande.preference_horaire,
        formulaire_data=new_formulaire_data,
        assigned_to=parent_demande.assigned_to,
        assigned_to_operations=parent_demande.assigned_to_operations,
        created_by=parent_demande.created_by,
        parent_demande=parent_demande,
    )
    if parent_demande.profils_envoyes.exists():
        child_demande.profils_envoyes.set(parent_demande.profils_envoyes.all())
    return child_demande

def sync_subscription_child_demands(demande, planning):
    """
    Implements Section 2.1 & Section 2.2 of subscription_memory.md:
    1. Ensures planning.semaines exists and contains valid weeks structure.
    2. Instantiates child demands for planned dates <= J-1 (Tomorrow or Today or Past) if not created yet.
    3. Deletes child demands for dates marked as annulée, retirée/excluded, or reportée (on date D1).
    """
    if not demande or not planning or demande.parent_demande is not None:
        return
        
    from django.utils import timezone
    today = timezone.localdate()
    tomorrow = today + datetime.timedelta(days=1)
    
    date_overrides = demande.formulaire_data.get('date_overrides', {}) if isinstance(demande.formulaire_data, dict) else {}
    semaines = planning.semaines or []
    
    planning_modified = False
    if not isinstance(semaines, list) or len(semaines) == 0:
        semaines = build_default_semaines_for_planning(demande, planning)
        planning.semaines = semaines
        planning_modified = True

    if not planning.date_fin and len(semaines) > 0 and semaines[-1].get('date_fin'):
        try:
            planning.date_fin = datetime.date.fromisoformat(semaines[-1].get('date_fin'))
            planning_modified = True
        except (ValueError, TypeError):
            pass

    if not planning.jours_intervention:
        detected_jours = extract_jours_intervention_from_demande(demande, planning)
        if detected_jours:
            planning.jours_intervention = detected_jours
            planning_modified = True

    active_dates = {}
    days_order = ['lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi', 'dimanche']
    
    for week in semaines:
        if not isinstance(week, dict):
            continue
        jours = week.get('jours', {})
        w_start = week.get('date_debut')
        if not w_start or not isinstance(jours, dict):
            continue
            
        try:
            d_start = datetime.date.fromisoformat(w_start)
        except (ValueError, TypeError):
            continue
            
        for offset, day_key in enumerate(days_order):
            day_info = jours.get(day_key)
            if not day_info or not isinstance(day_info, dict):
                continue
            if day_info.get('selected'):
                date_val = d_start + datetime.timedelta(days=offset)
                date_iso = date_val.isoformat()
                time_val = day_info.get('heure_debut', '09:00')
                active_dates[date_iso] = {'time': time_val, 'date_val': date_val}

    for k, ov in date_overrides.items():
        if isinstance(ov, dict):
            reprog_to = ov.get('reprogrammed_to')
            if reprog_to:
                try:
                    d_val = datetime.date.fromisoformat(reprog_to)
                    active_dates[reprog_to] = {'time': ov.get('heure', '09:00'), 'date_val': d_val}
                except (ValueError, TypeError):
                    pass

    existing_children = Demande.objects.filter(parent_demande=demande)
    children_by_date = {c.date_intervention.isoformat(): c for c in existing_children if c.date_intervention}

    for date_iso, child in list(children_by_date.items()):
        ov = date_overrides.get(date_iso, {})
        statut = (ov.get('statut') or '').lower()
        is_excluded = ov.get('excluded', False)
        
        if is_excluded or statut in ['annule', 'annulee', 'retirer', 'reporte', 'reportee'] or (date_iso not in active_dates and statut != 'termine'):
            child.delete()
            children_by_date.pop(date_iso, None)

    for date_iso, info in active_dates.items():
        ov = date_overrides.get(date_iso, {})
        statut = (ov.get('statut') or '').lower()
        is_excluded = ov.get('excluded', False)
        
        if is_excluded or statut in ['annule', 'annulee', 'retirer', 'reporte', 'reportee']:
            continue
            
        date_val = info['date_val']
        if date_val <= tomorrow:
            new_child = None
            if date_iso not in children_by_date:
                new_child = clone_demand_for_date_time(demande, date_val, info['time'])
                children_by_date[date_iso] = new_child
            else:
                new_child = children_by_date[date_iso]

            if new_child:
                for week in semaines:
                    if isinstance(week, dict) and isinstance(week.get('jours'), dict):
                        w_start = week.get('date_debut')
                        if w_start:
                            try:
                                d_start = datetime.date.fromisoformat(w_start)
                                for offset, day_key in enumerate(days_order):
                                    if d_start + datetime.timedelta(days=offset) == date_val:
                                        day_info = week['jours'].get(day_key)
                                        if isinstance(day_info, dict) and day_info.get('demande_id') != new_child.id:
                                            day_info['demande_id'] = new_child.id
                                            planning_modified = True
                            except (ValueError, TypeError):
                                pass

    if planning_modified:
        planning.semaines = semaines
        planning.save()

def sync_all_active_subscriptions():
    """
    Synchronizes all active subscriptions so that child demands due for
    today or tomorrow (J-1) or past are instantiated and visible on the dashboard.
    """
    from django.utils import timezone
    import logging
    logger = logging.getLogger(__name__)

    active_abos = Demande.objects.filter(
        frequency=Demande.ABONNEMENT,
        parent_demande__isnull=True
    ).exclude(statut__in=[Demande.ANNULE, Demande.TERMINE, Demande.EN_ATTENTE])
    
    for abo in active_abos:
        try:
            planning = getattr(abo, 'planning', None)
            if not planning:
                start_d = abo.date_intervention or timezone.localdate()
                jours = extract_jours_intervention_from_demande(abo)
                if not jours:
                    jours = ['lundi', 'jeudi']
                planning = SubscriptionPlanning.objects.create(
                    demande=abo,
                    date_debut=start_d,
                    jours_intervention=jours,
                    statut='en_cours'
                )
            sync_subscription_child_demands(abo, planning)
        except Exception as e:
            logger.error(f"Erreur lors de la synchronisation de l'abonnement #{abo.id}: {e}", exc_info=True)


class FeteReligieusePermission(BasePermission):
    """Lecture publique pour le site web et les calculs tarifaires (SAFE_METHODS),
    écriture réservée à l'admin ou au rôle disposant de `parametres_globaux`."""
    def has_permission(self, request, view):
        from rest_framework.permissions import SAFE_METHODS
        if request.method in SAFE_METHODS:
            return True
        if not request.user or not request.user.is_authenticated:
            return False
        user = request.user
        if getattr(user, 'role', None) == 'admin':
            return True
        from accounts.models import RolePermission
        from accounts.permissions import map_role_to_db_key
        rp = RolePermission.objects.filter(role=map_role_to_db_key(user.role)).first()
        perms = rp.permissions if rp else []
        return 'parametres_globaux' in perms


class FeteReligieuseViewSet(viewsets.ModelViewSet):
    """CRUD du calendrier des fêtes religieuses (Paramètres > Jours fériés)."""
    serializer_class = FeteReligieuseSerializer
    permission_classes = [FeteReligieusePermission]

    def get_queryset(self):
        qs = FeteReligieuse.objects.all()
        annee = self.request.query_params.get('annee')
        if annee:
            qs = qs.filter(annee=annee)
        return qs

    def perform_create(self, serializer):
        instance = serializer.save()
        self._trigger_notifications(instance)

    def perform_update(self, serializer):
        instance = serializer.save()
        self._trigger_notifications(instance)

    def _trigger_notifications(self, instance):
        if instance.actif and instance.date:
            try:
                from django.core.management import call_command
                call_command('send_holiday_suspension_notices')
            except Exception as e:
                import logging
                logging.getLogger(__name__).error(f"Error triggering holiday suspension notices: {e}")


class PublicContactLeadCreateView(viewsets.GenericViewSet):
    """Endpoint public (sans auth) pour enregistrer un lead / contact / SAV / candidature avec idempotence."""
    permission_classes = [AllowAny]
    serializer_class = PublicContactLeadCreateSerializer
    throttle_scope = 'public_write'

    def create(self, request):
        from django.conf import settings
        from django.db import IntegrityError, transaction
        from .notifications_v6 import dispatch_public_contact_lead_notifications
        from .tracking_v6 import (
            build_contact_lead_tracking_event,
            compute_idempotency_payload_hash,
        )
        from .validators_v6 import extract_idempotency_key

        payload = request.data.copy() if hasattr(request.data, 'copy') else (dict(request.data) if isinstance(request.data, dict) else {})
        try:
            idem_key = extract_idempotency_key(request, payload)
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if getattr(settings, 'REQUIRE_PUBLIC_IDEMPOTENCY_KEY', False) and not idem_key:
            return Response(
                {'idempotency_key': "La clé d'idempotence est obligatoire pour enregistrer votre demande."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        payload_hash = compute_idempotency_payload_hash(payload, "lead")

        if idem_key:
            existing = ContactLead.objects.filter(idempotency_key=idem_key).first()
            if existing:
                if existing.idempotency_payload_hash and existing.idempotency_payload_hash != payload_hash:
                    return Response(
                        {
                            'detail': "Cette clé d'idempotence a déjà été utilisée pour une demande différente.",
                            'code': 'idempotency_conflict',
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
                return Response(
                    {
                        'id': existing.pk,
                        'statut': existing.statut,
                        'is_commercial_lead': existing.is_commercial_lead,
                        'request_id': existing.request_id,
                        'event_id': existing.event_id,
                        'idempotent_replay': True,
                    },
                    status=status.HTTP_200_OK,
                )
            payload['idempotency_key'] = idem_key

        serializer = self.get_serializer(data=payload)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                lead = serializer.save(idempotency_payload_hash=payload_hash)
                tracking_event = build_contact_lead_tracking_event(lead)
                if tracking_event is not None:
                    from .outbox import record_business_event_and_outbox_atomic
                    attr_with_ua = dict(lead.marketing_attribution or {})
                    if attr_with_ua.get("consent_granted") and request.META.get("HTTP_USER_AGENT"):
                        attr_with_ua["client_user_agent"] = str(request.META.get("HTTP_USER_AGENT"))[:300]
                    record_business_event_and_outbox_atomic(
                        event_id=lead.event_id,
                        event_type="generate_lead",
                        entity_namespace="contact_lead",
                        entity_id=lead.pk,
                        transition_key="generate_lead",
                        occurred_at=lead.created_at,
                        request_id=lead.request_id,
                        attribution=attr_with_ua,
                        payload=tracking_event,
                        eligibility=True,
                    )
        except IntegrityError:
            if idem_key:
                existing = ContactLead.objects.filter(idempotency_key=idem_key).first()
                if existing:
                    if existing.idempotency_payload_hash and existing.idempotency_payload_hash != payload_hash:
                        return Response(
                            {
                                'detail': "Cette clé d'idempotence a déjà été utilisée pour une demande différente.",
                                'code': 'idempotency_conflict',
                            },
                            status=status.HTTP_409_CONFLICT,
                        )
                    return Response(
                        {
                            'id': existing.pk,
                            'statut': existing.statut,
                            'is_commercial_lead': existing.is_commercial_lead,
                            'request_id': existing.request_id,
                            'event_id': existing.event_id,
                            'idempotent_replay': True,
                        },
                        status=status.HTTP_200_OK,
                    )
            raise

        lead_id = lead.pk
        transaction.on_commit(lambda: dispatch_public_contact_lead_notifications(lead_id))

        body = {
            'id': lead.pk,
            'statut': lead.statut,
            'is_commercial_lead': lead.is_commercial_lead,
            'request_id': lead.request_id,
            'event_id': lead.event_id,
            'idempotent_replay': False,
        }
        if tracking_event is not None:
            body['tracking_event'] = tracking_event

        return Response(body, status=status.HTTP_201_CREATED)


class ContactLeadViewSet(viewsets.ModelViewSet):
    """Gestion back-office des Leads & Contacts avant éventuelle conversion en Demande."""
    queryset = ContactLead.objects.select_related('assigned_to', 'converted_demande', 'converted_by').prefetch_related('private_attachments').all()
    serializer_class = ContactLeadSerializer
    permission_classes = [IsAuthenticated, RoleBasedPermission]
    filter_backends = [DjangoFilterBackend, CanonicalPhoneSearchFilter, filters.OrderingFilter]
    filterset_fields = ['statut', 'segment', 'channel', 'assigned_to', 'secteur_activite', 'mode_contact_prefere']
    search_fields = [
        'entity_name', 'contact_name', 'phone', 'email',
        'city', 'service', 'secteur_activite', 'mode_contact_prefere', 'notes', 'utm_campaign', 'gclid',
    ]
    ordering_fields = ['created_at', 'updated_at', 'statut']
    ordering = ['-created_at']

    def perform_update(self, serializer):
        instance = self.get_object()
        tracked_fields = ('statut', 'commercial_notes', 'assigned_to_id', 'service', 'city')
        before = {f: getattr(instance, f) for f in tracked_fields}
        updated = serializer.save()
        changed = {}
        for f in tracked_fields:
            new_val = getattr(updated, f)
            if before[f] != new_val:
                changed[f] = {'before': before[f], 'after': new_val}
        if 'statut' in changed:
            from .crm_events_v6 import emit_lead_lost, emit_lead_qualified
            if updated.statut in (ContactLead.QUALIFIE, ContactLead.CONVERTI):
                emit_lead_qualified(updated)
            elif updated.statut == ContactLead.ARCHIVE:
                emit_lead_lost(updated, reason_raw=str(self.request.data.get('lost_reason') or ''))

        AuditLog.objects.create(
            user=self.request.user,
            action='update_contact_lead',
            model_name='ContactLead',
            object_id=updated.pk,
            extra_data={'changed_fields': changed},
        )

    def perform_destroy(self, instance):
        lead_id = instance.pk
        entity_name = instance.entity_name
        instance.delete()
        AuditLog.objects.create(
            user=self.request.user,
            action='delete_contact_lead',
            model_name='ContactLead',
            object_id=lead_id,
            extra_data={'entity_name': entity_name},
        )

    @action(detail=True, methods=['post'], url_path='withdraw-consent')
    def withdraw_consent(self, request, pk=None):
        """
        CNDP-06 : enregistre le retrait de l'accord futures missions avec horodatage et audit.
        Si close_application=True et qu'aucun accord futur n'est actif, purge immédiatement le dossier
        et l'inscrit au registre anti-réapparition (CNDP-14).
        """
        lead = self.get_object()
        now = timezone.now()
        close_application = bool(request.data.get('close_application'))

        if close_application:
            lead.closed_at = lead.closed_at or now
            lead.statut = ContactLead.ARCHIVE
            if not lead.consent_future_missions:
                request._full_data = {'reason': 'rh_closed_without_future_consent'}
                erasure_res = self.erase_cndp(request, pk=pk)
                payload = dict(erasure_res.data or {})
                payload['erased'] = True
                payload['closed_at'] = now.isoformat()
                return Response(payload, status=erasure_res.status_code)
            lead.save(update_fields=['closed_at', 'statut', 'updated_at'])
            AuditLog.objects.create(
                user=request.user,
                action='close_rh_lead',
                model_name='ContactLead',
                object_id=lead.pk,
                extra_data={'closed_at': lead.closed_at.isoformat(), 'consent_future_missions': True},
            )
            return Response({
                'status': 'closed',
                'closed_at': lead.closed_at.isoformat(),
                'erased': False,
                'lead': ContactLeadSerializer(lead, context={'request': request}).data,
            })

        lead.consent_future_missions = False
        lead.consent_withdrawn_at = now
        if lead.statut == ContactLead.ARCHIVE or lead.closed_at is not None:
            lead.retention_delete_after = now
        lead.save(update_fields=['consent_future_missions', 'consent_withdrawn_at', 'retention_delete_after', 'updated_at'])
        AuditLog.objects.create(
            user=request.user,
            action='withdraw_lead_consent',
            model_name='ContactLead',
            object_id=lead.pk,
            extra_data={'withdrawn_at': now.isoformat()},
        )
        return Response({
            'status': 'withdrawn',
            'withdrawn_at': now.isoformat(),
            'erased': False,
            'lead': ContactLeadSerializer(lead, context={'request': request}).data,
        })

    @action(detail=True, methods=['post'], url_path='erase-cndp')
    def erase_cndp(self, request, pk=None):
        """
        CNDP-14 : suppression définitive d'un dossier (pièces jointes S3 + DB + lead)
        avec inscription dans DataErasureRegistry (0 PII) pour empêcher toute réapparition après restauration.
        """
        import hashlib
        from config.storage_backends import get_private_attachment_storage
        from .models import DataErasureRegistry

        lead = self.get_object()
        lead_id = lead.pk
        reason = str(request.data.get('reason') or 'cndp_erasure_request')[:64]
        subject_raw = f"{lead.phone}|{lead.email}".strip().lower()
        subject_hash = hashlib.sha256(subject_raw.encode('utf-8')).hexdigest() if subject_raw else ''

        deleted_files = 0
        for att in lead.private_attachments.all():
            try:
                att_storage = get_private_attachment_storage(att.storage_backend)
                if att.storage_path and att_storage.exists(att.storage_path):
                    att_storage.delete(att.storage_path)
            except Exception:
                pass
            DataErasureRegistry.objects.update_or_create(
                entity_type='private_attachment',
                entity_id=str(att.id),
                defaults={'subject_hash': subject_hash, 'reason': reason},
            )
            att.delete()
            deleted_files += 1

        DataErasureRegistry.objects.update_or_create(
            entity_type='contact_lead',
            entity_id=str(lead_id),
            defaults={'subject_hash': subject_hash, 'reason': reason},
        )
        lead.delete()
        AuditLog.objects.create(
            user=request.user,
            action='cndp_erase_contact_lead',
            model_name='ContactLead',
            object_id=lead_id,
            extra_data={'reason': reason, 'deleted_attachments': deleted_files},
        )
        return Response({'status': 'erased', 'entity_id': lead_id, 'deleted_attachments': deleted_files})

    @action(detail=True, methods=['post'], url_path='convert')
    def convert(self, request, pk=None):
        """Convertit un ContactLead qualifié en Demande (is_devis=True) et crée/rattache le Client."""
        from django.db import transaction
        from clients.models import Client

        target_obj = self.get_object()
        payload = request.data if isinstance(request.data, dict) else {}

        with transaction.atomic():
            lead = ContactLead.objects.select_for_update().get(pk=target_obj.pk)
            source_page_low = (lead.source_page or '').strip().lower()
            service_low = (lead.service or '').strip().lower()
            notes_low = (lead.notes or '').strip().lower()
            is_candidat = (
                lead.segment == ContactLead.CANDIDAT
                or lead.channel == ContactLead.CHANNEL_RECRUITMENT
                or source_page_low.startswith('/espace-employe')
                or 'candidature' in service_low
                or 'recrutement' in service_low
                or 'profil=job' in source_page_low
            )
            if is_candidat:
                return Response(
                    {'detail': 'Une candidature recrutement ne peut pas être convertie en demande commerciale.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            is_sav = (
                lead.segment == ContactLead.SAV
                or lead.channel == ContactLead.CHANNEL_SAV
                or 'profil=existing' in source_page_low
                or service_low in ('sav', 'service client', 'réclamation', 'reclamation')
                or notes_low.startswith('[sav]')
            )
            if is_sav:
                return Response(
                    {'detail': 'Une demande de service client (SAV) ne peut pas être convertie en demande commerciale.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if lead.converted_demande_id:
                return Response(
                    {
                        'detail': 'Ce lead a déjà été converti en demande.',
                        'demande_id': lead.converted_demande_id,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            from .validators_v6 import get_phone_lookup_variants, normalize_and_validate_phone
            raw_phone = (lead.phone or '').strip()[:30]
            try:
                phone = normalize_and_validate_phone(raw_phone, allow_blank=True)[:30]
            except ValueError:
                phone = raw_phone
            phone_variants = get_phone_lookup_variants(phone) or ([phone] if phone else [])
            display_entity = (lead.entity_name or '').strip()
            display_contact = (lead.contact_name or display_entity).strip()
            client_name = (display_entity or display_contact).strip()

            existing_client = (
                Client.objects.filter(phone__in=phone_variants, is_archived=False)
                .order_by('-created_at')
                .first()
                if phone_variants
                else None
            )

            id_statut = Demande.ID_NOUVELLE
            potential_duplicate = None
            assignee = lead.assigned_to or request.user

            if existing_client:
                existing_name = (existing_client.display_name or '').lower()
                provided_name = client_name.lower()
                if not provided_name or provided_name in existing_name or existing_name in provided_name:
                    client = existing_client
                    id_statut = Demande.ID_EXISTANT
                    updated_client_fields = []
                    if lead.city and not client.city:
                        client.city = lead.city[:100]
                        updated_client_fields.append('city')
                    if lead.email and not client.email:
                        client.email = lead.email
                        updated_client_fields.append('email')
                    if lead.segment == ContactLead.ENTREPRISE and display_entity and not client.entity_name:
                        client.entity_name = display_entity[:200]
                        updated_client_fields.append('entity_name')
                    if display_contact and not client.contact_person:
                        client.contact_person = display_contact[:200]
                        updated_client_fields.append('contact_person')
                    if assignee and not client.assigned_commercial:
                        client.assigned_commercial = assignee
                        updated_client_fields.append('assigned_commercial')
                    if updated_client_fields:
                        client.save(update_fields=updated_client_fields)
                    if existing_client.assigned_commercial:
                        assignee = existing_client.assigned_commercial
                else:
                    id_statut = Demande.ID_VERIF_REQUISE
                    potential_duplicate = existing_client
                    client = Client.objects.create(
                        first_name='',
                        last_name=display_contact[:100],
                        entity_name=display_entity[:200] if lead.segment == ContactLead.ENTREPRISE else '',
                        contact_person=display_contact[:200],
                        phone=phone,
                        email=lead.email or '',
                        city=(lead.city or '')[:100],
                        segment=lead.segment,
                        assigned_commercial=assignee,
                    )
            else:
                client = Client.objects.create(
                    first_name='',
                    last_name=display_contact[:100],
                    entity_name=display_entity[:200] if lead.segment == ContactLead.ENTREPRISE else '',
                    contact_person=display_contact[:200],
                    phone=phone,
                    email=lead.email or '',
                    city=(lead.city or '')[:100],
                    segment=lead.segment,
                    assigned_commercial=assignee,
                )

            raw_service = payload.get('service') if isinstance(payload.get('service'), str) else ''
            target_service = raw_service.strip() or (lead.service or '').strip() or 'Entretien de bureaux'

            demande_segment = (
                Demande.ENTREPRISE
                if lead.segment == ContactLead.ENTREPRISE
                else Demande.PARTICULIER
            )

            formulaire_data = {
                'lead_id': lead.pk,
                'entityName': display_entity,
                'contactPerson': display_contact,
                'phoneNumber': lead.phone,
                'city': lead.city,
                'service': target_service,
                'additionalNotes': lead.notes,
                'commercial_notes': lead.commercial_notes,
                'channel': lead.channel,
                'source_page': lead.source_page,
                'landing_url': lead.landing_url,
                'utm_source': lead.utm_source,
                'utm_medium': lead.utm_medium,
                'utm_campaign': lead.utm_campaign,
                'utm_content': lead.utm_content,
                'utm_term': lead.utm_term,
                'gclid': lead.gclid,
                'gbraid': lead.gbraid,
                'wbraid': lead.wbraid,
                'fbclid': lead.fbclid,
                'referrer': lead.referrer,
            }

            from .attribution import normalize_marketing_attribution
            transferred_attr = lead.marketing_attribution or normalize_marketing_attribution(
                {},
                fallback_fields={
                    'utm_source': lead.utm_source,
                    'utm_medium': lead.utm_medium,
                    'utm_campaign': lead.utm_campaign,
                    'utm_content': lead.utm_content,
                    'utm_term': lead.utm_term,
                    'gclid': lead.gclid,
                    'gbraid': lead.gbraid,
                    'wbraid': lead.wbraid,
                    'fbclid': lead.fbclid,
                    'landing_url': lead.landing_url,
                    'referrer': lead.referrer,
                },
            )

            demande = Demande.objects.create(
                client=client,
                service=target_service,
                segment=demande_segment,
                frequency=Demande.ONCE,
                frequency_label='Sur devis',
                is_devis=True,
                prix=None,
                statut=Demande.EN_ATTENTE,
                source=Demande.SITE,
                mode_paiement=Demande.VIREMENT,
                identification_statut=id_statut,
                marketing_attribution=transferred_attr,
                potential_duplicate_client=potential_duplicate,
                assigned_to=assignee,
                created_by=request.user,
                formulaire_data=formulaire_data,
            )

            lead.converted_demande = demande
            lead.converted_at = timezone.now()
            lead.converted_by = request.user
            lead.statut = ContactLead.CONVERTI
            lead.save(
                update_fields=[
                    'converted_demande',
                    'converted_at',
                    'converted_by',
                    'statut',
                    'updated_at',
                ]
            )

            from .crm_events_v6 import emit_lead_qualified
            emit_lead_qualified(lead)

            AuditLog.objects.create(
                user=request.user,
                action='convert_contact_lead',
                model_name='ContactLead',
                object_id=lead.pk,
                extra_data={'demande_id': demande.pk, 'service': target_service},
            )

            return Response(
                {
                    'lead': ContactLeadSerializer(lead).data,
                    'demande_id': demande.pk,
                },
                status=status.HTTP_201_CREATED,
            )


class PublicServerTimeView(APIView):
    """
    Endpoint public léger (no-store) exposant l'heure serveur de référence Africa/Casablanca
    et les bornes métier RES-01 / RES-02 pour synchroniser les formulaires publics.
    """
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, *args, **kwargs):
        from .pricing_engine import (
            AFTERNOON_FLEX_END_HOUR,
            EVENING_FLEX_END_HOUR,
            MORNING_CUTOFF_HOUR,
            MORNING_END_HOUR,
            now_casablanca,
        )

        now_casa = now_casablanca()
        tomorrow_iso = (now_casa.date() + datetime.timedelta(days=1)).isoformat()
        resp = Response(
            {
                "server_time_iso": now_casa.isoformat(),
                "server_epoch_ms": int(now_casa.timestamp() * 1000),
                "timezone": "Africa/Casablanca",
                "date_iso": now_casa.date().isoformat(),
                "tomorrow_iso": tomorrow_iso,
                "hour": now_casa.hour,
                "minute": now_casa.minute,
                "morning_cutoff_hour": MORNING_CUTOFF_HOUR,
                "morning_end_hour": MORNING_END_HOUR,
                "afternoon_cutoff_hour": AFTERNOON_FLEX_END_HOUR,
                "evening_cutoff_hour": EVENING_FLEX_END_HOUR,
            },
            status=status.HTTP_200_OK,
        )
        resp["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp["Pragma"] = "no-cache"
        return resp


class PublicPricingQuoteView(APIView):
    """
    Endpoint public (POST) calculant le tarif officiel V6 RC3 côté serveur
    (194 zones, calendrier Africa/Casablanca, Standard/Abonnement/Grand/Bureaux HT).
    """
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request, *args, **kwargs):
        from .pricing_engine import (
            PricingValidationError,
            apply_promo_to_v6_quote,
            calculate_v6_pricing,
        )
        from marketing.validators import validate_promo_for_booking

        data = request.data if isinstance(request.data, dict) else {}
        try:
            quote = calculate_v6_pricing(
                service=data.get("service", ""),
                mode=data.get("mode") or data.get("frequency") or "once",
                city=data.get("city") or data.get("ville") or "",
                zone_id=data.get("zone_id") or data.get("zone") or data.get("locationChoice") or data.get("quartier") or "",
                people=data.get("people") if data.get("people") is not None else data.get("cleaners"),
                hours=data.get("hours") if data.get("hours") is not None else data.get("duration"),
                start_date=data.get("date") or data.get("start_date") or data.get("date_intervention"),
                scheduling_type=data.get("scheduling_type") or data.get("timeType") or "",
                fixed_time=data.get("fixed_time") or data.get("fixedTime") or data.get("heure_intervention") or "",
                scheduling_slot=data.get("scheduling_slot") or data.get("schedulingSlot") or "",
                preference_horaire=data.get("preference_horaire") or "",
                frequency_per_week=data.get("frequency_per_week") if data.get("frequency_per_week") is not None else data.get("frequencyPerWeek"),
                weekdays=data.get("weekdays") if data.get("weekdays") is not None else data.get("days"),
                products=bool(data.get("products", False)),
                cloths=bool(data.get("cloths", False)),
                grand_enabled=bool(data.get("grand_enabled", data.get("grandEnabled", False))),
                grand_people=data.get("grand_people") if data.get("grand_people") is not None else data.get("grandPeople"),
                grand_hours=data.get("grand_hours") if data.get("grand_hours") is not None else data.get("grandHours"),
                grand_months=data.get("grand_months") or data.get("grandMonths") or "recurring",
                segment=data.get("segment", ""),
                enforce_slot_cutoff=not bool(data.get("preview_pricing", False)),
                strict_unspecified_slot=False,
            )
        except PricingValidationError as exc:
            return Response(
                {"detail": exc.message, "field": exc.field},
                status=status.HTTP_400_BAD_REQUEST,
            )

        promo_code_raw = str(data.get("promo_code") or "").strip()
        if promo_code_raw and not quote.get("is_devis"):
            promo_result = validate_promo_for_booking(
                promo_code_raw,
                segment=data.get("segment") or ("entreprise" if quote.get("service_code") == "menage_bureaux" else "particulier"),
                service=data.get("service", ""),
                phone=data.get("phone", ""),
                city=data.get("city") or data.get("ville") or "",
                booking_mode=quote.get("mode", ""),
                order_amount=quote.get("labor_eligible_for_promo"),
            )
            if not promo_result["valid"]:
                return Response(
                    {"detail": promo_result["message"], "promo_code": promo_result["message"], "reason_code": promo_result["reason_code"]},
                    status=promo_result["status_code"],
                )
            try:
                quote = apply_promo_to_v6_quote(
                    quote,
                    promo_result["promo"],
                    property_type=str(data.get("property_type") or data.get("house") or ""),
                )
            except PricingValidationError as exc:
                err_payload = {
                    "detail": exc.message,
                    "field": exc.field,
                    "reason_code": exc.code or "promo_rule_error",
                    **exc.extra,
                }
                return Response(err_payload, status=status.HTTP_400_BAD_REQUEST)

        return Response(quote, status=status.HTTP_200_OK)


class PublicAttachmentUploadView(APIView):
    """
    Endpoint public sécurisé pour déposer une ou plusieurs pièces jointes privées
    (Fin de chantier, Post-sinistre, CV Recrutement, Contact/SAV).
    - Validation stricte : extension, taille, nombre max, MIME réel (magic bytes), scan antivirus.
    - Stockage sous préfixe privé UUID (`private_uploads/...`), AUCUNE URL publique renvoyée.
    """
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = 'public_write'

    def post(self, request, *args, **kwargs):
        from config.storage_backends import resolve_upload_storage_for_form_type
        from .models import PrivateAttachment
        from .upload_security import (
            AttachmentSecurityError,
            get_attachment_profile,
            validate_uploaded_file,
        )

        form_type = request.data.get('form_type') or request.query_params.get('form_type') or ''
        try:
            profile = get_attachment_profile(form_type)
        except AttachmentSecurityError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        files = request.FILES.getlist('files') or request.FILES.getlist('file')
        if not files:
            return Response(
                {'detail': 'Veuillez sélectionner au moins un fichier à envoyer.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(files) > profile.max_files:
            return Response(
                {
                    'detail': f"Vous pouvez envoyer au maximum {profile.max_files} fichier(s) pour ce formulaire."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        validated_items = []
        for f in files:
            try:
                validated_items.append(validate_uploaded_file(f, profile.code))
            except AttachmentSecurityError as exc:
                return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        backend_key, target_storage = resolve_upload_storage_for_form_type(profile.code)
        created = []
        for item in validated_items:
            file_obj = ContentFile(item['content'])
            file_obj.content_type = item['real_mime']
            saved_path = target_storage.save(item['storage_path'], file_obj)
            att = PrivateAttachment.objects.create(
                form_type=profile.code,
                storage_backend=backend_key,
                storage_path=saved_path,
                original_name=item['original_name'],
                mime_type=item['real_mime'],
                size_bytes=item['size_bytes'],
                scan_status='clean',
                scan_engine=item['scan_engine'],
                expires_at=item['expires_at'],
            )
            created.append({
                'id': str(att.id),
                'form_type': att.form_type,
                'original_name': att.original_name,
                'mime_type': att.mime_type,
                'size_bytes': att.size_bytes,
                'expires_at': att.expires_at.isoformat(),
            })

        return Response({'attachments': created}, status=status.HTTP_201_CREATED)


class PrivateAttachmentDownloadView(APIView):
    """
    Téléchargement privé authentifié (JWT + RBAC) d'une pièce jointe de formulaire.
    Bloque tout accès anonyme (401) et tout rôle non autorisé (403).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, attachment_id, *args, **kwargs):
        from config.storage_backends import get_private_attachment_storage
        from accounts.permissions import AIRBNB_ONLY_ROLES
        from .models import PrivateAttachment

        role = getattr(request.user, 'role', None)
        is_super = bool(getattr(request.user, 'is_superuser', False))
        if not is_super and role in AIRBNB_ONLY_ROLES:
            return Response(
                {'detail': "Vous n'avez pas l'autorisation d'accéder à cette pièce jointe."},
                status=status.HTTP_403_FORBIDDEN,
            )

        att = PrivateAttachment.objects.filter(id=attachment_id).first()
        if not att:
            raise Http404("Pièce jointe introuvable.")

        # A14 / T01 : contrôle RBAC granulaire par type de pièce jointe
        if not is_super and role != 'admin':
            from accounts.models import RolePermission
            from accounts.permissions import map_role_to_db_key
            rp = RolePermission.objects.filter(role=map_role_to_db_key(role)).first()
            perms = set(rp.permissions if rp else [])
            if att.form_type == 'recrutement':
                allowed_cv_roles = {'moderateur', 'responsable_operations', 'charge_operations'}
                allowed_cv_perms = {'consulter_candidats', 'modifier_candidat', 'creer_candidat', 'parametres_globaux'}
                if role not in allowed_cv_roles and not (perms & allowed_cv_perms):
                    return Response(
                        {'detail': "Accès aux CV réservé aux utilisateurs habilités au recrutement."},
                        status=status.HTTP_403_FORBIDDEN,
                    )
            else:
                allowed_backoffice_roles = {
                    'moderateur', 'responsable_commercial', 'commercial',
                    'responsable_operations', 'charge_operations', 'operationnel',
                }
                if role not in allowed_backoffice_roles:
                    return Response(
                        {'detail': "Vous n'avez pas l'autorisation d'accéder à cette pièce jointe."},
                        status=status.HTTP_403_FORBIDDEN,
                    )

        if att.expires_at and att.expires_at < timezone.now():
            return Response(
                {'detail': "Ce document a expiré et n'est plus disponible."},
                status=status.HTTP_410_GONE,
            )

        att_storage = get_private_attachment_storage(att.storage_backend)
        if not att_storage.exists(att.storage_path):
            raise Http404("Fichier introuvable sur le stockage.")

        file_obj = att_storage.open(att.storage_path, 'rb')
        safe_name = os.path.basename(att.original_name).replace('"', '_').replace('\r', '').replace('\n', '')
        response = FileResponse(file_obj, content_type=att.mime_type or 'application/octet-stream')
        response['X-Content-Type-Options'] = 'nosniff'
        response['Content-Security-Policy'] = "default-src 'none'; sandbox"
        response['Cache-Control'] = 'private, no-store'
        response['Content-Disposition'] = f'attachment; filename="{safe_name}"'
        return response


class OutboxHealthView(APIView):
    """Diagnostics techniques Outbox CAPI sans PII — réservé aux administrateurs (TR-22 / R48)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        role = getattr(request.user, 'role', None)
        if not (getattr(request.user, 'is_superuser', False) or role == 'admin'):
            return Response(
                {'detail': "Accès réservé aux administrateurs."},
                status=status.HTTP_403_FORBIDDEN,
            )
        from .outbox import (
            get_crm_and_cndp_audit_snapshot,
            get_outbox_detailed_inventory,
            get_outbox_health_metrics,
        )
        payload = get_outbox_health_metrics()
        if str(request.query_params.get('verify_auth', '')).strip().lower() in ('1', 'true', 'yes'):
            from .capi_connectors import verify_capi_credentials
            payload['credentials_check'] = verify_capi_credentials()
        if str(request.query_params.get('inventory', '')).strip().lower() in ('1', 'true', 'yes'):
            payload['inventory'] = get_outbox_detailed_inventory()
        if str(request.query_params.get('crm_audit', '')).strip().lower() in ('1', 'true', 'yes'):
            payload['crm_audit'] = get_crm_and_cndp_audit_snapshot()
        return Response(payload, status=status.HTTP_200_OK)


class CrmRoasReportView(APIView):
    """
    Rapport Attribution & ROAS P2 (TR-14 / CR-08) :
    - Agrège uniquement les BusinessEvent CRM & AdSpendEntry en MAD.
    - Dénominateurs à 0 retournés à null (N/A en UI).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from accounts.models import RolePermission
        from accounts.permissions import map_role_to_db_key

        user = request.user
        role = getattr(user, 'role', None)
        allowed = bool(getattr(user, 'is_superuser', False) or role in ('admin', 'moderateur', 'responsable_commercial'))
        if not allowed:
            db_role = map_role_to_db_key(role)
            rp = RolePermission.objects.filter(role=db_role).first()
            perms = rp.permissions if rp else []
            allowed = 'consulter_marketing' in perms
        if not allowed:
            return Response(
                {'detail': "Accès réservé aux utilisateurs autorisés Marketing / Direction."},
                status=status.HTTP_403_FORBIDDEN,
            )

        from .crm_events_v6 import compute_cohort_roas_report

        report = compute_cohort_roas_report(
            month=request.query_params.get('month'),
            channel=request.query_params.get('channel'),
            service=request.query_params.get('service'),
            city=request.query_params.get('city'),
            environment=request.query_params.get('environment'),
        )
        return Response(report, status=status.HTTP_200_OK)


class PublicConsentRevokeView(APIView):
    """
    Endpoint public de retrait du consentement publicitaire (C05 / Loi 09-08 / TR-23).
    Annule côté serveur les livraisons Outbox non encore acceptées liées à `consent_reference`.
    """
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'public_write'

    def post(self, request):
        ref = str(request.data.get('consent_reference') or '').strip()
        if not ref or not ref.startswith('cndp_') or len(ref) < 8 or len(ref) > 128:
            return Response(
                {'detail': 'Référence de consentement invalide.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from .outbox import revoke_consent_for_reference
        cancelled = revoke_consent_for_reference(ref)
        return Response(
            {'revoked': True, 'cancelled_deliveries': cancelled},
            status=status.HTTP_200_OK,
        )
