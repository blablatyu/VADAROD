import uuid

from django.db import models

from banking.models import Client


def new_session_id():
    return f"ses_{uuid.uuid4().hex[:16]}"


class ChatSession(models.Model):
    """Контекст диалога: агент помнит последнего найденного получателя и последний платёж."""

    id = models.CharField(max_length=40, primary_key=True, default=new_session_id)
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="chat_sessions")
    last_counterparty_id = models.CharField(max_length=20, blank=True, default="")
    last_payment_id = models.CharField(max_length=40, blank=True, default="")
    last_error_code = models.CharField(max_length=60, blank=True, default="")
    last_error_message = models.CharField(max_length=300, blank=True, default="")
    pending = models.JSONField(default=dict, blank=True)
    last_explanation = models.TextField(blank=True, default="")
    memory = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class AgentToolEvent(models.Model):
    session = models.ForeignKey(ChatSession, null=True, on_delete=models.SET_NULL, related_name="tool_events")
    created_at = models.DateTimeField(auto_now_add=True)
    request_id = models.CharField(max_length=32, unique=True)
    tool = models.CharField(max_length=40)
    http_status = models.PositiveSmallIntegerField()
    error_code = models.CharField(max_length=60, blank=True)
    payment_id = models.CharField(max_length=40, blank=True)
    outcome = models.JSONField(default=dict)
