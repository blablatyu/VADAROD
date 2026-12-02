"""Подготовка текста к озвучке: числа, даты, суммы, аббревиатуры и ударения.

Silero v5 не читает цифры: символы, которых нет в её словаре, молча
выбрасываются, а строка из одних цифр приводит к ошибке синтеза. Поэтому
модуль приводит ответ к «произносимому» виду: суммы, даты, проценты и
отдельные числа — словами с нужным падежом, латиница и служебные символы —
в русские эквиваленты.

Модуль не зависит от движка синтеза, поэтому его можно тестировать без
нейросети. Для Silero дополнительно расставляются знаки «+» перед ударным
гласным в словах, где автоматический акцентуатор чаще всего ошибается.
"""

import re
from decimal import Decimal, InvalidOperation

try:
    from num2words import num2words as _num2words
except ImportError:  # голосовой экстра-пакет не установлен
    _num2words = None

MONTHS = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)

_UNITS_M = ("ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять")
_UNITS_F = ("ноль", "одна", "две", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять")
_DIGIT_WORDS = ("ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять")
_TEENS = (
    "десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать",
    "пятнадцать", "шестнадцать", "семнадцать", "восемнадцать", "девятнадцать",
)
_TENS = ("", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто")
_HUNDREDS = ("", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот")

_CASES = ("nominative", "genitive", "dative", "accusative", "instrumental", "prepositional")
_CASE_CODES = {
    "nominative": "n",
    "genitive": "g",
    "dative": "d",
    "accusative": "a",
    "instrumental": "i",
    "prepositional": "p",
}
_GENDER_CODES = {"masculine": "m", "feminine": "f", "neuter": "n"}

# Склонение существительных после числительного.
_GROUP_FORMS = {
    1000: ("тысяча", "тысячи", "тысяч"),
    1_000_000: ("миллион", "миллиона", "миллионов"),
    1_000_000_000: ("миллиард", "миллиарда", "миллиардов"),
}

MONEY_RE = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,](\d{1,2}))?\s*"
    r"(BYN|RUB|USD|EUR|PLN|₽|\$|€|"
    r"белорусск\w*\s+руб\w*|российск\w*\s+руб\w*|"
    r"(?:бел\.?\s*)?руб(?:л\w*|\.)?|р\.)"
    r"(?![A-Za-zА-Яа-яЁё-])",
    re.IGNORECASE,
)
DATE_ISO_RE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
DATE_DOTTED_RE = re.compile(r"\b(\d{1,2})[./](\d{1,2})[./](20\d{2})\b")
DAY_MONTH_RE = re.compile(
    r"\b(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа|"
    r"сентября|октября|ноября|декабря)\b",
    re.IGNORECASE,
)
DATE_LIKE_RE = re.compile(r"\b\d{1,4}[./-]\d{1,2}[./-]\d{2,4}\b")
TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
RANGE_RE = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)\s*[-–—]\s*"
    r"(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?![\d]|[.,]\d)"
)
PERCENT_RE = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,](\d+))?\s*%"
)
YEAR_RE = re.compile(r"(?<![\d])(\d{4})\s*(год|году|года|годом|г\.)(?![\w])", re.IGNORECASE)
NUMBER_RE = re.compile(
    r"(?<![\w.,])(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,](\d+))?(?![\w]|[.,]\d)"
)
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
    "IBAN": "айбан",
    "SWIFT": "свифт",
    "QR": "кью ар",
    "SMS": "эс эм эс",
    "PIN": "пин",
    "API": "а пи ай",
    "ID": "ай ди",
    "PDF": "пэ дэ эф",
    "CSV": "цэ эс вэ",
}

# Латинские слова, которые полезно произнести по-русски, а не выбрасывать.
_LATIN_WORDS = {
    "api": "а пи ай",
    "qr": "кью ар",
    "sms": "эс эм эс",
    "pin": "пин",
    "iban": "айбан",
    "swift": "свифт",
    "pdf": "пэ дэ эф",
    "csv": "цэ эс вэ",
    "json": "джейсон",
    "excel": "эксель",
    "online": "онлайн",
    "offline": "офлайн",
    "email": "электронная почта",
    "alfa": "альфа",
    "alpha": "альфа",
}
_LATIN_LETTERS = {
    "A": "а", "B": "бэ", "C": "цэ", "D": "дэ", "E": "е", "F": "эф",
    "G": "гэ", "H": "аш", "I": "и", "J": "йот", "K": "ка", "L": "эль",
    "M": "эм", "N": "эн", "O": "о", "P": "пэ", "Q": "ку", "R": "эр",
    "S": "эс", "T": "тэ", "U": "у", "V": "вэ", "W": "дубль-вэ", "X": "икс",
    "Y": "игрек", "Z": "зет",
}

# Ударения для слов, которые встречаются в ответах помощника. Плюс ставится перед ударным гласным.
_STRESS = {
    "договор": "догов+ор",
    "договора": "догов+ора",
    "договоры": "догов+оры",
    "договоров": "догов+оров",
    "договорам": "догов+орам",
    "договором": "догов+ором",
    "договоре": "догов+оре",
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
    "перечисления": "перечисл+ения",
    "подтверждение": "подтвержд+ение",
    "подтверждения": "подтвержд+ения",
    "подтвердить": "подтверд+ить",
    "подтвердите": "подтверд+ите",
    "подтверждаю": "подтвержд+аю",
    "подтверждена": "подтвержден+а",
    "подтверждены": "подтвержден+ы",
    "платежа": "платеж+а",
    "платежи": "платеж+и",
    "платежей": "платеж+ей",
    "платежам": "платеж+ам",
    "платежах": "платеж+ах",
    "платежом": "платеж+ом",
    "платеже": "платеж+е",
    "платежу": "платеж+у",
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
    "операцией": "опер+ацией",
    "операциями": "опер+ациями",
    "контрагент": "контраг+ент",
    "контрагента": "контраг+ента",
    "контрагенту": "контраг+енту",
    "контрагентом": "контраг+ентом",
    "контрагенты": "контраг+енты",
    "реквизит": "реквиз+ит",
    "реквизиты": "реквиз+иты",
    "реквизитов": "реквиз+итов",
    "назначение": "назнач+ение",
    "назначения": "назнач+ения",
    "назначением": "назнач+ением",
    "получатель": "получ+атель",
    "получателя": "получ+ателя",
    "получателю": "получ+ателю",
    "получателем": "получ+ателем",
    "получатели": "получ+атели",
    "исполнение": "исполн+ение",
    "исполнения": "исполн+ения",
    "исполнен": "исп+олнен",
    "исполнена": "исп+олнена",
    "исполнены": "исп+олнены",
    "отклонение": "отклон+ение",
    "отклонения": "отклон+ения",
    "отмена": "отм+ена",
    "отмены": "отм+ены",
    "отменить": "отмен+ить",
    "отмените": "отмен+ите",
    "отменена": "отменен+а",
    "отменены": "отменен+ы",
    "проверка": "пров+ерка",
    "проверки": "пров+ерки",
    "проверку": "пров+ерку",
    "проверить": "пров+ерить",
    "проверьте": "пров+ерьте",
    "баланс": "бал+анс",
    "баланса": "бал+анса",
    "балансу": "бал+ансу",
    "балансом": "бал+ансом",
    "балансе": "бал+ансе",
    "сводка": "св+одка",
    "сводку": "св+одку",
    "сводке": "св+одке",
    "история": "ист+ория",
    "истории": "ист+ории",
    "историю": "ист+орию",
    "историей": "ист+орией",
    "прогноз": "прогн+оз",
    "комиссия": "ком+иссия",
    "комиссии": "ком+иссии",
    "комиссию": "ком+иссию",
    "комиссией": "ком+иссией",
    "лимит": "лим+ит",
    "лимита": "лим+ита",
    "лимиты": "лим+иты",
    "лимитов": "лим+итов",
    "лимитом": "лим+итом",
    "документ": "докум+ент",
    "документа": "докум+ента",
    "документы": "докум+енты",
    "документов": "докум+ентов",
    "черновик": "чернов+ик",
    "черновика": "чернов+ика",
    "черновики": "чернов+ики",
    "черновиков": "чернов+иков",
    "профиль": "пр+офиль",
    "профиля": "пр+офиля",
    "профилю": "пр+офилю",
    "микрофон": "микроф+он",
    "микрофона": "микроф+она",
    "голосовой": "голосов+ой",
    "голосового": "голосов+ого",
    "помощник": "помощн+ик",
    "помощника": "помощн+ика",
    "помощником": "помощн+иком",
    "нейроголос": "нейрог+олос",
    "нейроголоса": "нейрог+олоса",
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
    "доступно": "дост+упно",
    "доступен": "дост+упен",
    "доступна": "дост+упна",
    "недостаточно": "недост+аточно",
    "превышает": "превыш+ает",
    "превышен": "превыш+ен",
    "подготовлен": "подгот+овлен",
    "подготовлена": "подгот+овлена",
    "подготовлены": "подгот+овлены",
    "обработка": "обр+аботка",
    "обработке": "обр+аботке",
    "успешно": "усп+ешно",
    "ошибка": "ош+ибка",
    "ошибки": "ош+ибки",
    "ошибку": "ош+ибку",
    "ошибок": "ош+ибок",
    "итого": "итог+о",
    "крупнейшая": "крупн+ейшая",
    "крупнейший": "крупн+ейший",
    "аренда": "ар+енда",
    "аренды": "ар+енды",
    "аренду": "ар+енду",
    "канцтовары": "канцтов+ары",
    "канцтоваров": "канцтов+аров",
    "поступление": "поступл+ение",
    "поступления": "поступл+ения",
    "поступлений": "поступл+ений",
    "списание": "спис+ание",
    "списания": "спис+ания",
    "списаний": "спис+аний",
    "расходы": "расх+оды",
    "расходов": "расх+одов",
    "доходы": "дох+оды",
    "доходов": "дох+одов",
    "отправить": "отпр+авить",
    "отправьте": "отпр+авьте",
    "отправлен": "отпр+авлен",
    "отправлена": "отпр+авлена",
    "получить": "получ+ить",
    "получите": "получ+ите",
    "показать": "показ+ать",
    "покажите": "покаж+ите",
    "найти": "найт+и",
    "найдите": "найд+ите",
    "создать": "созд+ать",
    "создайте": "созд+айте",
    "открыть": "откр+ыть",
    "откройте": "откр+ойте",
    "закрыть": "закр+ыть",
    "закройте": "закр+ойте",
    "продолжить": "прод+олжить",
    "продолжите": "прод+олжите",
}
_STRESS_RE = re.compile(
    r"(?<![А-Яа-яЁёA-Za-z])(%s)(?![А-Яа-яЁёA-Za-z])" % "|".join(
        sorted((re.escape(word) for word in _STRESS), key=len, reverse=True)
    ),
    re.IGNORECASE,
)

_CURRENCY_FORMS = {
    "BYN": {
        "gender": "masculine",
        "main": {
            "nominative": ("рубль", "рубля", "рублей"),
            "genitive": ("рубля", "рублей", "рублей"),
            "dative": ("рублю", "рублям", "рублям"),
            "accusative": ("рубль", "рубля", "рублей"),
            "instrumental": ("рублём", "рублями", "рублями"),
            "prepositional": ("рубле", "рублях", "рублях"),
        },
        "sub_gender": "feminine",
        "sub": {
            "nominative": ("копейка", "копейки", "копеек"),
            "genitive": ("копейки", "копеек", "копеек"),
            "dative": ("копейке", "копейкам", "копейкам"),
            "accusative": ("копейку", "копейки", "копеек"),
            "instrumental": ("копейкой", "копейками", "копейками"),
            "prepositional": ("копейке", "копейках", "копейках"),
        },
    },
    "USD": {
        "gender": "masculine",
        "main": {
            "nominative": ("доллар", "доллара", "долларов"),
            "genitive": ("доллара", "долларов", "долларов"),
            "dative": ("доллару", "долларам", "долларам"),
            "accusative": ("доллар", "доллара", "долларов"),
            "instrumental": ("долларом", "долларами", "долларами"),
            "prepositional": ("долларе", "долларах", "долларах"),
        },
        "sub_gender": "masculine",
        "sub": {
            "nominative": ("цент", "цента", "центов"),
            "genitive": ("цента", "центов", "центов"),
            "dative": ("центу", "центам", "центам"),
            "accusative": ("цент", "цента", "центов"),
            "instrumental": ("центом", "центами", "центами"),
            "prepositional": ("центе", "центах", "центах"),
        },
    },
    "EUR": {
        "gender": "masculine",
        "main": {
            "nominative": ("евро", "евро", "евро"),
            "genitive": ("евро", "евро", "евро"),
            "dative": ("евро", "евро", "евро"),
            "accusative": ("евро", "евро", "евро"),
            "instrumental": ("евро", "евро", "евро"),
            "prepositional": ("евро", "евро", "евро"),
        },
        "sub_gender": "masculine",
        "sub": {
            "nominative": ("цент", "цента", "центов"),
            "genitive": ("цента", "центов", "центов"),
            "dative": ("центу", "центам", "центам"),
            "accusative": ("цент", "цента", "центов"),
            "instrumental": ("центом", "центами", "центами"),
            "prepositional": ("центе", "центах", "центах"),
        },
    },
    "PLN": {
        "gender": "masculine",
        "main": {
            "nominative": ("злотый", "злотых", "злотых"),
            "genitive": ("злотого", "злотых", "злотых"),
            "dative": ("злотому", "злотым", "злотым"),
            "accusative": ("злотый", "злотых", "злотых"),
            "instrumental": ("злотым", "злотыми", "злотыми"),
            "prepositional": ("злотом", "злотых", "злотых"),
        },
        "sub_gender": "masculine",
        "sub": {
            "nominative": ("грош", "гроша", "грошей"),
            "genitive": ("гроша", "грошей", "грошей"),
            "dative": ("грошу", "грошам", "грошам"),
            "accusative": ("грош", "гроша", "грошей"),
            "instrumental": ("грошем", "грошами", "грошами"),
            "prepositional": ("гроше", "грошах", "грошах"),
        },
    },
}
_CURRENCY_FORMS["RUB"] = _CURRENCY_FORMS["BYN"]

_PERCENT_FORMS = {
    "nominative": ("процент", "процента", "процентов"),
    "genitive": ("процента", "процентов", "процентов"),
    "dative": ("проценту", "процентам", "процентам"),
    "accusative": ("процент", "процента", "процентов"),
    "instrumental": ("процентом", "процентами", "процентами"),
    "prepositional": ("проценте", "процентах", "процентах"),
}
_HOUR_FORMS = ("час", "часа", "часов")
_MINUTE_FORMS = ("минута", "минуты", "минут")

_CURRENCY_WORDS = {
    "BYN": "белорусских рублей",
    "RUB": "российских рублей",
    "USD": "долларов",
    "EUR": "евро",
    "PLN": "польских злотых",
}
_CURRENCY_ADJECTIVES = {
    "BYN": ("белорусский", "белорусская", "белорусское", "белорусские"),
    "RUB": ("российский", "российская", "российское", "российские"),
    "USD": ("американский", "американская", "американское", "американские"),
    "EUR": ("европейский", "европейская", "европейское", "европейские"),
    "PLN": ("польский", "польская", "польское", "польские"),
}

_CASE_BY_PREPOSITION = {
    "до": "genitive", "от": "genitive", "около": "genitive", "более": "genitive",
    "менее": "genitive", "свыше": "genitive", "после": "genitive", "для": "genitive",
    "без": "genitive", "кроме": "genitive", "вместо": "genitive", "среди": "genitive",
    "у": "genitive", "из": "genitive", "порядка": "genitive",
    "на": "accusative", "за": "accusative", "в": "accusative", "во": "accusative",
    "через": "accusative", "про": "accusative", "спустя": "accusative", "по": "accusative",
    "к": "dative", "ко": "dative",
    "с": "genitive", "со": "genitive",
    "перед": "instrumental", "над": "instrumental", "под": "instrumental",
    "между": "instrumental",
    "о": "prepositional", "об": "prepositional", "при": "prepositional",
}
_TWO_WORD_PREPOSITIONS = {
    ("в", "течение"), ("в", "продолжение"), ("в", "размере"), ("в", "виде"),
    ("за", "исключением"), ("по", "сравнению"), ("в", "отношении"),
}

_FEMININE_NOUNS = {
    "операция", "операции", "операцию", "операций", "операциям", "операциями", "операциях",
    "неделя", "недели", "неделю", "недель", "неделям", "неделями", "неделях",
    "минута", "минуты", "минуту", "минут", "минутам", "минутами", "минутах",
    "секунда", "секунды", "секунду", "секунд",
    "тысяча", "тысячи", "тысячу", "тысяч",
    "копейка", "копейки", "копейку", "копеек",
    "карта", "карты", "карту", "карт",
    "комиссия", "комиссии", "комиссию", "комиссий",
    "история", "истории", "историю", "историй",
    "зарплата", "зарплаты", "зарплату", "зарплат",
    "аренда", "аренды", "аренду", "аренд",
    "сумма", "суммы", "сумму", "сумм",
    "выплата", "выплаты", "выплату", "выплат",
    "транзакция", "транзакции", "транзакцию", "транзакций",
    "сессия", "сессии", "сессию", "сессий",
    "ошибка", "ошибки", "ошибку", "ошибок",
    "заявка", "заявки", "заявку", "заявок",
    "поступление", "поступления", "поступлений",
    "списание", "списания", "списаний",
}
_MASCULINE_NOUNS = {
    "день", "дня", "дней", "дню", "днями", "днях",
    "месяц", "месяца", "месяцев", "месяцу", "месяцами", "месяцах",
    "год", "года", "лет", "году", "годом", "годах",
    "платёж", "платежа", "платежей", "платежу", "платежами", "платежах",
    "платеж", "счёт", "счёта", "счет", "счета", "счетов", "счёту", "счету",
    "счётом", "счетом", "счёте", "счете",
    "рубль", "рубля", "рублей", "рублю", "рублями", "рублях",
    "доллар", "доллара", "долларов",
    "процент", "процента", "процентов",
    "раз", "раза",
    "клиент", "клиента", "клиентов",
    "перевод", "перевода", "переводов",
    "контрагент", "контрагента", "контрагентов",
    "баланс", "баланса", "балансов",
    "лимит", "лимита", "лимитов",
    "остаток", "остатка", "остатков",
    "срок", "срока", "сроков",
    "черновик", "черновика", "черновиков",
    "документ", "документа", "документов",
    "профиль", "профиля", "профилей",
    "микрофон", "микрофона", "микрофонов",
    "голос", "голоса", "голосов",
    "ответ", "ответа", "ответов",
    "запрос", "запроса", "запросов",
}


def _plural(count, one, few, many):
    if count % 100 in range(11, 15):
        return many
    if count % 10 == 1:
        return one
    if count % 10 in (2, 3, 4):
        return few
    return many


def _is_one(count):
    return count % 10 == 1 and count % 100 != 11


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
    """Целое число прописью (0…999 999 999 999). Запасной вариант без num2words."""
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


def _ru_cardinal(value, case="nominative", gender="masculine"):
    if _num2words is not None:
        return _num2words(
            int(value),
            lang="ru",
            case=_CASE_CODES[case],
            gender=_GENDER_CODES[gender],
            animate=False,
        )
    return int_words(value, feminine=(gender == "feminine"))


def _ru_ordinal(value, case="nominative", gender="masculine"):
    if _num2words is not None:
        return _num2words(
            int(value),
            lang="ru",
            to="ordinal",
            case=_CASE_CODES[case],
            gender=_GENDER_CODES[gender],
            animate=False,
        )
    return int_words(value)


def _digit_words(digits):
    return " ".join(_DIGIT_WORDS[int(char)] for char in str(digits) if char.isdigit())


def _decimal_words(whole, fraction_text):
    fraction_text = str(fraction_text).rstrip("0")
    if not fraction_text:
        return _ru_cardinal(whole)
    fraction = int(fraction_text)
    if fraction == 0:
        return _ru_cardinal(whole)
    whole_words = _ru_cardinal(whole, gender="feminine")
    whole_noun = "целая" if _is_one(whole) else "целых"
    fraction_words = _ru_cardinal(fraction, gender="feminine")
    denominators = {
        1: ("десятая", "десятых"),
        2: ("сотая", "сотых"),
        3: ("тысячная", "тысячных"),
        4: ("десятитысячная", "десятитысячных"),
    }
    if len(fraction_text) not in denominators:
        return f"{whole_words} {whole_noun} {_digit_words(fraction_text)}"
    one, many = denominators[len(fraction_text)]
    return f"{whole_words} {whole_noun} {fraction_words} {one if _is_one(fraction) else many}"


def _noun_form(count, forms, case):
    one, few, many = forms
    if case in ("genitive", "dative", "instrumental", "prepositional"):
        return one if _is_one(count) else many
    return _plural(count, one, few, many)


def _money_words(amount, currency, case="nominative"):
    forms = _CURRENCY_FORMS.get(currency, _CURRENCY_FORMS["BYN"])
    whole = int(amount)
    cents = int((amount - whole).quantize(Decimal("0.01")) * 100)
    words = (
        f"{_ru_cardinal(whole, case, forms['gender'])} "
        f"{_noun_form(whole, forms['main'][case], case)}"
    )
    if cents:
        words += (
            f" и {_ru_cardinal(cents, case, forms['sub_gender'])} "
            f"{_noun_form(cents, forms['sub'][case], case)}"
        )
    return words


def _currency_code(token):
    normalized = token.lower().replace(".", "").replace(" ", "")
    if normalized in {"byn", "₽"} or normalized.startswith("белорусск") or normalized.startswith("бел"):
        return "BYN"
    if normalized in {"rub", "р"} or "руб" in normalized:
        return "RUB"
    if normalized in {"usd", "$"}:
        return "USD"
    if normalized in {"eur", "€"}:
        return "EUR"
    if normalized == "pln":
        return "PLN"
    return "BYN"


def _case_before(text, start):
    prefix = text[max(0, start - 64):start].lower()
    words = re.findall(r"[А-Яа-яЁё]+", prefix)
    if not words:
        return "nominative"
    if len(words) >= 2 and (words[-2], words[-1]) in _TWO_WORD_PREPOSITIONS:
        return "genitive"
    return _CASE_BY_PREPOSITION.get(words[-1], "nominative")


def _gender_of_word(word):
    lower = word.lower()
    if lower in _FEMININE_NOUNS:
        return "feminine"
    if lower in _MASCULINE_NOUNS:
        return "masculine"
    if lower.endswith(("ия", "ии", "ию")):
        return "feminine"
    if lower.endswith(("а", "я")):
        return "feminine"
    if lower.endswith(("о", "е")):
        return "neuter"
    if lower.endswith(("и", "ы")):
        return "feminine"
    return "masculine"


def _gender_after(text, end):
    match = re.match(r"\s*([А-Яа-яЁё][А-Яа-яЁё-]*)", text[end:end + 48])
    if not match:
        return "masculine"
    return _gender_of_word(match.group(1))


def _replace_dates(text):
    def date_repl(match, day_index, month_index, year_index):
        try:
            day = int(match.group(day_index))
            month = int(match.group(month_index))
            year = int(match.group(year_index))
        except (TypeError, ValueError):
            return match.group(0)
        if not 1 <= month <= 12 or not 1 <= day <= 31:
            return match.group(0)
        case = _case_before(text, match.start())
        day_words = _ru_ordinal(day, case=case, gender="neuter")
        year_words = _ru_ordinal(year, case="genitive", gender="masculine")
        return f"{day_words} {MONTHS[month - 1]} {year_words} года"

    def dotted_repl(match):
        return date_repl(match, 1, 2, 3)

    def iso_repl(match):
        return date_repl(match, 3, 2, 1)

    text = DATE_DOTTED_RE.sub(dotted_repl, text)
    text = DATE_ISO_RE.sub(iso_repl, text)
    # Некорректная дата не должна попасть в диапазоны или остаться цифрами.
    text = DATE_LIKE_RE.sub(
        lambda match: _digit_words(re.sub(r"\D", "", match.group(0))),
        text,
    )

    def day_month_repl(match):
        day = int(match.group(1))
        if not 1 <= day <= 31:
            return match.group(0)
        case = _case_before(text, match.start())
        return f"{_ru_ordinal(day, case=case, gender='neuter')} {match.group(2).lower()}"

    return DAY_MONTH_RE.sub(day_month_repl, text)


def _time_words(hours, minutes):
    words = f"{_ru_cardinal(hours)} {_plural(hours, *_HOUR_FORMS)}"
    if minutes:
        words += f" {_ru_cardinal(minutes)} {_plural(minutes, *_MINUTE_FORMS)}"
    return words


def _replace_times(text):
    text = re.sub(r"\b24\s*/\s*7\b", "двадцать четыре на семь", text)

    def repl(match):
        hours, minutes = int(match.group(1)), int(match.group(2))
        return _time_words(hours, minutes)

    return TIME_RE.sub(repl, text)


def _replace_ranges(text):
    def repl(match):
        first = int(re.sub(r"[^0-9]", "", match.group(1)))
        second = int(re.sub(r"[^0-9]", "", match.group(2)))
        return (
            f"от {_ru_cardinal(first, 'genitive')} "
            f"до {_ru_cardinal(second, 'genitive')}"
        )

    return RANGE_RE.sub(repl, text)


def _replace_prefixed_money(text):
    pattern = re.compile(
        r"([$€₽])\s*(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,](\d{1,2}))?"
    )

    def repl(match):
        fraction = f",{match.group(3)}" if match.group(3) else ""
        return f"{match.group(2)}{fraction} {match.group(1)}"

    return pattern.sub(repl, text)


def _replace_money(text):
    def repl(match):
        whole = re.sub(r"[ \u00a0]", "", match.group(1))
        fraction = match.group(2) or "0"
        case = _case_before(text, match.start())
        try:
            amount = Decimal(f"{whole}.{fraction}")
        except InvalidOperation:
            return match.group(0)
        return _money_words(amount, _currency_code(match.group(3)), case)

    return MONEY_RE.sub(repl, text)


def _replace_percents(text):
    def repl(match):
        whole = int(re.sub(r"[^0-9]", "", match.group(1)))
        fraction = match.group(2)
        case = _case_before(text, match.start())
        if fraction:
            return f"{_decimal_words(whole, fraction)} процента"
        return f"{_ru_cardinal(whole, case)} {_noun_form(whole, _PERCENT_FORMS[case], case)}"

    text = PERCENT_RE.sub(repl, text)
    return text.replace("%", " процентов")


def _replace_years(text):
    year_cases = {
        "год": "nominative",
        "году": "prepositional",
        "года": "genitive",
        "годом": "instrumental",
        "г.": "genitive",
    }

    def repl(match):
        year = int(match.group(1))
        if not 1900 <= year <= 2100:
            return match.group(0)
        word = match.group(2).lower()
        case = year_cases.get(word, "nominative")
        spoken = "года" if word == "г." else word
        return f"{_ru_ordinal(year, case=case, gender='masculine')} {spoken}"

    return YEAR_RE.sub(repl, text)


def _replace_numbers(text):
    def repl(match):
        raw = match.group(1)
        digits = re.sub(r"[ \u00a0]", "", raw)
        fraction = match.group(2)
        if fraction is not None:
            return _decimal_words(int(digits), fraction)
        if (len(digits) > 1 and digits.startswith("0")) or (
            len(digits) >= 8 and not re.search(r"[ \u00a0]", raw)
        ):
            return _digit_words(digits)
        case = _case_before(text, match.start())
        gender = _gender_after(text, match.end())
        return _ru_cardinal(int(digits), case, gender)

    return NUMBER_RE.sub(repl, text)


def _replace_currency_compounds(text):
    pattern = re.compile(
        r"\b(BYN|RUB|USD|EUR|PLN)-([А-Яа-яЁё][А-Яа-яЁё-]*)",
        re.IGNORECASE,
    )

    def repl(match):
        code = match.group(1).upper()
        word = match.group(2)
        forms = _CURRENCY_ADJECTIVES.get(code)
        if not forms:
            return match.group(0)
        gender = _gender_of_word(word)
        if gender == "feminine":
            adjective = forms[1]
        elif gender == "neuter":
            adjective = forms[2]
        elif word.lower().endswith(("и", "ы")):
            adjective = forms[3]
        else:
            adjective = forms[0]
        return f"{adjective} {word}"

    return pattern.sub(repl, text)


def _strip_markup(text):
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"__([^_]+)__", r"\1", text)
    text = re.sub(r"\*([^*\n]+)\*", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"^\s*\|?[\s:|-]+\|?\s*$", " ", text, flags=re.MULTILINE)
    text = text.replace("|", ", ")
    text = re.sub(r"^\s*#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*(?:[-*•·]|\d{1,2}[.)])\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[!✓✕]\s*", "Внимание: ", text, flags=re.MULTILINE)
    text = re.sub(r"\[[ xX]?\]", " ", text)
    text = text.replace("«", " ").replace("»", " ")
    text = text.replace("\"", " ").replace("'", " ")
    text = text.replace("“", " ").replace("”", " ").replace("„", " ")
    text = re.sub(r"[()\[\]{}]", ", ", text)
    text = text.replace("&", " и ")
    text = text.replace("№", " номер ")
    text = re.sub(r"[*#]+", " ", text)
    text = re.sub(r"\s*[\r\n]+\s*", ". ", text)
    return text


def _expand_abbreviations(text):
    for short, spoken in _LETTER_WORDS.items():
        text = re.sub(
            rf"(?<![А-Яа-яЁёA-Za-z]){re.escape(short)}(?![А-Яа-яЁёA-Za-z])",
            spoken,
            text,
            flags=re.IGNORECASE,
        )
    text = re.sub(r"ИИ-помощник", "помощник с искусственным интеллектом", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<![А-Яа-яЁёA-Za-z])ИИ(?![А-Яа-яЁёA-Za-z])", "искусственный интеллект", text)
    text = re.sub(r"\bт\.\s*е\.", "то есть", text, flags=re.IGNORECASE)
    text = re.sub(r"\bт\.\s*д\.", "так далее", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<!\w)руб\.", "рублей", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<!\w)р\.", "рублей", text, flags=re.IGNORECASE)
    return text


def _replace_currency_codes(text):
    for code, spoken in _CURRENCY_WORDS.items():
        text = re.sub(
            rf"(?<![A-Za-zА-Яа-яЁё]){code}(?![A-Za-zА-Яа-яЁё])",
            spoken,
            text,
            flags=re.IGNORECASE,
        )
    return text


def _replace_latin(text):
    def repl(match):
        word = match.group(0)
        lower = word.lower()
        if lower in _LATIN_WORDS:
            return _LATIN_WORDS[lower]
        if word.isupper() and 2 <= len(word) <= 6:
            return " ".join(_LATIN_LETTERS.get(char, char) for char in word)
        return " "

    return re.sub(r"[A-Za-z]+", repl, text)


def _cleanup_punctuation(text):
    text = text.replace("\u00a0", " ")
    text = re.sub(r"\s*[—–]\s*", ", ", text)
    text = re.sub(r"\s+-\s+", ", ", text)
    text = re.sub(r"\s*/\s*", ", ", text)
    text = re.sub(r"[@#$€₽^&*=<>~_`\\|]", " ", text)
    text = re.sub(r"(?<=\d)[.,](?=\d)", " ", text)
    text = re.sub(r"\.{2,}", "…", text)
    text = re.sub(r"\s+([,.;:!?…])", r"\1", text)
    text = re.sub(r"([,;:])\s*([.!?…])", r"\2", text)
    text = re.sub(r"([.!?…])\s*[,;:]+", r"\1", text)
    text = re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip(" ,;:")


_ALLOWED_RE = re.compile(r"[^А-Яа-яЁё .,!?:;…\-]")


def _sanitize(text):
    text = _ALLOWED_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([,.;:!?…])", r"\1", text)
    text = re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", text)
    text = re.sub(r"([!?…])\1+", r"\1", text)
    text = re.sub(r"\.{2,}", "…", text)
    text = text.strip(" ,;:-")
    if not re.search(r"[А-Яа-яЁё]", text):
        return ""
    if text[0].islower():
        text = text[0].upper() + text[1:]
    if text[-1] not in ".!?…":
        text += "."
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
    text = _replace_currency_compounds(text)
    text = PAYMENT_ID_RE.sub("номер платежа на экране", text)
    text = IBAN_RE.sub("номер счёта на экране", text)
    text = COUNTERPARTY_ID_RE.sub(" ", text)
    text = REFERENCE_RE.sub("номер на экране", text)
    text = re.sub(r"\b(плат[её]ж\w*)\s+номер платежа на экране", r"\1", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(сч[её]т\w*)\s+номер сч[её]та на экране", r"\1", text, flags=re.IGNORECASE)
    text = _replace_dates(text)
    text = _replace_times(text)
    text = _replace_ranges(text)
    text = re.sub(r"(?<![\d.,])-\s*(?=\d)", "минус ", text)
    text = _replace_prefixed_money(text)
    text = _replace_money(text)
    text = _replace_percents(text)
    text = _replace_years(text)
    text = _replace_numbers(text)
    text = _expand_abbreviations(text)
    text = _replace_currency_codes(text)
    text = _replace_latin(text)
    text = _cleanup_punctuation(text)
    text = re.sub(r"\d+", lambda match: _digit_words(match.group()), text)
    text = _sanitize(text)
    if stress_marks:
        text = _apply_stress(text)
    else:
        text = text.replace("+", "")
    return text
