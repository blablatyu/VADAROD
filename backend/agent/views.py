from common.http import ApiError, api, json_body, ok, query_int, require_int, require_str
from banking.services import get_client

from django.http import HttpResponse

from . import orchestrator, receipts, speech
from .models import ChatSession


def _session_payload(session):
    return {
        "session_id": session.id,
        "client_id": session.client_id,
        "last_counterparty_id": session.last_counterparty_id,
        "last_payment_id": session.last_payment_id,
        "last_error_code": session.last_error_code,
        "last_error_message": session.last_error_message,
    }


def _get_session(session_id, client_id):
    try:
        return ChatSession.objects.get(id=session_id, client_id=client_id)
    except ChatSession.DoesNotExist:
        raise ApiError("SESSION_NOT_FOUND", "Сессия не найдена.", 404)


@api(["POST"])
def chat(request):
    data = json_body(request)
    client_id = require_int(data, "client_id")
    message = require_str(data, "message", max_length=1000)
    get_client(client_id)
    session_id = data.get("session_id")
    if session_id:
        session = _get_session(str(session_id), client_id)
    else:
        session = ChatSession.objects.create(client_id=client_id)
    if "permissions" in data:
        orchestrator.save_permissions(session, data["permissions"])
    reply = orchestrator.process_message(session, message)
    return ok({"session": _session_payload(session), "reply": reply})


@api(["POST"])
def chat_contact(request):
    data = json_body(request)
    client_id = require_int(data, "client_id")
    session_id = require_str(data, "session_id", max_length=40)
    session = _get_session(session_id, client_id)
    if "permissions" in data:
        orchestrator.save_permissions(session, data["permissions"])
    fields = {
        "name": require_str(data, "name", max_length=120),
        "unp": require_str(data, "unp", max_length=9),
        "iban": require_str(data, "iban", max_length=28).upper(),
    }
    reply = orchestrator.save_contact(session, fields)
    return ok({"session": _session_payload(session), "reply": reply})


@api(["POST"])
def chat_contact_delete(request):
    data = json_body(request)
    client_id = require_int(data, "client_id")
    session = _get_session(require_str(data, "session_id", max_length=40), client_id)
    if "permissions" in data:
        orchestrator.save_permissions(session, data["permissions"])
    if not orchestrator.permissions(session)["contacts_delete"]:
        raise ApiError(
            "CAPABILITY_DISABLED",
            "Удаление контактов отключено в настройках ИИ.",
            403,
        )
    if data.get("confirmed") is not True:
        raise ApiError(
            "CONFIRMATION_REQUIRED",
            "Удаление контакта требует отдельного подтверждения в интерфейсе.",
            400,
        )
    reply = orchestrator.delete_contact(
        session,
        require_str(data, "contact_id", max_length=40),
        confirmed=True,
    )
    return ok({"session": _session_payload(session), "reply": reply})


@api(["GET"])
def chat_status(request):
    client_id = query_int(request, "client_id")
    get_client(client_id)
    session_id = request.GET.get("session_id")
    session = _get_session(session_id, client_id) if session_id else None
    return ok(orchestrator.assistant_status(session))


@api(["POST"])
def receipt(request):
    client_id = query_int(request, "client_id")
    get_client(client_id)
    fields = receipts.extract(request.FILES.get("receipt"))
    session_id = request.POST.get("session_id")
    session = _get_session(session_id, client_id) if session_id else ChatSession.objects.create(client_id=client_id)
    return ok({"session": _session_payload(session), "reply": orchestrator.process_receipt(session, fields)})


@api(["GET", "DELETE"])
def session_detail(request, session_id):
    client_id = query_int(request, "client_id")
    if request.method == "DELETE":
        ChatSession.objects.filter(id=session_id, client_id=client_id).delete()
        return ok({"cleared": True})
    return ok(_session_payload(_get_session(session_id, client_id)))


@api(["GET"])
def session_trace(request, session_id):
    session = _get_session(session_id, query_int(request, "client_id"))
    events = session.tool_events.order_by("-id").values(
        "created_at", "request_id", "tool", "http_status", "error_code", "payment_id", "outcome",
    )[:100]
    return ok({"events": list(reversed(events)), "simulated": True})


@api(["GET"])
def speech_status(request):
    return ok(speech.status())


@api(["POST"])
def speak(request):
    data = json_body(request)
    text = require_str(data, "text", max_length=4000)
    speaker = data.get("speaker")
    if speaker is not None and not isinstance(speaker, str):
        raise ApiError("VOICE_SPEAKER_UNKNOWN", "Такой голос недоступен.", 400)
    response = HttpResponse(speech.synthesize(text, speaker=speaker), content_type="audio/wav")
    response["Cache-Control"] = "no-store"
    return response
