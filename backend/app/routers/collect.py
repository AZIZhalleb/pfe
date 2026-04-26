import csv
import io

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import Feedback, WorkflowLog
from app.schemas import (
    BotAnalysisWithActionsOut,
    BotPreviewIn,
    BotPreviewOut,
    CsvImportSummary,
    FacebookCollectSummary,
    WorkflowDispatchActionResult,
    WorkflowDispatchOut,
    WorkflowDispatchPreviewIn,
)
from app.services.categorize import categorize_text_detail
from app.services.facebook_collect import FacebookGraphError, fetch_latest_published_post, iter_comment_messages
from app.services.ingest import ingest_feedback
from app.services.notifications import send_excuse_email_if_configured, send_excuse_sms_if_configured
from app.services.rules_engine import evaluate_workflow_actions

router = APIRouter()


def _status_from_delivery_detail(detail: str) -> str:
    t = (detail or "").lower()
    if "échec" in t or "echec" in t or "failed" in t or "erreur" in t:
        return "failed"
    if "simulation" in t:
        return "simulated"
    if "soumis a vonage" in t or "accepte par l'api" in t:
        return "accepted"
    return "processed"


def _pick_text_row(row: dict[str, str]) -> str | None:
    keys = {k.strip().lower(): v for k, v in row.items() if k is not None}
    for name in ("texte", "text", "message", "contenu", "commentaire", "body"):
        v = keys.get(name)
        if v and str(v).strip():
            return str(v).strip()
    if len(keys) == 1:
        v = next(iter(keys.values()))
        if v and str(v).strip():
            return str(v).strip()
    return None


def _pick_source_row(row: dict[str, str], default: str) -> str:
    keys = {k.strip().lower(): v for k, v in row.items() if k is not None}
    for name in ("source", "origine", "canal"):
        v = keys.get(name)
        if v and str(v).strip():
            return str(v).strip()[:64]
    return default


@router.post("/csv", response_model=CsvImportSummary)
async def import_csv(
    file: UploadFile = File(...),
    default_source: str = Query("csv", max_length=64),
    db: Session = Depends(get_db),
):
    """
    Agrège des réclamations classiques : fichier **CSV** UTF-8 avec une colonne parmi
    `texte`, `text`, `message`, `contenu`, `commentaire` (ou une seule colonne sans en-tête explicite).
    Colonne optionnelle `source` / `origine` / `canal`.
    """
    raw = await file.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise HTTPException(status_code=400, detail=f"Fichier non UTF-8 : {e}") from e

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="CSV vide ou sans en-têtes.")

    rows_total = 0
    imported = 0
    skipped = 0
    errors: list[str] = []

    for i, row in enumerate(reader, start=2):
        rows_total += 1
        norm = {str(k or ""): str(v or "") for k, v in row.items()}
        body = _pick_text_row(norm)
        if not body:
            errors.append(f"Ligne {i}: colonne texte introuvable.")
            continue
        src = _pick_source_row(norm, default_source)[:64]
        ext = f"csv_row:{file.filename}:{i}"
        try:
            _, st = ingest_feedback(db, source=src, raw_text=body, external_ref=ext)
            if st == "created":
                imported += 1
            else:
                skipped += 1
        except Exception as e:
            errors.append(f"Ligne {i}: {e!s}")

    return CsvImportSummary(rows_total=rows_total, imported=imported, skipped=skipped, errors=errors[:50])


@router.post("/bot/preview", response_model=BotPreviewOut)
def bot_preview(body: BotPreviewIn):
    """Aperçu NLP sans enregistrer (mini « bot » / assistant)."""
    cat, urg, sent, source = categorize_text_detail(body.text)
    return BotPreviewOut(category=cat, urgency=urg, sentiment=sent, categorization_source=source)


@router.post("/bot/analyze-with-actions", response_model=BotAnalysisWithActionsOut)
def bot_analyze_with_actions(body: BotPreviewIn):
    """Analyse NLP + prévisualisation des actions du moteur de règles."""
    cat, urg, sent, source = categorize_text_detail(body.text)
    actions = evaluate_workflow_actions(cat, urg, sent)
    return BotAnalysisWithActionsOut(
        category=cat,
        urgency=urg,
        sentiment=sent,
        categorization_source=source,
        actions=actions,
    )


@router.post("/bot/dispatch-actions", response_model=WorkflowDispatchOut)
def bot_dispatch_actions(payload: WorkflowDispatchPreviewIn, db: Session = Depends(get_db)):
    """
    Exécute les actions email/SMS réelles (si configurées) pour une analyse bot
    et enregistre le résultat dans l'historique.
    """
    actions = evaluate_workflow_actions(payload.category, payload.urgency, payload.sentiment)
    selected = (payload.selected_action_type or "").strip().lower()
    if selected:
        actions = [a for a in actions if a.get("action_type", "").lower() == selected]
        if not actions:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Action inconnue ou non applicable: {selected}",
            )
    fake_feedback = Feedback(
        id=0,
        source="bot_preview",
        raw_text=payload.text.strip(),
        category=payload.category.strip(),
        urgency=payload.urgency.strip(),
        sentiment=payload.sentiment.strip(),
        customer_email=(payload.customer_email or "").strip() or None,
        customer_phone=(payload.customer_phone or "").strip() or None,
    )

    results: list[WorkflowDispatchActionResult] = []
    for action in actions:
        at = action["action_type"]
        if at == "email":
            if not fake_feedback.customer_email and not (settings.smtp_to or "").strip():
                results.append(
                    WorkflowDispatchActionResult(
                        action_type="email",
                        status="missing_input",
                        detail="Email requis: saisissez une adresse email client.",
                    )
                )
                continue
            detail = send_excuse_email_if_configured(fake_feedback)
            results.append(
                WorkflowDispatchActionResult(
                    action_type="email",
                    status=_status_from_delivery_detail(detail),
                    detail=detail,
                )
            )
        elif at == "sms":
            if not fake_feedback.customer_phone and not (settings.sms_default_to or "").strip():
                results.append(
                    WorkflowDispatchActionResult(
                        action_type="sms",
                        status="missing_input",
                        detail="Numero requis: saisissez un numero client.",
                    )
                )
                continue
            detail = send_excuse_sms_if_configured(fake_feedback)
            results.append(
                WorkflowDispatchActionResult(
                    action_type="sms",
                    status=_status_from_delivery_detail(detail),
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
    # Persist bot action execution so it appears in the History panel.
    fb = Feedback(
        source="bot_assistant",
        raw_text=payload.text.strip(),
        category=payload.category.strip(),
        urgency=payload.urgency.strip(),
        sentiment=payload.sentiment.strip(),
        customer_email=(payload.customer_email or "").strip() or None,
        customer_phone=(payload.customer_phone or "").strip() or None,
    )
    db.add(fb)
    db.commit()
    db.refresh(fb)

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


@router.post("/facebook/latest-post-comments", response_model=FacebookCollectSummary)
def collect_facebook_latest_post_comments(db: Session = Depends(get_db)):
    """
    Récupère le **dernier post publié** de la page Facebook configurée, lit les **commentaires**,
    crée un `Feedback` par commentaire (dédoublonné via `external_ref`) et lance catégorisation + workflow.

    Nécessite `FACEBOOK_PAGE_ID` et `FACEBOOK_ACCESS_TOKEN` (Page Access Token avec droits lecture).
    """
    page_id = (settings.facebook_page_id or "").strip()
    token = (settings.facebook_access_token or "").strip()
    if not page_id or not token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Facebook non configuré. Ajoutez FACEBOOK_PAGE_ID et FACEBOOK_ACCESS_TOKEN dans backend/.env "
                "(jeton de page Meta, permissions lecture des publications et commentaires)."
            ),
        )

    try:
        post = fetch_latest_published_post(page_id, token)
    except FacebookGraphError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Erreur API Meta (posts): {e!s}",
        ) from e

    if not post:
        return FacebookCollectSummary(
            post_id=None,
            post_preview=None,
            comments_total=0,
            imported=0,
            skipped=0,
            feedbacks=[],
        )

    post_id = post["id"]
    preview = (post.get("message") or "").strip()
    if len(preview) > 200:
        preview = preview[:197] + "…"

    imported = 0
    skipped = 0
    created_items = []
    comments_total = 0

    try:
        for cid, msg in iter_comment_messages(post_id, token):
            comments_total += 1
            ext = f"fb_comment:{cid}"
            item, st = ingest_feedback(
                db,
                source="facebook",
                raw_text=msg,
                external_ref=ext,
            )
            if st == "created":
                imported += 1
                created_items.append(item)
            else:
                skipped += 1
    except FacebookGraphError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Erreur API Meta (commentaires): {e!s}",
        ) from e

    return FacebookCollectSummary(
        post_id=post_id,
        post_preview=preview or None,
        comments_total=comments_total,
        imported=imported,
        skipped=skipped,
        feedbacks=created_items,
    )
