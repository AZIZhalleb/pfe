"""Catégorisation via Ollama (ex. Mistral 7B en local) — JSON structuré."""

from __future__ import annotations

import json
import logging
import re
from urllib.parse import urljoin

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

ALLOWED_CATEGORY = frozenset(
    {"paiement", "logistique", "produit_technique", "relation_client", "commercial", "autre"}
)
ALLOWED_URGENCY = frozenset({"basse", "moyenne", "haute"})
ALLOWED_SENTIMENT = frozenset({"positif", "neutre", "négatif"})


def _chat_url(base: str) -> str:
    b = (base or "").strip().rstrip("/") + "/"
    return urljoin(b, "api/chat")


def categorize_ollama(text: str) -> tuple[str, str, str] | None:
    if not getattr(settings, "use_ollama_categorization", False):
        return None

    base = (settings.ollama_base_url or "").strip().rstrip("/")
    model = (settings.ollama_model or "mistral").strip()
    if not base or not model:
        return None

    system = (
        "Tu analyses des messages clients (français, arabe, dialecte tunisien tounsia, et Arabizi). "
        "Réponds UNIQUEMENT avec un JSON, "
        "clés : category, urgency, sentiment (sans markdown).\n"
        "- category : une parmi paiement, logistique, produit_technique, relation_client, commercial, autre. "
        "Réseau/ريزو, connexion/كونيكسيون طايح أو مقصوصة → produit_technique. "
        "Une simple demande d'achat / de commande / d'abonnement sans réclamation (ex. « نحب نعدى كموند », "
        "« nheb nchri », « je veux commander ») → commercial (urgency basse, sentiment neutre).\n"
        "- urgency : basse | moyenne | haute. Une réclamation, colère, retard grave, menace ou demande "
        "impérative → moyenne ou haute. Un simple renseignement sans tension → basse.\n"
        "- sentiment : positif | neutre | négatif. Mécontentement, panne, coupure, colère, arnaque "
        "→ négatif. Un « شكرا » / « merci » en fin de réclamation n'est PAS un avis positif.\n"
        "- Le message peut mélanger français + tunisien + arabizi (ex: 3lech, chnia, mouch, barcha, yesser, "
        "matousselnich, ma weselch). Interprète le sens local tunisien avant de classifier.\n"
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
        'Message: "الريزو طايح كونيكسيون مقصوصة حل وشكرا" -> {"category":"produit_technique","urgency":"moyenne","sentiment":"négatif"}\n'
        'Message: "Orange debit extremement faible aucune connexion Internet" -> '
        '{"category":"produit_technique","urgency":"haute","sentiment":"négatif"}'
    )
    user = f"{few_shot}\n\nMessage client :\n{text.strip()[:8000]}"

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": False,
        "format": "json",
    }

    last_err: Exception | None = None
    for attempt in range(2):
        try:
            r = httpx.post(_chat_url(base), json=payload, timeout=120.0)
            r.raise_for_status()
            data = r.json()
            raw = data.get("message", {}).get("content")
            if not raw:
                logger.warning("Ollama réponse sans message.content : %s", str(data)[:300])
                return None
            if isinstance(raw, str):
                cleaned = raw.strip()
                if cleaned.startswith("```"):
                    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
                    cleaned = re.sub(r"\s*```$", "", cleaned)
                obj = json.loads(cleaned)
            else:
                obj = raw
            if not isinstance(obj, dict):
                return None
            cat = str(obj.get("category", "autre")).strip().lower()
            urg = str(obj.get("urgency", "basse")).strip().lower()
            sent = str(obj.get("sentiment", "neutre")).strip().lower()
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
            last_err = e
            logger.warning("Ollama HTTP %s (essai %s) : %s", e.response.status_code, attempt + 1, body or e)
        except httpx.HTTPError as e:
            last_err = e
            logger.warning("Ollama requête (essai %s) : %s", attempt + 1, e)
        except (KeyError, json.JSONDecodeError, ValueError, TypeError) as e:
            last_err = e
            logger.warning("Ollama réponse invalide (essai %s) : %s", attempt + 1, e)
            break
    if last_err is not None:
        logger.warning("Ollama échec définitif : %s", last_err)
    return None
