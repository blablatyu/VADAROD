"""Подготовка текста к озвучке: суммы прописью, даты, аббревиатуры и пометки ударений.

Модуль не зависит от движка синтеза, поэтому его можно тестировать без нейросети.
Для Silero дополнительно расставляются знаки «+» перед ударным гласным в словах,
где автоматический акцентуатор чаще всего ошибается.
"""

import re
from decimal import Decimal, InvalidOperation

MONTHS = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)

_UNITS_M = ("ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять")
_UNITS_F = ("ноль", "одна", "две", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять")
_TEENS = (
    "десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать",
    "пятнадцать", "шестнадцать", "семнадцать", "восемнадцать", "девятнадцать",
)
_TENS = ("", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто")
_HUNDREDS = ("", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот")

_CURRENCIES = {
    "BYN": (("рубль", "рубля", "рублей"), ("копейка", "копейки", "копеек")),
    "RUB": (("рубль", "рубля", "рублей"), ("копейка", "копейки", "копеек")),
    "USD": (("доллар", "доллара", "долларов"), ("цент", "цента", "центов")),
    "EUR": (("евро", "евро", "евро"), ("цент", "цента", "центов")),
    "PLN": (("злотый", "злотых", "злотых"), ("грош", "гроша", "грошей")),
}
_CURRENCY_WORDS = {
    "BYN": "белорусских рублей",
    "RUB": "российских рублей",
    "USD": "долларов США",
    "EUR": "евро",
    "PLN": "польских злотых",
}

# Склонение существительных после числительного.
_GROUP_FORMS = {
    1000: ("тысяча", "тысячи", "тысяч"),
    1_000_000: ("миллион", "миллиона", "миллионов"),
    1_000_000_000: ("миллиард", "миллиарда", "миллиардов"),
}

MONEY_RE = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,](\d{1,2}))?\s*"
    r"(BYN|RUB|USD|EUR|PLN|бел\.?\s*руб\w*|российск\w*\s+руб\w*|руб\w*)",
    re.IGNORECASE,
)
DATE_RE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
PAYMENT_ID_RE = re.compile(r"\bpay_[0-9a-f]{6,}\b", re.IGNORECASE)
IBAN_RE = re.compile(r"\bBY\d{2}[A-Z0-9]{24}\b", re.IGNORECASE)
COUNTERPARTY_ID_RE = re.compile(r"\bCP-\d{3}\b", re.IGNORECASE)
REFERENCE_RE = re.compile(r"\bREF-[A-Z0-9]{4,}\b", re.IGNORECASE)

# Буквенные аббревиатуры читаем по буквам, иначе синтезатор пытается произнести их как слово.
_LETTER_WORDS = {
    "ООО": "О О О",
    "ОАО": "О А О",
    "ЗАО": "З А О",
    "ПАО": "П А О",
    "РУП": "Р У П",
    "ОДО": "О Д О",
    "УП": "У П",
    "ИП": "И П",
    "УНП": "У Н П",
    "БИК": "Б И К",
    "BIC": "Б И К",
    "ИНН": "И Н Н",
}

# Ударения для слов, которые встречаются в ответах помощника. Плюс ставится перед ударным гласным.
_STRESS = {
    "договор": "догов+ор",
    "договора": "догов+ора",
    "договоры": "догов+оры",
    "договоров": "догов+оров",
    "договорам": "догов+орам",
    "средства": "ср+едства",
    "средствами": "ср+едствами",
    "средств": "ср+едств",
    "деньги": "д+еньги",
    "денег": "д+енег",
    "денежный": "д+енежный",
    "денежные": "д+енежные",
    "банковский": "б+анковский",
    "банковские": "б+анковские",
    "перевод": "перев+од",
    "перевода": "перев+ода",
    "переводы": "перев+оды",
    "переводов": "перев+одов",
    "переводом": "перев+одом",
    "переводе": "перев+оде",
    "перевести": "перевест+и",
    "переведите": "перевед+ите",
    "переведи": "перевед+и",
    "перечисление": "перечисл+ение",
    "подтверждение": "подтвержд+ение",
    "подтверждения": "подтвержд+ения",
    "подтвердить": "подтверд+ить",
    "подтвердите": "подтверд+ите",
    "подтверждаю": "подтвержд+аю",
    "платежа": "платеж+а",
    "платежи": "платеж+и",
    "платежей": "платеж+ей",
    "платежам": "платеж+ам",
    "платежах": "платеж+ах",
    "счета": "счет+а",
    "счетам": "счет+ам",
    "счетах": "счет+ах",
    "счетов": "счет+ов",
    "остаток": "ост+аток",
    "остатки": "ост+атки",
    "остатков": "ост+атков",
    "остатке": "ост+атке",
    "остатку": "ост+атку",
    "операция": "опер+ация",
    "операции": "опер+ации",
    "операций": "опер+аций",
    "операциям": "опер+ациям",
    "операциях": "опер+ациях",
    "операцию": "опер+ацию",
    "контрагент": "контраг+ент",
    "контрагента": "контраг+ента",
    "реквизит": "реквиз+ит",
    "реквизиты": "реквиз+иты",
    "назначение": "назнач+ение",
    "назначения": "назнач+ения",
    "получатель": "получ+атель",
    "получателя": "получ+ателя",
    "получателю": "получ+ателю",
    "исполнение": "исполн+ение",
    "отклонение": "отклон+ение",
    "отмена": "отм+ена",
    "отменить": "отмен+ить",
    "отмените": "отмен+ите",
    "проверка": "пров+ерка",
    "проверить": "пров+ерить",
    "проверьте": "пров+ерьте",
    "баланс": "бал+анс",
    "балансе": "бал+ансе",
    "сводка": "св+одка",
    "сводку": "св+одку",
    "история": "ист+ория",
    "истории": "ист+ории",
    "историю": "ист+орию",
    "прогноз": "прогн+оз",
    "комиссия": "ком+иссия",
    "лимит": "лим+ит",
    "лимита": "лим+ита",
    "документ": "докум+ент",
    "документа": "докум+ента",
    "черновик": "чернов+ик",
    "черновика": "чернов+ика",
    "профиль": "пр+офиль",
    "профиля": "пр+офиля",
    "микрофон": "микроф+он",
    "голосовой": "голосов+ой",
    "помощник": "помощн+ик",
    "помощника": "помощн+ика",
    "нейроголос": "нейрог+олос",
    "белорусских": "белор+усских",
    "белорусский": "белор+усский",
    "белорусского": "белор+усского",
    "рубль": "р+убль",
    "рублей": "рубл+ей",
    "рубля": "рубл+я",
    "рублях": "рубл+ях",
    "копеек": "коп+еек",
    "копейка": "коп+ейка",
    "копейки": "коп+ейки",
    "копейку": "коп+ейку",
    "тысяч": "т+ысяч",
    "тысячи": "т+ысячи",
    "тысяча": "т+ысяча",
    "миллион": "милли+он",
    "миллиона": "милли+она",
}
_STRESS_RE = re.compile(
    r"(?<![А-Яа-яЁёA-Za-z])(%s)(?![А-Яа-яЁёA-Za-z])" % "|".join(
        sorted((re.escape(word) for word in _STRESS), key=len, reverse=True)
    ),
    re.IGNORECASE,
)


def _plural(count, one, few, many):
    if count % 100 in range(11, 15):
        return many
    if count % 10 == 1:
        return one
    if count % 10 in (2, 3, 4):
        return few
    return many


def _under_1000(value, feminine=False):
    words = []
    hundreds, rest = divmod(value, 100)
    if hundreds:
        words.append(_HUNDREDS[hundreds])
    if rest >= 20:
        tens, units = divmod(rest, 10)
        words.append(_TENS[tens])
        if units:
            words.append((_UNITS_F if feminine else _UNITS_M)[units])
    elif rest >= 10:
        words.append(_TEENS[rest - 10])
    elif rest:
        words.append((_UNITS_F if feminine else _UNITS_M)[rest])
    return words


def int_words(value, feminine=False):
    """Целое число прописью (0…999 999 999 999)."""
    value = int(value)
    if value == 0:
        return "ноль"
    words = []
    for power in (1_000_000_000, 1_000_000, 1000):
        group, value = divmod(value, power)
        if group:
            words.extend(_under_1000(group, feminine=(power == 1000)))
            words.append(_plural(group, *_GROUP_FORMS[power]))
    if value:
        words.extend(_under_1000(value, feminine))
    return " ".join(words)


def _money_words(amount, currency):
    main, sub = _CURRENCIES.get(currency, (("рубль", "рубля", "рублей"), ("копейка", "копейки", "копеек")))
    whole = int(amount)
    cents = int((amount - whole).quantize(Decimal("0.01")) * 100)
    words = f"{int_words(whole)} {_plural(whole, *main)}"
    if cents:
        words += f" и {int_words(cents, feminine=True)} {_plural(cents, *sub)}"
    return words


def _replace_money(match):
    whole = re.sub(r"[ \u00a0]", "", match.group(1))
    fraction = match.group(2) or "0"
    currency = match.group(3).upper()
    if not currency.isalpha():
        currency = "BYN"
    else:
        currency = {
            "БЕЛ": "BYN", "БЕЛОРУССКИХ": "BYN", "РОССИЙСКИХ": "RUB",
        }.get(currency, currency)
    try:
        amount = Decimal(f"{whole}.{fraction}").quantize(Decimal("0.01"))
    except InvalidOperation:
        return match.group(0)
    return _money_words(amount, currency)


def _replace_date(match):
    year, month, day = match.groups()
    number = int(month)
    if not 1 <= number <= 12:
        return match.group(0)
    return f"{int(day)} {MONTHS[number - 1]} {year} года"


def _strip_markup(text):
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"[*#]+", " ", text)
    text = re.sub(r"^\s*[•·]\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[!✓✕]\s*", "Внимание: ", text, flags=re.MULTILINE)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    return text


def _expand_abbreviations(text):
    for short, spoken in _LETTER_WORDS.items():
        text = re.sub(rf"(?<![А-Яа-яЁёA-Za-z]){short}(?![А-Яа-яЁёA-Za-z])", spoken, text)
    text = re.sub(r"ИИ-помощник", "помощник с искусственным интеллектом", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<![А-Яа-яЁёA-Za-z])ИИ(?![А-Яа-яЁёA-Za-z])", "искусственный интеллект", text)
    text = text.replace("№", " номер ")
    text = re.sub(r"\bт\.\s*е\.", "то есть", text, flags=re.IGNORECASE)
    text = re.sub(r"\bт\.\s*д\.", "так далее", text, flags=re.IGNORECASE)
    return text


def _apply_stress(text):
    def replace(match):
        word = match.group(1)
        marked = _STRESS.get(word.lower())
        if not marked:
            return word
        if word[:1].isupper():
            return marked[:1].upper() + marked[1:]
        return marked

    return _STRESS_RE.sub(replace, text)


def prepare(text, stress_marks=False):
    """Возвращает текст, пригодный для нейросинтеза.

    stress_marks=True включает ручные пометки ударений (для Silero). Для Piper их нужно
    убрать: espeak-ng не понимает «+» и может прочитать его как часть слова.
    """
    if not text:
        return ""
    text = _strip_markup(str(text))
    text = PAYMENT_ID_RE.sub("номер платежа на экране", text)
    text = IBAN_RE.sub("номер счёта на экране", text)
    text = COUNTERPARTY_ID_RE.sub("получатель", text)
    text = REFERENCE_RE.sub("референс на экране", text)
    text = DATE_RE.sub(_replace_date, text)
    text = MONEY_RE.sub(_replace_money, text)
    text = _expand_abbreviations(text)
    for code, spoken in _CURRENCY_WORDS.items():
        text = re.sub(rf"(?<![A-Za-z]){code}(?![A-Za-z])", spoken, text)
    text = re.sub(r"\bBYN\b", "белорусских рублей", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:руб\.|р\.)\s*(?=\d)", " рублей ", text, flags=re.IGNORECASE)
    # Не читаем «платежа номер платежа на экране»: идентификатор уже назван словом.
    text = re.sub(r"\b(плат[её]ж\w*)\s+номер платежа на экране", r"\1", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(сч[её]т\w*)\s+номер сч[её]та на экране", r"\1", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(получател\w*)\s+получатель\b", r"\1", text, flags=re.IGNORECASE)
    text = text.replace("—", ", ").replace("–", ", ")
    text = re.sub(r"\s*[\r\n]+\s*", ". ", text)
    text = re.sub(r"\s*\.\s*\.\s*", ". ", text)
    text = re.sub(r"[•·]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if stress_marks:
        text = _apply_stress(text)
    else:
        text = text.replace("+", "")
    text = text.strip(" .,")
    if text and text[-1] not in ".!?":
        text += "."
    return text
