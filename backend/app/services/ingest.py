from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Feedback, WorkflowLog
from app.schemas import FeedbackRead, FeedbackWithActions, WorkflowLogRead
from app.services.categorize import categorize_text_detail
from app.services.rules_engine import evaluate_workflow_actions, run_workflow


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


def _replace_workflow(db: Session, fb: Feedback) -> list[WorkflowLog]:
    """Efface les anciens logs puis rejoue le moteur de règles."""
    old_logs = db.scalars(select(WorkflowLog).where(WorkflowLog.feedback_id == fb.id)).all()
    for row in old_logs:
        db.delete(row)
    db.commit()
    return run_workflow(db, fb)


def _workflow_out_of_date(fb: Feedback, logs: list[WorkflowLog]) -> bool:
    """True si les logs ne correspondent plus à la catégorisation actuelle."""
    expected = {a["action_type"] for a in evaluate_workflow_actions(fb.category, fb.urgency, fb.sentiment)}
    actual = {row.action_type for row in logs}
    return expected != actual


def ingest_feedback(
    db: Session,
    *,
    source: str,
    raw_text: str,
    external_ref: str | None = None,
    customer_email: str | None = None,
    customer_phone: str | None = None,
    owner_user_id: int | None = None,
) -> tuple[FeedbackWithActions, str]:
    """
    Crée un retour, catégorise, exécute le workflow.
    Si external_ref est déjà connu *pour ce propriétaire*, met à jour la
    catégorisation / le workflow si besoin, sans créer de doublon
    (status 'skipped' ou 'updated').
    """
    text = raw_text.strip()
    src = source.strip()
    if external_ref:
        existing = db.scalar(
            select(Feedback).where(
                Feedback.external_ref == external_ref,
                Feedback.owner_user_id == owner_user_id,
            )
        )
        if existing:
            old_source = existing.categorization_source
            prev = (existing.category, existing.urgency, existing.sentiment)
            category, urgency, sentiment, cat_src = categorize_text_detail(text)
            existing.category = category
            existing.urgency = urgency
            existing.sentiment = sentiment
            existing.categorization_source = cat_src
            if customer_email is not None:
                existing.customer_email = (customer_email or "").strip() or None
            if customer_phone is not None:
                existing.customer_phone = (customer_phone or "").strip() or None
            db.commit()
            db.refresh(existing)

            logs = db.scalars(
                select(WorkflowLog).where(WorkflowLog.feedback_id == existing.id)
            ).all()
            should_rerun = (
                _is_failed_source(old_source)
                or prev != (category, urgency, sentiment)
                or _workflow_out_of_date(existing, list(logs))
            )
            if should_rerun:
                _replace_workflow(db, existing)
                return _feedback_with_actions(db, existing), "updated"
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
        owner_user_id=owner_user_id,
    )
    db.add(fb)
    db.commit()
    db.refresh(fb)

    logs = run_workflow(db, fb)
    log_reads = [WorkflowLogRead.model_validate(x) for x in logs]

    base = FeedbackRead.model_validate(fb).model_dump()
    base["workflow_logs"] = log_reads
    return FeedbackWithActions(**base), "created"
