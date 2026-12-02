import calendar
import json
import re
import uuid
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import Reminder, ReminderSms

THREE_DAYS = 4320
UNITS = r"недел\w*|день|дня|дней|час\w*|минут\w*"
OFFSETS = re.compile(rf"(?:(\d{{1,4}})\s*)?({UNITS})\b")
PERIOD = re.compile(r"каждые\s+(\d{1,3})\s+(месяц\w*|недел\w*|день|дня|дней)")
DATE = re.compile(r"\b(\d{1,2}\.\d{1,2}\.\d{4}|\d{4}-\d{2}-\d{2})\b")
DAY = re.compile(r"\b(\d{1,2})(?:-го)?\s+числа\b")
TIME = re.compile(r"\bв\s+(\d{1,2}):(\d{2})\b")
REQUEST = re.compile(r"\b(?:напомни(?:те|ть)?|напоминай(?:те)?|(?:создай|добавь) напоминание)\b")
RELATIVE_DATE = re.compile(r"\b(?:послезавтра|завтра|сегодня|через\s+(?:(\d{1,3})\s+)?(день|дня|дней|недел\w*))\b")


class MissingDate(ValueError):
    pass


def _month_after(moment, months, anchor):
    month_index = moment.year * 12 + moment.month - 1 + months
    year, month = divmod(month_index, 12)
    month += 1
    return moment.replace(year=year, month=month, day=min(anchor, calendar.monthrange(year, month)[1]))


def _duration(count, unit):
    if unit.startswith("недел"):
        return count * 10080
    if unit.startswith("час"):
        return count * 60
    if unit.startswith("минут"):
        return count
    return count * 1440


def _parse(text, now):
    quoted = re.search(r'[«„"]([^»“”"]+)[»“”"]', text)
    schedule = text[:quoted.start()] + " " * len(quoted[0]) + text[quoted.end():] if quoted else text
    normalized = schedule.lower().replace("ё", "е")
    date_match, day_match = DATE.search(normalized), DAY.search(normalized)
    relative = RELATIVE_DATE.search(normalized)
    if not (date_match or day_match or relative):
        raise MissingDate
    time_match = TIME.search(normalized)
    hour, minute = map(int, time_match.groups()) if time_match else (10, 0)
    interval_months = interval_days = 0
    period = PERIOD.search(normalized)
    if period:
        count, unit = int(period[1]), period[2]
        if not 1 <= count <= 60:
            raise ValueError("Укажите интервал повторения от 1 до 60.")
        if unit.startswith("месяц"):
            interval_months = count
        else:
            interval_days = _duration(count, unit) // 1440
    elif "ежемесячно" in normalized:
        interval_months = 1
    elif "еженедельно" in normalized:
        interval_days = 7
    elif "ежедневно" in normalized:
        interval_days = 1
    try:
        if date_match:
            value = date_match[1]
            due = datetime.fromisoformat(value) if "-" in value else datetime.strptime(value, "%d.%m.%Y")
            anchor = due.day
        elif relative:
            days = {"сегодня": 0, "завтра": 1, "послезавтра": 2}.get(relative[0])
            if days is None:
                days = int(relative[1] or 1) * (7 if relative[2].startswith("недел") else 1)
            due = now + timedelta(days=days)
            anchor = due.day
        else:
            anchor = int(day_match[1])
            if not 1 <= anchor <= 31:
                raise ValueError
            due = now.replace(day=min(anchor, calendar.monthrange(now.year, now.month)[1]))
        due = due.replace(hour=hour, minute=minute, second=0, microsecond=0, tzinfo=now.tzinfo)
        if not date_match and not relative and due <= now:
            due = _month_after(due, 1, anchor)
        if due <= now:
            raise ValueError
    except (ValueError, OverflowError) as exc:
        raise ValueError("Проверьте дату и время. Событие должно быть в будущем.") from exc
    offsets = {THREE_DAYS}
    for clause in re.split(r"\bза\s+", normalized)[1:]:
        for count, unit in OFFSETS.findall(re.split(r"[.;]", clause, maxsplit=1)[0]):
            minutes = _duration(int(count or 1), unit)
            if not 0 < minutes <= 10080:
                raise ValueError("Укажите срок уведомления от одной минуты до недели.")
            offsets.add(minutes)
    request = REQUEST.search(normalized)
    if quoted:
        title = quoted[1]
    elif request and request.start():
        title = text[:request.start()].strip(" .;,:")
    else:
        title = text[request.end():] if request else text
        title = re.split(r"[.;]\s+|\s+(?:с\s+)?(?:\d|сегодня\b|завтра\b|послезавтра\b|через\s|в\s+\d|каждые\b|ежемесячно\b|еженедельно\b|ежедневно\b|за\s)", title, maxsplit=1, flags=re.I)[0]
        title = re.sub(r"^\s*(?:мне\s+)?(?:о\s+|об\s+|про\s+)?", "", title, flags=re.I)
    title = title.strip(" .;,:")
    if not 2 <= len(title) <= 180:
        raise ValueError("Укажите название события длиной от 2 до 180 символов. Можно написать его в кавычках.")
    return {
        "title": title, "category": _category(title), "next_due": due.isoformat(), "anchor_day": anchor,
        "interval_months": interval_months, "interval_days": interval_days, "lead_minutes": sorted(offsets, reverse=True),
    }


def _category(title):
    if re.search(r"оплат|платеж|платёж|рассроч|кредит|перевод", title, re.I):
        return "payment"
    if re.search(r"\b(?:задач\w*|сделать|подготовить|купить|отправить|позвонить|закончить)\b", title, re.I):
        return "task"
    return "event"


def _event_json(fields, due):
    months, days = fields["interval_months"], fields["interval_days"]
    if months:
        recurrence = {"type": "monthly" if months == 1 else "custom_months", "interval": months,
                      "day_of_month": fields["anchor_day"]}
    elif days:
        recurrence = {"type": "weekly" if days % 7 == 0 else "daily", "interval": days // 7 if days % 7 == 0 else days}
    else:
        recurrence = {"type": "once"}
    return {
        "title": fields["title"], "category": fields["category"],
        "date": due.date().isoformat(), "time": due.strftime("%H:%M"),
        "recurrence": recurrence,
        "sms_notifications": [
            f"{minutes // 1440}d" if minutes % 1440 == 0 else f"{minutes // 60}h" if minutes % 60 == 0 else f"{minutes}m"
            for minutes in fields["lead_minutes"]
        ],
    }


def _format(moment):
    return timezone.localtime(moment).strftime("%d.%m.%Y в %H:%M")


def _lead_label(minutes):
    if minutes % 1440 == 0:
        return f"{minutes // 1440} дн."
    if minutes % 60 == 0:
        return f"{minutes // 60} ч."
    return f"{minutes} мин."


def chat(session, text):
    normalized = text.lower().strip(" .!?")
    active = Reminder.objects.filter(client_id=session.client_id, cancelled=False, next_due__isnull=False)
    if normalized in {"мои напоминания", "список напоминаний", "покажи напоминания"}:
        lines = [f"№{item.pk} · {item.title} · {_format(item.next_due)}" for item in active.order_by("next_due")[:20]]
        return ("Ближайшие напоминания (до 20)\n" + "\n".join(lines) if lines else "Активных напоминаний пока нет."), []
    if normalized == "журнал смс":
        rows = ReminderSms.objects.filter(reminder__client_id=session.client_id, delivered_at__isnull=False)
        lines = [
            f"{_format(row.delivered_at)} · {row.reminder.title} · за {_lead_label(int((row.due - row.scheduled_at).total_seconds() // 60))}"
            f" · {'имитация' if row.simulated else 'принято шлюзом'}"
            for row in rows.select_related("reminder").order_by("-delivered_at")[:10]
        ]
        return ("Последние СМС\n" + "\n".join(lines) if lines else "В журнале СМС пока нет записей."), []
    cancel = re.fullmatch(r"отмени(?:ть)? напоминание\s+№?\s*(\d{1,12})", normalized)
    if cancel:
        deleted = active.filter(pk=int(cancel[1])).update(cancelled=True)
        return ("Напоминание отменено." if deleted else "Активное напоминание с таким номером не найдено."), []
    if normalized == "отменить настройку напоминания":
        session.memory.pop("reminder_preview", None)
        session.memory.pop("reminder_missing_date", None)
        return "Настройка напоминания отменена.", []
    if normalized == "сохранить напоминание":
        fields = session.memory.pop("reminder_preview", None)
        if not fields:
            return "Сначала укажите событие и дату.", []
        due = datetime.fromisoformat(fields["next_due"])
        if due <= timezone.now():
            return "Дата уже прошла. Укажите новую дату напоминания.", []
        token = fields.pop("creation_token")
        fields.pop("event_json", None)
        reminder, _ = Reminder.objects.get_or_create(
            creation_token=token, defaults={**fields, "next_due": due, "client_id": session.client_id},
        )
        return f"Напоминание №{reminder.pk} сохранено.", ["Мои напоминания", "Журнал СМС"]
    missing = session.memory.get("reminder_missing_date")
    if REQUEST.search(normalized):
        session.memory.pop("reminder_missing_date", None)
    elif missing and (DATE.search(normalized) or DAY.search(normalized) or RELATIVE_DATE.search(normalized)):
        text = f"{missing}. {text}"
    else:
        return None
    session.memory.pop("reminder_preview", None)
    try:
        fields = _parse(text, timezone.localtime())
    except MissingDate:
        session.memory["reminder_missing_date"] = text[:1000]
        return "На какую дату назначить событие? Например, завтра, через неделю или 11 числа.", ["Отменить настройку напоминания"]
    except ValueError as exc:
        return f"{exc} Например: «Напомни „Оплатить рассрочку“ с 11.02.2027 в 12:00 каждые 4 месяца за неделю, день и 2 часа».", []
    session.memory.pop("reminder_missing_date", None)
    due = datetime.fromisoformat(fields["next_due"])
    session.memory["reminder_preview"] = {**fields, "creation_token": uuid.uuid4().hex, "event_json": _event_json(fields, due)}
    leads = ", ".join(_lead_label(value) for value in fields["lead_minutes"])
    recurrence = "однократно"
    if fields["interval_months"]:
        recurrence = f"каждые {fields['interval_months']} мес."
    elif fields["interval_days"]:
        recurrence = f"каждые {fields['interval_days']} дн."
    warning = "\nДля ближайшего события срок СМС за 3 дня уже прошёл. Если сохраните, оно будет поставлено в очередь сразу." if (
        due - timedelta(minutes=THREE_DAYS) < timezone.now()
    ) else ""
    mode = "СМС через шлюз" if settings.REMINDER_SMS_URL else "Демо-СМС в журнале"
    return (
        f"«{fields['title']}»\nПервая дата — {_format(due)}, {recurrence}.\n"
        f"{mode} за {leads} до события.{warning}",
        ["Сохранить напоминание", "Отменить настройку напоминания"],
    )


@transaction.atomic
def enqueue_sms(now):
    reminders = Reminder.objects.filter(cancelled=False, next_due__isnull=False, next_due__lte=now + timedelta(days=7))
    for reminder in reminders.select_for_update():
        due = timezone.localtime(reminder.next_due)
        while due and due <= now:
            due = _next_occurrence(reminder, due)
        if due != reminder.next_due:
            reminder.next_due = due
            reminder.save(update_fields=["next_due"])
        while due and due <= now + timedelta(days=7):
            for minutes in reminder.lead_minutes:
                scheduled = due - timedelta(minutes=minutes)
                if scheduled <= now:
                    ReminderSms.objects.get_or_create(
                        reminder=reminder, due=due, scheduled_at=scheduled, defaults={"retry_at": now},
                    )
            due = _next_occurrence(reminder, due)


def _next_occurrence(reminder, due):
    if reminder.interval_months:
        return _month_after(due, reminder.interval_months, reminder.anchor_day)
    if reminder.interval_days:
        return due + timedelta(days=reminder.interval_days)
    return None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _send(row):
    url = settings.REMINDER_SMS_URL
    if not url:
        return True
    recipients = dict(entry.split("=", 1) for entry in settings.REMINDER_SMS_RECIPIENTS.split(",") if "=" in entry)
    phone = recipients.get(str(row.reminder.client_id), "").strip()
    if urlsplit(url).scheme != "https" or not settings.REMINDER_SMS_TOKEN or not re.fullmatch(r"\+[1-9]\d{7,14}", phone):
        raise ValueError("SMS gateway configuration is incomplete")
    request = Request(url, method="POST", data=json.dumps({
        "to": phone,
        "text": f"Напоминание: {row.reminder.title}. Срок — {_format(row.due)}.",
    }).encode("utf-8"), headers={
        "Authorization": f"Bearer {settings.REMINDER_SMS_TOKEN}",
        "Content-Type": "application/json",
        "Idempotency-Key": f"reminder-sms-{row.reminder.creation_token}-{int(row.scheduled_at.timestamp())}-{int(row.due.timestamp())}",
    })
    with build_opener(_NoRedirect()).open(request, timeout=10) as response:
        if not 200 <= response.status < 300:
            raise OSError("SMS gateway rejected message")
    return False


def deliver_due_sms(now):
    enqueue_sms(now)
    rows = ReminderSms.objects.filter(
        delivered_at__isnull=True, due__gt=now, retry_at__lte=now, reminder__cancelled=False,
    )
    delivered = failed = 0
    for row in rows.select_related("reminder").order_by("retry_at")[:100]:
        claimed = rows.filter(pk=row.pk).update(retry_at=now + timedelta(minutes=2))
        if not claimed:
            continue
        try:
            simulated = _send(row)
        except (OSError, ValueError):
            failed += 1
            continue
        ReminderSms.objects.filter(pk=row.pk).update(delivered_at=now, simulated=simulated)
        delivered += 1
    return delivered, failed
