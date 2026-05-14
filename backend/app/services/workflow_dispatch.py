"""Exécution des actions email / SMS / promo (réutilisé par le bot et par les retours persistés)."""

from __future__ import annotations

from app.config import settings
from app.models import Feedback
from app.schemas import WorkflowDispatchActionResult
from app.services.notifications import send_excuse_email_if_configured, send_excuse_sms_if_configured


def status_from_delivery_detail(detail: str) -> str:
    t = (detail or "").lower()
    if "échec" in t or "echec" in t or "failed" in t or "erreur" in t:
        return "failed"
    if "simulation" in t:
        return "simulated"
    if "soumis a vonage" in t or "accepte par l'api" in t:
        return "accepted"
    return "processed"


def run_dispatch_actions_on_feedback(
    feedback: Feedback,
    actions: list[dict],
) -> list[WorkflowDispatchActionResult]:
    """
    Exécute une liste d’actions (format `evaluate_workflow_actions`) pour un `Feedback`
    déjà renseigné (id, raw_text, category, etc.).
    """
    results: list[WorkflowDispatchActionResult] = []
    for action in actions:
        at = action["action_type"]
        if at == "email":
            if not feedback.customer_email and not (settings.smtp_to or "").strip():
                results.append(
                    WorkflowDispatchActionResult(
                        action_type="email",
                        status="missing_input",
                        detail="Email requis: saisissez une adresse email client.",
                    )
                )
                continue
            detail = send_excuse_email_if_configured(feedback)
            results.append(
                WorkflowDispatchActionResult(
                    action_type="email",
                    status=status_from_delivery_detail(detail),
                    detail=detail,
                )
            )
        elif at == "sms":
            if not feedback.customer_phone and not (settings.sms_default_to or "").strip():
                results.append(
                    WorkflowDispatchActionResult(
                        action_type="sms",
                        status="missing_input",
                        detail="Numero requis: saisissez un numero client.",
                    )
                )
                continue
            detail = send_excuse_sms_if_configured(feedback)
            results.append(
                WorkflowDispatchActionResult(
                    action_type="sms",
                    status=status_from_delivery_detail(detail),
                    detail=detail,
                )
            )
        elif at == "promo":
            results.append(
                WorkflowDispatchActionResult(
                    action_type="promo",
                    status="processed",
                    detail=action["detail"],
                )
            )
        elif at == "alert_call":
            results.append(
                WorkflowDispatchActionResult(
                    action_type="alert_call",
                    status="processed",
                    detail=action["detail"],
                )
            )
        else:
            results.append(
                WorkflowDispatchActionResult(
                    action_type="none",
                    status="skipped",
                    detail=action["detail"],
                )
            )
    return results
