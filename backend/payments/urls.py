from django.urls import path

from . import views

urlpatterns = [
    path("v1/payments", views.payments, name="payments"),
    path("v1/transfers", views.transfers, name="transfers"),
    path("v1/payments/validate", views.validate, name="payments-validate"),
    path("v1/payments/<str:payment_id>", views.payment_detail, name="payment-detail"),
    path("v1/payments/<str:payment_id>/audit", views.payment_audit, name="payment-audit"),
    path("v1/payments/<str:payment_id>/confirm", views.confirm, name="payment-confirm"),
    path("v1/payments/<str:payment_id>/cancel", views.cancel, name="payment-cancel"),
]
