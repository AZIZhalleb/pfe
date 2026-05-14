"""
Scraping navigateur (Selenium) — périmètre légal / CGU à respecter ; Facebook change souvent le DOM.

Prévoir : fréquence raisonnable, pas de republication de données personnelles inutiles, préférer l’API Graph
(`facebook_collect`) lorsque la page et les tokens le permettent.

Les imports Selenium sont **paresseux** : l’API démarre sans eux ; seul l’endpoint Selenium exige
`pip install -r requirements.txt` dans le venv.
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse


class FacebookSeleniumError(Exception):
    pass


@dataclass
class SeleniumPostPreview:
    """Aperçu du premier bloc « article » (souvent la publication) : auteur / page vs texte."""

    author: str | None
    body: str | None


_FB_HOST = re.compile(r"^(www\.|m\.|web\.)?facebook\.com$", re.I)
_NOISE_LINE = frozenset(
    {
        "j'aime",
        "like",
        "love",
        "répondre",
        "reply",
        "·",
        "voir plus",
        "see more",
        "most relevant",
        "pertinents",
        "photo",
        "vidéo",
        "video",
    }
)


def _normalize_ws(text: str) -> str:
    return " ".join(text.split()).strip()


def _allowed_facebook_url(url: str) -> bool:
    u = urlparse(url.strip())
    if u.scheme not in ("http", "https") or not u.netloc:
        return False
    host = u.netloc.split(":")[0].lower()
    return bool(_FB_HOST.match(host))


def _strip_author_prefix(author: str | None, body: str | None) -> str | None:
    if not author or not body:
        return body
    b = body.strip()
    a = author.strip()
    if b.startswith(a):
        return _normalize_ws(b[len(a) :])
    return b


def _strip_trailing_reaction_count(text: str) -> str:
    """Enlève souvent un compteur de réactions collé en fin de ligne (ex. « … ورد 1 »)."""
    s = _normalize_ws((text or "").strip())
    return _normalize_ws(re.sub(r"\s+\d{1,6}$", "", s))


def _strip_fb_trailing_chrome(text: str) -> str:
    """
    Retire en fin de chaîne les morceaux d’UI Facebook souvent collés au texte par Selenium
    (date relative « 1 j », « 2 h », « Like », « Reply », etc.).
    """
    s = _normalize_ws((text or "").strip())
    patterns = (
        r"(?i)\s+(like|love|répondre|reply|j'aime|haha|wow|care|angry|sad)\s*$",
        r"(?i)\s+\d+\s*(min|mins|minute|minutes|min\.|sec|secs|second|seconds|hour|hours|hr|hrs|day|days|week|weeks|semaine|semaines|sem\.?|month|months|mois|year|years|ans?|jours?|heures?)\b\.?\s*$",
        r"(?i)\s+\d+\s*(j|h|d|w|m|s|mo|yr|y)\b\s*$",
        r"(?i)\s+\d+[jhdmwsy]\s*$",
        r"(?i)\s+\d+sem\.?\s*$",
        r"(?i)\s+(most relevant|pertinents|plus pertinents)\s*$",
        r"\s+\d{1,4}$",
    )
    for _ in range(20):
        prev = s
        for p in patterns:
            s = _normalize_ws(re.sub(p, "", s))
        if s == prev:
            break
    return s


def _clean_scraped_comment_line(line: str) -> str:
    """Prépare une ligne scrapée (commentaire / bulle) avant découpe auteur / corps."""
    s = _normalize_ws(line)
    s = _strip_fb_trailing_chrome(s)
    s = _strip_trailing_reaction_count(s)
    return s


def _trim_trailing_meta_tokens(words: list[str]) -> list[str]:
    """Enlève depuis la fin les paires « chiffre + unité » et mots d’action (like, reply…)."""
    w = list(words)
    junk = frozenset(
        {
            "like",
            "love",
            "reply",
            "répondre",
            "haha",
            "wow",
            "care",
            "angry",
            "sad",
            "pertinents",
            "pertinent",
        }
    )
    units = frozenset(
        {
            "j",
            "h",
            "d",
            "w",
            "m",
            "s",
            "mo",
            "yr",
            "y",
            "min",
            "mins",
            "min.",
            "sec",
            "secs",
            "jour",
            "jours",
            "heure",
            "heures",
            "semaine",
            "semaines",
            "sem",
            "sem.",
            "mois",
            "an",
            "ans",
        }
    )
    while w:
        low = w[-1].lower()
        if low in junk:
            w.pop()
            continue
        if len(w) >= 2 and w[-2].isdigit() and low in units:
            w.pop()
            w.pop()
            continue
        # « 1 sem. », « 2 min. » (abréviations FR fréquentes sur Facebook)
        if len(w) >= 2 and w[-2].isdigit() and re.fullmatch(r"sem\.?", low):
            w.pop()
            w.pop()
            continue
        if len(w) >= 2 and w[-2].isdigit() and re.fullmatch(r"min\.?", low):
            w.pop()
            w.pop()
            continue
        if len(w) >= 1 and re.fullmatch(r"\d+\s*sem\.?", low, re.I):
            w.pop()
            continue
        if re.fullmatch(r"\d+[jhdmwsy]", low, re.I):
            w.pop()
            continue
        if w[-1].isdigit() and len(w[-1]) <= 4:
            w.pop()
            continue
        break
    return w


def _looks_like_meta_only(tx: str) -> bool:
    t = _normalize_ws(tx).lower()
    if not t:
        return True
    if re.fullmatch(r"\d+\s*[jhdmwsy]?", t):
        return True
    if re.fullmatch(r"\d+\s*sem\.?", t, re.I):
        return True
    if re.fullmatch(r"\d+\s*min\.?", t, re.I):
        return True
    if t in _NOISE_LINE or t in {"j", "h", "d", "m", "w", "s", "1j", "2h"}:
        return True
    return False


def _script_letter_counts(s: str) -> tuple[int, int]:
    """Compte approximatif lettres latines vs lettres arabes."""
    lat = ar = 0
    for c in s:
        if "A" <= c <= "Z" or "a" <= c <= "z":
            lat += 1
        elif "\u0600" <= c <= "\u06FF":
            ar += 1
    return lat, ar


def _latin_heavy_text(s: str) -> bool:
    lat, ar = _script_letter_counts(s)
    return lat >= 10 and lat >= ar * 1.2


def _first_two_tokens_look_like_given_name(w0: str, w1: str) -> bool:
    """Prénom + nom souvent en Title Case (ex. Yasser Abidi)."""
    if not w0 or not w1 or len(w0) < 2 or len(w1) < 2:
        return False
    return w0[0].isupper() and w1[0].isupper()


def _tail_pair_looks_like_bad_split(rest: str, last_two: str, words: list[str], full: str) -> bool:
    """
    Les 2 derniers mots ne ressemblent pas à un vrai commentaire (fragment collé au scraping),
    surtout sur texte latin / tunisien latin long.
    """
    if len(words) < 4:
        return False
    lt = (last_two or "").strip()
    rs = (rest or "").strip()
    if len(lt) <= 6 and len(rs) >= 35:
        return True
    if len(rs) >= 45 and len(lt) <= 24 and len(rs) >= len(lt) * 4:
        return True
    w1, w2 = words[-2], words[-1]
    if len(rs) >= 30 and len(w1) <= 2 and len(w2) <= 6:
        return True
    if len(rs) >= 40 and len(w1) <= 3 and len(w2) <= 4:
        return True
    if _latin_heavy_text(full) and len(words) >= 6 and len(lt) < len(rs) * 0.12:
        return True
    return False


def _split_collapsed_author_comment(line: str) -> SeleniumPostPreview:
    """
    Texte sur une seule ligne : heuristique auteur / message.

    - Cas arabe fréquent : tout sauf les 2 derniers mots = auteur (si la queue n’est pas suspecte).
    - Cas latin / mixte long : si les 2 derniers mots sont un minuscule fragment, préférer **Prénom + Nom**
      (2 premiers mots en Title Case) puis le reste comme commentaire.
    """
    s = _clean_scraped_comment_line(line)
    words = _trim_trailing_meta_tokens(s.split())
    if not words:
        return SeleniumPostPreview(None, None)
    if len(words) >= 3:
        rest = _normalize_ws(" ".join(words[:-2]))
        last_two = _normalize_ws(" ".join(words[-2:]))
        if _tail_pair_looks_like_bad_split(rest, last_two, words, s):
            if len(words) >= 3 and _first_two_tokens_look_like_given_name(words[0], words[1]):
                author = _normalize_ws(" ".join(words[:2]))
                body = _normalize_ws(" ".join(words[2:]))
                return SeleniumPostPreview(author[:500], body[:12000] or None)
            if _latin_heavy_text(s):
                return SeleniumPostPreview(None, s[:12000] or None)
        return SeleniumPostPreview(
            rest[:500] or None,
            last_two[:12000] or None,
        )
    if len(words) == 2:
        return SeleniumPostPreview(words[0][:500], words[1][:12000])
    return SeleniumPostPreview(None, words[0][:2000])


def _split_by_link_prefix(
    raw_clean: str, article: Any, By: Any, WebDriverException: type
) -> SeleniumPostPreview | None:
    """Si un lien profil a le même préfixe que le texte brut, sépare auteur / reste."""
    if not raw_clean:
        return None
    candidates: list[str] = []
    try:
        for link in article.find_elements(By.CSS_SELECTOR, "a[role='link']"):
            try:
                t = _normalize_ws(link.text or "")
                href = (link.get_attribute("href") or "").lower()
            except WebDriverException:
                continue
            if not t or len(t) > 160:
                continue
            if any(x in href for x in ("/posts/", "/reel/", "/videos/", "permalink", "/watch")):
                continue
            if t.lower() in _NOISE_LINE:
                continue
            if any(
                h in href
                for h in (
                    "facebook.com",
                    "fb.com",
                    "l.facebook.com",
                    "lm.facebook.com",
                    "m.facebook.com",
                )
            ):
                candidates.append(t)
    except WebDriverException:
        return None
    seen: set[str] = set()
    ordered: list[str] = []
    for c in sorted(set(candidates), key=len, reverse=True):
        if c not in seen:
            seen.add(c)
            ordered.append(c)
    for author in ordered:
        if raw_clean.startswith(author):
            rest = _normalize_ws(raw_clean[len(author) :])
            rest = re.sub(r"^\d+\s*", "", rest).strip()
            rest = _clean_scraped_comment_line(rest)
            if rest:
                return SeleniumPostPreview(author[:500], rest[:12000])
            return SeleniumPostPreview(author[:500], None)
    return None


def _finalize_selenium_preview(
    first_el: Any, raw_flat: str, By: Any, WebDriverException: type
) -> SeleniumPostPreview:
    raw_clean = _clean_scraped_comment_line(raw_flat)
    collapsed = _split_collapsed_author_comment(raw_flat)

    link_p = _split_by_link_prefix(raw_clean, first_el, By, WebDriverException)
    if link_p and link_p.author and link_p.body:
        b = _strip_author_prefix(link_p.author, link_p.body) or link_p.body
        return SeleniumPostPreview(link_p.author[:500], (b or "")[:12000] or None)

    try:
        dom_p = _try_dom_author_body(first_el, By, WebDriverException)
    except WebDriverException:
        dom_p = SeleniumPostPreview(None, None)
    heur_p = _preview_from_flat_text(raw_flat)
    merged = _merge_previews(dom_p, heur_p, raw_flat)

    author = merged.author or (link_p.author if link_p else None) or collapsed.author
    body = merged.body or (link_p.body if link_p else None) or collapsed.body

    if link_p and link_p.author and not link_p.body:
        author = link_p.author
        body = body or collapsed.body

    if author and body:
        body = _strip_author_prefix(author, body) or body
    return SeleniumPostPreview(
        (author or "")[:500] or None,
        (body or "")[:12000] or None,
    )


def _preview_from_flat_text(raw: str) -> SeleniumPostPreview:
    """Découpe le texte brut (souvent plusieurs lignes dans l’accessibilité) en auteur + message."""
    if not (raw or "").strip():
        return SeleniumPostPreview(None, None)
    lines = [ln.strip() for ln in raw.replace("\r", "\n").split("\n") if ln.strip()]
    filtered: list[str] = []
    for ln in lines:
        if re.fullmatch(r"\d+", ln):
            continue
        if ln.lower() in _NOISE_LINE:
            continue
        if len(ln) <= 2 and ln in "+·•":
            continue
        filtered.append(ln)
    if not filtered:
        return SeleniumPostPreview(None, _normalize_ws(raw)[:2000])
    if len(filtered) == 1:
        return _split_collapsed_author_comment(filtered[0])
    # Première ligne courte = souvent le nom affiché ; le reste = contenu
    if len(filtered[0]) <= 120:
        rest = _clean_scraped_comment_line(_normalize_ws(" ".join(filtered[1:])))
        return SeleniumPostPreview(filtered[0], rest[:2000] if rest else None)
    joined = _clean_scraped_comment_line(_normalize_ws(" ".join(filtered)))
    return SeleniumPostPreview(None, joined[:2000] if joined else None)


def split_scraped_block_for_display(raw: str) -> SeleniumPostPreview:
    """Nom + texte pour l’affichage d’un bloc commentaire scrapé (sans élément DOM)."""
    if not (raw or "").strip():
        return SeleniumPostPreview(None, None)
    p = _preview_from_flat_text(raw)
    if p.author and p.body:
        return SeleniumPostPreview(p.author[:500], p.body[:12000])
    if p.author and not p.body:
        rest = _strip_author_prefix(p.author, _normalize_ws(raw)) or ""
        rest = _clean_scraped_comment_line(rest) if rest else ""
        return SeleniumPostPreview(p.author[:500], (rest[:12000] if rest else None))
    if p.body and not p.author:
        return SeleniumPostPreview(None, p.body[:12000])
    return SeleniumPostPreview(None, (_normalize_ws(raw)[:12000] if raw else None))


def _try_dom_author_body(article: Any, By: Any, WebDriverException: type) -> SeleniumPostPreview:
    author: str | None = None
    body: str | None = None
    try:
        for link in article.find_elements(By.CSS_SELECTOR, "a[role='link']"):
            try:
                t = _normalize_ws(link.text or "")
                href = (link.get_attribute("href") or "").lower()
            except WebDriverException:
                continue
            if not t or len(t) > 160:
                continue
            if any(x in href for x in ("/posts/", "/reel/", "/videos/", "permalink", "/events/", "/watch")):
                continue
            if t.lower() in _NOISE_LINE:
                continue
            if "facebook.com" in href or "fb.com" in href:
                author = t
                break
    except WebDriverException:
        pass

    try:
        best = ""
        for node in article.find_elements(By.CSS_SELECTOR, "div[dir='auto'], span[dir='auto']"):
            try:
                tx = _normalize_ws(node.text or "")
            except WebDriverException:
                continue
            if not tx or tx == author:
                continue
            if re.fullmatch(r"\d+", tx):
                continue
            if _looks_like_meta_only(tx):
                continue
            if len(tx) > len(best):
                best = tx
        if best:
            body = best[:12000]
    except WebDriverException:
        pass

    body = _strip_author_prefix(author, body)
    return SeleniumPostPreview(author, body)


def _merge_previews(dom: SeleniumPostPreview, heur: SeleniumPostPreview, raw_flat: str) -> SeleniumPostPreview:
    author = dom.author or heur.author
    # Le DOM prend souvent tout le bloc « article » ; l’heuristique (lignes / derniers mots) est en général plus lisible.
    body = heur.body or dom.body
    if author and body:
        body = _strip_author_prefix(author, body) or body
    if not author and not body and raw_flat.strip():
        return SeleniumPostPreview(None, _normalize_ws(raw_flat)[:2000])
    return SeleniumPostPreview(
        (author or "")[:500] or None,
        (body or "")[:12000] or None,
    )


def _extract_nested_article_texts(
    parent_article: Any,
    *,
    parent_flat_text: str,
    min_comment_chars: int,
    By: Any,
    WebDriverException: type,
    max_blocks: int = 16,
) -> list[str]:
    """
    Facebook imbrique souvent le 1er (voire plusieurs) commentaire(s) sous le bloc « publication ».
    Le `.text` du parent concatène tout, alors que le même commentaire n’existe pas encore comme
    `article` frère au niveau du fil — on collecte les sous-articles pour ne pas les perdre.
    """
    parent_key = _normalize_ws(parent_flat_text)
    out: list[str] = []
    try:
        nested = parent_article.find_elements(By.CSS_SELECTOR, "div[role='article']")
    except WebDriverException:
        return out
    for el in nested[:max_blocks]:
        try:
            t = _normalize_ws(el.text or "")
        except WebDriverException:
            continue
        if len(t) < min_comment_chars:
            continue
        if parent_key and t == parent_key:
            continue
        out.append(t[:12000])
    return out


def _extra_tail_after_post_body(
    raw_flat: str,
    post_preview: SeleniumPostPreview,
    min_comment_chars: int,
) -> list[str]:
    """
    Quand le 1er « article » concatène publication + 1er commentaire sans `role='article'` imbriqué,
    récupère le suffixe après le corps du post (plusieurs préfixes testés car le DOM peut tronquer).
    """
    if not (raw_flat or "").strip():
        return []
    raw_n = _normalize_ws(raw_flat)
    body_norm = _normalize_ws((post_preview.body or "").strip())
    if len(body_norm) < min_comment_chars:
        return []

    needles: list[str] = []
    seen_n: set[str] = set()

    def _add_needle(n: str) -> None:
        n = n.strip()
        if len(n) < min_comment_chars or n in seen_n:
            return
        seen_n.add(n)
        needles.append(n)

    first_line = body_norm.split("\n")[0].strip()
    _add_needle(first_line[:500])
    for cap in (800, 600, 500, 400, 320, 240, 180, 120, 80, 60, 40):
        if len(body_norm) >= cap:
            _add_needle(body_norm[:cap])
        elif body_norm:
            _add_needle(body_norm)

    for needle in needles:
        idx = raw_n.find(needle)
        if idx < 0:
            continue
        tail = _normalize_ws(raw_n[idx + len(needle) :])
        tail = _clean_scraped_comment_line(tail)
        if len(tail) >= min_comment_chars:
            return [tail[:12000]]
    return []


def _import_selenium():
    try:
        from selenium import webdriver
        from selenium.common.exceptions import TimeoutException, WebDriverException
        from selenium.webdriver.chrome.options import Options
        from selenium.webdriver.chrome.service import Service
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait
        from webdriver_manager.chrome import ChromeDriverManager
    except ImportError as e:
        raise FacebookSeleniumError(
            "Module « selenium » (ou webdriver-manager) introuvable. "
            "Dans le dossier backend, avec le venv activé : pip install -r requirements.txt"
        ) from e
    return (
        webdriver,
        TimeoutException,
        WebDriverException,
        Options,
        Service,
        By,
        EC,
        WebDriverWait,
        ChromeDriverManager,
    )


def scrape_facebook_post_comments_selenium(
    post_url: str,
    *,
    headless: bool = True,
    max_scrolls: int = 15,
    scroll_pause_sec: float = 1.5,
    skip_first_article: bool = True,
    page_load_timeout_sec: int = 60,
    chrome_user_data_dir: str = "",
    min_comment_chars: int = 2,
) -> tuple[SeleniumPostPreview | None, list[str]]:
    """
    Ouvre l’URL d’un post Facebook, fait défiler pour charger du contenu, extrait les textes des blocs
    `div[role='article']` (souvent : 1er = publication, suivants = commentaires / sous-arbres).

    Retourne (aperçu structuré du premier bloc si `skip_first_article`, sinon None, liste de textes uniques).
    """
    (
        webdriver,
        TimeoutException,
        WebDriverException,
        Options,
        Service,
        By,
        EC,
        WebDriverWait,
        ChromeDriverManager,
    ) = _import_selenium()

    def _build_chrome(*, headless_: bool, user_data_dir: str) -> Any:
        opts = Options()
        if headless_:
            opts.add_argument("--headless=new")
        opts.add_argument("--window-size=1400,1000")
        opts.add_argument("--disable-gpu")
        opts.add_argument("--no-sandbox")
        opts.add_argument("--disable-dev-shm-usage")
        opts.add_argument("--lang=fr-FR,fr")
        ud = (user_data_dir or "").strip()
        if ud:
            opts.add_argument(f"--user-data-dir={ud}")
            opts.add_argument("--profile-directory=Default")
        svc = Service(ChromeDriverManager().install())
        return webdriver.Chrome(service=svc, options=opts)

    def _collect_article_nodes(driver: Any) -> list:
        feed = driver.find_elements(By.CSS_SELECTOR, "div[role='feed'] div[role='article']")
        if feed:
            return feed
        return driver.find_elements(By.CSS_SELECTOR, "div[role='article']")

    url = (post_url or "").strip()
    if not url:
        raise FacebookSeleniumError("URL vide.")
    if not _allowed_facebook_url(url):
        raise FacebookSeleniumError("URL non Facebook (attendu: facebook.com).")

    driver = _build_chrome(headless_=headless, user_data_dir=chrome_user_data_dir)
    try:
        driver.set_page_load_timeout(page_load_timeout_sec)
        driver.get(url)

        try:
            WebDriverWait(driver, 25).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
        except TimeoutException as e:
            raise FacebookSeleniumError("Timeout: page non chargée.") from e

        cur = (driver.current_url or "").lower()
        if "login" in cur or "checkpoint" in cur or "two_step" in cur:
            raise FacebookSeleniumError(
                "Facebook demande une connexion ou une vérification. "
                "Utilisez un profil Chrome déjà connecté (FACEBOOK_SELENIUM_CHROME_USER_DATA_DIR) "
                "ou l’API Graph."
            )

        time.sleep(2.0)
        for _ in range(max(1, max_scrolls)):
            driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
            time.sleep(max(0.3, scroll_pause_sec))

        articles = _collect_article_nodes(driver)
        texts: list[str] = []
        for el in articles:
            try:
                t = _normalize_ws(el.text or "")
            except WebDriverException:
                continue
            if t:
                texts.append(t)

        post_preview: SeleniumPostPreview | None = None
        comment_blocks: list[str] = list(texts)
        if skip_first_article and articles and texts:
            raw_flat = texts[0]
            try:
                post_preview = _finalize_selenium_preview(articles[0], raw_flat, By, WebDriverException)
            except WebDriverException:
                post_preview = _split_collapsed_author_comment(raw_flat)
            nested_first = _extract_nested_article_texts(
                articles[0],
                parent_flat_text=raw_flat,
                min_comment_chars=min_comment_chars,
                By=By,
                WebDriverException=WebDriverException,
            )
            if not nested_first:
                nested_first = _extra_tail_after_post_body(
                    raw_flat, post_preview, min_comment_chars
                )
            comment_blocks = nested_first + texts[1:]

        seen: set[str] = set()
        out: list[str] = []
        for block in comment_blocks:
            key = _normalize_ws(block)
            if len(key) < min_comment_chars:
                continue
            if key in seen:
                continue
            seen.add(key)
            out.append(key[:12000])

        return post_preview, out
    finally:
        try:
            driver.quit()
        except Exception:
            pass


def selenium_comment_external_ref(message: str) -> str:
    h = hashlib.sha256(_normalize_ws(message).encode("utf-8")).hexdigest()
    return f"fb_sel:{h}"
