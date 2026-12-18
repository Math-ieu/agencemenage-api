from rest_framework import viewsets, filters
from rest_framework.response import Response
from rest_framework.decorators import action
from django_filters.rest_framework import DjangoFilterBackend
from agencemenage.search_filters import CanonicalPhoneSearchFilter
from .models import Client, ClientActionLog, ClientCommercialAssignment
from .serializers import ClientSerializer, ClientListSerializer, ClientActionLogSerializer, ClientCommercialAssignmentSerializer
from .filters import ClientFilter


class ClientViewSet(viewsets.ModelViewSet):
    queryset = Client.objects.prefetch_related('demandes').filter(is_archived=False)
    filter_backends = [DjangoFilterBackend, CanonicalPhoneSearchFilter, filters.OrderingFilter]

    def get_queryset(self):
        user = self.request.user
        qs = super().get_queryset()
        if user and user.is_authenticated and user.role != 'admin':
            if user.role == 'client_conciergerie':
                if user.client_id:
                    return qs.filter(id=user.client_id)
                return qs.none()
            if user.role == 'responsable_facturation':
                return qs.filter(Client.airbnb_client_q()).distinct()
            from accounts.models import RolePermission
            from accounts.permissions import map_role_to_db_key
            db_role = map_role_to_db_key(user.role)
            try:
                rp = RolePermission.objects.filter(role=db_role).first()
                permissions_list = rp.permissions if rp else []
            except Exception:
                permissions_list = []
                
            if 'consulter_clients' not in permissions_list:
                from django.db.models import Q
                qs = qs.filter(
                    Q(assigned_commercial=user) |
                    Q(demandes__created_by=user) |
                    Q(demandes__assigned_to=user) |
                    Q(demandes__assigned_to_operations=user)
                ).distinct()
        return qs
    filterset_class = ClientFilter
    search_fields = ['first_name', 'last_name', 'entity_name', 'phone', 'whatsapp', 'email', 'neighborhood', 'city']
    ordering_fields = ['created_at', 'last_name', 'entity_name']
    ordering = ['-created_at']

    def get_permissions(self):
        from accounts.permissions import RoleBasedPermission
        from rest_framework.permissions import IsAuthenticated
        return [IsAuthenticated(), RoleBasedPermission()]

    def get_serializer_class(self):
        if self.action == 'list':
            return ClientListSerializer
        return ClientSerializer

    def perform_destroy(self, instance):
        if instance.biens_airbnb.exists() or instance.factures.exists():
            instance.is_archived = True
            instance.save(update_fields=['is_archived'])
            return
        instance.demandes.all().delete()
        instance.is_archived = True
        instance.save(update_fields=['is_archived'])

    @action(detail=True, methods=['get'])
    def action_logs(self, request, pk=None):
        client = self.get_object()
        logs = getattr(client, 'action_logs', ClientActionLog.objects.none()).all()
        serializer = ClientActionLogSerializer(logs, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def affecter(self, request, pk=None):
        """Affecter le client à un commercial."""
        client = self.get_object()
        commercial_id = request.data.get('commercial_id')
        commercial = None
        if commercial_id:
            from accounts.models import User
            try:
                commercial = User.objects.get(pk=commercial_id, is_active=True)
            except User.DoesNotExist:
                return Response({'error': 'Commercial introuvable'}, status=404)
        client.assigned_commercial = commercial
        client.save()

        ClientCommercialAssignment.objects.create(
            client=client,
            commercial=commercial,
            assigned_by=request.user if request.user.is_authenticated else None,
            assigned_by_name=request.data.get('assigned_by_name', ''),
            notes=request.data.get('notes', '')
        )
        return Response(ClientSerializer(client).data)

    @action(detail=True, methods=['get'])
    def assignments(self, request, pk=None):
        """Retourner l'historique des affectations pour ce client."""
        client = self.get_object()
        assignments = client.assignments.all().order_by('-created_at')
        serializer = ClientCommercialAssignmentSerializer(assignments, many=True)
        return Response(serializer.data)

