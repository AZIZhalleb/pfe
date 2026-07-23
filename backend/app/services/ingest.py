from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Feedback, WorkflowLog
from app.schemas import FeedbackRead, FeedbackWithActions, WorkflowLogRead
from app.services.categorize import categorize_text_detail
from app.services.rules_engine import run_workflow


def _is_failed_source(src: str | None) -> bool:
    s = (src or "").strip().lower()
    return s in {"ollama_failed", "openai_failed"}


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
            # If the previous categorization failed (e.g. Ollama timeout), retry categorization
            # so a user can click again and recover without creating duplicates.
            if _is_failed_source(existing.categorization_source):
                category, urgency, sentiment, cat_src = categorize_text_detail(text)
                existing.category = category
                existing.urgency = urgency
                existing.sentiment = sentiment
                existing.categorization_source = cat_src
                db.commit()
                db.refresh(existing)
            return _feedback_with_actions(db, existing), "skipped"

    category, urgency, sentiment, cat_src = categorize_text_detail(text)
    fb = Feedback(
        source=src,
        raw_text=text,
        category=category,
        urgency=urgency,
        sentiment=sentiment,
        external_ref=external_ref,
        customer_email=(customer_email or "").strip() or None,
        customer_phone=(customer_phone or "").strip() or None,
        categorization_source=cat_src,
    )
    db.add(fb)
    db.commit()
    db.refresh(fb)

    logs = run_workflow(db, fb)
    log_reads = [WorkflowLogRead.model_validate(x) for x in logs]

    base = FeedbackRead.model_validate(fb).model_dump()
    base["workflow_logs"] = log_reads
    return FeedbackWithActions(**base), "created"
