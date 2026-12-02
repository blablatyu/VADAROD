from django.urls import path

from . import views

urlpatterns = [
    path("v1/clients", views.clients, name="clients"),
    path("v1/accounts", views.accounts, name="accounts"),
    path("v1/accounts/<str:iban>", views.account_detail, name="account-detail"),
    path("v1/accounts/<str:iban>/balance", views.balance, name="balance"),
    path("v1/transactions", views.transactions, name="transactions"),
    path("v1/rates", views.currency_rates, name="currency-rates"),
    path("v1/counterparties", views.counterparties, name="counterparties"),
    path("v1/counterparties/<str:contact_id>", views.counterparty_detail, name="counterparty-detail"),
]
