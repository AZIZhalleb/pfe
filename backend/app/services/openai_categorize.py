"""Catégorisation via OpenAI (JSON structuré) — optionnel si OPENAI_API_KEY est définie."""

from __future__ import annotations

import json
import logging

import httpx

logger = logging.getLogger(__name__)

from app.config import settings

ALLOWED_CATEGORY = frozenset(
    {"paiement", "logistique", "produit_technique", "relation_client", "commercial", "autre"}
)
ALLOWED_URGENCY = frozenset({"basse", "moyenne", "haute"})
ALLOWED_SENTIMENT = frozenset({"positif", "neutre", "négatif"})


def categorize_openai(text: str) -> tuple[str, str, str] | None:
    key = (settings.openai_api_key or "").strip()
    if not key:
        return None

    model = (settings.openai_model or "gpt-4o-mini").strip()
    system = (
        "Tu analyses des messages clients (français, arabe, dialecte tunisien tounsia, et Arabizi). "
        "Réponds UNIQUEMENT avec un JSON, "
        "clés : category, urgency, sentiment (sans markdown).\n"
        "- category : une parmi paiement, logistique, produit_technique, relation_client, commercial, autre. "
        "Réseau mobile (4G/5G), Wi‑Fi, débit, connexion instable, ريزو طايح, كونيكسيون مقصوصة → produit_technique (pas paiement). "
        "Une simple demande d'achat / de commande / d'abonnement sans réclamation (ex. « نحب نعدى كموند », "
        "« nheb nchri », « je veux commander ») → commercial (urgency basse, sentiment neutre).\n"
        "- urgency : basse | moyenne | haute. Une réclamation, colère, retard grave, menace ou demande "
        "impérative → moyenne ou haute. Un simple renseignement sans tension → basse.\n"
        "- sentiment : positif | neutre | négatif. Mécontentement, panne, coupure, colère, arnaque "
        "→ négatif. Un « شكرا » / « merci » en fin de réclamation n'est PAS un avis positif.\n"
        "- Le message peut mélanger français + tunisien + arabizi. Interprète le sens local tunisien avant classification.\n"
        "Sois réaliste : un client furieux ou une plainte sérieuse ne doit pas être classée neutre/basse "
        "sans bonne raison."
    )
    few_shot = (
        'Exemples:\n'
        'Message: "yaatikom saha service top" -> {"category":"relation_client","urgency":"basse","sentiment":"positif"}\n'
        'Message: "commande ma weselch baad 10 jours, brabi hal" -> {"category":"logistique","urgency":"haute","sentiment":"négatif"}\n'
        'Message: "nheb nakhles b carte ama paiement yrefused" -> {"category":"paiement","urgency":"moyenne","sentiment":"négatif"}\n'
        'Message: "app mte3kom mriguel barcha, bravo" -> {"category":"produit_technique","urgency":"basse","sentiment":"positif"}\n'
        'Message: "بربي نحب نعدى كموند" -> {"category":"commercial","urgency":"basse","sentiment":"neutre"}\n'
        'Message: "الريزو طايح كونيكسيون مقصوصة حل وشكرا" -> {"category":"produit_technique","urgency":"moyenne","sentiment":"négatif"}'
    )
    user = f"{few_shot}\n\nMessage client :\n{text.strip()[:8000]}"

    try:
        r = httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            timeout=60.0,
        )
        r.raise_for_status()
        data = r.json()
        raw = data["choices"][0]["message"]["content"]
        obj = json.loads(raw)
        cat = str(obj.get("category", "autre")).strip().lower()
        urg = str(obj.get("urgency", "basse")).strip().lower()
        sent = str(obj.get("sentiment", "neutre")).strip().lower()
        # Variantes sans accent renvoyées par le modèle
        if sent in ("negatif", "negative"):
            sent = "négatif"
        if urg in ("haut", "high"):
            urg = "haute"
        if urg in ("moyen", "medium"):
            urg = "moyenne"
        if urg in ("bas", "low"):
            urg = "basse"
        if cat not in ALLOWED_CATEGORY:
            cat = "autre"
        if urg not in ALLOWED_URGENCY:
            urg = "basse"
        if sent not in ALLOWED_SENTIMENT:
            sent = "neutre"
        return cat, urg, sent
    except httpx.HTTPStatusError as e:
        body = ""
        try:
            body = (e.response.text or "")[:500]
        except Exception:
            pass
        logger.warning("OpenAI HTTP %s : %s", e.response.status_code, body or e)
        return None
    except httpx.HTTPError as e:
        logger.warning("OpenAI requête : %s", e)
        return None
    except (KeyError, json.JSONDecodeError, ValueError) as e:
        logger.warning("OpenAI réponse invalide : %s", e)
        return None
