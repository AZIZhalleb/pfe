from sqlalchemy.orm import Session

from app.config import settings
from app.models import Feedback, WorkflowLog
from app.services.notifications import send_excuse_email_if_configured, send_excuse_sms_if_configured


def run_workflow(db: Session, feedback: Feedback) -> list[WorkflowLog]:
    """Décide des actions selon catégorie / urgence / sentiment et enregistre les logs."""
    logs: list[WorkflowLog] = []

    def log(action_type: str, detail: str) -> None:
        row = WorkflowLog(feedback_id=feedback.id, action_type=action_type, detail=detail)
        db.add(row)
        logs.append(row)

    severity_score = 0
    if feedback.sentiment == "négatif":
        severity_score += 2
    if feedback.urgency == "moyenne":
        severity_score += 1
    elif feedback.urgency == "haute":
        severity_score += 3
    if feedback.category in {"paiement", "produit_technique"}:
        severity_score += 1

    # 1) Escalade prioritaire (appel immédiat) pour les cas critiques.
    if feedback.urgency == "haute" or severity_score >= 4:
        sla = max(1, int(settings.alert_call_sla_minutes or 15))
        log("alert_call", f"File prioritaire service client — appel sous {sla} min.")

    # 2) Message d'excuse automatisé sur sentiment négatif.
    if feedback.sentiment == "négatif":
        log("email", send_excuse_email_if_configured(feedback))

    # 3) Geste commercial (promo) pour les litiges paiement ou cas très sensibles.
    if feedback.category == "paiement" or (
        feedback.sentiment == "négatif" and feedback.urgency == "haute"
    ):
        promo_code = (settings.promo_code_default or "REMISE10").strip()[:32]
        promo_percent = max(1, min(99, int(settings.promo_discount_percent or 10)))
        log("promo", f"Génération code promo {promo_code} ({promo_percent}% — simulation).")

    # 4) SMS pour logistique négative ou incident technique urgent.
    if (
        (feedback.category == "logistique" and feedback.sentiment == "négatif")
        or (feedback.category == "produit_technique" and feedback.urgency in {"moyenne", "haute"})
    ):
        log("sms", send_excuse_sms_if_configured(feedback))

    if not logs:
        log("none", "Aucune action automatique — revue manuelle conseillée.")

    db.commit()
    for row in logs:
        db.refresh(row)
    return logs


def evaluate_workflow_actions(category: str | None, urgency: str | None, sentiment: str | None) -> list[dict]:
    """
    Version pure du moteur de règles pour prévisualiser les actions côté interface
    sans créer d'enregistrement DB.
    """
    cat = (category or "").strip().lower()
    urg = (urgency or "").strip().lower()
    sent = (sentiment or "").strip().lower()

    severity_score = 0
    if sent == "négatif":
        severity_score += 2
    if urg == "moyenne":
        severity_score += 1
    elif urg == "haute":
        severity_score += 3
    if cat in {"paiement", "produit_technique"}:
        severity_score += 1

    actions: list[dict] = []
    if urg == "haute" or severity_score >= 4:
        sla = max(1, int(settings.alert_call_sla_minutes or 15))
        actions.append(
            {
                "action_type": "alert_call",
                "title": "Alerte appel immédiat",
                "detail": f"Escalade au service client (SLA {sla} min).",
                "requires_email": False,
                "requires_phone": False,
            }
        )

    if sent == "négatif":
        actions.append(
            {
                "action_type": "email",
                "title": "Email d'excuse",
                "detail": "Envoyer un email d'excuse au client.",
                "requires_email": True,
                "requires_phone": False,
            }
        )

    if cat == "paiement" or (sent == "négatif" and urg == "haute"):
        promo_code = (settings.promo_code_default or "REMISE10").strip()[:32]
        promo_percent = max(1, min(99, int(settings.promo_discount_percent or 10)))
        actions.append(
            {
                "action_type": "promo",
                "title": "Code promo",
                "detail": f"Generer {promo_code} ({promo_percent}%).",
                "requires_email": False,
                "requires_phone": False,
            }
        )

    if (cat == "logistique" and sent == "négatif") or (cat == "produit_technique" and urg in {"moyenne", "haute"}):
        actions.append(
            {
                "action_type": "sms",
                "title": "SMS d'excuse",
                "detail": "Envoyer un SMS de prise en charge au client.",
                "requires_email": False,
                "requires_phone": True,
            }
        )

    if not actions:
        actions.append(
            {
                "action_type": "none",
                "title": "Revue manuelle",
                "detail": "Aucune action automatique recommandee.",
                "requires_email": False,
                "requires_phone": False,
            }
        )
    return actions
