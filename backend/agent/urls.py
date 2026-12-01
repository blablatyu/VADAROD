from django.urls import path

from . import views

urlpatterns = [
    path("v1/chat", views.chat, name="agent-chat"),
    path("v1/sessions/<str:session_id>", views.session_detail, name="agent-session"),
]
