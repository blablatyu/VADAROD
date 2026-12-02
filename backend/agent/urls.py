from django.urls import path

from . import views

urlpatterns = [
    path("v1/chat", views.chat, name="agent-chat"),
    path("v1/chat/status", views.chat_status, name="agent-status"),
    path("v1/chat/contact", views.chat_contact, name="agent-contact"),
    path("v1/chat/contact/delete", views.chat_contact_delete, name="agent-contact-delete"),
    path("v1/chat/receipt", views.receipt, name="agent-receipt"),
    path("v1/chat/speech/status", views.speech_status, name="agent-speech-status"),
    path("v1/chat/speech", views.speak, name="agent-speech"),
    path("v1/sessions/<str:session_id>", views.session_detail, name="agent-session"),
    path("v1/sessions/<str:session_id>/trace", views.session_trace, name="agent-session-trace"),
]
