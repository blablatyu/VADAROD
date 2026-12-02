"""Локальные вопросы и инструкции для банковских сценариев."""

import json
import re
from functools import lru_cache

from django.conf import settings


def _key(text):
    return " ".join(re.findall(r"\w+", text.casefold().replace("ё", "е")))


@lru_cache(maxsize=1)
def _articles():
    articles = json.loads((settings.BASE_DIR / "data" / "agent_knowledge.json").read_text(encoding="utf-8"))
    return {article["intent"]: article for article in articles}


@lru_cache(maxsize=1)
def _question_index():
    return {_key(question): intent for intent, article in _articles().items() for question in article["questions"]}


def match(text):
    return _question_index().get(_key(text))


def answer(intent):
    return _articles()[intent]["answer"]


def planner_guide():
    return "\n".join(
        f"{intent}. Источник: {article['source']}. {article['instructions']}"
        for intent, article in _articles().items() if "answer" not in article
    )
