from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Feedback, WorkflowLog
from app.schemas import FeedbackRead, FeedbackWithActions, WorkflowLogRead
from app.services.categorize import categorize_text
from app.services.rules_engine import run_workflow


def _feedback_with_actions(db: Session, fb: Feedback) -> FeedbackWithActions:
    logs = db.scalars(
        select(WorkflowLog).where(WorkflowLog.feedback_id == fb.id).order_by(WorkflowLog.created_at)
    ).all()
    data = FeedbackRead.model_validate(fb).model_dump()
    data["workflow_logs"] = [WorkflowLogRead.model_validate(x) for x in logs]
    return FeedbackWithActions(**data)


def ingest_feedback(
    db: Session,
    *,
    source: str,
    raw_text: str,
    external_ref: str | None = None,
    customer_email: str | None = None,
    customer_phone: str | None = None,
) -> tuple[FeedbackWithActions, str]:
    """
    Crée un retour, catégorise, exécute le workflow.
    Si external_ref est déjà connu, renvoie l'existant sans dupliquer (status 'skipped').
    """
    text = raw_text.strip()
    src = source.strip()
    if external_ref:
        existing = db.scalar(select(Feedback).where(Feedback.external_ref == external_ref))
        if existing:
            return _feedback_with_actions(db, existing), "skipped"

    category, urgency, sentiment = categorize_text(text)
    fb = Feedback(
        source=src,
        raw_text=text,
        category=category,
        urgency=urgency,
        sentiment=sentiment,
        external_ref=external_ref,
        customer_email=(customer_email or "").strip() or None,
        customer_phone=(customer_phone or "").strip() or None,
    )
    db.add(fb)
    db.commit()
    db.refresh(fb)

    logs = run_workflow(db, fb)
    log_reads = [WorkflowLogRead.model_validate(x) for x in logs]

    base = FeedbackRead.model_validate(fb).model_dump()
    base["workflow_logs"] = log_reads
    return FeedbackWithActions(**base), "created"
