import httpx
import pytest

from app.config import settings
from app.models import Feedback
from app.services.notifications import (
    send_excuse_email_if_configured,
    send_excuse_sms_if_configured,
    send_promo_email_if_configured,
)
from app.services.ollama_categorize import _chat_url, categorize_ollama
from app.services.openai_categorize import categorize_openai
from app.services.workflow_dispatch import run_dispatch_actions_on_feedback


class FakeResponse:
    def __init__(self, payload, status_code=200, text=""):
        self.payload = payload
        self.status_code = status_code
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            request = httpx.Request("POST", "https://example.test")
            response = httpx.Response(self.status_code, request=request, text=self.text)
            raise httpx.HTTPStatusError("error", request=request, response=response)

    def json(self):
        return self.payload


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (
            {"choices": [{"message": {"content": '{"category":"paiement","urgency":"high","sentiment":"negative"}'}}]},
            ("paiement", "haute", "négatif"),
        ),
        (
            {"choices": [{"message": {"content": '{"category":"unknown","urgency":"bad","sentiment":"bad"}'}}]},
            ("autre", "basse", "neutre"),
        ),
    ],
)
def test_openai_response_is_normalized(monkeypatch, payload, expected):
    monkeypatch.setattr(settings, "openai_api_key", "test-key")
    monkeypatch.setattr("app.services.openai_categorize.httpx.post", lambda *_, **__: FakeResponse(payload))

    assert categorize_openai("message test") == expected


def test_openai_missing_key_or_http_error_returns_none(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "")
    assert categorize_openai("test") is None

    monkeypatch.setattr(settings, "openai_api_key", "test-key")
    monkeypatch.setattr(
        "app.services.openai_categorize.httpx.post",
        lambda *_, **__: FakeResponse({}, status_code=503),
    )
    assert categorize_openai("test") is None


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        ("http://localhost:11434", "http://localhost:11434/api/chat"),
        ("http://localhost:11434/", "http://localhost:11434/api/chat"),
    ],
)
def test_ollama_chat_url(base, expected):
    assert _chat_url(base) == expected


def test_ollama_response_is_normalized(monkeypatch):
    monkeypatch.setattr(settings, "use_ollama_categorization", True)
    monkeypatch.setattr(settings, "ollama_base_url", "http://ollama.test")
    monkeypatch.setattr(settings, "ollama_model", "mistral")
    monkeypatch.setattr(
        "app.services.ollama_categorize.httpx.post",
        lambda *_, **__: FakeResponse(
            {"message": {"content": '{"category":"commercial","urgency":"low","sentiment":"neutral"}'}}
        ),
    )

    assert categorize_ollama("commande") == ("commercial", "basse", "neutre")


def test_ollama_invalid_content_returns_none(monkeypatch):
    monkeypatch.setattr(settings, "use_ollama_categorization", True)
    monkeypatch.setattr(settings, "ollama_base_url", "http://ollama.test")
    monkeypatch.setattr(settings, "ollama_model", "mistral")
    monkeypatch.setattr(
        "app.services.ollama_categorize.httpx.post",
        lambda *_, **__: FakeResponse({"message": {"content": "not-json"}}),
    )

    assert categorize_ollama("commande") is None


def test_email_helpers_use_simulation_when_smtp_is_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "")
    monkeypatch.setattr(settings, "smtp_to", "")
    feedback = Feedback(id=5, source="test", raw_text="Message", customer_email=None)

    assert "Modèle d’e-mail" in send_excuse_email_if_configured(feedback)
    assert "Code promo généré PROMO-TEST" in send_promo_email_if_configured(
        feedback, "PROMO-TEST", 10
    )


def test_email_helpers_send_through_mocked_smtp(monkeypatch):
    sent_messages = []

    class FakeSMTP:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def starttls(self):
            return None

        def login(self, *_args):
            return None

        def sendmail(self, sender, recipients, message):
            sent_messages.append((sender, recipients, message))

    monkeypatch.setattr(settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(settings, "smtp_user", "sender@test.local")
    monkeypatch.setattr(settings, "smtp_password", "secret")
    monkeypatch.setattr(settings, "smtp_from", "sender@test.local")
    monkeypatch.setattr(settings, "smtp_to", "")
    monkeypatch.setattr("app.services.notifications.smtplib.SMTP", FakeSMTP)
    feedback = Feedback(
        id=5,
        source="test",
        raw_text="Message",
        customer_email="client@example.com",
    )

    assert "envoyé par SMTP" in send_excuse_email_if_configured(feedback)
    assert "E-mail promo envoyé" in send_promo_email_if_configured(
        feedback, "PROMO-TEST", 10
    )
    assert len(sent_messages) == 2


def test_email_helper_returns_manual_follow_up_on_smtp_error(monkeypatch):
    class BrokenSMTP:
        def __init__(self, *_args, **_kwargs):
            raise OSError("offline")

    monkeypatch.setattr(settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(settings, "smtp_to", "client@example.com")
    monkeypatch.setattr("app.services.notifications.smtplib.SMTP", BrokenSMTP)

    result = send_excuse_email_if_configured(
        Feedback(id=5, source="test", raw_text="Message")
    )

    assert "Échec envoi SMTP" in result


def test_sms_validation_and_simulation_paths(monkeypatch):
    feedback = Feedback(id=5, source="test", raw_text="Message", customer_phone="91234567")
    monkeypatch.setattr(settings, "sms_enabled", False)
    assert "simulation" in send_excuse_sms_if_configured(feedback).lower()

    monkeypatch.setattr(settings, "sms_enabled", True)
    monkeypatch.setattr(settings, "sms_provider", "other")
    assert "non supporté" in send_excuse_sms_if_configured(feedback)

    monkeypatch.setattr(settings, "sms_provider", "vonage")
    monkeypatch.setattr(settings, "vonage_api_key", "")
    monkeypatch.setattr(settings, "vonage_api_secret", "")
    assert "simulation" in send_excuse_sms_if_configured(feedback).lower()


def test_sms_vonage_success_uses_mocked_http_client(monkeypatch):
    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, *_args, **_kwargs):
            return FakeResponse(
                {"messages": [{"status": "0", "network": "60503", "message-id": "abc"}]}
            )

    monkeypatch.setattr(settings, "sms_enabled", True)
    monkeypatch.setattr(settings, "sms_provider", "vonage")
    monkeypatch.setattr(settings, "vonage_api_key", "key")
    monkeypatch.setattr(settings, "vonage_api_secret", "secret")
    monkeypatch.setattr(settings, "vonage_from", "OrangeTN")
    monkeypatch.setattr("app.services.notifications.httpx.Client", FakeClient)
    feedback = Feedback(id=5, source="test", raw_text="Message", customer_phone="91234567")

    result = send_excuse_sms_if_configured(feedback)

    assert "SMS transmis a Vonage" in result
    assert "id abc" in result


def test_sms_vonage_error_response_is_reported(monkeypatch):
    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, *_args, **_kwargs):
            return FakeResponse(
                {"messages": [{"error-text": "insufficient credit"}]}, status_code=401
            )

    monkeypatch.setattr(settings, "sms_enabled", True)
    monkeypatch.setattr(settings, "sms_provider", "vonage")
    monkeypatch.setattr(settings, "vonage_api_key", "key")
    monkeypatch.setattr(settings, "vonage_api_secret", "secret")
    monkeypatch.setattr(settings, "vonage_from", "OrangeTN")
    monkeypatch.setattr("app.services.notifications.httpx.Client", FakeClient)

    result = send_excuse_sms_if_configured(
        Feedback(id=5, source="test", raw_text="Message", customer_phone="91234567")
    )

    assert "Echec envoi SMS Vonage (401)" in result
    assert "insufficient credit" in result


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ({"status": "5", "error-text": "rejected"}, "status 5: rejected"),
        ({"status": "0", "network": "20801"}, "Echec probable"),
    ],
)
def test_sms_vonage_delivery_errors_are_reported(monkeypatch, message, expected):
    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, *_args, **_kwargs):
            return FakeResponse({"messages": [message]})

    monkeypatch.setattr(settings, "sms_enabled", True)
    monkeypatch.setattr(settings, "sms_provider", "vonage")
    monkeypatch.setattr(settings, "vonage_api_key", "key")
    monkeypatch.setattr(settings, "vonage_api_secret", "secret")
    monkeypatch.setattr(settings, "vonage_from", "OrangeTN")
    monkeypatch.setattr("app.services.notifications.httpx.Client", FakeClient)

    result = send_excuse_sms_if_configured(
        Feedback(id=5, source="test", raw_text="Message", customer_phone="91234567")
    )

    assert expected in result


def test_dispatch_uses_mocked_delivery_results(monkeypatch):
    feedback = Feedback(
        id=5,
        source="test",
        raw_text="Message",
        customer_email="client@example.com",
        customer_phone="+21691234567",
    )
    monkeypatch.setattr(
        "app.services.workflow_dispatch.send_excuse_email_if_configured",
        lambda _: "E-mail d’excuse envoyé par SMTP à client@example.com.",
    )
    monkeypatch.setattr(
        "app.services.workflow_dispatch.send_excuse_sms_if_configured",
        lambda _: "SMS transmis a Vonage vers +21691234567",
    )
    monkeypatch.setattr(
        "app.services.workflow_dispatch.send_promo_email_if_configured",
        lambda *_: "Code promo généré — simulation",
    )

    results = run_dispatch_actions_on_feedback(
        feedback,
        [
            {"action_type": "email"},
            {"action_type": "sms"},
            {"action_type": "promo"},
            {"action_type": "alert_call", "detail": "Appel prioritaire"},
            {"action_type": "unknown", "detail": "Ignoré"},
        ],
    )

    assert [result.status for result in results] == [
        "processed",
        "submitted",
        "simulated",
        "processed",
        "skipped",
    ]
