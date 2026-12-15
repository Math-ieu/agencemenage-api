from django.contrib import admin
from .models import Demande, NRPLog, Document, AuditLog, ContactLead, BusinessEvent, OutboxDelivery


class NRPLogInline(admin.TabularInline):
    model = NRPLog
    extra = 0
    readonly_fields = ['commercial', 'date']


class DocumentInline(admin.TabularInline):
    model = Document
    extra = 0
    readonly_fields = ['created_at', 'created_by']


@admin.register(Demande)
class DemandeAdmin(admin.ModelAdmin):
    list_display = ['__str__', 'service', 'segment', 'statut', 'source', 'assigned_to', 'created_at']
    list_filter = ['statut', 'segment', 'source', 'service']
    search_fields = ['client__first_name', 'client__last_name', 'client__entity_name', 'service']
    ordering = ['-created_at']
    inlines = [NRPLogInline, DocumentInline]
    raw_id_fields = ['client', 'assigned_to']


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ['action', 'model_name', 'object_id', 'user', 'timestamp']
    list_filter = ['model_name', 'action']
    ordering = ['-timestamp']
    readonly_fields = ['user', 'action', 'model_name', 'object_id', 'extra_data', 'timestamp']


@admin.register(ContactLead)
class ContactLeadAdmin(admin.ModelAdmin):
    list_display = ['id', 'entity_name', 'phone', 'city', 'service', 'statut', 'channel', 'assigned_to', 'converted_demande', 'created_at']
    list_filter = ['statut', 'segment', 'channel']
    search_fields = ['entity_name', 'contact_name', 'phone', 'email', 'city', 'service', 'utm_campaign', 'gclid']
    ordering = ['-created_at']
    raw_id_fields = ['assigned_to', 'converted_demande', 'converted_by']
    readonly_fields = ['created_at', 'updated_at', 'converted_at']


@admin.register(BusinessEvent)
class BusinessEventAdmin(admin.ModelAdmin):
    list_display = ['event_id', 'event_type', 'entity_namespace', 'entity_id', 'eligibility', 'consent_granted', 'environment', 'occurred_at']
    list_filter = ['event_type', 'entity_namespace', 'eligibility', 'consent_granted', 'environment']
    search_fields = ['event_id', 'request_id', 'entity_id', 'consent_reference']
    readonly_fields = ['event_id', 'event_type', 'entity_namespace', 'entity_id', 'transition_key', 'occurred_at', 'request_id', 'schema_version', 'attribution_snapshot', 'payload', 'created_at']


@admin.register(OutboxDelivery)
class OutboxDeliveryAdmin(admin.ModelAdmin):
    list_display = ['delivery_id', 'destination', 'destination_action', 'status', 'attempt_count', 'next_retry_at', 'sent_at', 'expires_at']
    list_filter = ['destination', 'status', 'routing_mode']
    search_fields = ['delivery_id', 'event__event_id', 'provider_request_id', 'last_error_code']
    readonly_fields = ['delivery_id', 'event', 'created_at', 'sent_at', 'confirmed_at']
