from app.models import Feedback
from app.services.chat_rag import (
    answer_operator_chat,
    format_rag_context,
    retrieve_feedback_snippets,
)


def test_retrieve_feedback_snippets_prefers_keyword_matches(client, db_session):
    owner_id = client.get("/auth/me").json()["id"]
    db_session.add_all(
        [
            Feedback(
                owner_user_id=owner_id,
                source="facebook_selenium",
                raw_text="Le débit internet est très faible à Tunis",
                category="produit_technique",
                urgency="haute",
                sentiment="négatif",
            ),
            Feedback(
                owner_user_id=owner_id,
                source="formulaire",
                raw_text="Merci pour le service excellent",
                category="relation_client",
                urgency="basse",
                sentiment="positif",
            ),
        ]
    )
    db_session.commit()

    rows = retrieve_feedback_snippets(db_session, owner_id, "urgence réseau débit")
    assert rows
    assert "débit" in (rows[0].raw_text or "").lower() or rows[0].category == "produit_technique"
    ctx = format_rag_context(rows)
    assert "id=" in ctx


def test_chat_endpoint_returns_rag_reply_even_without_ollama(client, db_session, monkeypatch):
    owner_id = client.get("/auth/me").json()["id"]
    db_session.add(
        Feedback(
            owner_user_id=owner_id,
            source="test",
            raw_text="Paiement carte refusé plusieurs fois",
            category="paiement",
            urgency="haute",
            sentiment="négatif",
        )
    )
    db_session.commit()
    monkeypatch.setattr("app.services.chat_rag.call_ollama_chat", lambda **_: (None, "unreachable"))

    response = client.post(
        "/chat",
        json={"message": "Quels retours paiement urgents ai-je ?", "history": []},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["sources_used"] >= 1
    assert "paiement" in payload["reply"].lower() or payload["rag_previews"]
    assert payload["model"] in {"fallback", "mistral"} or payload["reply"]


def test_greeting_is_instant_without_ollama(db_session, monkeypatch):
    called = {"n": 0}

    def _fake_ollama(**_):
        called["n"] += 1
        return "ne doit pas être appelé", None

    monkeypatch.setattr("app.services.chat_rag.call_ollama_chat", _fake_ollama)
    reply, _sources, model, _ = answer_operator_chat(
        db_session,
        owner_user_id=999999,
        message="bonjour",
        history=[],
    )
    assert "Bonjour" in reply
    assert model == "local-fast"
    assert called["n"] == 0


def test_answer_operator_chat_uses_ollama_when_available(db_session, monkeypatch):
    monkeypatch.setattr(
        "app.services.chat_rag.call_ollama_chat",
        lambda **_: ("Vous avez 1 retour paiement urgent.", None),
    )
    reply, sources, model, _ = answer_operator_chat(
        db_session,
        owner_user_id=999999,
        message="Comment scraper un post Facebook ?",
        history=[],
    )
    assert reply == "Vous avez 1 retour paiement urgent."
    assert sources == 0
    assert model
