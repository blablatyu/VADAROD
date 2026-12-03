"""Детерминированный разбор запроса (demo-режим без LLM). Возвращает типизированный intent.

Текст пользователя — недоверенные данные: результат разбора никогда не исполняется напрямую,
а проходит через реестр инструментов и серверную валидацию.
"""

import re
from decimal import Decimal, InvalidOperation
from difflib import get_close_matches

CP_ID_RE = re.compile(r"\b(?:CP-\d{3}|CT-[a-f0-9]{16})\b", re.IGNORECASE)
SCALED_AMOUNT_RE = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*(тысяч(?:а|и)?|тыс\.?|миллион(?:а|ов)?)(?!\w)", re.I)
PAY_ID_RE = re.compile(r"pay_[0-9a-f]{16}", re.IGNORECASE)
IBAN_RE = re.compile(r"\bBY\d{2}[A-Z0-9]{24}\b", re.IGNORECASE)
PHONE_RE = re.compile(r"(?<!\d)(?:\+375|375|8[ -]?0)[ ()-]*\d{2}[ ()-]*\d{3}[ -]*\d{2}[ -]*\d{2}(?!\d)")
# Прошедшее время — это вопрос об истории, а не команда «оплати». Различаем «заплатил» и «заплати».
PAST_ACTION_RE = re.compile(
    r"\b(?:заплатил(?:а|и|о)?|оплатил(?:а|и|о)?|платил(?:а|и|о)?|оплачивал(?:а|и|о)?|"
    r"перев[её]л(?:а|и|о)?|переводил(?:а|и|о)?|перечислил(?:а|и|о)?|отправлял(?:а|и|о)?|"
    r"отправил(?:а|и|о)?|потратил(?:а|и|о)?|истратил(?:а|и|о)?|израсходовал(?:а|и|о)?|"
    r"получил(?:а|и|о)?|пришл(?:о|и|а)?|поступил(?:а|и|о)?|ушл(?:о|и|а)?|прошл(?:о|и|а)?|"
    r"списал(?:а|и|о|ось|ись)?|зачислил(?:а|и|о|ись)?|покупал(?:а|и|о)?|тратил(?:а|и|о)?)\b",
    re.IGNORECASE,
)
LIMIT_RE = re.compile(
    r"\b(?:лимит\w*|ограничени\w*\s+(?:на|по|для)\s+(?:перевод|платеж|операци)|"
    r"максимальн\w*\s+(?:сумм|размер|перевод|платеж)|"
    r"какую\s+(?:максимальн\w*\s+)?сумму\s+можно|"
    r"сколько\s+можно\s+(?:перевести|отправить|заплатить|оплатить))",
    re.IGNORECASE,
)
FEE_RE = re.compile(
    r"\b(?:комисси\w*|тариф\w*|"
    r"сколько\s+стоит\s+(?:перевод|платеж|обслуживание|оплата)|"
    r"стоимость\s+(?:перевода|платежа|обслуживания)|"
    r"плата\s+за\s+(?:перевод|платеж|обслуживание))",
    re.IGNORECASE,
)

LEGAL_FORMS = r"ООО|ОАО|ЗАО|ПАО|РУП|УП|ОДО|ИП"
# «ООО Альфа», «ооо «Альфа»», «РУП Минскэнерго». Одно слово после организационной формы,
# потому что следующий токен часто предлог («ООО Альфа на 450»).
NAME_RE = re.compile(
    rf"\b(?:{LEGAL_FORMS})(?:\s+|(?=[«\"']))[«\"']?([A-Za-zА-Яа-яЁё0-9][A-Za-zА-Яа-яЁё0-9\-]*)",
    re.IGNORECASE,
)
QUOTED_RE = re.compile(r"[«\"']([A-Za-zА-Яа-яЁё0-9][^»\"']{1,40})[»\"']")
MONEY_SUFFIX = (
    r"BYN|RUB|USD|EUR|PLN|CNY|GBP|₽|€|\$|бел\.?\s*руб\w*|бун\w*|руб(?:л[а-я]*)?|"
    r"дол+ар\w*|бакс\w*|евро|юан\w*|фунт\w*|злот\w*|р[укс]?пи\w*|[рp]"
)
# Опечатки в названии валюты после суммы: «50 ркпиц» не должны попадать в имя контрагента.
CURRENCY_WORD_RE = re.compile(
    r"^(?:руб(?:л[а-я]*)?|бун[а-я]*|дол+ар[а-я]*|бакс[а-я]*|евро|юан[а-я]*|фунт[а-я]*|"
    r"злот[а-я]*|р[укс]?пи[а-я]*)$",
    re.IGNORECASE,
)
# Незнакомое название валюты между суммой и получателем: «10 мандаринов на альфу».
# Слово перед счётом считаем получателем: «10 альфе на карту».
UNKNOWN_CURRENCY_RE = re.compile(
    r"(?<![\w.,])(?:[-−]?(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+))(?:[.,]\d+)?"
    r"\s+([А-Яа-яЁёA-Za-z][А-Яа-яЁёA-Za-z\-]{2,})"
    r"\s+(?:на|для|получател\w*)\s+"
    r"(?:(?:мою|мой|моего|моей|свою|свой|своего|своей)\s+)?"
    r"[«\"]?([А-Яа-яЁёA-Za-z0-9][А-Яа-яЁёA-Za-z0-9\-]*)",
    re.IGNORECASE,
)
KNOWN_CURRENCY_CODES = {"BYN", "RUB", "USD", "EUR", "PLN", "CNY", "GBP", "INR"}
GENERIC_ACCOUNT_WORDS = {
    "карта", "карту", "карты", "карте", "картой", "картою",
    "счет", "счету", "счета", "счетом", "счете", "счетов", "счетам",
}
AMOUNT_RE = re.compile(
    rf"(?<![\w.,])([-−]?(?:\d{{1,3}}(?:[ \u00a0\u202f]\d{{3}})+|\d+))(?:[.,](\d+))?"
    rf"(?:\s*({MONEY_SUFFIX})(?!\w)|(?!\w|[.,]\d))",
    re.IGNORECASE,
)

# Слова, которые не могут быть названием контрагента в свободной формулировке.
STOPWORDS = {
    # команды
    "переведи", "перевести", "переведите", "перевод", "перечисли", "перечислить",
    "оплати", "оплатить", "оплата", "оплачу", "заплати", "заплатить", "оплач",
    "заплатил", "заплатила", "оплатил", "оплатила", "перевел", "перевёл", "перевела",
    "перечислил", "перечислила", "отправил", "отправила", "потратил", "потратила",
    "получил", "получила", "пришло", "пришли", "ушло", "ушли", "списал", "списали",
    "сделай", "сделать", "подготовь", "подготовить", "отправь", "отправить",
    "скинь", "закинь", "создай", "создать", "найди", "найти", "покажи", "показать",
    "посмотри", "проверь", "проверить", "узнай", "скажи", "подскажи", "подскажите",
    "объясни", "объясните", "расскажи", "расскажите", "произвести", "осуществить",
    "хочу", "хотел", "хотела", "могу", "можете",
    "удали", "удалить", "удаление", "убери", "убрать", "исключи", "исключить", "стереть",
    "контакт", "контакта", "контакты", "контактов", "получатель", "получателя",
    "контрагент", "контрагента", "справочник", "справочника",
    "измени", "изменить", "поменяй", "поменять", "смени", "сменить", "поправь", "поправить",
    "обнови", "обновить", "редактировать", "редактируй", "черновика", "черновики",
    # банковские сущности
    "платеж", "платежа", "платежей", "платежи", "перевода", "реквизиты", "реквизит",
    "документ", "документа", "поручение", "черновик", "номеру", "номер", "телефон", "телефона",
    "счет", "счета", "счетов", "карту", "карта", "деньги", "денег", "сумму", "сумма",
    "баланс", "остаток", "остатки", "операции", "операций", "транзакции", "транзакций",
    "историю", "история", "выписку", "выписка", "статус", "статуса", "договор",
    # уточнения/частицы
    "последний", "последнего", "последние", "последних", "прошлый", "прошлой",
    "текущий", "текущего", "мне", "ему", "ей", "им", "этому", "этой", "этих",
    "пожалуйста", "можно", "нужно", "надо", "плиз", "пожалуйсто",
    # разговорные заполнители: «кароче переведи на альфа» — не часть имени получателя
    "кароче", "короче", "типа", "вообще", "значит", "просто", "ладно",
    "давай", "давайте", "окей", "слушай", "слушайте", "извини", "извините",
    "так", "вот", "ну", "раз", "такое", "дело",
    # вопрос и служебные слова: «сколько я заплатил» — не имя получателя
    "сколько", "сколко", "как", "какой", "какая", "какие", "каких", "каком", "какую",
    "когда", "где", "куда", "откуда", "почему", "зачем", "кто", "что", "чем", "это",
    "чего", "ли", "было", "были", "будет", "есть", "всего", "итого", "про",
    # валюта и время
    "рубль", "рублей", "рубля", "руб", "рублях", "byn", "бел", "копеек",
    "доллар", "доллара", "долларов", "доллары", "долларах", "бакс", "баксов",
    "евро", "юань", "юаня", "юаней", "фунт", "фунта", "фунтов",
    "злотый", "злотого", "злотых", "рупия", "рупии", "рупий", "рупиях",
    "сегодня", "завтра", "вчера", "сейчас", "срочно", "неделю", "недели",
    "дней", "дня", "день", "месяц", "месяца", "год", "года",
    # служебные
    "на", "за", "в", "во", "от", "для", "с", "со", "по", "из", "об", "о",
}


def _norm(text):
    """Нормализация для сравнений: регистр и «ё» → «е» (иначе «не прошёл» не ловится)."""
    return (text or "").strip().lower().replace("ё", "е")


def _unknown_currency(text):
    """Название валюты вне поддерживаемого списка: «10 мандаринов на альфу».

    Если после «на» идёт счёт, а не получатель, слово перед ним — не валюта:
    «переведи 10 альфе на карту» остаётся переводом контакту «альфе».
    """
    for match in UNKNOWN_CURRENCY_RE.finditer(text):
        word, target = match.group(1), _norm(match.group(2))
        if target in GENERIC_ACCOUNT_WORDS:
            continue
        if CURRENCY_WORD_RE.match(word) or word.upper() in KNOWN_CURRENCY_CODES:
            continue
        return word
    return None


# Числа словами: распознавание речи часто возвращает «две тысячи пятьсот рублей»
# вместо цифр, а банковские команды удобнее разбирать по цифрам.
_SPOKEN_UNITS = {
    "ноль": 0, "один": 1, "одна": 1, "одно": 1, "два": 2, "две": 2, "три": 3,
    "четыре": 4, "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9,
}
_SPOKEN_TEENS = {
    "десять": 10, "одиннадцать": 11, "двенадцать": 12, "тринадцать": 13,
    "четырнадцать": 14, "пятнадцать": 15, "шестнадцать": 16, "семнадцать": 17,
    "восемнадцать": 18, "девятнадцать": 19,
}
_SPOKEN_TENS = {
    "двадцать": 20, "тридцать": 30, "сорок": 40, "пятьдесят": 50,
    "шестьдесят": 60, "семьдесят": 70, "восемьдесят": 80, "девяносто": 90,
}
_SPOKEN_HUNDREDS = {
    "сто": 100, "двести": 200, "триста": 300, "четыреста": 400,
    "пятьсот": 500, "шестьсот": 600, "семьсот": 700, "восемьсот": 800, "девятьсот": 900,
}
_SPOKEN_SCALES = {
    "тысяча": 1000, "тысячи": 1000, "тысяч": 1000,
    "миллион": 1_000_000, "миллиона": 1_000_000, "миллионов": 1_000_000,
}
_SPOKEN_HALF = {"полтора", "полторы"}
_SPOKEN_WORDS = (
    set(_SPOKEN_UNITS) | set(_SPOKEN_TEENS) | set(_SPOKEN_TENS)
    | set(_SPOKEN_HUNDREDS) | set(_SPOKEN_SCALES) | _SPOKEN_HALF
)
_WORD_RE = re.compile(r"[А-Яа-яЁё]+")
FILLER_RE = re.compile(
    r"^\s*(?:(?:ну|э+|слушай(?:те)?|извини(?:те)?|пожалуйста|так|вот|короче|кароче)"
    r"[\s,.\-]+)+",
    re.IGNORECASE,
)


def _spoken_value(tokens):
    total = 0
    current = 0
    index = 0
    if tokens and tokens[0] in _SPOKEN_HALF:
        scale = _SPOKEN_SCALES.get(tokens[1]) if len(tokens) > 1 else None
        if not scale:
            return None
        total = int(scale * 1.5)
        index = 2
    for token in tokens[index:]:
        if token in _SPOKEN_UNITS:
            current += _SPOKEN_UNITS[token]
        elif token in _SPOKEN_TEENS:
            current += _SPOKEN_TEENS[token]
        elif token in _SPOKEN_TENS:
            current += _SPOKEN_TENS[token]
        elif token in _SPOKEN_HUNDREDS:
            current += _SPOKEN_HUNDREDS[token]
        elif token in _SPOKEN_SCALES:
            total += (current or 1) * _SPOKEN_SCALES[token]
            current = 0
        else:
            return None
    return total + current


def _spoken_numbers(text):
    """Заменяет числительные словами на цифры: «две тысячи» → «2000»."""
    matches = list(_WORD_RE.finditer(text))
    spans = []
    index = 0
    while index < len(matches):
        if matches[index].group(0).lower() not in _SPOKEN_WORDS:
            index += 1
            continue
        end = index + 1
        while end < len(matches) and matches[end].group(0).lower() in _SPOKEN_WORDS:
            gap = text[matches[end - 1].end():matches[end].start()]
            if gap.strip(" -"):
                break
            end += 1
        value = _spoken_value([m.group(0).lower() for m in matches[index:end]])
        if value is not None:
            spans.append((matches[index].start(), matches[end - 1].end(), str(value)))
        index = end
    for start, end, value in reversed(spans):
        text = text[:start] + value + text[end:]
    return text


def _clean_fillers(text):
    text = FILLER_RE.sub("", text)
    return re.sub(r"[\s,]+пожалуйста\s*([.!?]?)$", r"\1", text, flags=re.IGNORECASE)


def _scaled_number(match):
    scale = 1000000 if match[2].lower().startswith("миллион") else 1000
    return format(Decimal(match[1].replace(",", ".")) * scale, "f")


# Слова-ориентиры для опечаток: «балнс» → баланс, «перевсти» → перевести.
# Сравнение только при неизвестном интенте и только с порогом 0.86, чтобы не угадывать лишнее.
_NEAR_INTENT_WORDS = (
    ("BALANCE", ("баланс", "остаток", "счет", "карта", "деньги", "средства")),
    ("TRANSACTIONS", ("операция", "транзакция", "история", "выписка", "покупка", "списание")),
    ("PREPARE_PAYMENT", ("перевести", "оплатить", "заплатить", "отправить", "перечислить")),
    ("RATES", ("курс", "котировка", "валюта")),
    ("LIMITS", ("лимит", "ограничение")),
    ("FEES", ("комиссия", "тариф")),
)


def _near_intent(text):
    words = re.findall(r"[а-яa-z]{4,}", text)
    scores = []
    for intent, vocabulary in _NEAR_INTENT_WORDS:
        score = sum(
            2 if word in vocabulary else 1
            for word in words
            if word in vocabulary or get_close_matches(word, vocabulary, n=1, cutoff=0.86)
        )
        if score:
            scores.append((score, intent))
    if not scores:
        return None
    scores.sort(reverse=True)
    if len(scores) > 1 and scores[0][0] == scores[1][0]:
        return None
    return scores[0][1]


def _amount(text):
    text = PHONE_RE.sub(" ", text)
    cleaned = IBAN_RE.sub(" ", PAY_ID_RE.sub(" ", CP_ID_RE.sub(" ", text)))
    cleaned = re.sub(r"\bУНП\s*\d{9}\b", " ", cleaned, flags=re.IGNORECASE)
    candidates = list(AMOUNT_RE.finditer(cleaned))
    if not candidates:
        return None
    with_currency = [m for m in candidates if m.group(3)]
    m = with_currency[0] if with_currency else candidates[0]
    whole = re.sub(r"\s", "", m.group(1)).replace("−", "-")
    frac = m.group(2) or ""
    try:
        value = Decimal(f"{whole}.{frac}" if frac else whole)
    except InvalidOperation:
        return None
    return str(value)


def _purpose(text):
    m = re.search(r"\sза\s+(.+)$", text, re.IGNORECASE)
    if not m:
        return ""
    value = m.group(1).strip(" .!?")[:200]
    # «за последние 7 дней» — это период, а не назначение платежа.
    if re.match(r"(последн|прошл|этот|текущ|\d)", _norm(value)):
        return ""
    return value


_ACCOUNT_GENERIC = {
    "карта", "карты", "карту", "карте", "картой", "картою", "картам", "картами",
    "счет", "счета", "счету", "счетом", "счете", "счетов", "счетам", "счетами",
    "мой", "моя", "мое", "моей", "моего", "мою", "моим", "свой", "своя", "свое",
    "своей", "своего", "свою", "своим", "текущий", "текущего", "основной", "основного",
    "рубль", "рублей", "рубля", "руб", "byn", "бел", "деньги", "денег",
    "перевод", "перевода", "переводу", "переводом", "переводе",
    "платеж", "платежа", "платежу", "платежом", "платеже",
    "оплата", "оплаты", "оплату", "оплатой", "оплате",
    "документ", "документа", "документу", "документом",
    "поручение", "поручения", "реквизит", "реквизиты", "реквизитов",
}


def _account_query(value):
    """Очищает название счёта от служебных слов и кавычек."""
    cleaned = (value or "").strip(" .,!?;:«»\"'")
    tokens = re.findall(r"[A-Za-zА-Яа-яЁё0-9][A-Za-zА-Яа-яЁё0-9\-]*", cleaned)
    keep = [token for token in tokens if _norm(token) not in _ACCOUNT_GENERIC]
    if not keep or (len(keep) == 1 and re.fullmatch(r"\d{1,3}", keep[0])):
        return None
    return " ".join(keep)[:80] or None


def _account_refs(text):
    """Извлекает названия счетов списания и зачисления из фразы «с карты X на карту Y»."""
    source = target = None
    target_explicit = False
    source_match = re.search(
        r"\b(?:с|со)\s+(?:(?:моей|моего|своей|своего)\s+)?"
        r"(?:карт[а-яё]*|сч[её]т[а-яё]*)\s+«?"
        r"([A-Za-zА-Яа-яЁё0-9][A-Za-zА-Яа-яЁё0-9\- ]{0,40}?)»?"
        r"(?=\s+на\s+|\s+за\s+|$|[,.!?]|\s+\d)",
        text, re.IGNORECASE,
    )
    if source_match:
        source = _account_query(source_match.group(1))
    if not source:
        source_match = re.search(
            r"\b(?:с|со)\s+«?([A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё0-9\-]{1,24})»?\s+(?=на\s+)",
            text, re.IGNORECASE,
        )
        if source_match:
            source = _account_query(source_match.group(1))

    target_match = re.search(
        r"\bна\s+(?:(?:мою|мой|свою|свой|своего|моей)\s+)?"
        r"(?:карт[а-яё]*|сч[её]т[а-яё]*)\s+«?"
        r"([A-Za-zА-Яа-яЁё0-9][A-Za-zА-Яа-яЁё0-9\- ]{0,40}?)»?"
        r"(?=\s+(?:с|со)\s+|\s+за\s+|$|[,.!?]|\s+\d)",
        text, re.IGNORECASE,
    )
    if target_match:
        target = _account_query(target_match.group(1))
        target_explicit = bool(target)
    if not target and not re.search(rf"\bна\s+(?:{LEGAL_FORMS})\b", text, re.IGNORECASE):
        target_match = re.search(
            r"\bна\s+«?([A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё0-9\-]{1,24})»?"
            r"(?=\s+\d|\s+за\s+|$|[,.!?])",
            text, re.IGNORECASE,
        )
        if target_match:
            target = _account_query(target_match.group(1))
    return source, target, target_explicit


def _bare_name(text):
    """Название получателя без организационной формы: «оплати альфа 100» → «альфа».

    Берём слова из части до «за <назначение>», отбрасываем числа, валюту и служебные слова.
    """
    head = re.split(r"\sза\s", text, maxsplit=1, flags=re.IGNORECASE)[0]
    head = IBAN_RE.sub(" ", PAY_ID_RE.sub(" ", CP_ID_RE.sub(" ", head)))
    head = AMOUNT_RE.sub(" ", head)
    head = re.sub(r"\d+(?:[.,]\d+)?", " ", head)
    tokens = re.findall(r"[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё\-]{2,}", head)
    keep = [w for w in tokens if _norm(w) not in STOPWORDS and not CURRENCY_WORD_RE.match(w)]
    return " ".join(keep) or None


def parse(text):
    t = _clean_fillers((text or "").strip())
    t = _spoken_numbers(SCALED_AMOUNT_RE.sub(_scaled_number, t))
    low = _norm(t)
    edit_verb = re.search(
        r"\b(?:измени|изменить|поменяй|поменять|смени|сменить|поправь|поправить|обнови|обновить|редактир\w*)\b",
        low,
    )
    # «Обнови остаток по счёту» — не редактирование черновика. Для счёта списания
    # нужен явный глагол изменения, поэтому «обнови» сам по себе его не включает.
    edit_target = re.search(r"черновик|платеж|перевод|сумм|назначен", low) or (
        re.search(r"сч[её]т|спиши", low)
        and re.search(r"измени|поменяй|смени|поправь|редактир", low)
    )
    edit_requested = bool(edit_verb and edit_target)
    result = {
        "intent": "UNKNOWN",
        "amount": None,
        "currency": None,
        "unknown_currency": None,
        "counterparty_query": None,
        "counterparty_id": None,
        "uses_previous_counterparty": bool(
            re.search(r"\b(ему|ей|им|этому|этой|ему же|ей же)\b", low)
        ),
        "payment_id": None,
        "purpose": "",
        "days": None,
        "account_iban": None,
        "account_hint": None,
        "account_ordinal": None,
        "source_account_query": None,
        "target_account_query": None,
        "target_account_explicit": False,
    }

    source_ref, target_ref, target_explicit = _account_refs(t)
    result["source_account_query"] = source_ref
    result["target_account_query"] = target_ref
    result["target_account_explicit"] = target_explicit
    legal_recipient = bool(target_ref and re.search(rf"\b(?:{LEGAL_FORMS})\b", target_ref, re.IGNORECASE))
    between_accounts = bool(re.search(
        r"\bмежду\s+(?:моими\s+|своими\s+)?счетами\b"
        r"|\bсо?\s+сч[её]та\s+на\s+сч[её]т\b"
        r"|\bс\s+одного\s+сч[её]та\s+на\s+другой\b",
        low,
    ))
    internal_requested = bool(
        (source_ref and target_ref and not legal_recipient)
        or between_accounts
        # Без слов «карта»/«счёт» адресат неоднозначен: это может быть контакт.
        or (target_ref and target_explicit and not legal_recipient and re.search(r"\bперевед|перевод|перечисл", low))
    )

    cp = CP_ID_RE.search(t)
    if cp:
        result["counterparty_id"] = cp.group(0).upper()
    quoted = QUOTED_RE.search(t)
    name = NAME_RE.search(t)
    if quoted:
        result["counterparty_query"] = quoted.group(1).strip()
    elif name:
        result["counterparty_query"] = name.group(0).strip()
    pay = PAY_ID_RE.search(t)
    if pay:
        result["payment_id"] = pay.group(0)
    iban = IBAN_RE.search(t)
    if iban:
        prefix = _norm(t[max(0, iban.start() - 48):iban.start()])
        if re.search(r"получател|recipient", prefix):
            result["recipient_iban"] = iban.group(0).upper()
        elif re.search(r"списани|спиши|со?\s+сч[её]т", prefix):
            result["account_iban"] = iban.group(0).upper()
        elif edit_requested:
            result["account_iban"] = iban.group(0).upper()
        else:
            result["recipient_iban"] = iban.group(0).upper()
    amount_text = t
    hint = re.search(
        r"(?:со?\s+)?(?:сч[её]т[а-яё]*|спиши(?:те)?\s+с)\s*(?:списания\s*)?(?:на\s+)?[^\d]{0,16}(\d{4})(?!\d)",
        t, re.IGNORECASE,
    )
    if hint and not re.search(r"получател", _norm(hint.group(0))):
        result["account_hint"] = hint.group(1)
        amount_text = amount_text[:hint.start(1)] + " " + amount_text[hint.end(1):]
    ordinal_match = re.search(
        r"\b(?:на|по|со?|из)\s+(\d{1,2})(?:-?[а-яё]*)?\s+сч[её]т(?:а|у|ом|е)?\b", t, re.IGNORECASE,
    ) or re.search(r"\bсч[её]т(?:а|у|ом|е)?\s*(?:№|номер)?\s*(\d{1,2})(?!\d)", t, re.IGNORECASE)
    ordinal_number = int(ordinal_match.group(1)) if ordinal_match else None
    if ordinal_number is None:
        ordinal_word = re.search(
            r"\b(перв|втор|трет|четверт|пят|шест|седьм|восьм|девят|десят)\w*\s+сч[её]т(?:а|у|ом|е)?\b",
            low,
        )
        if ordinal_word:
            ordinal_number = (
                "перв втор трет четверт пят шест седьм восьм девят десят".split()
            ).index(ordinal_word.group(1)) + 1
    if ordinal_number is not None:
        result["account_ordinal"] = ordinal_number
        if ordinal_match:
            amount_text = amount_text[:ordinal_match.start()] + " " + amount_text[ordinal_match.end():]
    if result["account_iban"]:
        amount_text = IBAN_RE.sub(" ", amount_text)
    for reference in (source_ref, target_ref):
        if reference and re.fullmatch(r"\d{4}", reference):
            amount_text = re.sub(rf"\b{reference}\b", " ", amount_text, count=1)
    result["amount"] = _amount(amount_text)
    phone = PHONE_RE.search(t)
    if phone:
        result["counterparty_query"] = "+375" + re.sub(r"\D", "", phone.group())[-9:]
    currency = re.search(r"(?<![^\W\d_])(BYN|RUB|USD|EUR|PLN|CNY|GBP)(?!\w)", t, re.IGNORECASE)
    if currency:
        result["currency"] = currency.group(1).upper()
    elif re.search(r"₽|российск\w*\s+руб", low):
        result["currency"] = "RUB"
    elif "$" in t:
        result["currency"] = "USD"
    elif "€" in t:
        result["currency"] = "EUR"
    elif re.search(r"\b(?:дол+ар|бакс)\w*", low):
        result["currency"] = "USD"
    elif re.search(r"\bевро\b", low):
        result["currency"] = "EUR"
    elif re.search(r"\b(?:юан|женьминьби)\w*", low):
        result["currency"] = "CNY"
    elif re.search(r"\b(?:фунт|стерлинг)\w*", low):
        result["currency"] = "GBP"
    elif re.search(r"\bзлот\w*", low):
        result["currency"] = "PLN"
    elif re.search(r"\bрупи\w*", low):
        result["currency"] = "INR"
    elif re.search(r"\bбел(?:орусск\w*)?\.?\s*руб|\bбун\b", low):
        result["currency"] = "BYN"
    if result["currency"] is None:
        result["unknown_currency"] = _unknown_currency(t)
    result["purpose"] = _purpose(t)
    if edit_requested:
        purpose_match = re.search(
            r"назначени[ея]\s*(?:на\s+|[:—–-]\s*)(.+?)(?:[.;]|$)", t, re.IGNORECASE,
        )
        if purpose_match:
            purpose = purpose_match[1].strip(' .,!?;:«»"')
            if purpose:
                result["purpose"] = purpose[:200]
    if result["purpose"]:
        # «за бумагу с счёта 0020» — счёт списания, а не часть назначения.
        result["purpose"] = re.sub(
            r"\s*(?:со?\s+)?(?:сч[её]т[а-яё]*|спиши(?:те)?\s+с)\s*(?:списания\s*)?(?:на\s+)?"
            r"(?:BY\d{2}[A-Z0-9]{24}|\d{4})(?!\d)\s*",
            " ", result["purpose"], flags=re.IGNORECASE,
        ).strip(" .,!?;:—–-")[:200]
    days = re.search(r"(\d+)\s*(дн|day)", low)
    weeks = re.search(r"\b(\d+)\s*недел\w*", low)
    months = re.search(r"\b(\d+)\s*месяц\w*", low)
    if days:
        result["days"] = int(days.group(1))
    elif weeks:
        result["days"] = int(weeks.group(1)) * 7
    elif months:
        count = int(months.group(1))
        result["days"] = 365 if count == 12 else count * 30
    elif "неделю" in low or "недел" in low:
        result["days"] = 7
    elif re.search(r"\b(?:год|12 месяцев)\b", low):
        result["days"] = 365
    elif re.search(r"\b(?:месяц|30 суток)\b", low):
        result["days"] = 30

    if re.search(r"\b(?:удали|удалить|убери|убрать|исключи|исключить|стереть)\b", low) and re.search(
        r"контакт|получател|контрагент|справочник", low
    ):
        result["intent"] = "DELETE_CONTACT"
    elif re.search(r"\bконтакты\b|\bсписок (?:моих |сохраненных )?(?:контактов|получателей)\b"
                   r"|\bкому (?:я )?(?:могу |можно )?(?:перевести|отправить|перечислить)\b", low):
        result["intent"] = "CONTACTS"
    elif edit_requested:
        result["intent"] = "EDIT_PAYMENT"
    elif re.search(r"почему|причин", low) and re.search(
        r"отклон|отказ|ошиб|не прош|не исполн|не удал|заблок|лимит", low
    ):
        result["intent"] = "WHY_REJECTED"
    elif PAST_ACTION_RE.search(low) and not (
        pay or re.search(r"статус", low) or (
            re.search(r"исполнен|прош|выполнен", low)
            and re.search(r"платеж|перевод|последн", low)
        )
    ):
        # «Почему списали деньги?» и «Сколько я заплатил за аренду?» — вопросы об истории,
        # а не команда оплаты и не запрос объяснения последнего ответа.
        result["intent"] = "TRANSACTIONS"
    elif re.search(r"почему|объясни|как (?:ты )?посчитал", low):
        result["intent"] = "EXPLAIN"
    elif pay or re.search(r"статус", low) or (
        re.search(r"исполнен|прош|выполнен", low)
        and re.search(r"платеж|перевод|последн", low)
    ) or re.search(
        r"\bчто\s+(?:с|по|там)\s+(?:моим\s+|последним\s+|этим\s+)?(?:платеж|перевод|оплат)", low
    ):
        result["intent"] = "PAYMENT_STATUS"
    elif re.search(r"сделк", low) or (
        re.search(r"договор", low) and not re.search(r"операц|платеж|перевод|счет|деньг", low)
    ):
        result["intent"] = "DEAL_UNSUPPORTED"
    elif re.search(r"календар|напомн", low):
        result["intent"] = "CALENDAR_UNSUPPORTED"
    elif re.search(r"прогноз|хватит|достаточн|сколько останется|остат\w*\s+через", low):
        result["intent"] = "FORECAST"
        if days and not re.search(r"\d[.,\d ]*\s*(?:byn|руб)", low):
            result["amount"] = None
    elif re.search(r"повтор", low) and re.search(r"платеж|перевод|оплат", low):
        result["intent"] = "REPEAT_PAYMENT"
    elif re.search(r"\b(?:покажи|показать|список|какие|мои|последние)\b", low) and re.search(
        r"\b(?:платеж(?:и|ей|ах)?|черновик(?:и|ов|ах)?)\b", low
    ) and not re.search(
        r"операц|истори|выписк|за\s+\d+\s*(?:дн|день|дня|дней)|за\s+(?:месяц|год|неделю)", low
    ):
        result["intent"] = "LIST_PAYMENTS"
    elif re.search(
        r"операц|транзакц|истори|выписк|покупк|трат|потрат|поступлен|зачислен|"
        r"на что ушл|куда ушл|куда дел|куда пропал|откуда пришл",
        low,
    ) or (
        re.search(r"найди|покажи|последн", low) and re.search(r"платеж|перевод", low)
    ):
        result["intent"] = "TRANSACTIONS"
    elif internal_requested:
        result["intent"] = "INTERNAL_TRANSFER"
    elif LIMIT_RE.search(t):
        result["intent"] = "LIMITS"
    elif FEE_RE.search(t):
        result["intent"] = "FEES"
    elif (
        re.search(r"\bкурс\w*|котиров\w*", low)
        or re.search(
            r"(?:сколько\s+стоит|почем|почём)\s+(?:доллар|евро|юан|фунт|злот|рубл)", low
        )
    ) and not re.search(r"перевед|перевод|перечисл|подготов|оплат|заплат|спиши", low):
        result["intent"] = "RATES"
    elif re.search(
        r"подготов|перевед|перевод|перечисл|платеж|оплат|заплат|оплач|отправ|скинь|закин",
        low,
    ):
        result["intent"] = "PREPARE_PAYMENT"
    elif re.search(
        r"баланс|остат|сколько денег|на счет|на счету|на карте|счетах|сколько у меня|"
        r"доступн\w* (?:средств|баланс|сумм)|средств\w* на",
        low,
    ):
        result["intent"] = "BALANCE"
    elif re.search(
        r"транзакц|операц|истори|выписк|поступ|расход|приход|движен|исполненн|сводк",
        low,
    ):
        result["intent"] = "TRANSACTIONS"
    elif result["amount"] is not None and (name or cp or phone or re.search(r"\bна\s+[а-яa-z]", low)):
        result["intent"] = "PREPARE_PAYMENT"
    elif re.search(r"найди|найти|реквизит|контрагент|получател|кто такой", low) or name or cp or phone:
        result["intent"] = "FIND_COUNTERPARTY"
    elif re.search(
        r"помощ|помоч|помог|поможет|умеешь|что можешь|кто ты|кто вы|ты кто|"
        r"что это за приложение|как пользоваться|возможност|справк|help|команд",
        low,
    ):
        result["intent"] = "HELP"
    elif re.search(r"привет|здравств|добрый (день|вечер)|доброе утро|хай|hello|hi", low):
        result["intent"] = "GREETING"
    elif result["intent"] == "UNKNOWN":
        # Мягкое распознавание опечаток: «балнс», «перевсти», «какая камиссия».
        result["intent"] = _near_intent(low) or "UNKNOWN"

    if result["intent"] == "INTERNAL_TRANSFER":
        result["counterparty_query"] = None
        result["counterparty_id"] = None
    if result["intent"] in ("FIND_COUNTERPARTY", "PREPARE_PAYMENT", "DELETE_CONTACT") and not result["counterparty_query"]:
        result["counterparty_query"] = _bare_name(t)
    if result["unknown_currency"] and result["counterparty_query"]:
        result["counterparty_query"] = re.sub(
            rf"(?<!\w){re.escape(result['unknown_currency'])}(?!\w)", " ",
            result["counterparty_query"], flags=re.IGNORECASE,
        ).strip() or None
    if result["intent"] in {"PREPARE_PAYMENT", "FIND_COUNTERPARTY"} and _norm(result["counterparty_query"]) in {"маме", "маму", "мамы"}:
        result["counterparty_query"] = "Мама"
    if result["intent"] == "TRANSACTIONS" and not (result["counterparty_query"] or result["counterparty_id"]):
        target = re.search(r"\b(?:операци\w*|плат[её]ж\w*|перевод\w*)\s+(?:с\s+|для\s+|в пользу\s+)?(.+)", t, re.I)
        if target:
            candidate = re.split(r"\s+за\s+|\s+с\s+\d", target[1], maxsplit=1, flags=re.I)[0].strip(" .!?")
            if candidate and not re.match(r"^(?:за\b|\d|вчера\b|сегодня\b|на\s+неделе\b|по\s+счет)", _norm(candidate)):
                result["counterparty_query"] = candidate
    if result["intent"] in {"FIND_COUNTERPARTY", "PREPARE_PAYMENT", "REPEAT_PAYMENT", "TRANSACTIONS"}:
        unp = re.search(r"\bУНП\s*(\d{9})\b", t, re.IGNORECASE)
        if unp:
            result["counterparty_query"] = unp.group(1)
    if result["intent"] not in {"PREPARE_PAYMENT", "REPEAT_PAYMENT", "EDIT_PAYMENT", "INTERNAL_TRANSFER"}:
        result["purpose"] = ""

    return result
