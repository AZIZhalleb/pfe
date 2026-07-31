import csv
import hashlib
import io
import logging
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone

from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal, get_db
from app.deps_auth import get_current_user
from app.models import FacebookWatchAlert, Feedback, User, WorkflowLog
from app.schemas import (
    BotAnalysisWithActionsOut,
    BotPreviewIn,
    BotPreviewOut,
    CsvImportSummary,
    FacebookCollectSummary,
    FacebookSeleniumCollectIn,
    FacebookSeleniumScrapeOut,
    FacebookWatchJobOut,
    FacebookWatchScanIn,
    FacebookWatchScanOut,
    FacebookWatchAlertRead,
    FacebookWatchPost,
    ScrapedCommentItem,
    WorkflowDispatchOut,
    WorkflowDispatchPreviewIn,
)
from app.services.categorize import categorize_text_detail
from app.services.ingest import ingest_feedback
from app.services.social_scrape import (
    FacebookSeleniumError,
    clean_facebook_watch_text,
    filter_comments_with_usable_profile,
    filter_out_post_author_comments,
    filter_scraped_comment_blocks,
    scrape_facebook_post_comments_selenium,
    scan_facebook_source_posts_selenium,
    selenium_author_profile_key,
    selenium_profile_author_for_block,
    selenium_comment_external_ref,
    split_scraped_block_for_display,
)
from app.services.rules_engine import evaluate_workflow_actions
from app.services.workflow_dispatch import run_dispatch_actions_on_feedback

logger = logging.getLogger(__name__)
facebook_watch_scan_lock = threading.Lock()
_facebook_watch_jobs: dict[str, dict] = {}
_facebook_watch_jobs_lock = threading.Lock()

router = APIRouter()

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _facebook_selenium_post_url(body: FacebookSeleniumCollectIn | None) -> str:
    return ((body.post_url if body else None) or "").strip() or (settings.facebook_selenium_post_url or "").strip()


def _watch_posts_are_same(first: str, second: str) -> bool:
    """Tolère les petits changements d'extrait injectés par Facebook."""
    first_tokens = {token.casefold() for token in re.findall(r"\w{4,}", first or "")}
    second_tokens = {token.casefold() for token in re.findall(r"\w{4,}", second or "")}
    if not first_tokens or not second_tokens:
        return False
    shared = len(first_tokens & second_tokens)
    return shared / min(len(first_tokens), len(second_tokens)) >= 0.82


def _active_watch_alerts(db: Session, source_url: str) -> list[FacebookWatchAlert]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    db.execute(delete(FacebookWatchAlert).where(FacebookWatchAlert.last_seen_at < cutoff))
    db.commit()
    alerts = db.scalars(
        select(FacebookWatchAlert)
        .where(FacebookWatchAlert.source_url == source_url)
        .where(FacebookWatchAlert.last_seen_at >= cutoff)
        # Les nouveaux posts doivent toujours apparaître avant les alertes
        # plus anciennes, même si celles-ci sont retrouvées lors d'un scan.
        .order_by(FacebookWatchAlert.first_seen_at.desc())
    ).all()
    changed = False
    valid_alerts: list[FacebookWatchAlert] = []
    for alert in alerts:
        # Sans permalien, le bouton ouvre la recherche générale : ces alertes
        # ne sont plus utiles pour le flux « ouvrir le post → copier le lien ».
        if not alert.direct_post_url:
            db.delete(alert)
            changed = True
            continue
        clean_text = clean_facebook_watch_text(alert.text)
        if clean_text.startswith("Publication Facebook détectée"):
            db.delete(alert)
            changed = True
            continue
        if clean_text and clean_text != alert.text:
            alert.text = clean_text
            changed = True
        duplicate = next(
            (
                existing
                for existing in valid_alerts
                if existing.post_url == alert.post_url
                or (
                    not (existing.direct_post_url and alert.direct_post_url)
                    and _watch_posts_are_same(existing.text, alert.text)
                )
            ),
            None,
        )
        if duplicate:
            db.delete(alert)
            changed = True
            continue
        valid_alerts.append(alert)
    if changed:
        db.commit()
    return valid_alerts


@router.get("/facebook/watch-alerts", response_model=list[FacebookWatchAlertRead])
def get_facebook_watch_alerts(
    source_url: str = Query(..., min_length=1, max_length=2048),
    db: Session = Depends(get_db),
):
    """Alertes de veille conservées au maximum 30 jours pour une source."""
    return _active_watch_alerts(db, source_url.strip())


@router.delete("/facebook/watch-alerts/{alert_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_facebook_watch_alert(alert_id: int, db: Session = Depends(get_db)):
    """Supprime une alerte de veille à la demande de l'utilisateur."""
    alert = db.get(FacebookWatchAlert, alert_id)
    if not alert:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alerte Facebook introuvable.")
    db.delete(alert)
    db.commit()


def _run_facebook_watch_scan(source_url: str, keywords: list[str], db: Session) -> FacebookWatchScanOut:
    try:
        with facebook_watch_scan_lock:
            checked_posts, posts = scan_facebook_source_posts_selenium(
                source_url,
                headless=settings.facebook_selenium_headless,
                chrome_user_data_dir=settings.facebook_selenium_chrome_user_data_dir,
                chromedriver_path=settings.facebook_selenium_chromedriver_path,
                keywords=keywords,
            )
    except FacebookSeleniumError as e:
        logger.warning("facebook-watch-posts: %s", e)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e)) from e
    unique_posts = []
    for post in posts:
        duplicate = next(
            (
                existing
                for existing in unique_posts
                if (
                    post.direct_post_url
                    and existing.direct_post_url
                    and post.post_url == existing.post_url
                )
                or (
                    not (post.direct_post_url and existing.direct_post_url)
                    and _watch_posts_are_same(existing.text, post.text)
                )
            ),
            None,
        )
        if duplicate:
            duplicate.matched_keywords = sorted(set((duplicate.matched_keywords or []) + (post.matched_keywords or [])))
            if post.direct_post_url and not duplicate.direct_post_url:
                duplicate.post_url = post.post_url
                duplicate.direct_post_url = True
            continue
        unique_posts.append(post)
    posts = [post for post in unique_posts if post.direct_post_url]
    now = datetime.utcnow()
    new_alerts = 0
    for post in posts:
        post.text = clean_facebook_watch_text(post.text)
        if not post.text or post.text.startswith("Publication Facebook détectée"):
            # Facebook a fourni un permalien sans le contenu réel : ne jamais
            # afficher une alerte de référence générique à la place d'un post.
            continue
        scan_keywords = keywords or ["Orange Tunisie", "OrangeTN", "Orange"]
        if not any(keyword.casefold() in post.text.casefold() for keyword in scan_keywords):
            # La mention provenait d'un commentaire, d'une suggestion ou du DOM
            # Facebook, pas du contenu de la publication.
            continue
        identity = post.post_url if post.direct_post_url else post.text
        content = " ".join((source_url, identity))
        content_key = hashlib.sha256(content.encode("utf-8")).hexdigest()
        alert = db.scalar(select(FacebookWatchAlert).where(FacebookWatchAlert.content_key == content_key))
        if not alert:
            recent_alerts = db.scalars(
                select(FacebookWatchAlert)
                .where(FacebookWatchAlert.source_url == source_url)
                .where(FacebookWatchAlert.last_seen_at >= datetime.utcnow() - timedelta(days=30))
            ).all()
            alert = next(
                (
                    existing
                    for existing in recent_alerts
                    if (
                        not (existing.direct_post_url and post.direct_post_url)
                        and _watch_posts_are_same(existing.text, post.text)
                    )
                ),
                None,
            )
        if alert:
            alert.last_seen_at = now
            alert.matched_keywords = ", ".join(post.matched_keywords or [])
            if post.text and not post.text.startswith("Publication Facebook détectée"):
                alert.text = post.text
            if post.author:
                alert.author = post.author
            if post.direct_post_url or not alert.direct_post_url:
                alert.post_url = post.post_url
                alert.direct_post_url = post.direct_post_url
            continue
        db.add(
            FacebookWatchAlert(
                source_url=source_url,
                content_key=content_key,
                post_url=post.post_url,
                text=post.text,
                author=post.author,
                matched_keywords=", ".join(post.matched_keywords or []),
                direct_post_url=post.direct_post_url,
                first_seen_at=now,
                last_seen_at=now,
            )
        )
        new_alerts += 1
    db.commit()
    active_alerts = _active_watch_alerts(db, source_url)
    return FacebookWatchScanOut(
        source_url=source_url,
        checked_posts=checked_posts,
        matches=[
            FacebookWatchPost(
                post_url=p.post_url,
                text=p.text,
                author=p.author,
                matched_keywords=p.matched_keywords or [],
                direct_post_url=p.direct_post_url,
            )
            for p in posts
        ],
        new_alerts=new_alerts,
        active_alerts=[FacebookWatchAlertRead.model_validate(alert) for alert in active_alerts],
    )


def _facebook_watch_job_worker(job_id: str, source_url: str, keywords: list[str]) -> None:
    db = SessionLocal()
    try:
        result = _run_facebook_watch_scan(source_url, keywords, db)
        with _facebook_watch_jobs_lock:
            _facebook_watch_jobs[job_id] = {
                "status": "done",
                "message": None,
                "result": result.model_dump(mode="json"),
            }
    except HTTPException as e:
        with _facebook_watch_jobs_lock:
            _facebook_watch_jobs[job_id] = {
                "status": "error",
                "message": str(e.detail),
                "result": None,
            }
    except Exception as e:
        logger.exception("facebook-watch-job %s failed", job_id)
        with _facebook_watch_jobs_lock:
            _facebook_watch_jobs[job_id] = {
                "status": "error",
                "message": str(e),
                "result": None,
            }
    finally:
        db.close()


@router.post("/facebook/watch-posts/start", response_model=FacebookWatchJobOut)
def start_facebook_watch_posts(body: FacebookWatchScanIn | None = None):
    """Démarre la veille en arrière-plan pour ne pas bloquer l'interface."""
    source_url = ((body.source_url if body else None) or "").strip() or (settings.facebook_watch_source_url or "").strip()
    if not source_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="URL de la Page ou du groupe Facebook requise.",
        )
    keywords = [k.strip() for k in ((body.keywords if body else []) or []) if k and k.strip()][:12]
    if not keywords:
        keywords = ["Orange", "Orange Tunisie"]
    if facebook_watch_scan_lock.locked():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Une vérification Facebook est déjà en cours. Réessayez dans un moment.",
        )
    job_id = str(uuid.uuid4())
    with _facebook_watch_jobs_lock:
        _facebook_watch_jobs[job_id] = {
            "status": "running",
            "message": "Scan Facebook en cours…",
            "result": None,
        }
    threading.Thread(
        target=_facebook_watch_job_worker,
        args=(job_id, source_url, keywords),
        daemon=True,
    ).start()
    return FacebookWatchJobOut(
        job_id=job_id,
        status="running",
        message="Scan Facebook démarré en arrière-plan.",
    )


@router.get("/facebook/watch-posts/jobs/{job_id}", response_model=FacebookWatchJobOut)
def get_facebook_watch_job(job_id: str):
    with _facebook_watch_jobs_lock:
        job = _facebook_watch_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tâche de veille introuvable.")
    result = None
    if job.get("result"):
        result = FacebookWatchScanOut.model_validate(job["result"])
    return FacebookWatchJobOut(
        job_id=job_id,
        status=job["status"],
        message=job.get("message"),
        result=result,
    )


@router.post("/facebook/watch-posts", response_model=FacebookWatchScanOut)
def watch_facebook_posts(
    body: FacebookWatchScanIn | None = None,
    db: Session = Depends(get_db),
):
    """
    Vérifie manuellement une Page ou un groupe Facebook et retourne les publications
    visibles contenant au moins un mot-clé de veille.
    """
    source_url = ((body.source_url if body else None) or "").strip() or (settings.facebook_watch_source_url or "").strip()
    if not source_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="URL de la Page ou du groupe Facebook requise.",
        )
    keywords = [k.strip() for k in ((body.keywords if body else []) or []) if k and k.strip()][:12]
    if not keywords:
        keywords = ["Orange", "Orange Tunisie"]
    return _run_facebook_watch_scan(source_url, keywords, db)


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

    preview_struct = None
    messages: list[str] = []
    comments_excluded_no_profile = 0
    try:
        preview_struct, messages, profile_urls = scrape_facebook_post_comments_selenium(
            post_url,
            headless=settings.facebook_selenium_headless,
            max_scrolls=settings.facebook_selenium_max_scrolls,
            scroll_pause_sec=settings.facebook_selenium_scroll_pause_sec,
            initial_wait_sec=settings.facebook_selenium_initial_wait_sec,
            idle_scrolls_to_stop=settings.facebook_selenium_idle_scrolls_to_stop,
            skip_first_article=settings.facebook_selenium_skip_first_article,
            chrome_user_data_dir=settings.facebook_selenium_chrome_user_data_dir,
            chromedriver_path=settings.facebook_selenium_chromedriver_path,
            post_only=bool(body and body.post_only),
            fast_mode=settings.facebook_selenium_fast_mode,
        )
        # Optionnel : seconde session Chrome (lent, désactivé par défaut).
        # Ne l’activer que si la première passe renvoie trop peu de commentaires.
        primary_customer_comments = filter_out_post_author_comments(
            messages, profile_urls, preview_struct.author if preview_struct else None
        )
        if (
            settings.facebook_selenium_enable_fallback_session
            and len(primary_customer_comments) < settings.facebook_selenium_fallback_min_comments
        ):
            try:
                fallback_profile_dir = (
                    f"{settings.facebook_selenium_chrome_user_data_dir}-fallback"
                    if settings.facebook_selenium_chrome_user_data_dir
                    else None
                )
                fallback_preview, fallback_messages, fallback_profiles = (
                    scrape_facebook_post_comments_selenium(
                        post_url,
                        headless=settings.facebook_selenium_headless,
                        max_scrolls=settings.facebook_selenium_max_scrolls,
                        scroll_pause_sec=settings.facebook_selenium_scroll_pause_sec,
                        initial_wait_sec=settings.facebook_selenium_initial_wait_sec,
                        idle_scrolls_to_stop=settings.facebook_selenium_idle_scrolls_to_stop,
                        skip_first_article=settings.facebook_selenium_skip_first_article,
                        chrome_user_data_dir=fallback_profile_dir,
                        chromedriver_path=settings.facebook_selenium_chromedriver_path,
                        post_only=bool(body and body.post_only),
                        fast_mode=settings.facebook_selenium_fast_mode,
                    )
                )
                if not preview_struct and fallback_preview:
                    preview_struct = fallback_preview
                messages.extend(fallback_messages)
                for author_key, profile_url in fallback_profiles.items():
                    if profile_url or author_key not in profile_urls:
                        profile_urls[author_key] = profile_url
            except Exception as e:
                logger.info("selenium-scrape fallback session unavailable: %s", e)
        messages = filter_scraped_comment_blocks(messages)
        messages = filter_out_post_author_comments(
            messages, profile_urls, preview_struct.author if preview_struct else None
        )
        comments_before_profile_filter = len(messages)
        messages = filter_comments_with_usable_profile(messages, profile_urls)
        comments_excluded_no_profile = comments_before_profile_filter - len(messages)
        # Les deux sessions Selenium peuvent formater différemment le même
        # commentaire (horodatage, caractères Unicode Facebook). Dédupliquer sur
        # l'auteur de profil et le texte visible normalisé, plutôt que sur le
        # bloc brut, afin de ne présenter qu'une fois chaque commentaire.
        unique_messages: list[str] = []
        seen_comment_keys: set[tuple[str, str]] = set()
        for message in messages:
            profile_author = selenium_profile_author_for_block(message, profile_urls)
            display = split_scraped_block_for_display(
                message, author_override=profile_author
            )
            author_key = selenium_author_profile_key(profile_author or display.author)
            body_key = " ".join((display.body or "").split()).casefold().strip(" .·•")
            comment_key = (author_key, body_key)
            if not author_key or comment_key not in seen_comment_keys:
                unique_messages.append(message)
                seen_comment_keys.add(comment_key)
        messages = unique_messages
    except FacebookSeleniumError as e:
        logger.warning("selenium-scrape: %s", e)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(e),
        ) from e
    except Exception as e:
        logger.exception("selenium-scrape failed")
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
        profile_author = selenium_profile_author_for_block(m, profile_urls)
        d = split_scraped_block_for_display(m, author_override=profile_author)
        comments.append(
            ScrapedCommentItem(
                text=m,
                external_ref=selenium_comment_external_ref(m),
                display_author=d.author,
                display_body=d.body,
                profile_url=profile_urls.get(selenium_author_profile_key(profile_author or d.author)),
            )
        )

    return FacebookSeleniumScrapeOut(
        post_preview=prev_one,
        post_preview_author=prev_author,
        post_preview_body=prev_body,
        post_preview_profile_url=profile_urls.get(selenium_author_profile_key(prev_author)),
        comments_total=len(comments),
        comments_excluded_no_profile=comments_excluded_no_profile,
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
    current_user: CurrentUser,
    db: DbSession,
    file: UploadFile = File(...),
    default_source: str = Query("csv", max_length=64),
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
            _, st = ingest_feedback(
                db,
                source=src,
                raw_text=body,
                external_ref=ext,
                owner_user_id=current_user.id,
            )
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
def bot_dispatch_actions(
    payload: WorkflowDispatchPreviewIn,
    current_user: CurrentUser,
    db: DbSession,
):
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
    # Persister le feedback avant l'envoi pour que les e-mails/SMS référencent
    # le vrai identifiant (auparavant un id=0 fictif apparaissait dans les messages).
    fb = Feedback(
        source="bot_assistant",
        raw_text=payload.text.strip(),
        category=payload.category.strip(),
        urgency=payload.urgency.strip(),
        sentiment=payload.sentiment.strip(),
        customer_email=(payload.customer_email or "").strip() or None,
        customer_phone=(payload.customer_phone or "").strip() or None,
        owner_user_id=current_user.id,
    )
    db.add(fb)
    db.commit()
    db.refresh(fb)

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


@router.post("/facebook/selenium-post-comments", response_model=FacebookCollectSummary)
def collect_facebook_selenium_post_comments(
    current_user: CurrentUser,
    db: DbSession,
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
        preview_struct, messages, profile_urls = scrape_facebook_post_comments_selenium(
            post_url,
            headless=settings.facebook_selenium_headless,
            max_scrolls=settings.facebook_selenium_max_scrolls,
            scroll_pause_sec=settings.facebook_selenium_scroll_pause_sec,
            initial_wait_sec=settings.facebook_selenium_initial_wait_sec,
            idle_scrolls_to_stop=settings.facebook_selenium_idle_scrolls_to_stop,
            skip_first_article=settings.facebook_selenium_skip_first_article,
            chrome_user_data_dir=settings.facebook_selenium_chrome_user_data_dir,
            chromedriver_path=settings.facebook_selenium_chromedriver_path,
            fast_mode=settings.facebook_selenium_fast_mode,
        )
        messages = filter_scraped_comment_blocks(messages)
        messages = filter_out_post_author_comments(
            messages, profile_urls, preview_struct.author if preview_struct else None
        )
        messages = filter_comments_with_usable_profile(messages, profile_urls)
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
            owner_user_id=current_user.id,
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
