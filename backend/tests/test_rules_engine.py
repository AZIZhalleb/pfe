from app.services.rules_engine import evaluate_workflow_actions


def _action_types(category: str, urgency: str, sentiment: str) -> set[str]:
    return {
        action["action_type"]
        for action in evaluate_workflow_actions(category, urgency, sentiment)
    }


def test_neutral_commercial_feedback_requires_manual_review_only():
    assert _action_types("commercial", "basse", "neutre") == {"none"}


def test_negative_payment_feedback_gets_email_and_promo():
    assert _action_types("paiement", "basse", "négatif") == {"email", "promo"}


def test_high_priority_technical_feedback_gets_all_required_actions():
    assert _action_types("produit_technique", "haute", "négatif") == {
        "alert_call",
        "email",
        "promo",
        "sms",
    }


def test_sms_preview_requires_a_phone_number():
    actions = evaluate_workflow_actions("logistique", "basse", "négatif")
    sms = next(action for action in actions if action["action_type"] == "sms")

    assert sms["requires_phone"] is True
