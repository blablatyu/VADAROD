import json
from decimal import Decimal
from functools import wraps

from django.http import JsonResponse


class ApiError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def json_body(request):
    try:
        data = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        raise ApiError("MALFORMED_JSON", "Тело запроса не является корректным JSON.")
    if not isinstance(data, dict):
        raise ApiError("MALFORMED_JSON", "Ожидается JSON-объект.")
    return data


def require_int(data, key):
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ApiError("INVALID_ARGUMENT", f"Поле «{key}» должно быть целым числом.")
    return value


def query_int(request, key):
    try:
        return int(request.GET.get(key))
    except (TypeError, ValueError):
        raise ApiError("INVALID_ARGUMENT", f"Поле «{key}» должно быть целым числом.")


def require_str(data, key, max_length=200):
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ApiError("INVALID_ARGUMENT", f"Поле «{key}» обязательно.")
    if len(value) > max_length:
        raise ApiError("INVALID_ARGUMENT", f"Поле «{key}» слишком длинное.")
    return value.strip()


def money(value):
    if value is None:
        return None
    return str(Decimal(value).quantize(Decimal("0.01")))


def api(methods):
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.method not in methods:
                return error_response("METHOD_NOT_ALLOWED", "Метод не поддерживается.", 405)
            try:
                return view(request, *args, **kwargs)
            except ApiError as exc:
                return error_response(exc.code, exc.message, exc.status)

        return wrapper

    return decorator


def error_response(code, message, status):
    return JsonResponse({"error": {"code": code, "message": message}}, status=status)


def ok(payload, status=200):
    return JsonResponse(payload, status=status, json_dumps_params={"ensure_ascii": False})
