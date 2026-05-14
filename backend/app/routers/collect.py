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
    FacebookSeleniumCollectIn,
    FacebookSeleniumScrapeOut,
    ScrapedCommentItem,
    WorkflowDispatchOut,
    WorkflowDispatchPreviewIn,
)
from app.services.categorize import categorize_text_detail
from app.services.facebook_collect import FacebookGraphError, fetch_latest_published_post, iter_comment_messages
from app.services.ingest import ingest_feedback
from app.services.social_scrape import (
    FacebookSeleniumError,
    scrape_facebook_post_comments_selenium,
    selenium_comment_external_ref,
    split_scraped_block_for_display,
)
from app.services.rules_engine import evaluate_workflow_actions
from app.services.workflow_dispatch import run_dispatch_actions_on_feedback

router = APIRouter()


def _facebook_selenium_post_url(body: FacebookSeleniumCollectIn | None) -> str:
    return ((body.post_url if body else None) or "").strip() or (settings.facebook_selenium_post_url or "").strip()


@router.post("/facebook/selenium-scrape", response_model=FacebookSeleniumScrapeOut)
def scrape_facebook_selenium_only(
    body: FacebookSeleniumCollectIn | None = None,
):
    """
    Scrape uniquement : retourne les commentaires visibles **sans** les enregistrer.
    Chaque entrée inclut un `external_ref` stable pour `POST /feedbacks` (catégorisation + workflow).
    """
    post_url = _facebook_selenium_post_url(body)
    if not post_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "URL du post manquante. Saisissez l’URL dans l’interface ou définissez "
                "FACEBOOK_SELENIUM_POST_URL dans backend/.env."
            ),
        )

    try:
        preview_struct, messages = scrape_facebook_post_comments_selenium(
            post_url,
            headless=settings.facebook_selenium_headless,
            max_scrolls=settings.facebook_selenium_max_scrolls,
            scroll_pause_sec=settings.facebook_selenium_scroll_pause_sec,
            skip_first_article=settings.facebook_selenium_skip_first_article,
            chrome_user_data_dir=settings.facebook_selenium_chrome_user_data_dir,
        )
    except FacebookSeleniumError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(e),
        ) from e
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Selenium / navigateur: {e!s}",
        ) from e

    prev_author = preview_struct.author if preview_struct else None
    prev_body = preview_struct.body if preview_struct else None
    prev_one = (prev_body or prev_author or "").strip() or None
    if prev_one and len(prev_one) > 280:
        prev_one = prev_one[:277] + "…"

    comments = []
    for m in messages:
        d = split_scraped_block_for_display(m)
        comments.append(
            ScrapedCommentItem(
                text=m,
                external_ref=selenium_comment_external_ref(m),
                display_author=d.author,
                display_body=d.body,
            )
        )

    return FacebookSeleniumScrapeOut(
        post_preview=prev_one,
        post_preview_author=prev_author,
        post_preview_body=prev_body,
        comments_total=len(comments),
        comments=comments,
    )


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

    results = run_dispatch_actions_on_feedback(fake_feedback, actions)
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


@router.post("/facebook/selenium-post-comments", response_model=FacebookCollectSummary)
def collect_facebook_selenium_post_comments(
    db: Session = Depends(get_db),
    body: FacebookSeleniumCollectIn | None = None,
):
    """
    Charge l’URL du post avec **Chrome + Selenium**, fait défiler la page,
    extrait les textes des blocs « article » (voir module `social_scrape`) et ingère chaque bloc
    comme un `Feedback` (référence stable `fb_sel:<sha256>`).

    L’URL peut être envoyée en JSON : `{"post_url": "https://www.facebook.com/.../posts/..."}`.
    Sinon, valeur par défaut : `FACEBOOK_SELENIUM_POST_URL` dans `.env`.

    Nécessite Chrome installé. Si Facebook exige une connexion, configurez
    `FACEBOOK_SELENIUM_CHROME_USER_DATA_DIR` avec le dossier profil d’une session déjà connectée
    (fermer Chrome avant le test).
    """
    post_url = _facebook_selenium_post_url(body)
    if not post_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "URL du post manquante. Saisissez l’URL dans l’interface ou définissez "
                "FACEBOOK_SELENIUM_POST_URL dans backend/.env."
            ),
        )

    try:
        preview_struct, messages = scrape_facebook_post_comments_selenium(
            post_url,
            headless=settings.facebook_selenium_headless,
            max_scrolls=settings.facebook_selenium_max_scrolls,
            scroll_pause_sec=settings.facebook_selenium_scroll_pause_sec,
            skip_first_article=settings.facebook_selenium_skip_first_article,
            chrome_user_data_dir=settings.facebook_selenium_chrome_user_data_dir,
        )
    except FacebookSeleniumError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(e),
        ) from e
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Selenium / navigateur: {e!s}",
        ) from e

    imported = 0
    skipped = 0
    created_items = []
    comments_total = len(messages)

    for msg in messages:
        ext = selenium_comment_external_ref(msg)
        item, st = ingest_feedback(
            db,
            source="facebook_selenium",
            raw_text=msg,
            external_ref=ext,
        )
        if st == "created":
            imported += 1
            created_items.append(item)
        else:
            skipped += 1

    prev_author = preview_struct.author if preview_struct else None
    prev_body = preview_struct.body if preview_struct else None
    prev_one = (prev_body or prev_author or "").strip() or None
    if prev_one and len(prev_one) > 280:
        prev_one = prev_one[:277] + "…"

    return FacebookCollectSummary(
        post_id=None,
        post_preview=prev_one,
        post_preview_author=prev_author,
        post_preview_body=prev_body,
        comments_total=comments_total,
        imported=imported,
        skipped=skipped,
        feedbacks=created_items,
    )
