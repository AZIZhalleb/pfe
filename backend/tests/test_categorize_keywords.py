import pytest

from app.services.categorize_keywords import categorize_keywords, sentiment_signal_counts


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("بربي نحب نعدى كموند", ("commercial", "basse", "neutre")),
        ("je veux commander", ("commercial", "basse", "neutre")),
        ("nheb nchri box 5g", ("produit_technique", "basse", "positif")),
    ],
)
def test_purchase_intent_is_not_a_customer_complaint(text, expected):
    assert categorize_keywords(text) == expected


def test_technical_complaint_is_negative():
    category, urgency, sentiment = categorize_keywords("La 5g ma yekhdemch depuis hier")

    assert category == "produit_technique"
    assert sentiment == "négatif"
    assert urgency in {"basse", "moyenne"}


def test_arabic_network_outage_is_technical_negative_not_thanks():
    text = "الريزو طايح.. كونيكسيون مقصوصة... حل وشكرا"
    category, urgency, sentiment = categorize_keywords(text)

    assert category == "produit_technique"
    assert sentiment == "négatif"
    assert urgency in {"moyenne", "haute"}


def test_network_outage_triggers_workflow_actions():
    from app.services.categorize import categorize_text_detail
    from app.services.rules_engine import evaluate_workflow_actions

    category, urgency, sentiment, source = categorize_text_detail(
        "الريزو طايح.. كونيكسيون مقصوصة... حل وشكرا"
    )
    assert category == "produit_technique"
    assert sentiment == "négatif"
    assert source == "keywords"

    actions = evaluate_workflow_actions(category, urgency, sentiment)
    types = {a["action_type"] for a in actions}
    assert "none" not in types
    assert "email" in types
    assert "sms" in types


def test_positive_word_does_not_match_inside_negative_word():
    positive, negative = sentiment_signal_counts("Je suis mécontent du service")

    assert positive == 0
    assert negative > 0
