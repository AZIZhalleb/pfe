import pytest

from app.config import settings
from app.models import Feedback
from app.services.categorize import categorize_text_detail
from app.services.categorize_keywords import categorize_keywords
from app.services.notifications import normalize_tunisia_mobile
from app.services.workflow_dispatch import (
    run_dispatch_actions_on_feedback,
    status_from_delivery_detail,
)


@pytest.mark.parametrize(
    ("text", "category", "urgency", "sentiment"),
    [
        ("Ma facture contient un prélèvement incorrect", "paiement", "basse", "neutre"),
        ("Ma commande pas arrivée après une semaine", "logistique", "moyenne", "négatif"),
        ("Service client sans réponse", "relation_client", "moyenne", "négatif"),
        ("Merci beaucoup pour votre excellent service", "autre", "basse", "positif"),
        ("C'est une arnaque, je vais porter plainte", "autre", "haute", "négatif"),
    ],
)
def test_keyword_categories_cover_main_business_cases(text, category, urgency, sentiment):
    assert categorize_keywords(text) == (category, urgency, sentiment)


def test_commercial_intent_short_circuits_ai(monkeypatch):
    monkeypatch.setattr(settings, "use_openai_categorization", True)
    monkeypatch.setattr(settings, "openai_api_key", "test-key")
    monkeypatch.setattr(
        "app.services.categorize.categorize_openai",
        lambda _: pytest.fail("OpenAI must not run for explicit commercial intent"),
    )

    assert categorize_text_detail("بربي نحب نعدى كموند") == (
        "commercial",
        "basse",
        "neutre",
        "keywords",
    )


def test_openai_fallbacks_to_ollama_when_openai_fails(monkeypatch):
    monkeypatch.setattr(settings, "use_openai_categorization", True)
    monkeypatch.setattr(settings, "openai_api_key", "test-key")
    monkeypatch.setattr(settings, "use_ollama_categorization", True)
    monkeypatch.setattr(settings, "categorization_order", "openai_first")
    monkeypatch.setattr("app.services.categorize.categorize_openai", lambda _: None)
    monkeypatch.setattr(
        "app.services.categorize.categorize_ollama",
        lambda _: ("autre", "moyenne", "négatif"),
    )

    assert categorize_text_detail("Je cherche une offre adaptée pour ma famille") == (
        "autre",
        "moyenne",
        "négatif",
        "ollama",
    )


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("91234567", "+21691234567"),
        ("+216 91 234 567", "+21691234567"),
        ("0021691234567", "+21691234567"),
        ("21691234567", "+21691234567"),
    ],
)
def test_tunisian_mobile_normalization(raw, normalized):
    assert normalize_tunisia_mobile(raw) == (normalized, None)


@pytest.mark.parametrize("raw", ["", "123", "+21671234567"])
def test_invalid_tunisian_mobile_is_rejected(raw):
    normalized, error = normalize_tunisia_mobile(raw)

    assert normalized is None
    assert error


@pytest.mark.parametrize(
    ("detail", "status"),
    [
        ("SMS d’excuse (simulation)", "simulated"),
        ("SMS transmis a Vonage vers +21691234567", "submitted"),
        ("Échec envoi SMTP", "failed"),
        ("Alerte créée", "processed"),
    ],
)
def test_dispatch_status_is_derived_from_delivery_detail(detail, status):
    assert status_from_delivery_detail(detail) == status


def test_dispatch_requires_customer_contact_details(monkeypatch):
    monkeypatch.setattr(settings, "smtp_to", "")
    monkeypatch.setattr(settings, "sms_default_to", "")
    feedback = Feedback(id=1, source="test", raw_text="test")

    results = run_dispatch_actions_on_feedback(
        feedback,
        [{"action_type": "email"}, {"action_type": "sms"}, {"action_type": "promo"}],
    )

    assert [result.status for result in results] == [
        "missing_input",
        "missing_input",
        "missing_input",
    ]
