"""Catégorisation : mots-clés + fusion Ollama (local) ou OpenAI (cloud) si activés."""

import re

from app.config import settings
from app.services.categorize_keywords import (
    categorize_keywords,
    looks_like_network_outage,
    sentiment_signal_counts,
)
from app.services.ollama_categorize import categorize_ollama
from app.services.openai_categorize import categorize_openai

_URG_ORDER = {"basse": 0, "moyenne": 1, "haute": 2}
_CRITICAL_CUES = (
    "urgent",
    "urgence",
    "arnaque",
    "escroquerie",
    "remboursement",
    "ma weselch",
    "mawselch",
    "ma wsalch",
    "ma yekhdemch",
    "matjawebch",
    "plainte",
    "tribunal",
    "avocat",
)


def _max_urgency(a: str, b: str) -> str:
    keys = list(_URG_ORDER.keys())
    ia = _URG_ORDER.get(a, 0)
    ib = _URG_ORDER.get(b, 0)
    return a if ia >= ib else b


def _merge_sentiment(a: str, b: str) -> str:
    """Fusion : le négatif prime ; neutre + positif → positif ; neutre + neutre → neutre."""
    if a == b:
        return a
    if a == "négatif" or b == "négatif":
        return "négatif"
    if a == "neutre" or b == "neutre":
        return "positif" if (a == "positif" or b == "positif") else "neutre"
    if a == "positif" or b == "positif":
        return "positif"
    return "neutre"


def _resolve_sentiment_conflict(kw_sent: str, ai_sent: str, text: str) -> str:
    """Arbitre les conflits IA vs mots-clés avec score local tunisien/français."""
    if kw_sent == ai_sent:
        return kw_sent
    pos, neg = sentiment_signal_counts(text)
    if pos >= neg + 1 and kw_sent == "positif":
        return "positif"
    if neg >= pos + 1 and kw_sent == "négatif":
        return "négatif"
    if kw_sent == "neutre":
        if ai_sent == "positif":
            return "positif" if pos > neg else "neutre"
        if ai_sent == "négatif":
            if neg > pos or (neg > 0 and neg >= pos):
                return "négatif"
            if pos == 0 and neg == 0:
                return "négatif"
            return "neutre"
    return _merge_sentiment(kw_sent, ai_sent)


def _is_short_ambiguous_text(text: str, kw_cat: str) -> bool:
    """Évite la surinterprétation IA sur messages très courts non explicites."""
    t = text.lower().strip()
    words = re.findall(r"\w+", t, flags=re.UNICODE)
    if len(words) > 3:
        return False
    if kw_cat != "autre":
        return False
    if any(cue in t for cue in _CRITICAL_CUES):
        return False
    return True


def _merge_category(kw_cat: str, ai_cat: str) -> str:
    if kw_cat != "autre":
        return kw_cat
    if ai_cat != "autre":
        return ai_cat
    return "autre"


def categorize_text_detail(text: str) -> tuple[str, str, str, str]:
    """
    Retourne (category, urgency, sentiment, source) avec source ∈
    ollama | openai | keywords | ollama_failed | openai_failed
    """
    kw = categorize_keywords(text)
    k_cat, k_urg, k_sent = kw
    if k_cat == "commercial":
        # Intention d'achat/commande explicite : ne pas laisser l'IA la
        # reclasser en réclamation (négatif / urgence haute).
        return k_cat, k_urg, k_sent, "keywords"
    if looks_like_network_outage(text):
        # Panne réseau/connexion : ne pas laisser Ollama transformer « شكرا »
        # de politesse en sentiment positif (sinon workflow = none).
        return "produit_technique", k_urg if k_urg != "basse" else "moyenne", "négatif", "keywords"
    if _is_short_ambiguous_text(text, k_cat):
        return k_cat, k_urg, k_sent, "keywords"

    order = (getattr(settings, "categorization_order", None) or "openai_first").strip().lower()
    if order not in ("openai_first", "ollama_first"):
        order = "openai_first"

    use_ollama = bool(getattr(settings, "use_ollama_categorization", False))
    use_openai_key = bool(
        getattr(settings, "use_openai_categorization", True) and (settings.openai_api_key or "").strip()
    )

    def _from_openai() -> tuple[str, str, str, str] | None:
        if not use_openai_key:
            return None
        ai = categorize_openai(text)
        if ai is None:
            return None
        a_cat, a_urg, a_sent = ai
        cat = _merge_category(k_cat, a_cat)
        urg = _max_urgency(k_urg, a_urg)
        sent = _resolve_sentiment_conflict(k_sent, a_sent, text)
        return cat, urg, sent, "openai"

    def _from_ollama() -> tuple[str, str, str, str] | None:
        if not use_ollama:
            return None
        oll = categorize_ollama(text)
        if oll is None:
            return None
        o_cat, o_urg, o_sent = oll
        cat = _merge_category(k_cat, o_cat)
        urg = _max_urgency(k_urg, o_urg)
        sent = _resolve_sentiment_conflict(k_sent, o_sent, text)
        return cat, urg, sent, "ollama"

    if order == "openai_first":
        r = _from_openai()
        if r is not None:
            return r
        openai_failed = use_openai_key
        r2 = _from_ollama()
        if r2 is not None:
            return r2
        if use_ollama:
            return k_cat, k_urg, k_sent, "ollama_failed"
        if openai_failed:
            return k_cat, k_urg, k_sent, "openai_failed"
        return k_cat, k_urg, k_sent, "keywords"

    r = _from_ollama()
    if r is not None:
        return r
    ollama_failed = use_ollama
    r2 = _from_openai()
    if r2 is not None:
        return r2
    if use_openai_key:
        return k_cat, k_urg, k_sent, "openai_failed"
    if ollama_failed:
        return k_cat, k_urg, k_sent, "ollama_failed"
    return k_cat, k_urg, k_sent, "keywords"
