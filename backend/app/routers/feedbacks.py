from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Feedback, WorkflowLog
from app.schemas import (
    FeedbackCreate,
    FeedbackDispatchIn,
    FeedbackRead,
    FeedbackWithActions,
    StatsSummary,
    WorkflowDispatchOut,
    WorkflowLogRead,
)
from app.services.ingest import ingest_feedback
from app.services.rules_engine import evaluate_workflow_actions
from app.services.workflow_dispatch import run_dispatch_actions_on_feedback

router = APIRouter()


@router.get("/stats/summary", response_model=StatsSummary)
def stats_summary(db: Session = Depends(get_db)):
    rows = db.scalars(select(Feedback)).all()
    by_category: dict[str, int] = {}
    by_urgency: dict[str, int] = {}
    by_sentiment: dict[str, int] = {}
    for f in rows:
        c = f.category or "—"
        u = f.urgency or "—"
        s = f.sentiment or "—"
        by_category[c] = by_category.get(c, 0) + 1
        by_urgency[u] = by_urgency.get(u, 0) + 1
        by_sentiment[s] = by_sentiment.get(s, 0) + 1
    return StatsSummary(total=len(rows), by_category=by_category, by_urgency=by_urgency, by_sentiment=by_sentiment)


@router.get("", response_model=list[FeedbackRead])
def list_feedbacks(skip: int = 0, limit: int = 50, db: Session = Depends(get_db)):
    stmt = select(Feedback).order_by(Feedback.created_at.desc()).offset(skip).limit(limit)
    return list(db.scalars(stmt).all())


@router.get("/{feedback_id}", response_model=FeedbackWithActions)
def get_feedback(feedback_id: int, db: Session = Depends(get_db)):
    fb = db.get(Feedback, feedback_id)
    if not fb:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feedback introuvable")
    logs = db.scalars(
        select(WorkflowLog).where(WorkflowLog.feedback_id == feedback_id).order_by(WorkflowLog.created_at)
    ).all()
    data = FeedbackRead.model_validate(fb).model_dump()
    data["workflow_logs"] = [WorkflowLogRead.model_validate(x) for x in logs]
    return FeedbackWithActions(**data)


@router.post("", response_model=FeedbackWithActions, status_code=status.HTTP_201_CREATED)
def create_feedback(payload: FeedbackCreate, db: Session = Depends(get_db)):
    result, _ = ingest_feedback(
        db,
        source=payload.source,
        raw_text=payload.raw_text,
        external_ref=payload.external_ref,
        customer_email=payload.customer_email,
        customer_phone=payload.customer_phone,
    )
    return result


@router.post("/{feedback_id}/dispatch-action", response_model=WorkflowDispatchOut)
def dispatch_action_on_feedback(
    feedback_id: int,
    body: FeedbackDispatchIn,
    db: Session = Depends(get_db),
):
    """
    Relance une action du workflow (e-mail, SMS, etc.) pour un retour existant
    et ajoute des entrées dans l’historique (`WorkflowLog`).
    """
    fb = db.get(Feedback, feedback_id)
    if not fb:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feedback introuvable")

    sel = body.action_type.strip().lower()
    if not sel:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="action_type requis (ex. email, sms).",
        )

    if body.customer_email is not None:
        e = body.customer_email.strip()
        fb.customer_email = e or None
    if body.customer_phone is not None:
        p = body.customer_phone.strip()
        fb.customer_phone = p or None
    db.commit()
    db.refresh(fb)

    actions_all = evaluate_workflow_actions(fb.category, fb.urgency, fb.sentiment)
    actions = [a for a in actions_all if a.get("action_type", "").lower() == sel]
    if not actions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"L'action « {sel} » n'est pas prévue pour ce retour (catégorie / urgence / sentiment).",
        )

    results = run_dispatch_actions_on_feedback(fb, actions)
    for item in results:
        db.add(
            WorkflowLog(
                feedback_id=fb.id,
                action_type=item.action_type,
                detail=f"[{item.status}] {item.detail}",
            )
        )
    db.commit()
    return WorkflowDispatchOut(sent_actions=results)
