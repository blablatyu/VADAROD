from django.urls import path

from . import views

urlpatterns = [
    path("v1/payment-passkey", views.passkey_status, name="payment-passkey-status"),
    path("v1/payment-passkey/options", views.passkey_registration_options, name="payment-passkey-options"),
    path("v1/payment-passkey/register", views.passkey_register, name="payment-passkey-register"),
    path("v1/eds/keys", views.eds_keys, name="eds-keys"),
    path("v1/eds/keys/<str:key_id>", views.eds_key_detail, name="eds-key-detail"),
    path("v1/payments", views.payments, name="payments"),
    path("v1/transfers", views.transfers, name="transfers"),
    path("v1/payments/validate", views.validate, name="payments-validate"),
    path("v1/payments/<str:payment_id>", views.payment_detail, name="payment-detail"),
    path("v1/payments/<str:payment_id>/audit", views.payment_audit, name="payment-audit"),
    path("v1/payments/<str:payment_id>/confirm", views.confirm, name="payment-confirm"),
    path("v1/payments/<str:payment_id>/signature-options", views.payment_signature_options, name="payment-signature-options"),
    path("v1/payments/<str:payment_id>/eds-options", views.payment_eds_options, name="payment-eds-options"),
    path("v1/payments/<str:payment_id>/cancel", views.cancel, name="payment-cancel"),
]
