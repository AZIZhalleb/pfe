from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Feedback, WorkflowLog
from app.schemas import (
    FeedbackBulkDeleteIn,
    FeedbackBulkDeleteOut,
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


def _is_negative_sentiment(value: str | None) -> bool:
    s = (value or "").strip().lower()
    return s in ("négatif", "negatif", "negative")


@router.get("/stats/summary", response_model=StatsSummary)
def stats_summary(db: Session = Depends(get_db)):
    rows = db.scalars(select(Feedback)).all()
    by_category: dict[str, int] = {}
    by_urgency: dict[str, int] = {}
    by_sentiment: dict[str, int] = {}
    by_source: dict[str, int] = {}
    high_urgency = 0
    negative_sentiment = 0
    last_7_days = 0
    now = datetime.now(timezone.utc)
    week_ago = now - timedelta(days=7)
    day_keys = [(now - timedelta(days=i)).date().isoformat() for i in range(13, -1, -1)]
    by_day_map: dict[str, int] = dict.fromkeys(day_keys, 0)

    for f in rows:
        c = f.category or "—"
        u = f.urgency or "—"
        s = f.sentiment or "—"
        src = f.source or "—"
        by_category[c] = by_category.get(c, 0) + 1
        by_urgency[u] = by_urgency.get(u, 0) + 1
        by_sentiment[s] = by_sentiment.get(s, 0) + 1
        by_source[src] = by_source.get(src, 0) + 1
        if (f.urgency or "").strip().lower() == "haute":
            high_urgency += 1
        if _is_negative_sentiment(f.sentiment):
            negative_sentiment += 1
        created = f.created_at
        if created is not None:
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if created >= week_ago:
                last_7_days += 1
            day_key = created.astimezone(timezone.utc).date().isoformat()
            if day_key in by_day_map:
                by_day_map[day_key] += 1

    return StatsSummary(
        total=len(rows),
        high_urgency=high_urgency,
        negative_sentiment=negative_sentiment,
        last_7_days=last_7_days,
        by_category=by_category,
        by_urgency=by_urgency,
        by_sentiment=by_sentiment,
        by_source=by_source,
        by_day=[{"date": d, "count": by_day_map[d]} for d in day_keys],
    )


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


@router.post("/bulk-delete", response_model=FeedbackBulkDeleteOut)
def bulk_delete_feedbacks(body: FeedbackBulkDeleteIn, db: Session = Depends(get_db)):
    """Supprime plusieurs retours et leurs journaux de workflow associés."""
    unique_ids = list(dict.fromkeys(body.ids))
    existing = set(
        db.scalars(select(Feedback.id).where(Feedback.id.in_(unique_ids))).all()
    )
    not_found = [i for i in unique_ids if i not in existing]
    if not existing:
        return FeedbackBulkDeleteOut(deleted=0, not_found=not_found)

    ids_list = list(existing)
    db.execute(delete(WorkflowLog).where(WorkflowLog.feedback_id.in_(ids_list)))
    db.execute(delete(Feedback).where(Feedback.id.in_(ids_list)))
    db.commit()
    return FeedbackBulkDeleteOut(deleted=len(ids_list), not_found=not_found)


@router.delete("/{feedback_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_feedback(feedback_id: int, db: Session = Depends(get_db)):
    fb = db.get(Feedback, feedback_id)
    if not fb:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feedback introuvable")
    db.execute(delete(WorkflowLog).where(WorkflowLog.feedback_id == feedback_id))
    db.delete(fb)
    db.commit()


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
