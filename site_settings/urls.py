from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import SiteConfigViewSet, SiteConfigPublicView, PublicZonesView

router = DefaultRouter()
router.register(r'config', SiteConfigViewSet, basename='site-config')

urlpatterns = [
    path('public/config/', SiteConfigPublicView.as_view(), name='public-site-config'),
    path('public/config', SiteConfigPublicView.as_view(), name='public-site-config-no-slash'),
    path('public/site-config/', SiteConfigPublicView.as_view(), name='public-site-config-alias'),
    path('public/site-config', SiteConfigPublicView.as_view(), name='public-site-config-alias-no-slash'),
    path('public/zones/', PublicZonesView.as_view(), name='public-site-zones'),
    path('public/zones', PublicZonesView.as_view(), name='public-site-zones-no-slash'),
    path('site-config/', SiteConfigPublicView.as_view(), name='public-site-config-direct'),
    path('site-config', SiteConfigPublicView.as_view(), name='public-site-config-direct-no-slash'),
    path('', include(router.urls)),
]
