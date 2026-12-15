from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import PromoCodeViewSet, CommercialGestureViewSet, CampaignViewSet, AdSpendEntryViewSet

router = DefaultRouter()
router.register(r'promos', PromoCodeViewSet, basename='promo')
router.register(r'gestes', CommercialGestureViewSet, basename='geste')
router.register(r'campagnes', CampaignViewSet, basename='campagne')
router.register(r'ad-spend', AdSpendEntryViewSet, basename='ad-spend')

urlpatterns = [
    path('', include(router.urls)),
]
