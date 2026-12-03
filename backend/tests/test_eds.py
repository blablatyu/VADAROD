import base64
import json

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from django.test import TestCase

from banking.models import Account, BankTransaction
from banking.seed import load_seed
from common.http import ApiError
from payments import eds, services
from payments.models import AuditEvent, Payment, PaymentEdsKey, PaymentStatus

ALFA_ACCOUNT = "BY02BPSB30121962750139330010"
CLIENT_20 = 20


def _b64(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def new_keypair():
    private = ec.generate_private_key(ec.SECP256R1())
    numbers = private.public_key().public_numbers()
    jwk = {
        "kty": "EC",
        "crv": "P-256",
        "x": _b64(numbers.x.to_bytes(32, "big")),
        "y": _b64(numbers.y.to_bytes(32, "big")),
    }
    return private, jwk


def sign(private, document):
    der = private.sign(document.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    return _b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


class EdsFlowTests(TestCase):
    def setUp(self):
        load_seed()
        self.base_tx = BankTransaction.objects.count()
        self.private, self.jwk = new_keypair()

    def _register(self):
        return eds.register_key(CLIENT_20, self.jwk)

    def _prepare(self, amount="450"):
        return services.prepare_payment(
            CLIENT_20, ALFA_ACCOUNT, "CP-001", amount, "BYN", purpose="канцтовары",
        )

    def _options(self, draft, key="eds-confirm", key_id=None):
        body = {
            "client_id": CLIENT_20,
            "confirmation_key": key,
            "updated_at": draft["updated_at"],
        }
        if key_id:
            body["key_id"] = key_id
        response = self.client.post(
            f"/api/v1/payments/{draft['id']}/eds-options",
            body,
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def _confirm(self, draft, proof=None, key="eds-confirm"):
        return self.client.post(
            f"/api/v1/payments/{draft['id']}/confirm",
            {"client_id": CLIENT_20, "confirmed": True, "eds_proof": proof},
            content_type="application/json",
            headers={"Idempotency-Key": key},
        )

    def _balance(self):
        return Account.objects.get(client_id=CLIENT_20, iban=ALFA_ACCOUNT).balance

    def test_registration_stores_only_public_key_and_audits(self):
        key = self._register()
        self.assertEqual(key["algorithm"], "ECDSA_P256_SHA256")
        self.assertEqual(len(key["fingerprint"]), 64)
        self.assertTrue(key["active"])
        stored = PaymentEdsKey.objects.get(pk=key["id"])
        self.assertEqual(stored.client_id, CLIENT_20)
        self.assertEqual(set(stored.public_jwk), {"kty", "crv", "x", "y"})
        self.assertNotIn("d", stored.public_jwk)
        self.assertTrue(AuditEvent.objects.filter(event="EDS_KEY_REGISTERED", detail__key_id=key["id"]).exists())

    def test_private_jwk_is_rejected(self):
        with self.assertRaises(ApiError) as ctx:
            eds.register_key(CLIENT_20, {**self.jwk, "d": "private"})
        self.assertEqual(ctx.exception.code, "EDS_KEY_INVALID")
        self.assertFalse(PaymentEdsKey.objects.exists())

    def test_wrong_curve_and_broken_point_are_rejected(self):
        with self.assertRaises(ApiError):
            eds.register_key(CLIENT_20, {**self.jwk, "crv": "P-384"})
        with self.assertRaises(ApiError):
            eds.register_key(CLIENT_20, {**self.jwk, "y": _b64(b"\x01" * 32)})
        self.assertFalse(PaymentEdsKey.objects.exists())

    def test_options_without_issued_key_are_not_required(self):
        draft = self._prepare()
        options = self._options(draft)
        self.assertEqual(options, {"required": False})

    def test_options_return_server_document_bound_to_payment(self):
        self._register()
        draft = self._prepare()
        options = self._options(draft)
        self.assertTrue(options["required"])
        document = json.loads(options["document"])
        self.assertEqual(document["id"], draft["id"])
        self.assertEqual(document["amount"], "450.00")
        self.assertEqual(document["confirmation_key"], "eds-confirm")
        self.assertEqual(document["updated_at"], draft["updated_at"])
        self.assertEqual(options["key_id"], PaymentEdsKey.objects.get().id)
        self.assertEqual(len(options["digest_sha256"]), 64)

    def test_valid_signature_executes_once_and_is_audited(self):
        key = self._register()
        draft = self._prepare()
        before = self._balance()
        options = self._options(draft)
        proof = {"key_id": options["key_id"], "signature": sign(self.private, options["document"])}

        response = self._confirm(draft, proof)

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["status"], PaymentStatus.SUCCEEDED)
        self.assertFalse(body["replayed"])
        self.assertEqual(self._balance(), before - 450)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx + 1)
        event = AuditEvent.objects.get(payment_id=draft["id"], event="PAYMENT_SIGNED_EDS")
        self.assertEqual(event.detail["key_id"], key["id"])
        self.assertEqual(event.detail["fingerprint"], key["fingerprint"])
        self.assertEqual(event.detail["algorithm"], "ECDSA_P256_SHA256")

    def test_missing_signature_is_rejected_before_debit(self):
        self._register()
        draft = self._prepare()
        before = self._balance()

        response = self._confirm(draft)

        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json()["error"]["code"], "EDS_REQUIRED")
        self.assertEqual(Payment.objects.get(pk=draft["id"]).status, PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(self._balance(), before)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx)

    def test_invalid_signature_is_rejected_before_debit(self):
        self._register()
        draft = self._prepare()
        before = self._balance()
        options = self._options(draft)
        proof = {"key_id": options["key_id"], "signature": sign(self.private, "not the payment")}

        response = self._confirm(draft, proof)

        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json()["error"]["code"], "EDS_SIGNATURE_INVALID")
        self.assertEqual(Payment.objects.get(pk=draft["id"]).status, PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(self._balance(), before)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx)

    def test_signature_is_bound_to_idempotency_key(self):
        self._register()
        draft = self._prepare()
        options = self._options(draft, key="signed-key")
        proof = {"key_id": options["key_id"], "signature": sign(self.private, options["document"])}

        response = self._confirm(draft, proof, key="other-key")

        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json()["error"]["code"], "EDS_SIGNATURE_INVALID")
        self.assertEqual(BankTransaction.objects.count(), self.base_tx)

    def test_signature_is_bound_to_current_draft(self):
        self._register()
        draft = self._prepare()
        options = self._options(draft)
        proof = {"key_id": options["key_id"], "signature": sign(self.private, options["document"])}
        changed = self.client.patch(
            f"/api/v1/payments/{draft['id']}",
            {"client_id": CLIENT_20, "amount": "100.00"},
            content_type="application/json",
        )
        self.assertEqual(changed.status_code, 200, changed.content)

        response = self._confirm(draft, proof)

        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json()["error"]["code"], "EDS_SIGNATURE_INVALID")
        self.assertEqual(BankTransaction.objects.count(), self.base_tx)

    def test_signature_from_another_private_key_is_rejected(self):
        self._register()
        other_private, _ = new_keypair()
        draft = self._prepare()
        options = self._options(draft)
        proof = {"key_id": options["key_id"], "signature": sign(other_private, options["document"])}

        response = self._confirm(draft, proof)

        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json()["error"]["code"], "EDS_SIGNATURE_INVALID")

    def test_revoked_key_blocks_confirmation_instead_of_falling_back(self):
        key = self._register()
        draft = self._prepare()
        response = self.client.delete(f"/api/v1/eds/keys/{key['id']}?client_id={CLIENT_20}")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.json()["key"]["active"])

        options = self.client.post(
            f"/api/v1/payments/{draft['id']}/eds-options",
            {"client_id": CLIENT_20, "confirmation_key": "eds-confirm", "updated_at": draft["updated_at"]},
            content_type="application/json",
        )
        self.assertEqual(options.status_code, 409, options.content)
        self.assertEqual(options.json()["error"]["code"], "EDS_KEY_REVOKED")

        confirm = self._confirm(draft)
        self.assertEqual(confirm.status_code, 409, confirm.content)
        self.assertEqual(confirm.json()["error"]["code"], "EDS_KEY_REVOKED")
        self.assertEqual(Payment.objects.get(pk=draft["id"]).status, PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx)

    def test_new_key_revokes_previous_and_old_key_cannot_sign(self):
        first = self._register()
        second_private, second_jwk = new_keypair()
        second = eds.register_key(CLIENT_20, second_jwk)
        self.assertFalse(PaymentEdsKey.objects.get(pk=first["id"]).revoked_at is None)
        self.assertTrue(PaymentEdsKey.objects.get(pk=second["id"]).revoked_at is None)

        draft = self._prepare()
        options = self._options(draft, key_id=second["id"])
        proof = {"key_id": first["id"], "signature": sign(second_private, options["document"])}
        response = self._confirm(draft, proof)
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.json()["error"]["code"], "EDS_KEY_REVOKED")

    def test_replay_with_same_key_does_not_require_a_second_signature(self):
        self._register()
        draft = self._prepare()
        before = self._balance()
        options = self._options(draft)
        proof = {"key_id": options["key_id"], "signature": sign(self.private, options["document"])}
        first = self._confirm(draft, proof)
        self.assertEqual(first.status_code, 200, first.content)

        replay = self._confirm(draft)

        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertTrue(replay.json()["replayed"])
        self.assertEqual(self._balance(), before - 450)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx + 1)

    def test_stale_updated_at_cannot_be_signed(self):
        self._register()
        draft = self._prepare()
        response = self.client.post(
            f"/api/v1/payments/{draft['id']}/eds-options",
            {"client_id": CLIENT_20, "confirmation_key": "eds-confirm", "updated_at": "2000-01-01T00:00:00+00:00"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.json()["error"]["code"], "PAYMENT_CHANGED")

    def test_options_reject_broken_signature_format(self):
        self._register()
        draft = self._prepare()
        options = self._options(draft)
        proof = {"key_id": options["key_id"], "signature": "AAAA"}
        response = self._confirm(draft, proof)
        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json()["error"]["code"], "EDS_SIGNATURE_INVALID")

    def test_no_payment_can_execute_before_explicit_confirmation_even_with_signature(self):
        self._register()
        draft = self._prepare()
        options = self._options(draft)
        proof = {"key_id": options["key_id"], "signature": sign(self.private, options["document"])}
        response = self.client.post(
            f"/api/v1/payments/{draft['id']}/confirm",
            {"client_id": CLIENT_20, "confirmed": False, "eds_proof": proof},
            content_type="application/json",
            headers={"Idempotency-Key": "eds-confirm"},
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()["error"]["code"], "CONFIRMATION_REQUIRED")
        self.assertEqual(Payment.objects.get(pk=draft["id"]).status, PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx)
