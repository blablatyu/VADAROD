from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.core.cache import cache

from common.http import ApiError


def verify_payment_password(password):
    encoded = settings.PAYMENT_PASSWORD_HASH
    if not encoded:
        raise ApiError("PAYMENT_PASSWORD_NOT_CONFIGURED", "Пароль платежей ещё не настроен на сервере.", 503)
    if not isinstance(password, str) or not password or len(password) > 128:
        raise ApiError("PAYMENT_PASSWORD_REQUIRED", "Введите пароль для подтверждения платежа.")

    # Один лимит для стенда: переключение демо-профиля не обнуляет попытки.
    key = "payment-password-failures"
    if not cache.add(key, 1, timeout=300):
        try:
            attempts = cache.incr(key)
        except ValueError:
            raise ApiError("PAYMENT_PASSWORD_LOCKED", "Повторите попытку через несколько секунд.", 429)
        if attempts > 5:
            cache.decr(key)
            raise ApiError("PAYMENT_PASSWORD_LOCKED", "Слишком много попыток. Попробуйте через 5 минут.", 429)
    if not check_password(password, encoded):
        raise ApiError("PAYMENT_PASSWORD_INVALID", "Неверный пароль платежей.", 403)
    try:
        cache.decr(key)
    except ValueError:
        pass
