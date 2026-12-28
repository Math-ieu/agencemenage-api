"""
URL Configuration for agencemenage-api.
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView

# Import views
from accounts.permissions import IsAdminOrDebugOnly
from accounts.views import (
    CustomTokenObtainPairView, CookieTokenRefreshView, LogoutView, UserViewSet,
    MeView, ChangePasswordView, RolePermissionView, ForgotPasswordView, ResetPasswordView
)
from clients.views import ClientViewSet
from agents.views import AgentViewSet
from demandes.views import (
    DemandeViewSet, PublicDemandeCreateView, AuditLogViewSet, DocumentViewSet,
    AppNotificationViewSet, FeteReligieuseViewSet, ContactLeadViewSet, PublicContactLeadCreateView,
    PublicServerTimeView, PublicPricingQuoteView, PublicAttachmentUploadView, PrivateAttachmentDownloadView,
    PublicConsentRevokeView,
    OutboxHealthView,
    CrmRoasReportView,
)
from missions.views import MissionViewSet
from finance.views import FactureViewSet, PaiementViewSet, EntreeCaisseViewSet
from feedback.views import FeedbackViewSet
from blog.views import CategoryViewSet, PostViewSet
from media.views import MediaFileView
from marketing.views import PublicPromoCodeValidateView
from site_settings.views import SiteConfigPublicView, PublicZonesView


# Router
router = DefaultRouter()
router.register(r'users', UserViewSet, basename='user')
router.register(r'clients', ClientViewSet, basename='client')
router.register(r'agents', AgentViewSet, basename='agent')
router.register(r'demandes', DemandeViewSet, basename='demande')
router.register(r'leads', ContactLeadViewSet, basename='contact-lead')
router.register(r'documents', DocumentViewSet, basename='document')
router.register(r'missions', MissionViewSet, basename='mission')
router.register(r'finance/factures', FactureViewSet, basename='facture')
router.register(r'finance/paiements', PaiementViewSet, basename='paiement')
router.register(r'finance/caisse', EntreeCaisseViewSet, basename='caisse')
router.register(r'feedback', FeedbackViewSet, basename='feedback')
router.register(r'audit', AuditLogViewSet, basename='audit')
router.register(r'notifications', AppNotificationViewSet, basename='notification')
router.register(r'fetes-religieuses', FeteReligieuseViewSet, basename='fete-religieuse')
router.register(r'blog/categories', CategoryViewSet, basename='blog-category')
router.register(r'blog/posts', PostViewSet, basename='blog-post')

urlpatterns = [
    *(
        [path(getattr(settings, 'DJANGO_ADMIN_PATH', 'admin/'), admin.site.urls)]
        if getattr(settings, 'DJANGO_ADMIN_ENABLED', True)
        else []
    ),

    # Public endpoint (no auth required — from website)
    path('api/public/demandes/', PublicDemandeCreateView.as_view({'post': 'create'}), name='public_demande_create'),
    path('api/public/demand/', PublicDemandeCreateView.as_view({'post': 'create'}), name='public_demand_create'),
    path('api/public/leads/', PublicContactLeadCreateView.as_view({'post': 'create'}), name='public_lead_create'),
    path('api/public/leads', PublicContactLeadCreateView.as_view({'post': 'create'}), name='public_lead_create_no_slash'),
    path('api/public/blog/posts/', PostViewSet.as_view({'get': 'list'}), name='public-blog-list'),
    path('api/public/blog/posts/<slug:slug>/', PostViewSet.as_view({'get': 'retrieve'}), name='public-blog-detail'),
    path('api/public/promos/validate/', PublicPromoCodeValidateView.as_view(), name='public_promos_validate'),
    path('api/public/jours-feries/', FeteReligieuseViewSet.as_view({'get': 'list'}), name='public_jours_feries'),
    path('api/public/jours-feries', FeteReligieuseViewSet.as_view({'get': 'list'}), name='public_jours_feries_no_slash'),
    path('api/public/site-config/', SiteConfigPublicView.as_view(), name='public_site_config'),
    path('api/public/site-config', SiteConfigPublicView.as_view(), name='public_site_config_no_slash'),
    path('api/public/zones/', PublicZonesView.as_view(), name='public_zones'),
    path('api/public/zones', PublicZonesView.as_view(), name='public_zones_no_slash'),
    path('api/public/server-time/', PublicServerTimeView.as_view(), name='public_server_time'),
    path('api/public/server-time', PublicServerTimeView.as_view(), name='public_server_time_no_slash'),
    path('api/public/pricing/quote/', PublicPricingQuoteView.as_view(), name='public_pricing_quote'),
    path('api/public/pricing/quote', PublicPricingQuoteView.as_view(), name='public_pricing_quote_no_slash'),
    path('api/public/attachments/', PublicAttachmentUploadView.as_view(), name='public_attachment_upload'),
    path('api/public/attachments', PublicAttachmentUploadView.as_view(), name='public_attachment_upload_no_slash'),
    path('api/public/consent/revoke/', PublicConsentRevokeView.as_view(), name='public_consent_revoke'),
    path('api/public/consent/revoke', PublicConsentRevokeView.as_view(), name='public_consent_revoke_no_slash'),
    path('api/attachments/<uuid:attachment_id>/download/', PrivateAttachmentDownloadView.as_view(), name='private_attachment_download'),
    path('api/tracking/outbox-health/', OutboxHealthView.as_view(), name='tracking_outbox_health'),
    path('api/tracking/crm-roas-report/', CrmRoasReportView.as_view(), name='tracking_crm_roas_report'),

    # API routes
    path('api/', include(router.urls)),
    path('api/marketing/', include('marketing.urls')),
    path('api/airbnb/', include('airbnb.urls')),
    path('api/site/', include('site_settings.urls')),

    # Auth endpoints
    path('api/auth/login/', CustomTokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('api/auth/refresh/', CookieTokenRefreshView.as_view(), name='token_refresh'),
    path('api/auth/logout/', LogoutView.as_view(), name='logout'),
    path('api/auth/me/', MeView.as_view(), name='me'),
    path('api/auth/change-password/', ChangePasswordView.as_view(), name='change_password'),
    path('api/auth/roles-permissions/', RolePermissionView.as_view(), name='roles_permissions'),
    path('api/auth/forgot-password/', ForgotPasswordView.as_view(), name='forgot_password'),
    path('api/auth/reset-password/', ResetPasswordView.as_view(), name='reset_password'),

    # Public media endpoint — serves files from S3 / Railway bucket (supports with & without trailing slash)
    path('api/media/<path:file_path>', MediaFileView.as_view(), name='media_file'),
    path('api/media/<path:file_path>/', MediaFileView.as_view(), name='media_file_slash'),


    # OpenAPI docs
    path('api/schema/', SpectacularAPIView.as_view(permission_classes=[IsAdminOrDebugOnly]), name='schema'),
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='schema', permission_classes=[IsAdminOrDebugOnly]), name='swagger-ui'),
    path('api/redoc/', SpectacularRedocView.as_view(url_name='schema', permission_classes=[IsAdminOrDebugOnly]), name='redoc'),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
