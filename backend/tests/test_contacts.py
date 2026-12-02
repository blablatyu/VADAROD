from django.test import TestCase

from banking import services
from banking.models import Client, Counterparty
from banking.seed import load_seed
from common.http import ApiError
from payments import services as payments
from payments.models import Payment

CLIENT_20 = 20
CLIENT_21 = 21
ALFA_ACCOUNT = "BY02BPSB30121962750139330010"
PRIVATE_IBAN = "BY00TEST00000000000000000999"


class ContactDeletionTests(TestCase):
    def setUp(self):
        load_seed()

    def _private_contact(self, client_id=CLIENT_20, name="ООО Пример", iban=PRIVATE_IBAN):
        return services.create_demo_contact(client_id, name, "900000999", iban)

    def test_shared_directory_contact_is_only_unlinked_from_profile(self):
        result = services.delete_demo_contact(CLIENT_20, "CP-001")
        self.assertTrue(result["removed"])
        self.assertFalse(result["deleted"])
        self.assertEqual(result["scope"], "directory")
        self.assertTrue(Counterparty.objects.filter(pk="CP-001").exists())
        linked = services.search_counterparties(CLIENT_20, "", linked_only=True)
        self.assertNotIn("CP-001", {contact["id"] for contact in linked})
        self.assertNotIn(Client.objects.get(pk=CLIENT_20), Counterparty.objects.get(pk="CP-001").clients.all())

    def test_private_contact_is_archived_and_payment_history_survives(self):
        contact = self._private_contact()
        draft = payments.prepare_payment(CLIENT_20, ALFA_ACCOUNT, contact.pk, "100", "BYN", purpose="услуги")
        payments.cancel_payment(draft["id"], CLIENT_20)

        result = services.delete_demo_contact(CLIENT_20, contact.pk)

        self.assertTrue(result["deleted"])
        self.assertEqual(result["scope"], "private")
        stored = Counterparty.objects.get(pk=contact.pk)
        self.assertIsNotNone(stored.archived_at)
        self.assertTrue(Payment.objects.filter(pk=draft["id"], counterparty_id=contact.pk).exists())
        self.assertNotIn(contact.pk, {c["id"] for c in services.search_counterparties(CLIENT_20)})

    def test_deleted_private_contact_is_restored_when_same_iban_is_added_again(self):
        contact = self._private_contact()
        services.delete_demo_contact(CLIENT_20, contact.pk)

        restored = services.create_demo_contact(CLIENT_20, "ООО Пример снова", "900000999", PRIVATE_IBAN)

        self.assertEqual(restored.pk, contact.pk)
        self.assertIsNone(Counterparty.objects.get(pk=contact.pk).archived_at)
        self.assertTrue(Client.objects.get(pk=CLIENT_20).counterparties.filter(pk=contact.pk).exists())

    def test_contact_with_active_draft_cannot_be_deleted(self):
        contact = self._private_contact()
        draft = payments.prepare_payment(CLIENT_20, ALFA_ACCOUNT, contact.pk, "100", "BYN", purpose="услуги")

        with self.assertRaises(ApiError) as ctx:
            services.delete_demo_contact(CLIENT_20, contact.pk)

        self.assertEqual(ctx.exception.code, "CONTACT_HAS_ACTIVE_PAYMENT")
        self.assertEqual(ctx.exception.status, 409)
        self.assertIsNone(Counterparty.objects.get(pk=contact.pk).archived_at)
        self.assertTrue(Client.objects.get(pk=CLIENT_20).counterparties.filter(pk=contact.pk).exists())
        self.assertEqual(payments.get_payment(draft["id"], CLIENT_20)["status"], "AWAITING_CONFIRMATION")

    def test_other_profiles_private_contact_is_not_visible_or_deleted(self):
        contact = self._private_contact(client_id=CLIENT_21)

        with self.assertRaises(ApiError) as ctx:
            services.delete_demo_contact(CLIENT_20, contact.pk)

        self.assertEqual(ctx.exception.code, "CONTACT_NOT_FOUND")
        self.assertIsNone(Counterparty.objects.get(pk=contact.pk).archived_at)
        self.assertTrue(Client.objects.get(pk=CLIENT_21).counterparties.filter(pk=contact.pk).exists())

    def test_delete_api_unlinks_shared_contact(self):
        response = self.client.delete("/api/v1/counterparties/CP-001?client_id=20")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["deleted"])
        self.assertEqual(response.json()["scope"], "directory")
        self.assertNotIn("CP-001", {
            contact["id"] for contact in services.search_counterparties(CLIENT_20, "", linked_only=True)
        })

    def test_delete_api_returns_conflict_for_active_draft(self):
        contact = self._private_contact()
        payments.prepare_payment(CLIENT_20, ALFA_ACCOUNT, contact.pk, "100", "BYN", purpose="услуги")

        response = self.client.delete(f"/api/v1/counterparties/{contact.pk}?client_id=20")

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "CONTACT_HAS_ACTIVE_PAYMENT")
