"""Assistant chat + RAG léger sur les feedbacks de l’opérateur connecté."""

from __future__ import annotations

import logging
import re
from urllib.parse import urljoin

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Feedback

logger = logging.getLogger(__name__)

_STOP = frozenset(
    {
        "les",
        "des",
        "une",
        "uns",
        "aux",
        "par",
        "pour",
        "avec",
        "dans",
        "sur",
        "sous",
        "chez",
        "que",
        "qui",
        "quoi",
        "dont",
        "est",
        "sont",
        "avoir",
        "être",
        "fait",
        "faire",
        "plus",
        "moins",
        "très",
        "tres",
        "tout",
        "tous",
        "toute",
        "toutes",
        "cette",
        "cet",
        "ces",
        "mon",
        "ton",
        "son",
        "mes",
        "tes",
        "ses",
        "nos",
        "vos",
        "leur",
        "leurs",
        "comment",
        "combien",
        "quel",
        "quelle",
        "quels",
        "quelles",
        "donc",
        "alors",
        "aussi",
        "bien",
        "peut",
        "peux",
        "pouvez",
        "svp",
        "stp",
        "merci",
        "bonjour",
        "salut",
        "hello",
        "the",
        "and",
        "for",
        "you",
        "are",
    }
)

APP_GUIDE = """
Tu es l’assistant Orange Tunisie (app Retours clients). Réponds en français, court (4-8 phrases max).
Aide les opérateurs : scrape Facebook, catégorisation, actions SMS/e-mail/promo, historique par compte.
Utilise uniquement le contexte RAG fourni pour les chiffres / retours. Si insuffisant, dis-le.
Ne invente pas d’IDs ni de contacts.
""".strip()

_GREETING_RE = re.compile(
    r"^\s*(bonjour|bonsoir|salut|hello|hey|hi|coucou)([\s!,.?]|$)",
    re.IGNORECASE,
)


def _chat_url(base: str) -> str:
    b = (base or "").strip().rstrip("/") + "/"
    return urljoin(b, "api/chat")


def _is_simple_greeting(message: str) -> bool:
    text = (message or "").strip()
    if not text or len(text) > 48:
        return False
    return bool(_GREETING_RE.match(text))


def _wants_stats(message: str) -> bool:
    q = (message or "").lower()
    return any(
        k in q
        for k in ("combien", "nombre", "stats", "statistique", "urgence", "total", "historique")
    )


def _tokens(query: str) -> list[str]:
    raw = re.findall(r"[0-9A-Za-zÀ-ÿ_]{3,}", (query or "").lower())
    out: list[str] = []
    seen: set[str] = set()
    for t in raw:
        if t in _STOP or t in seen:
            continue
        seen.add(t)
        out.append(t)
    return out[:12]


def _score_feedback(fb: Feedback, tokens: list[str], query_l: str) -> int:
    hay = " ".join(
        [
            fb.raw_text or "",
            fb.category or "",
            fb.urgency or "",
            fb.sentiment or "",
            fb.source or "",
        ]
    ).lower()
    score = sum(2 if t in hay else 0 for t in tokens)
    if any(k in query_l for k in ("urgent", "urgence", "haute")) and (fb.urgency or "").lower() == "haute":
        score += 3
    if any(k in query_l for k in ("négatif", "negatif", "mécontent", "mecontent")) and (
        (fb.sentiment or "").lower() in {"négatif", "negatif"}
    ):
        score += 2
    if "paiement" in query_l and (fb.category or "").lower() == "paiement":
        score += 2
    if any(k in query_l for k in ("réseau", "reseau", "technique", "debit", "débit")) and (
        (fb.category or "").lower() == "produit_technique"
    ):
        score += 2
    if "facebook" in query_l and "facebook" in (fb.source or "").lower():
        score += 1
    return score


def build_operator_stats(db: Session, owner_user_id: int) -> str:
    rows = list(db.scalars(select(Feedback).where(Feedback.owner_user_id == owner_user_id)).all())
    total = len(rows)
    haute = sum(1 for f in rows if (f.urgency or "").lower() == "haute")
    negatif = sum(1 for f in rows if (f.sentiment or "").lower() in {"négatif", "negatif"})
    by_cat: dict[str, int] = {}
    for f in rows:
        c = f.category or "—"
        by_cat[c] = by_cat.get(c, 0) + 1
    top_cats = ", ".join(f"{k}={v}" for k, v in sorted(by_cat.items(), key=lambda x: -x[1])[:5]) or "—"
    return (
        f"Statistiques de VOTRE historique : total={total}, urgence_haute={haute}, "
        f"sentiment_negatif={negatif}. Top catégories : {top_cats}."
    )


def retrieve_feedback_snippets(
    db: Session,
    owner_user_id: int,
    query: str,
    *,
    limit: int = 8,
) -> list[Feedback]:
    tokens = _tokens(query)
    query_l = (query or "").lower()
    recent = list(
        db.scalars(
            select(Feedback)
            .where(Feedback.owner_user_id == owner_user_id)
            .order_by(Feedback.created_at.desc())
            .limit(100)
        ).all()
    )
    if not recent:
        return []

    if tokens:
        scored = [(_score_feedback(fb, tokens, query_l), fb) for fb in recent]
        scored = [(s, fb) for s, fb in scored if s > 0]
        scored.sort(key=lambda x: (-x[0], -(x[1].id or 0)))
        picked = [fb for _, fb in scored[:limit]]
        if picked:
            return picked

    return recent[:limit]


def format_rag_context(feedbacks: list[Feedback]) -> str:
    if not feedbacks:
        return "(Aucun retour dans votre historique pour cette question.)"
    lines: list[str] = []
    for fb in feedbacks:
        text = (fb.raw_text or "").strip().replace("\n", " ")
        if len(text) > 280:
            text = text[:277] + "…"
        lines.append(
            f"- id={fb.id} | source={fb.source} | cat={fb.category or '—'} | "
            f"urgence={fb.urgency or '—'} | sentiment={fb.sentiment or '—'} | texte={text}"
        )
    return "\n".join(lines)


def call_ollama_chat(
    *,
    system: str,
    history: list[dict[str, str]],
    user_message: str,
) -> tuple[str | None, str | None]:
    """Retourne (reply, error_kind) où error_kind ∈ {None, timeout, unreachable, empty, disabled}."""
    if not getattr(settings, "use_ollama_chat", True):
        return None, "disabled"
    base = (settings.ollama_base_url or "").strip().rstrip("/")
    model = (getattr(settings, "ollama_chat_model", None) or settings.ollama_model or "mistral").strip()
    if not base or not model:
        return None, "disabled"

    messages: list[dict[str, str]] = [{"role": "system", "content": system}]
    for item in history[-6:]:
        role = item.get("role")
        content = (item.get("content") or "").strip()
        if role in {"user", "assistant"} and content:
            messages.append({"role": role, "content": content[:1500]})
    messages.append({"role": "user", "content": user_message.strip()[:1500]})

    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": 0.2,
            "num_predict": 220,
        },
    }
    try:
        r = httpx.post(
            _chat_url(base),
            json=payload,
            timeout=httpx.Timeout(connect=5.0, read=180.0, write=30.0, pool=5.0),
        )
        r.raise_for_status()
        data = r.json()
        content = (data.get("message") or {}).get("content")
        if isinstance(content, str) and content.strip():
            return content.strip(), None
        logger.warning("Ollama chat sans content : %s", str(data)[:300])
        return None, "empty"
    except httpx.TimeoutException as e:
        logger.warning("Ollama chat timeout : %s", e)
        return None, "timeout"
    except httpx.HTTPError as e:
        logger.warning("Ollama chat HTTP : %s", e)
        return None, "unreachable"
    except (KeyError, TypeError, ValueError) as e:
        logger.warning("Ollama chat réponse invalide : %s", e)
        return None, "empty"


def fallback_reply(*, stats: str, context: str, question: str, reason: str | None = None) -> str:
    if reason == "timeout":
        intro = (
            "Ollama met trop de temps à répondre (modèle local lent). "
            "Voici une réponse immédiate basée sur votre historique (RAG)."
        )
    elif reason == "unreachable":
        intro = (
            "Ollama n’est pas joignable pour le moment. "
            "Voici une réponse basée sur votre historique (RAG)."
        )
    else:
        intro = "Réponse basée sur votre historique (RAG)."
    tip = (
        "Astuce : laissez Ollama démarré (`ollama serve`). "
        "Pour aller plus vite : `ollama pull llama3.2:1b` puis `OLLAMA_CHAT_MODEL=llama3.2:1b`."
    )
    return (
        f"{intro}\n\n"
        f"{stats}\n\n"
        f"Extraits pour « {question.strip()[:120]} » :\n"
        f"{context}\n\n"
        f"{tip}"
    )


def answer_operator_chat(
    db: Session,
    *,
    owner_user_id: int,
    message: str,
    history: list[dict[str, str]] | None = None,
) -> tuple[str, int, str, list[str]]:
    """Retourne (reply, sources_used, model_name, previews)."""
    stats = build_operator_stats(db, owner_user_id)
    snippets = retrieve_feedback_snippets(db, owner_user_id, message, limit=5)
    context = format_rag_context(snippets)
    previews: list[str] = []
    for fb in snippets[:5]:
        t = (fb.raw_text or "").strip().replace("\n", " ")
        if len(t) > 90:
            t = t[:87] + "…"
        previews.append(f"#{fb.id} · {fb.urgency or '—'} · {t}")

    model_name = (getattr(settings, "ollama_chat_model", None) or settings.ollama_model or "mistral").strip()

    # Salutations : réponse immédiate (pas d’attente Ollama).
    if _is_simple_greeting(message):
        reply = (
            "Bonjour ! Je suis l’assistant Orange Tunisie.\n\n"
            f"{stats}\n\n"
            "Exemples : « Combien d’urgences hautes ai-je ? », "
            "« Comment scraper un post Facebook ? »."
        )
        return reply, len(snippets), "local-fast", previews

    # Questions stats : réponse RAG immédiate (Ollama optionnel, non bloquant trop longtemps).
    if _wants_stats(message) and not (message or "").lower().strip().startswith("comment"):
        fast = (
            f"Voici ce que je vois dans votre historique :\n\n{stats}\n\n"
            "Demandez un détail (catégorie, sentiment) ou comment utiliser une fonction de l’app."
        )
        system = f"{APP_GUIDE}\n\nContexte :\n{stats}\nRéponds brièvement avec ces stats."
        ollama_reply, err = call_ollama_chat(
            system=system,
            history=history or [],
            user_message=message,
        )
        if ollama_reply:
            return ollama_reply, len(snippets), model_name, previews
        return fast, len(snippets), "local-fast", previews

    system = f"{APP_GUIDE}\n\n=== RAG ===\n{stats}\n{context}\n=== FIN ==="
    reply, err = call_ollama_chat(system=system, history=history or [], user_message=message)
    if reply:
        return reply, len(snippets), model_name, previews
    return (
        fallback_reply(stats=stats, context=context, question=message, reason=err),
        len(snippets),
        "fallback",
        previews,
    )
