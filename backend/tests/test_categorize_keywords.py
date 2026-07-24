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


def test_positive_word_does_not_match_inside_negative_word():
    positive, negative = sentiment_signal_counts("Je suis mécontent du service")

    assert positive == 0
    assert negative > 0
