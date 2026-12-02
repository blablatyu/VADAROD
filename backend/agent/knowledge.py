"""Локальные вопросы и инструкции для банковских сценариев."""

import json
import re
from functools import lru_cache

from django.conf import settings

# Нечёткое сопоставление включаем только для справочных ответов. Сценарные статьи
# (баланс, платежи, контакты) должны находиться по точному запросу или через parser.
_FUZZY_INTENTS = ("BANK_FAQ", "UNP", "BIC", "SAFETY", "FEES", "HELP")
_SKIP_WORDS = {
    "а", "без", "бы", "был", "была", "были", "в", "во", "вот", "все", "где", "да",
    "для", "до", "его", "ее", "если", "есть", "еще", "же", "за", "здесь", "и", "из",
    "или", "как", "какая", "какие", "какой", "когда", "кто", "ли", "мне", "можно",
    "мой", "моя", "мои", "на", "надо", "нам", "нас", "не", "но", "ну", "о", "об",
    "он", "она", "они", "от", "по", "под", "при", "про", "с", "со", "так", "такое",
    "там", "то", "ты", "у", "уже", "что", "чтобы", "это", "я", "подскажи", "скажи",
    "объясни", "расскажи", "покажи", "значит", "означает",
}
_WORD_RE = re.compile(r"[a-zа-я0-9]+")
_SUFFIXES = (
    "ами", "ями", "ого", "ому", "ыми", "ими", "ей", "ой", "ом", "ем",
    "ах", "ях", "ый", "ий", "ая", "яя", "ое", "ее", "ые", "ие", "ую", "юю",
    "а", "я", "у", "ю", "ы", "и", "е", "о",
)


def _key(text):
    return " ".join(_WORD_RE.findall(text.casefold().replace("ё", "е")))


def _stem(word):
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[:-len(suffix)]
    return word


def _tokens(text):
    normalized = text.casefold().replace("ё", "е")
    return {
        _stem(word)
        for word in _WORD_RE.findall(normalized)
        if len(word) > 2 and word not in _SKIP_WORDS
    }


@lru_cache(maxsize=1)
def _articles():
    articles = json.loads((settings.BASE_DIR / "data" / "agent_knowledge.json").read_text(encoding="utf-8"))
    return {article["intent"]: article for article in articles}


@lru_cache(maxsize=1)
def _question_index():
    return {_key(question): intent for intent, article in _articles().items() for question in article["questions"]}


def match(text):
    """Точное совпадение, затем осторожное совпадение по словам для справочных вопросов."""
    exact = _question_index().get(_key(text))
    if exact:
        return exact
    tokens = _tokens(text)
    if not tokens:
        return None
    best = None
    best_score = 0.0
    for intent in _FUZZY_INTENTS:
        article = _articles().get(intent)
        if not article or "answer" not in article:
            continue
        for question in article["questions"]:
            question_tokens = _tokens(question)
            if not question_tokens:
                continue
            common = question_tokens & tokens
            if not common:
                continue
            question_coverage = len(common) / len(question_tokens)
            text_coverage = len(common) / len(tokens)
            if question_coverage < 0.75 or text_coverage < 0.5:
                continue
            score = question_coverage + text_coverage
            if score > best_score:
                best = intent
                best_score = score
    return best


def has_answer(intent):
    return "answer" in (_articles().get(intent) or {})


def answer(intent):
    return _articles()[intent]["answer"]


def planner_guide():
    """Описание всех интентов, включая справочные статьи с готовым ответом."""
    lines = []
    for intent, article in _articles().items():
        line = f"{intent}. Источник: {article['source']}. {article['instructions']}"
        if "answer" in article:
            line += " Примеры: " + "; ".join(article["questions"][:3]) + "."
        lines.append(line)
    return "\n".join(lines)
