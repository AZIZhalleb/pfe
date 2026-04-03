from sqlalchemy.orm import Session

from app.models import Feedback, WorkflowLog
from app.services.notifications import send_excuse_email_if_configured


def run_workflow(db: Session, feedback: Feedback) -> list[WorkflowLog]:
    """Décide des actions selon catégorie / urgence / sentiment et enregistre les logs."""
    logs: list[WorkflowLog] = []

    def log(action_type: str, detail: str) -> None:
        row = WorkflowLog(feedback_id=feedback.id, action_type=action_type, detail=detail)
        db.add(row)
        logs.append(row)

    if feedback.urgency == "haute":
        log("alert_call", "File prioritaire service client — appel sous 15 min (simulation).")

    if feedback.sentiment == "négatif":
        email_detail = send_excuse_email_if_configured(feedback)
        log("email", email_detail)

    if feedback.category == "paiement":
        log("promo", "Génération code promo REMISE10 (simulation).")
    elif feedback.category == "logistique" and feedback.sentiment == "négatif":
        log("sms", "SMS : suivi colis + délai de réponse (simulation).")

    if not logs:
        log("none", "Aucune action automatique — revue manuelle conseillée.")

    db.commit()
    for row in logs:
        db.refresh(row)
    return logs
