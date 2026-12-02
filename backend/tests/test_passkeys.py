import hashlib
import json
import struct

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth.hashers import make_password
from django.core.cache import cache
from django.test import TestCase, override_settings
from webauthn.helpers import bytes_to_base64url

from banking.seed import load_seed
from payments.models import AuditEvent, Payment, PaymentPasskey, PaymentStatus
from payments.services import prepare_payment

ORIGIN = "http://localhost:5173"
PASSWORD = "test-payment-password"
IBAN = "BY02BPSB30121962750139330010"


@override_settings(PAYMENT_PASSKEY_ORIGINS=(ORIGIN,))
class PaymentPasskeyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        load_seed()

    def setUp(self):
        self.addCleanup(cache.clear)
        override = override_settings(PAYMENT_PASSWORD_HASH=make_password(PASSWORD))
        override.enable()
        self.addCleanup(override.disable)
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = b"test-authenticator-credential"
        self.payment = prepare_payment(20, IBAN, "CP-001", "10", "BYN", purpose="канцтовары")
        self.base = f"/api/v1/payments/{self.payment['id']}"

    def post(self, url, data, **headers):
        return self.client.post(url, data, content_type="application/json", headers={"Origin": ORIGIN, **headers})

    def enroll(self):
        response = self.post("/api/v1/payment-passkey/options", {"payment_password": PASSWORD})
        self.assertEqual(response.status_code, 200)
        options = response.json()
        numbers = self.private_key.public_key().public_numbers()
        public_key = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32), -3: numbers.y.to_bytes(32)})
        auth_data = (
            hashlib.sha256(b"localhost").digest() + struct.pack(">BI", 0x45, 0) + bytes(16)
            + struct.pack(">H", len(self.credential_id)) + self.credential_id + public_key
        )
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        identifier = bytes_to_base64url(self.credential_id)
        client_data = json.dumps({
            "type": "webauthn.create", "challenge": options["options"]["challenge"], "origin": ORIGIN,
        }).encode()
        credential = {"id": identifier, "rawId": identifier, "type": "public-key", "response": {
            "clientDataJSON": bytes_to_base64url(client_data), "attestationObject": bytes_to_base64url(attestation),
        }}
        payload = {"token": options["token"], "credential": credential}
        registered = self.post("/api/v1/payment-passkey/register", payload)
        self.assertEqual(registered.status_code, 201)
        self.assertEqual(bytes(PaymentPasskey.objects.get().credential_id), self.credential_id)
        self.assertEqual(self.post("/api/v1/payment-passkey/register", payload).status_code, 409)

    def options(self):
        response = self.post(self.base + "/signature-options", {
            "client_id": 20, "confirmation_key": "test-key", "updated_at": self.payment["updated_at"],
        })
        self.assertEqual(response.status_code, 200)
        return response.json()

    def confirm(self, **fields):
        return self.post(self.base + "/confirm", {
            "client_id": 20, "confirmed": True, "payment_password": PASSWORD, **fields,
        }, **{"Idempotency-Key": "test-key"})

    def proof(self, options, user_verified=True):
        challenge = options["options"]["challenge"]
        client_data = json.dumps({"type": "webauthn.get", "challenge": challenge, "origin": ORIGIN}).encode()
        flags = 0x05 if user_verified else 0x01
        authenticator_data = hashlib.sha256(b"localhost").digest() + struct.pack(">BI", flags, 1)
        signature = self.private_key.sign(authenticator_data + hashlib.sha256(client_data).digest(), ec.ECDSA(hashes.SHA256()))
        credential_id = bytes_to_base64url(self.credential_id)
        return {"token": options["token"], "credential": {
            "id": credential_id, "rawId": credential_id, "type": "public-key", "response": {
                "clientDataJSON": bytes_to_base64url(client_data),
                "authenticatorData": bytes_to_base64url(authenticator_data),
                "signature": bytes_to_base64url(signature),
            },
        }}

    def test_password_alone_cannot_execute_and_signature_is_logged_once(self):
        self.enroll()
        self.assertEqual(self.confirm().json()["error"]["code"], "PASSKEY_REQUIRED")
        options = self.options()
        self.assertEqual(self.confirm(passkey_proof=self.proof(options, user_verified=False)).status_code, 403)
        self.assertEqual(Payment.objects.get(pk=self.payment["id"]).status, PaymentStatus.AWAITING_CONFIRMATION)
        response = self.confirm(passkey_proof=self.proof(options))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], PaymentStatus.SUCCEEDED)
        self.assertTrue(self.confirm().json()["replayed"])
        signed = AuditEvent.objects.get(event="PAYMENT_SIGNED_WEBAUTHN")
        self.assertEqual(signed.detail["document"]["amount"], "10.00")
        self.assertEqual(signed.detail["document"]["id"], self.payment["id"])

    def test_edit_invalidates_previously_issued_signature(self):
        self.enroll()
        options = self.options()
        Payment.objects.filter(pk=self.payment["id"]).update(purpose="другое назначение")
        self.assertEqual(self.confirm(passkey_proof=self.proof(options)).json()["error"]["code"], "PASSKEY_EXPIRED")
        self.assertEqual(Payment.objects.get(pk=self.payment["id"]).status, PaymentStatus.AWAITING_CONFIRMATION)

    def test_registration_requires_password_and_allowed_origin(self):
        url = "/api/v1/payment-passkey/options"
        self.assertEqual(self.post(url, {}).status_code, 400)
        response = self.client.post(url, {"payment_password": PASSWORD}, content_type="application/json",
                                    headers={"Origin": "http://example.invalid"})
        self.assertEqual(response.status_code, 403)
        response = self.post(url, {"payment_password": PASSWORD})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["options"]["authenticatorSelection"]["userVerification"], "required")
