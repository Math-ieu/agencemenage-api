from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from agents.models import Agent
from clients.models import Client
from demandes.models import Demande, ProfilShare


User = get_user_model()


class AgentDesactiveStatusTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            email='admin-agent-test@example.com',
            username='admin_agent_test',
            password='Password123!',
            first_name='Admin',
            last_name='Test',
            role='admin',
        )
        self.client.force_authenticate(user=self.admin)

        self.active_agent = Agent.objects.create(
            first_name='Lou',
            last_name='TRA',
            phone='0600000001',
            statut='active',
        )
        self.other_agent = Agent.objects.create(
            first_name='Sanaa',
            last_name='Bennani',
            phone='0600000002',
            statut='nouveau',
        )

    def test_deactivating_profile_updates_availability_and_moves_to_deactivated_list(self):
        self.assertEqual(self.active_agent.disponibilite_intervention, 'disponible')

        resp = self.client.patch(
            f'/api/agents/{self.active_agent.id}/',
            {'statut': 'desactive'},
            format='json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['statut'], 'desactive')
        self.assertEqual(resp.data['disponibilite_intervention'], 'non_disponible')

        self.active_agent.refresh_from_db()
        self.assertEqual(self.active_agent.statut, 'desactive')
        self.assertEqual(self.active_agent.disponibilite_intervention, 'non_disponible')

        # Excluded from default active list
        list_resp = self.client.get('/api/agents/?no_page=true')
        self.assertEqual(list_resp.status_code, 200)
        ids = [a['id'] for a in list_resp.data]
        self.assertNotIn(self.active_agent.id, ids)
        self.assertIn(self.other_agent.id, ids)

        # Present in deactivated accounts list
        deactivated_resp = self.client.get('/api/agents/?no_page=true&statut=desactive')
        self.assertEqual(deactivated_resp.status_code, 200)
        deactivated_ids = [a['id'] for a in deactivated_resp.data]
        self.assertEqual(deactivated_ids, [self.active_agent.id])

        # Still accessible by detail endpoint and include_desactive=true
        detail_resp = self.client.get(f'/api/agents/{self.active_agent.id}/')
        self.assertEqual(detail_resp.status_code, 200)
        self.assertEqual(detail_resp.data['statut'], 'desactive')

        all_resp = self.client.get('/api/agents/?no_page=true&include_desactive=true')
        self.assertEqual(all_resp.status_code, 200)
        all_ids = [a['id'] for a in all_resp.data]
        self.assertIn(self.active_agent.id, all_ids)
        self.assertIn(self.other_agent.id, all_ids)

    def test_deactivating_blacklisted_profile_clears_blacklist_flag(self):
        self.active_agent.statut = 'blacklist'
        self.active_agent.save()
        self.assertTrue(self.active_agent.is_blacklisted)

        resp = self.client.patch(
            f'/api/agents/{self.active_agent.id}/',
            {'statut': 'desactive'},
            format='json',
        )
        self.assertEqual(resp.status_code, 200)
        self.active_agent.refresh_from_db()
        self.assertEqual(self.active_agent.statut, 'desactive')
        self.assertFalse(self.active_agent.is_blacklisted)
        self.assertEqual(self.active_agent.disponibilite_intervention, 'non_disponible')

    def test_reactivating_profile_restores_availability_and_main_list(self):
        self.active_agent.statut = 'desactive'
        self.active_agent.save()

        resp = self.client.patch(
            f'/api/agents/{self.active_agent.id}/',
            {'statut': 'active'},
            format='json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['statut'], 'active')
        self.assertEqual(resp.data['disponibilite_intervention'], 'disponible')

        list_resp = self.client.get('/api/agents/?no_page=true')
        ids = [a['id'] for a in list_resp.data]
        self.assertIn(self.active_agent.id, ids)

        deactivated_resp = self.client.get('/api/agents/?no_page=true&statut=desactive')
        self.assertEqual(deactivated_resp.data, [])

    def test_deactivated_profile_is_blocked_from_public_share_and_demande_assignment(self):
        client_obj = Client.objects.create(
            first_name='Test',
            last_name='Client',
            phone='0611111111',
        )
        demande = Demande.objects.create(
            client=client_obj,
            service='Ménage standard',
        )
        share = ProfilShare.objects.create(agent=self.active_agent, demande=demande)

        # Public share works while active
        self.client.force_authenticate(user=None)
        share_ok = self.client.get(f'/api/agents/by-share/{share.uuid}/')
        self.assertEqual(share_ok.status_code, 200)

        # Deactivate agent
        self.active_agent.statut = 'desactive'
        self.active_agent.save()

        # Public share now returns 404
        share_blocked = self.client.get(f'/api/agents/by-share/{share.uuid}/')
        self.assertEqual(share_blocked.status_code, 404)

        # Assigning deactivated agent to a demande is rejected
        self.client.force_authenticate(user=self.admin)
        assign_resp = self.client.post(
            f'/api/demandes/{demande.id}/envoyer_profil/',
            {'agent_id': self.active_agent.id},
            format='json',
        )
        self.assertEqual(assign_resp.status_code, 400)
