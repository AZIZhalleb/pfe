"""
Scraping navigateur (Selenium) — périmètre légal / CGU à respecter ; Facebook change souvent le DOM.

Prévoir : fréquence raisonnable, pas de republication de données personnelles inutiles.

Les imports Selenium sont **paresseux** : l’API démarre sans eux ; seul l’endpoint Selenium exige
`pip install -r requirements.txt` dans le venv.
"""

from __future__ import annotations

import hashlib
import logging
import re
import socket
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

logger = logging.getLogger(__name__)

# Une seule instance Chrome chaude : démarrer Chrome à chaque clic coûte souvent
# 15–40 s, bien plus que le scroll / l’extraction.
_chrome_lock = threading.RLock()
_shared_chrome: Any | None = None
_shared_chrome_key: tuple[Any, ...] | None = None
_facebook_dns_cache: dict[str, str] | None = None
_facebook_dns_cache_at: float = 0.0
_FACEBOOK_DNS_CACHE_TTL_SEC = 600.0


class FacebookSeleniumError(Exception):
    pass


@dataclass
class SeleniumPostPreview:
    """Aperçu du premier bloc « article » (souvent la publication) : auteur / page vs texte."""

    author: str | None
    body: str | None


@dataclass
class SeleniumWatchPost:
    """Publication détectée dans une source Facebook surveillée."""

    post_url: str
    text: str
    author: str | None = None
    matched_keywords: list[str] | None = None
    direct_post_url: bool = True


_FB_HOST = re.compile(r"^(www\.|m\.|web\.)?(facebook\.com|fb\.com|fb\.watch)$", re.I)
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
        "commenter",
        "comment",
        "partager",
        "share",
        "en ligne",
    }
)

# Badges / rôles Facebook (pas le nom du commentateur).
_FB_BADGE_WORDS = frozenset(
    {
        "fan",
        "fans",
        "rising",
        "top",
        "super",
        "loyal",
        "star",
        "badge",
        "contributor",
        "supporter",
        "ambassador",
    }
)
_FB_BADGE_PHRASES = frozenset(
    {
        "rising fan",
        "top fan",
        "super fan",
        "loyal fan",
        "star fan",
        "fan de la page",
        "top contributor",
        "super supporter",
    }
)
# Bruit UI parfois collé avant le vrai nom dans le texte scrapé.
_LEADING_BODY_NOISE = frozenset(
    {
        "montant",
        "rising",
        "top",
        "super",
        "loyal",
        "fan",
        "fans",
        "badge",
        "contributor",
        "supporter",
        "verified",
        "vérifié",
        "verifie",
    }
)

# Bloc entier = légende de la page / chrome Facebook (pas un commentaire utilisateur).
_POST_OR_FEED_MARKERS = (
    "toutes les réactions",
    "all reactions",
    "commentaires",
    "comments",
    "partages",
    "shares",
    "j'aime",
    "commenter",
    "indicateur de statut",
    "status indicator",
    "en ligne",
    "online",
    "a répondu",
    "replied",
    "see more",
    "voir plus",
    "onelink.to",
    "orange.tn",
)


def _normalize_ws(text: str) -> str:
    return " ".join(text.split()).strip()


def _preserve_visible_lines(text: str) -> str:
    """
    Nettoie les espaces à l'intérieur de chaque ligne, sans supprimer les retours
    à la ligne du DOM Facebook. Ces retours séparent souvent le nom en gras du
    commentaire et sont donc plus fiables que toute heuristique sur les mots.
    """
    return "\n".join(_normalize_ws(line) for line in (text or "").splitlines() if _normalize_ws(line))


def _is_fb_badge_label(text: str | None) -> bool:
    """True si le libellé ressemble à un badge Facebook (Rising fan, Fan seul…), pas à un nom."""
    if not text or not str(text).strip():
        return False
    t = _normalize_ws(str(text)).lower()
    if t in _FB_BADGE_PHRASES:
        return True
    if t in _FB_BADGE_WORDS:
        return True
    words = t.split()
    if len(words) == 2 and words[0] in {"rising", "top", "super", "loyal", "star"} and words[1] in {
        "fan",
        "fans",
    }:
        return True
    if len(words) <= 3 and all(w in _FB_BADGE_WORDS or w in {"de", "la", "le", "page"} for w in words):
        return True
    return False


def _strip_leading_body_noise_words(words: list[str]) -> list[str]:
    w = list(words)
    while w and w[0].lower() in _LEADING_BODY_NOISE:
        w.pop(0)
    while len(w) >= 2 and _is_fb_badge_label(_normalize_ws(" ".join(w[:2]))):
        w = w[2:]
    while w and _is_fb_badge_label(w[0]):
        w.pop(0)
    return w


def _normalize_facebook_post_url(url: str) -> str:
    """Nettoie l’URL saisie (espaces, BOM, https manquant) avant navigation Selenium."""
    u = (url or "").strip()
    u = re.sub(r"[\u200b-\u200d\ufeff\u00a0]", "", u)
    if not u:
        return ""
    if not re.match(r"^https?://", u, re.I):
        if u.startswith("//"):
            u = "https:" + u
        elif re.search(r"(facebook\.com|fb\.com|fb\.watch)", u, re.I):
            u = "https://" + u.lstrip("/")
    parsed = urlparse(u)
    if not parsed.netloc and parsed.path and re.match(
        r"^((www\.|m\.|web\.)?(facebook\.com|fb\.com|fb\.watch))", parsed.path, re.I
    ):
        rest = parsed.path
        if parsed.query:
            rest += "?" + parsed.query
        u = "https://" + rest
    return u.strip()


def _allowed_facebook_url(url: str) -> bool:
    u = urlparse(_normalize_facebook_post_url(url) or url.strip())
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


# Mots qui commencent souvent le commentaire (pas un nom de famille).
_COMMENT_START_WORDS = frozenset(
    {
        "merci",
        "bonjour",
        "bonsoir",
        "salut",
        "slm",
        "slt",
        "cc",
        "bjr",
        "please",
        "svp",
        "stp",
        "blhi",
        "belhi",
        "bel7i",
        "kifech",
        "kifach",
        "kifash",
        "chno",
        "chbon",
        "aide",
        "help",
        "pourquoi",
        "problem",
        "probleme",
        "souci",
        "plainte",
    }
)


def _token_is_latin_display_name_part(w: str) -> bool:
    """
    Token susceptible d’être une partie du nom affiché Facebook (prénom / nom),
    pas le début du commentaire (arabizi minuscule, arabe, mots courants).
    """
    w = (w or "").strip()
    if len(w) < 2 or len(w) > 48:
        return False
    low = w.lower()
    if low in _COMMENT_START_WORDS or low in _NOISE_LINE or low in _FB_BADGE_WORDS:
        return False
    lat, ar = _script_letter_counts(w)
    if ar > 0 and lat == 0:
        return False
    if ar > lat:
        return False
    if not any(c.isalpha() for c in w):
        return False
    # Arabizi (ex. N7eb, 3lech, 5g) est du texte de commentaire, jamais une partie fiable d'un nom.
    if any(c.isdigit() for c in w):
        return False
    if w[0].islower():
        return False
    if w[0].isupper():
        return True
    return False


def _guess_author_prefix_len(words: list[str]) -> int:
    """
    Nombre de mots en tête formant le nom affiché (souvent 2 : Prénom Nom),
    avant le commentaire (arabe, arabizi, phrase en minuscules).
    """
    if not words:
        return 0
    n = 0
    for i, w in enumerate(words):
        if i >= 3:
            break
        if _token_is_latin_display_name_part(w):
            n = i + 1
        else:
            break
    if n == 0:
        return 0
    # « Lass Sassi Lass » : le 3ᵉ token répète déjà le préfixe → garder Prénom + Nom.
    if n >= 3 and words[2].casefold() in {words[0].casefold(), words[1].casefold()}:
        n = 2
    if n >= len(words):
        return min(len(words), 2 if n == 2 else 3)
    return n


def _collapse_repeated_author_tokens(words: list[str]) -> tuple[list[str], list[str]] | None:
    """
    Détecte un nom Facebook répété dans le scrape (ex. « Lass Sassi Lass Sassi »).

    Retourne (mots_auteur, mots_corps) ou None.
    """
    if len(words) < 3:
        return None
    for name_len in (2, 1):
        if len(words) < name_len + 1:
            continue
        name = words[:name_len]
        name_cf = [w.casefold() for w in name]
        # Répétition complète : Name Name …
        if len(words) >= 2 * name_len and [w.casefold() for w in words[name_len : 2 * name_len]] == name_cf:
            return name, words[2 * name_len :]
        # Écho partiel : Name + token(s) déjà présents dans le nom
        if words[name_len].casefold() in name_cf:
            i = name_len
            while i < len(words) and words[i].casefold() in name_cf:
                i += 1
            if i > name_len:
                return name, words[i:]
    return None


def _looks_like_display_name_line(line: str) -> bool:
    """Ligne courte type nom affiché Facebook (1–4 tokens Title-Case)."""
    words = [w for w in _normalize_ws(line).split() if w]
    if not (1 <= len(words) <= 4):
        return False
    if len(_normalize_ws(line)) > 80:
        return False
    return all(_token_is_latin_display_name_part(w) for w in words)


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
    - Nom répété par le DOM groupe : « Lass Sassi Lass Sassi » → auteur « Lass Sassi ».
    """
    s = _clean_scraped_comment_line(line)
    words = _strip_leading_body_noise_words(_trim_trailing_meta_tokens(s.split()))
    if not words:
        return SeleniumPostPreview(None, None)

    collapsed = _collapse_repeated_author_tokens(words)
    if collapsed is not None:
        author_words, body_words = collapsed
        author = _normalize_ws(" ".join(author_words))[:500] or None
        body = _normalize_ws(" ".join(body_words))[:12000] or None
        return SeleniumPostPreview(author, body)

    n_name = _guess_author_prefix_len(words)
    if n_name > 0 and n_name < len(words):
        return SeleniumPostPreview(
            _normalize_ws(" ".join(words[:n_name]))[:500],
            _normalize_ws(" ".join(words[n_name:]))[:12000] or None,
        )
    if n_name > 0 and n_name == len(words):
        return SeleniumPostPreview(_normalize_ws(" ".join(words))[:500], None)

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


def _preview_from_known_author(author: str, raw: str) -> SeleniumPostPreview:
    """Construit un aperçu quand l’auteur JS/DOM est déjà connu."""
    known = _normalize_ws(author)[:500] or None
    if not known:
        return _preview_from_flat_text(raw)
    flat = _preview_from_flat_text(raw)
    body = flat.body
    if flat.author and flat.author.casefold() == known.casefold() and body:
        return _refine_scraped_author_body(known, body, raw)
    stripped = _strip_author_prefix(known, _normalize_ws(raw))
    # Si le scrape a collé « Name Name body », retirer aussi la 2ᵉ occurrence.
    if stripped:
        stripped2 = _strip_author_prefix(known, stripped)
        if stripped2 is not None and len(stripped2) < len(stripped):
            stripped = stripped2
    body = (stripped or body or "").strip() or None
    if body:
        body = _clean_scraped_comment_line(body)[:12000] or None
    return _refine_scraped_author_body(known, body, raw)


def _preview_from_article_row(author: str | None, raw: str) -> SeleniumPostPreview:
    """Aperçu post à partir d’une ligne JS (auteur lien + texte article)."""
    known = _normalize_ws(author or "") or None
    if known:
        return _preview_from_known_author(known, raw)
    flat = _preview_from_flat_text(raw)
    collapsed = _split_collapsed_author_comment(_clean_scraped_comment_line(raw))
    flat_body_len = len(flat.body or "")
    collapsed_body_len = len(collapsed.body or "")
    if flat_body_len >= collapsed_body_len and (flat.author or flat.body):
        return _refine_scraped_author_body(flat.author, flat.body, raw)
    return _refine_scraped_author_body(collapsed.author or flat.author, collapsed.body or flat.body, raw)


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
            if t.lower() in _NOISE_LINE or _is_fb_badge_label(t):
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
    return _refine_scraped_author_body(
        (author or "")[:500] or None,
        (body or "")[:12000] or None,
        raw_flat,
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
    while filtered and _is_fb_badge_label(filtered[0]):
        filtered.pop(0)
    if not filtered:
        return SeleniumPostPreview(None, _normalize_ws(raw)[:2000])
    if len(filtered) == 1:
        return _split_collapsed_author_comment(filtered[0])
    # UI groupe : NomDuGroupe puis Poster puis corps
    if (
        len(filtered) >= 3
        and _looks_like_display_name_line(filtered[0])
        and _looks_like_display_name_line(filtered[1])
        and len(filtered[1].split()) <= 3
    ):
        author = filtered[1]
        rest_lines = filtered[2:]
        while rest_lines and re.fullmatch(r"\d+\s*[hdwmy]?", rest_lines[0], re.I):
            rest_lines = rest_lines[1:]
        while rest_lines and rest_lines[0] in {"·", "•", "."}:
            rest_lines = rest_lines[1:]
        rest = _clean_scraped_comment_line(_normalize_ws(" ".join(rest_lines)))
        return SeleniumPostPreview(author[:500], rest[:12000] if rest else None)
    # Première ligne courte = souvent le nom affiché ; le reste = contenu
    if len(filtered[0]) <= 120:
        rest = _clean_scraped_comment_line(_normalize_ws(" ".join(filtered[1:])))
        return SeleniumPostPreview(filtered[0], rest[:12000] if rest else None)
    joined = _clean_scraped_comment_line(_normalize_ws(" ".join(filtered)))
    return SeleniumPostPreview(None, joined[:2000] if joined else None)


def _refine_scraped_author_body(
    author: str | None,
    body: str | None,
    raw: str | None = None,
) -> SeleniumPostPreview:
    """Corrige auteur = badge Fan / Rising fan ou nom encore présent dans le commentaire."""
    a = (author or "").strip() or None
    b = (body or "").strip() or None
    if a and _is_fb_badge_label(a):
        a = None

    if not a and (b or (raw or "").strip()):
        src = _clean_scraped_comment_line(b or raw or "")
        words = _strip_leading_body_noise_words(_trim_trailing_meta_tokens(src.split()))
        n = _guess_author_prefix_len(words)
        if n > 0 and n < len(words):
            a = _normalize_ws(" ".join(words[:n]))
            b = _normalize_ws(" ".join(words[n:])) or None
        elif not b and raw:
            collapsed = _split_collapsed_author_comment(raw)
            if collapsed.author and not _is_fb_badge_label(collapsed.author):
                a, b = collapsed.author, collapsed.body

    if a and b:
        b = _strip_author_prefix(a, b) or b
        bw = _strip_leading_body_noise_words(b.split())
        b = _normalize_ws(" ".join(bw)) if bw else b
        b = _strip_author_prefix(a, b) or b

    if a and _is_fb_badge_label(a):
        a = None
    return SeleniumPostPreview(
        (a or "")[:500] or None,
        (b or "")[:12000] or None,
    )


_TS_LEAD_PUNCT = "·•|-–—:>* \t\ufffd\u200b\u200e\u200f"
_TS_WORD_RE = re.compile(
    r"^\d+\s*(?:sec|secs|min|mins|heures?|hrs?|hours?|jours?|semaines?|weeks?|"
    r"mois|months?|ans?|années?|annees?|years?|sem)\b",
    re.IGNORECASE,
)
_TS_COMPACT_RE = re.compile(r"^\d+\s*[smhdwy]\b", re.IGNORECASE)


def _strip_leading_timestamp(text: str | None) -> str | None:
    """Retire l'horodatage relatif Facebook en tête de commentaire (« 2d », « 1w », « 5 min »…)."""
    if not text:
        return text
    out = _normalize_ws(text).lstrip(_TS_LEAD_PUNCT)
    m = _TS_WORD_RE.match(out) or _TS_COMPACT_RE.match(out)
    if m:
        out = out[m.end() :].lstrip(_TS_LEAD_PUNCT)
    low = out.lower()
    for phrase in ("just now", "à l'instant", "a l'instant", "à l’instant"):
        if low.startswith(phrase):
            out = out[len(phrase) :].lstrip(_TS_LEAD_PUNCT)
            break
    return _normalize_ws(out)


def split_scraped_block_for_display(raw: str, *, author_override: str | None = None) -> SeleniumPostPreview:
    """Nom + texte pour l’affichage d’un bloc commentaire scrapé (sans élément DOM)."""
    if not (raw or "").strip():
        return SeleniumPostPreview(None, None)
    known_author = _normalize_ws(author_override or "")
    clean_raw = _clean_scraped_comment_line(raw)
    if known_author and clean_raw.casefold().startswith(known_author.casefold()):
        body = _normalize_ws(clean_raw[len(known_author) :])
        body = _clean_scraped_comment_line(body) if body else ""
        refined = _refine_scraped_author_body(
            known_author[:500],
            body[:12000] or None,
            raw,
        )
        return SeleniumPostPreview(refined.author, _strip_leading_timestamp(refined.body) or refined.body)
    p = _preview_from_flat_text(raw)
    if p.author and p.body:
        out = SeleniumPostPreview(p.author[:500], p.body[:12000])
    elif p.author and not p.body:
        rest = _strip_author_prefix(p.author, _normalize_ws(raw)) or ""
        rest = _clean_scraped_comment_line(rest) if rest else ""
        out = SeleniumPostPreview(p.author[:500], (rest[:12000] if rest else None))
    elif p.body and not p.author:
        out = SeleniumPostPreview(None, p.body[:12000])
    else:
        out = SeleniumPostPreview(None, (_normalize_ws(raw)[:12000] if raw else None))
    refined = _refine_scraped_author_body(out.author, out.body, raw)
    return SeleniumPostPreview(refined.author, _strip_leading_timestamp(refined.body) or refined.body)


def selenium_author_profile_key(author: str | None) -> str:
    """Clé stable pour associer le nom affiché à son lien de profil extrait du DOM."""
    return _normalize_ws(author or "").casefold()


def selenium_profile_author_for_block(raw: str, profile_urls: dict[str, str]) -> str | None:
    """
    Retrouve le nom complet du lien de profil placé au début d'un commentaire.
    Facebook peut aplatir le texte du commentaire et faire croire qu'un nom long
    s'arrête après trois mots : le texte du lien est alors la source fiable.
    """
    raw_key = selenium_author_profile_key(raw)
    # Les commentaires imbriqués peuvent commencer directement par le texte et
    # placer le nom de l'auteur sur une ligne suivante. On cherche donc aussi
    # le nom dans le début du bloc, pas seulement au premier caractère.
    searchable_key = raw_key[:800]
    matches = [
        author
        for author in profile_urls
        if author
        and (
            raw_key.startswith(author)
            or (len(author) >= 4 and author in searchable_key)
        )
    ]
    return max(matches, key=len) if matches else None


def filter_comments_with_usable_profile(
    blocks: list[str],
    profile_urls: dict[str, str],
) -> list[str]:
    """
    Conserve uniquement les commentaires dont l'auteur possède un lien de
    profil Facebook exploitable. Un pseudonyme sans profil ne peut pas être
    recontacté dans le workflow et est donc exclu.
    """
    kept: list[str] = []
    for block in blocks:
        author = selenium_profile_author_for_block(block, profile_urls)
        if not author:
            # Dernier secours : la découpe du bloc retrouve parfois le nom même
            # lorsque Facebook a déplacé les lignes dans le DOM.
            try:
                author = split_scraped_block_for_display(block).author
            except Exception:
                author = None
        profile_url = profile_urls.get(selenium_author_profile_key(author))
        if profile_url:
            kept.append(block)
    return kept


# Identités de la page Orange : tout commentaire signé par ces noms est une
# réponse « admin » (pas un client) et doit être écarté.
_PAGE_AUTHOR_KEYS = frozenset(
    {
        selenium_author_profile_key(n)
        for n in ("Orange", "Orange Tunisie", "OrangeTN", "Orange TN", "Orange Tunisia")
    }
)


def comment_is_from_post_author(raw: str, comment_author: str | None, post_author: str | None) -> bool:
    """
    True si le commentaire provient de la page / de l'auteur du post (réponse
    « admin » type « Orange »), et non d'un client. Ces réponses ne sont pas
    des réclamations et ne doivent pas apparaître dans les commentaires clients.
    """
    a = selenium_author_profile_key(comment_author)
    p = selenium_author_profile_key(post_author)
    if a and (a in _PAGE_AUTHOR_KEYS or (p and a == p)):
        return True
    # Badge « Author » / « Auteur » que Facebook affiche sur les réponses de
    # l'auteur de la publication. Il apparaît en tête du bloc, parfois collé au
    # nom (« Author عسلامة … »), donc on teste le premier mot des premières lignes.
    seen = 0
    for line in (raw or "").splitlines():
        norm = _normalize_ws(line)
        if not norm:
            continue
        first = norm.split()[0].strip(":·•|-–—").lower()
        if first in ("author", "auteur"):
            return True
        seen += 1
        if seen >= 6:
            break
    return False


def filter_out_post_author_comments(
    blocks: list[str],
    profile_urls: dict[str, str],
    post_author: str | None,
) -> list[str]:
    """Retire les réponses écrites par la page/auteur du post (ex. « Orange »)."""
    kept: list[str] = []
    for block in blocks:
        author = selenium_profile_author_for_block(block, profile_urls)
        if not author:
            try:
                author = split_scraped_block_for_display(block).author
            except Exception:
                author = None
        if comment_is_from_post_author(block, author, post_author):
            continue
        kept.append(block)
    return kept


def _public_facebook_profile_url(href: str) -> str | None:
    """Garde uniquement les liens directs de profil Facebook, sans tracking."""
    raw = (href or "").strip()
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").rstrip("/")
    if host not in {"facebook.com", "www.facebook.com", "m.facebook.com"} or not path:
        return None
    if path.lower() == "/l.php":
        target = (parse_qs(parsed.query).get("u") or [""])[0]
        return _public_facebook_profile_url(unquote(target)) if target else None
    # Hovercard / user.php?id=
    if "user.php" in path.lower():
        match = re.search(r"(?:^|&)id=(\d+)(?:&|$)", parsed.query)
        if match:
            return f"https://www.facebook.com/profile.php?id={match.group(1)}"
    # Dans les groupes, Facebook ne donne pas toujours /profile.php?id=… :
    # le nom du commentateur pointe vers /groups/<groupe>/user/<identifiant>.
    # Cet identifiant est bien celui du profil membre et permet de construire
    # une URL de profil exploitable pour le workflow.
    group_member = re.fullmatch(r"/groups/[^/]+/user/(\d+)", path, flags=re.I)
    if group_member:
        return f"https://www.facebook.com/profile.php?id={group_member.group(1)}"
    people = re.fullmatch(r"/people/[^/]+/(\d+)", path, flags=re.I)
    if people:
        return f"https://www.facebook.com/profile.php?id={people.group(1)}"
    blocked_prefixes = (
        "/posts",
        "/reel",
        "/reels",
        "/videos",
        "/watch",
        "/groups",
        "/photo",
        "/events",
        "/help",
        "/friends",
        "/saved",
        "/onthisday",
        "/professional_dashboard",
        "/policies",
        "/business",
        "/settings",
        "/marketplace",
        "/gaming",
        "/messages",
    )
    if path.lower().startswith(blocked_prefixes):
        return None
    if path.lower() == "/profile.php":
        match = re.search(r"(?:^|&)id=(\d+)(?:&|$)", parsed.query)
        return f"https://www.facebook.com/profile.php?id={match.group(1)}" if match else None
    if path.count("/") != 1:
        return None
    return f"https://www.facebook.com{path}"


def _author_names_match(left: str | None, right: str | None) -> bool:
    a = selenium_author_profile_key(left)
    b = selenium_author_profile_key(right)
    return bool(a and b and a == b)


def _best_profile_url_from_hrefs(
    hrefs: list[str] | tuple[str, ...] | None,
    *,
    author: str | None = None,
) -> str | None:
    """
    Première URL de profil exploitable.
    Si `author` est fourni, ne renvoie une URL que si le href est un profil
    « membre de groupe » / profile.php — le filtrage par nom se fait ailleurs (DOM/JS).
    Sans auteur, ne pas deviner (évite d’ouvrir le mauvais profil).
    """
    if not author:
        return None
    for href in hrefs or []:
        url = _public_facebook_profile_url(str(href))
        if url:
            # Sans libellé du lien ici, on refuse les vanity URL ambiguës :
            # on n’accepte que les ids numériques (profile.php?id= / people / group user).
            if "profile.php?id=" in url:
                return url
    return None


def _extract_user_id_near_author_name(snippet: str, author: str) -> str | None:
    """Dans une fenêtre autour du nom, n’accepte que des motifs name↔id structurés."""
    s = snippet or ""
    author_norm = _normalize_ws(author or "")
    if not s or not author_norm:
        return None
    name_re = re.escape(author_norm)
    for pattern in (
        rf'"name"\s*:\s*"{name_re}"\s*,\s*"id"\s*:\s*"(\d{{5,}})"',
        rf'"id"\s*:\s*"(\d{{5,}})"\s*,\s*"name"\s*:\s*"{name_re}"',
        rf'"name"\s*:\s*"{name_re}"[^\\]{{0,120}}?"id"\s*:\s*"(\d{{5,}})"',
        rf'"id"\s*:\s*"(\d{{5,}})"[^\\]{{0,120}}?"name"\s*:\s*"{name_re}"',
        rf'"__typename"\s*:\s*"User"[^\\]{{0,80}}?"name"\s*:\s*"{name_re}"[^\\]{{0,80}}?"id"\s*:\s*"(\d{{5,}})"',
        rf'"__typename"\s*:\s*"User"[^\\]{{0,80}}?"id"\s*:\s*"(\d{{5,}})"[^\\]{{0,80}}?"name"\s*:\s*"{name_re}"',
    ):
        match = re.search(pattern, s, flags=re.I | re.DOTALL)
        if match:
            return match.group(1)
    # Lien membre de groupe immédiatement autour du nom affiché (pas n’importe où).
    for match in re.finditer(re.escape(author_norm), s, flags=re.I):
        region = s[max(0, match.start() - 80) : min(len(s), match.end() + 160)]
        uid = re.search(r"/groups/[^/\"'\\]+/user/(\d{5,})", region, flags=re.I)
        if uid:
            return uid.group(1)
        uid = re.search(r"profile\.php\?id=(\d{5,})", region, flags=re.I)
        if uid:
            return uid.group(1)
    return None


def _profile_url_from_facebook_html(html: str, author: str | None) -> str | None:
    """
    Récupère profile.php?id=… depuis le HTML embarqué (Relay/JSON).
    Strict : le nom de l’auteur doit être lié à l’id (évite un autre profil de la page).
    """
    raw = html or ""
    author_norm = _normalize_ws(author or "")
    if not raw or not author_norm:
        return None

    name_re = re.escape(author_norm)
    for pattern in (
        rf'"name"\s*:\s*"{name_re}"\s*,\s*"id"\s*:\s*"(\d{{5,}})"',
        rf'"id"\s*:\s*"(\d{{5,}})"\s*,\s*"name"\s*:\s*"{name_re}"',
        rf'"name"\s*:\s*"{name_re}"[^\\]{{0,220}}?"id"\s*:\s*"(\d{{5,}})"',
        rf'"id"\s*:\s*"(\d{{5,}})"[^\\]{{0,220}}?"name"\s*:\s*"{name_re}"',
        rf'"__typename"\s*:\s*"User"[^\\]{{0,120}}?"name"\s*:\s*"{name_re}"[^\\]{{0,120}}?"id"\s*:\s*"(\d{{5,}})"',
        rf'"__typename"\s*:\s*"User"[^\\]{{0,120}}?"id"\s*:\s*"(\d{{5,}})"[^\\]{{0,120}}?"name"\s*:\s*"{name_re}"',
    ):
        m = re.search(pattern, raw, flags=re.I | re.DOTALL)
        if m:
            return f"https://www.facebook.com/profile.php?id={m.group(1)}"

    for match in re.finditer(re.escape(author_norm), raw, flags=re.I):
        start = max(0, match.start() - 200)
        end = min(len(raw), match.end() + 200)
        uid = _extract_user_id_near_author_name(raw[start:end], author_norm)
        if uid:
            return f"https://www.facebook.com/profile.php?id={uid}"
    return None


def _js_find_author_profile(driver: Any, author: str | None) -> str | None:  # pragma: no cover - Selenium JS bridge
    """Cherche un lien profil dont le libellé correspond exactement à l’auteur du post."""
    target = _normalize_ws(author or "")
    if not target:
        return None
    try:
        href = driver.execute_script(
            """
            const target = (arguments[0] || '').replace(/\\s+/g, ' ').trim().toLowerCase();
            if (!target) return '';
            const normalize = (s) => (s || '').replace(/\\s+/g, ' ').trim().toLowerCase()
              .replace(/^profil de\\s+/i, '')
              .replace(/'s profile$/i, '')
              .replace(/\\s+profile$/i, '');
            const scored = [];
            for (const a of document.querySelectorAll('a[href]')) {
              const href = a.href || '';
              const h = href.toLowerCase();
              if (!h.includes('facebook.com') && !h.includes('fb.com')) continue;
              if (h.includes('/posts/') || h.includes('/reel/') || h.includes('/watch') || h.includes('permalink')) continue;
              if (h.includes('/groups/') && !/\\/groups\\/[^/]+\\/user\\/\\d+/i.test(h)) continue;
              const rawName = (a.innerText || a.getAttribute('aria-label') || '')
                .replace(/\\s+/g, ' ').trim();
              if (!rawName || rawName.length > 160) continue;
              const name = normalize(rawName);
              // Correspondance stricte uniquement (évite d’ouvrir un autre compte).
              if (name !== target) continue;
              let score = 1;
              if (/profile\\.php\\?id=\\d+/i.test(h)) score = 6;
              else if (/\\/groups\\/[^/]+\\/user\\/\\d+/i.test(h)) score = 6;
              else if (/\\/people\\/[^/]+\\/\\d+/i.test(h)) score = 5;
              else if (!h.includes('/groups/')) score = 3;
              // Préférer les liens dans le premier article (publication).
              const inFirstArticle = !!(a.closest("div[role='article']"));
              if (inFirstArticle) score += 2;
              scored.push({ href, score });
            }
            scored.sort((a, b) => b.score - a.score);
            return scored.length ? scored[0].href : '';
            """,
            target,
        )
    except Exception:
        return None
    return _public_facebook_profile_url(str(href or ""))


def _author_profile_from_article(  # pragma: no cover - Selenium element adapter
    article: Any,
    By: Any,
    WebDriverException: type,
    *,
    expected_author: str | None = None,
) -> tuple[str, str | None] | None:
    """Extrait le href cliquable du nom d'auteur visible dans un commentaire."""
    try:
        for link in article.find_elements(By.CSS_SELECTOR, "a[href]"):
            try:
                author = _normalize_ws(link.text or "") or _normalize_ws(
                    link.get_attribute("aria-label") or ""
                )
                href = link.get_attribute("href") or ""
                if _is_facebook_group_non_member_href(href):
                    continue
                profile_url = _public_facebook_profile_url(href)
            except WebDriverException:
                continue
            if not author or len(author) > 160 or _is_fb_badge_label(author):
                continue
            if expected_author and not _author_names_match(author, expected_author):
                continue
            if profile_url:
                return author, profile_url
            # Un nom visible sans URL vérifiable reste volontairement exclu :
            # il peut s'agir d'un pseudonyme Facebook, impossible à recontacter.
    except WebDriverException:
        pass
    return None


def _try_dom_author_body(article: Any, By: Any, WebDriverException: type) -> SeleniumPostPreview:  # pragma: no cover - Selenium element adapter
    author: str | None = None
    body: str | None = None
    try:
        for link in article.find_elements(By.CSS_SELECTOR, "a[href]"):
            try:
                t = _normalize_ws(link.text or "")
                href_raw = link.get_attribute("href") or ""
                href = href_raw.lower()
            except WebDriverException:
                continue
            if not t or len(t) > 160:
                continue
            if any(x in href for x in ("/posts/", "/reel/", "/videos/", "permalink", "/events/", "/watch")):
                continue
            if _is_facebook_group_non_member_href(href_raw):
                continue
            if t.lower() in _NOISE_LINE or _is_fb_badge_label(t):
                continue
            if (
                _public_facebook_profile_url(href_raw)
                or (href.startswith("/") and not href.startswith(("/l.php", "/share", "/login")))
                or "facebook.com" in href
                or "fb.com" in href
            ):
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
    dom_author = dom.author if dom.author and not _is_fb_badge_label(dom.author) else None
    heur_author = heur.author if heur.author and not _is_fb_badge_label(heur.author) else None
    author = heur_author or dom_author
    # Le DOM prend souvent tout le bloc « article » ; l’heuristique (lignes / derniers mots) est en général plus lisible.
    body = heur.body or dom.body
    if author and body:
        body = _strip_author_prefix(author, body) or body
    if not author and not body and raw_flat.strip():
        return SeleniumPostPreview(None, _normalize_ws(raw_flat)[:2000])
    return _refine_scraped_author_body(
        (author or "")[:500] or None,
        (body or "")[:12000] or None,
        raw_flat,
    )


def _text_looks_like_post_or_feed_block(text: str) -> bool:
    """True si le texte ressemble à la publication + compteurs / barre d’actions, pas à un commentaire seul."""
    t = _normalize_ws(text)
    if not t:
        return True
    low = t.lower()
    marker_hits = sum(1 for m in _POST_OR_FEED_MARKERS if m in low)
    if marker_hits >= 2:
        return True
    if marker_hits >= 1 and len(t) > 280:
        return True
    if re.search(r"\d+\s*(k|m)?\s*commentaires?", low) or re.search(r"\d+\s*comments?", low):
        return True
    if re.search(r"\d+\s*partages?", low) or re.search(r"\d+\s*shares?", low):
        return True
    if "http://" in low or "https://" in low:
        if len(t) > 200 and marker_hits >= 1:
            return True
    return False


# Textes de la page de connexion / inscription Facebook (pas des commentaires).
_LOGIN_UI_PHRASES = (
    "voir plus sur facebook",
    "see more on facebook",
    "mot de passe oublié",
    "forgotten password",
    "forgot password",
    "créer un compte",
    "create a new account",
    "create new account",
    "créer un nouveau compte",
    "code qr",
    "scannez le code",
    "scan the qr",
    "confirmez que les codes",
    "log in to facebook",
    "log into facebook",
    "se connecter à facebook",
    "connectez-vous à facebook",
    "comment as ",
    "commenter en tant que",
)
_LOGIN_UI_WORDS = frozenset(
    {
        "voir",
        "plus",
        "mot",
        "passe",
        "oublié",
        "créer",
        "compte",
        "nouveau",
        "scannez",
        "scanner",
        "code",
        "qr",
        "confirmez",
        "connecter",
        "connexion",
        "see",
        "more",
        "forgotten",
        "password",
        "create",
        "account",
        "login",
        "signup",
        "ou",
        "or",
    }
)


def _text_looks_like_login_or_signup_ui(text: str | None) -> bool:
    if not text or not str(text).strip():
        return True
    t = _normalize_ws(str(text)).lower()
    if any(p in t for p in _LOGIN_UI_PHRASES):
        return True
    words = [w for w in t.split() if w]
    if not words:
        return True
    if len(words) <= 4 and all(w.lower() in _LOGIN_UI_WORDS for w in words):
        return True
    if len(t) <= 18 and all(w.lower() in _LOGIN_UI_WORDS for w in words):
        return True
    return False


def filter_scraped_comment_blocks(blocks: list[str]) -> list[str]:
    """Retire le bruit UI (page de connexion Facebook, etc.)."""
    out: list[str] = []
    seen: set[str] = set()
    for b in blocks or []:
        k = _normalize_ws(b)
        if len(k) < 2 or k in seen or _text_looks_like_login_or_signup_ui(k):
            continue
        seen.add(k)
        out.append(_preserve_visible_lines(b) or k)
    return out


def _block_contains_post_body(block: str, post_body: str | None) -> bool:
    """Le bloc inclut la légende du post (à exclure de la liste commentaires)."""
    if not post_body or len(post_body.strip()) < 40:
        return False
    b = _normalize_ws(block)
    pb = _normalize_ws(post_body)
    if b == pb:
        return True
    if pb in b and len(b) <= len(pb) * 1.15:
        return True
    if len(pb) >= 80 and pb[:80] in b and len(b) > len(pb) + 40:
        return True
    return False


def _should_keep_as_comment(
    block: str,
    *,
    post_preview: SeleniumPostPreview | None,
    first_article_raw: str | None,
) -> bool:
    if not block or _looks_like_meta_only(block):
        return False
    if _text_looks_like_login_or_signup_ui(block):
        return False
    if _text_looks_like_post_or_feed_block(block):
        return False
    low = _normalize_ws(block).lower()
    if low in {"en ligne", "online"} or low.startswith("indicateur de statut"):
        return False
    if first_article_raw:
        fr = _normalize_ws(first_article_raw)
        bn = _normalize_ws(block)
        if bn == fr:
            return False
        if len(fr) > 150 and fr[:150] in bn:
            return False
    if post_preview and post_preview.body:
        if _block_contains_post_body(block, post_preview.body):
            return False
    return True


def _sanitize_post_preview(preview: SeleniumPostPreview | None) -> SeleniumPostPreview | None:
    """Aperçu court : pas la légende complète ni le fil commentaires dans « Publication »."""
    if not preview:
        return None
    body = (preview.body or "").strip()
    if body and _text_looks_like_post_or_feed_block(body):
        body = None
    if body and len(body) > 400:
        body = body[:397] + "…"
    author = (preview.author or "").strip() or None
    if author and _looks_like_meta_only(author):
        author = None
    if not author and not body:
        return None
    return SeleniumPostPreview(author, body)


def _collect_comment_blocks_from_articles(  # pragma: no cover - Selenium DOM collection
    articles: list,
    texts: list[str],
    *,
    post_article_index: int | None,
    post_preview: SeleniumPostPreview | None,
    min_comment_chars: int,
    By: Any,
    WebDriverException: type,
) -> list[str]:
    """Ne garde que des blocs commentaire (pas la légende du post ni le panneau global).

    `post_article_index` : index de l'article qui EST réellement la publication
    (ou None si la publication n'est pas un article, cas fréquent des URLs
    /posts/pfbid… où la légende provient du texte de la page). On ne saute que
    cet article-là ; tous les autres sont traités comme des commentaires, ce qui
    évite de perdre un vrai commentaire placé en tête.
    """
    blocks: list[str] = []
    has_post_article = (
        post_article_index is not None and 0 <= post_article_index < len(articles)
    )
    post_raw = (
        texts[post_article_index]
        if (has_post_article and post_article_index < len(texts))
        else None
    )

    if has_post_article:
        blocks.extend(
            _extract_nested_article_texts(
                articles[post_article_index],
                parent_flat_text=post_raw or "",
                min_comment_chars=min_comment_chars,
                By=By,
                WebDriverException=WebDriverException,
            )
        )
        if not blocks:
            blocks.extend(_extra_tail_after_post_body(post_raw or "", post_preview or SeleniumPostPreview(None, None), min_comment_chars))

    for idx in range(len(articles)):
        if idx == post_article_index:
            continue
        el = articles[idx]
        try:
            flat = _preserve_visible_lines(el.text or "")
        except WebDriverException:
            continue
        if not flat:
            continue
        nested = _extract_nested_article_texts(
            el,
            parent_flat_text=flat,
            min_comment_chars=min_comment_chars,
            By=By,
            WebDriverException=WebDriverException,
        )
        if nested:
            blocks.extend(nested)
        elif len(flat) <= 900:
            blocks.append(flat)
        else:
            try:
                deep = el.find_elements(By.CSS_SELECTOR, "div[role='article']")
            except WebDriverException:
                deep = []
            if not deep:
                try:
                    deep = el.find_elements(By.CSS_SELECTOR, "div[role='article']")
                except WebDriverException:
                    deep = []
            for sub in deep[:24]:
                try:
                    st = _preserve_visible_lines(sub.text or "")
                except WebDriverException:
                    continue
                if len(st) >= min_comment_chars and st != flat:
                    blocks.append(st[:12000])

    # La publication est déjà exclue par son index explicite ci-dessus. Ne pas
    # redonner `post_preview` ici : pour certains liens /posts/pfbid…, Facebook
    # ne fournit pas d'article de publication et l'heuristique du preview peut
    # reprendre le premier commentaire client comme « corps du post », ce qui le
    # ferait rejeter à tort.
    return [
        b
        for b in blocks
        if _should_keep_as_comment(b, post_preview=None, first_article_raw=post_raw)
    ]


def _extract_nested_article_texts(  # pragma: no cover - Selenium nested DOM collection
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
            t = _preserve_visible_lines(el.text or "")
        except WebDriverException:
            continue
        if len(t) < min_comment_chars:
            continue
        if parent_key and t == parent_key:
            continue
        out.append(t[:12000])

    # Le commentaire PARENT lui-même (ex. le client) n'est pas un « article »
    # imbriqué : sans ça, un commentaire avec réponses (souvent la réponse de la
    # page Orange) écrasait le vrai commentaire client, qui disparaissait.
    if out:
        own = parent_key
        for t in out:
            own = own.replace(_normalize_ws(t), " ")
        own = _normalize_ws(own)
        if len(own) >= min_comment_chars and own != parent_key:
            out.insert(0, own[:12000])
    return out


def _extra_tail_after_post_body(  # pragma: no cover - Selenium parent-block fallback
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


def _resolve_selenium_chrome_profile(user_data_dir: str) -> tuple[str, str]:
    """
    Évite d’utiliser le dossier « User Data » principal (souvent verrouillé si Chrome est ouvert).
    Utilise un sous-dossier dédié ClientFeedbackSelenium à côté du profil Chrome.
    """
    raw = (user_data_dir or "").strip()
    if not raw:
        return "", "Default"
    p = Path(raw)
    if p.name.lower() == "user data":
        p = p.parent / "ClientFeedbackSelenium"
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise FacebookSeleniumError(f"Impossible de créer le profil Chrome Selenium : {p} ({e})") from e
    return str(p.resolve()), "Default"


def _clear_chrome_profile_locks(user_data_dir: str) -> None:
    """Retire les verrous laissés par un Chrome Selenium planté (DevToolsActivePort)."""
    root = Path(user_data_dir or "")
    if not root.is_dir():
        return
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket", "DevToolsActivePort"):
        for path in (root / name, root / "Default" / name):
            try:
                if path.exists() or path.is_symlink():
                    path.unlink()
            except OSError:
                continue


def _kill_chrome_using_profile(user_data_dir: str) -> None:
    """Ferme uniquement les Chrome qui utilisent le profil Selenium dédié."""
    marker = (user_data_dir or "").replace("/", "\\").casefold()
    if not marker:
        return
    try:
        import subprocess

        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                (
                    "Get-CimInstance Win32_Process -Filter \"Name = 'chrome.exe'\" |"
                    " Where-Object { $_.CommandLine -like '*ClientFeedbackSelenium*' } |"
                    " ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
                ),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if completed.returncode not in (0, None):
            logger.debug("kill selenium chrome rc=%s", completed.returncode)
    except Exception:
        logger.debug("kill selenium chrome ignored", exc_info=True)


def _start_chrome_driver(  # pragma: no cover - requires local Chrome/driver integration
    webdriver: Any,
    Service: Any,
    ChromeDriverManager: Any,
    Options: Any,
    *,
    headless: bool,
    host_rules: str,
    chrome_user_data_dir: str = "",
    chromedriver_path: str = "",
    page_load_timeout_sec: int = 25,
    force_kill_profile: bool = True,
) -> Any:
    """Démarre Chrome avec retries si le profil Selenium est verrouillé."""
    user_data_dir, profile_dir = _resolve_selenium_chrome_profile(chrome_user_data_dir)
    last_error: Exception | None = None
    for attempt in range(2):
        opts = Options()
        # "none" = driver.get() returns immédiatement ; on attend ensuite le DOM utile.
        # "eager/normal" fait souvent attendre Facebook 30–90s pour rien.
        opts.page_load_strategy = "none"
        if headless:
            opts.add_argument("--headless=new")
        else:
            opts.add_argument("--window-position=-32000,-32000")
        opts.add_argument("--window-size=1400,1000")
        opts.add_argument("--disable-gpu")
        opts.add_argument("--no-sandbox")
        opts.add_argument("--disable-dev-shm-usage")
        opts.add_argument("--disable-extensions")
        opts.add_argument("--disable-notifications")
        opts.add_argument("--disable-features=DnsOverHttps,AsyncDns,UseDnsHttpsSvcb")
        opts.add_argument("--disable-ipv6")
        opts.add_argument(f"--host-resolver-rules={host_rules}")
        opts.add_argument("--lang=fr-FR,fr")
        opts.add_argument("--remote-debugging-port=0")
        opts.add_argument("--no-first-run")
        opts.add_argument("--no-default-browser-check")
        opts.add_argument(
            "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        opts.add_argument("--blink-settings=imagesEnabled=false")
        opts.add_argument("--disable-blink-features=AutomationControlled")
        opts.add_experimental_option("excludeSwitches", ["enable-automation"])
        opts.add_experimental_option("useAutomationExtension", False)
        if user_data_dir:
            # PowerShell kill à chaque démarrage est très lent : seulement si profil verrouillé.
            if attempt > 0 or (force_kill_profile and _chrome_profile_looks_locked(user_data_dir)):
                _kill_chrome_using_profile(user_data_dir)
                _clear_chrome_profile_locks(user_data_dir)
            opts.add_argument(f"--user-data-dir={user_data_dir}")
            opts.add_argument(f"--profile-directory={profile_dir}")
        try:
            service = _build_chrome_service(Service, ChromeDriverManager, chromedriver_path=chromedriver_path)
            driver = webdriver.Chrome(service=service, options=opts)
            driver.set_page_load_timeout(page_load_timeout_sec)
            try:
                driver.set_script_timeout(8)
            except Exception:
                pass
            return driver
        except Exception as e:
            last_error = e
            message = str(e).casefold()
            if "devtoolsactiveport" in message or "chrome failed to start" in message or "crashed" in message:
                if user_data_dir:
                    _kill_chrome_using_profile(user_data_dir)
                    _clear_chrome_profile_locks(user_data_dir)
                time.sleep(0.6)
                continue
            raise FacebookSeleniumError(f"Impossible de démarrer Chrome Selenium : {e!s}") from e
    raise FacebookSeleniumError(
        "Chrome Selenium a planté (profil verrouillé). Fermez les fenêtres Chrome du profil "
        "ClientFeedbackSelenium, puis réessayez."
    ) from last_error


def _chrome_profile_looks_locked(user_data_dir: str) -> bool:
    root = Path(user_data_dir or "")
    if not root.is_dir():
        return False
    return any(
        (root / name).exists() or (root / "Default" / name).exists()
        for name in ("SingletonLock", "SingletonCookie", "SingletonSocket", "DevToolsActivePort")
    )


def _chrome_session_key(
    *,
    headless: bool,
    chrome_user_data_dir: str,
    chromedriver_path: str,
) -> tuple[Any, ...]:
    user_data_dir, profile_dir = _resolve_selenium_chrome_profile(chrome_user_data_dir)
    return (bool(headless), user_data_dir or "", profile_dir or "", (chromedriver_path or "").strip())


def _chrome_driver_alive(driver: Any) -> bool:
    """Ne jamais utiliser current_url ici : sur un onglet Facebook coincé ça peut bloquer 30–90s."""
    try:
        driver.set_script_timeout(1.5)
        return driver.execute_script("return 1") == 1
    except Exception:
        return False


def _reset_chrome_navigation_state(driver: Any) -> None:  # pragma: no cover - Selenium tab reset
    """Évite d’enchaîner deux posts Facebook dans le même onglet (SPA de plus en plus lente)."""
    try:
        driver.set_page_load_timeout(5)
        driver.get("about:blank")
    except Exception:
        try:
            driver.execute_script("window.stop(); location.href='about:blank';")
        except Exception:
            pass
    # Ferme les onglets supplémentaires accumulés.
    try:
        handles = list(driver.window_handles)
        if len(handles) > 1:
            current = driver.current_window_handle
            for handle in handles:
                if handle == current:
                    continue
                try:
                    driver.switch_to.window(handle)
                    driver.close()
                except Exception:
                    continue
            driver.switch_to.window(driver.window_handles[0])
    except Exception:
        pass


def _quit_chrome_driver(driver: Any | None) -> None:
    if driver is None:
        return
    try:
        driver.quit()
    except Exception:
        pass


def acquire_shared_chrome_driver(  # pragma: no cover - Selenium browser session reuse
    webdriver: Any,
    Service: Any,
    ChromeDriverManager: Any,
    Options: Any,
    *,
    headless: bool,
    host_rules: str,
    chrome_user_data_dir: str = "",
    chromedriver_path: str = "",
    page_load_timeout_sec: int = 25,
) -> Any:
    """
    Réutilise une instance Chrome déjà ouverte entre les scrapes.
    Premier clic : démarrage lent. Clics suivants : navigation seule (beaucoup plus rapide).
    """
    global _shared_chrome, _shared_chrome_key
    key = _chrome_session_key(
        headless=headless,
        chrome_user_data_dir=chrome_user_data_dir,
        chromedriver_path=chromedriver_path,
    )
    _chrome_lock.acquire()
    try:
        if _shared_chrome is not None and _shared_chrome_key == key and _chrome_driver_alive(_shared_chrome):
            try:
                _shared_chrome.set_page_load_timeout(page_load_timeout_sec)
                _shared_chrome.set_script_timeout(8)
            except Exception:
                pass
            _reset_chrome_navigation_state(_shared_chrome)
            try:
                _shared_chrome.set_page_load_timeout(page_load_timeout_sec)
            except Exception:
                pass
            logger.info("fb-scrape: réutilisation de la session Chrome chaude (onglet réinitialisé).")
            print("fb-scrape: Chrome réutilisé (reset about:blank).", flush=True)
            return _shared_chrome

        if _shared_chrome is not None:
            logger.info("fb-scrape: redémarrage Chrome (session précédente invalide ou config changée).")
            _quit_chrome_driver(_shared_chrome)
            _shared_chrome = None
            _shared_chrome_key = None

        started = time.perf_counter()
        _shared_chrome = _start_chrome_driver(
            webdriver,
            Service,
            ChromeDriverManager,
            Options,
            headless=headless,
            host_rules=host_rules,
            chrome_user_data_dir=chrome_user_data_dir,
            chromedriver_path=chromedriver_path,
            page_load_timeout_sec=page_load_timeout_sec,
            force_kill_profile=True,
        )
        _shared_chrome_key = key
        logger.info("fb-scrape: Chrome démarré en %.1fs (gardé au chaud pour le prochain clic).", time.perf_counter() - started)
        return _shared_chrome
    except Exception:
        _chrome_lock.release()
        raise


def release_shared_chrome_driver(*, invalidate: bool = False) -> None:  # pragma: no cover - Selenium session lifecycle
    """Libère le verrou Chrome ; optionnellement détruit la session (crash / login wall)."""
    global _shared_chrome, _shared_chrome_key
    try:
        if invalidate and _shared_chrome is not None:
            _quit_chrome_driver(_shared_chrome)
            _shared_chrome = None
            _shared_chrome_key = None
            logger.info("fb-scrape: session Chrome invalidée.")
    finally:
        try:
            _chrome_lock.release()
        except RuntimeError:
            pass


def warmup_shared_chrome_driver(  # pragma: no cover - Selenium browser warmup
    *,
    headless: bool = True,
    chrome_user_data_dir: str = "",
    chromedriver_path: str = "",
) -> bool:
    """Prépare Chrome + session Facebook pour que le premier scrape soit déjà rapide."""
    (
        webdriver,
        _TimeoutException,
        WebDriverException,
        Options,
        Service,
        _By,
        _EC,
        _WebDriverWait,
        ChromeDriverManager,
    ) = _import_selenium()
    host_rules = _chrome_host_resolver_rules(_facebook_dns_preflight())
    try:
        driver = acquire_shared_chrome_driver(
            webdriver,
            Service,
            ChromeDriverManager,
            Options,
            headless=headless,
            host_rules=host_rules,
            chrome_user_data_dir=chrome_user_data_dir,
            chromedriver_path=chromedriver_path,
        )
        # Précharge facebook.com (TLS, cookies, shell React) hors du clic utilisateur.
        try:
            t0 = time.perf_counter()
            driver.get("https://www.facebook.com/")
            time.sleep(0.8)
            logger.info(
                "fb-scrape: Facebook préchargé en %.1fs pendant le warmup.",
                time.perf_counter() - t0,
            )
        except WebDriverException:
            logger.debug("fb-scrape: préchargement Facebook ignoré", exc_info=True)
        return True
    except Exception:
        logger.warning("fb-scrape: préchauffage Chrome impossible", exc_info=True)
        return False
    finally:
        release_shared_chrome_driver(invalidate=False)


def shutdown_shared_chrome_driver() -> None:  # pragma: no cover - Selenium session shutdown
    """Ferme la session Chrome chaude à l’arrêt de l’API (sans voler un scrape en cours)."""
    global _shared_chrome, _shared_chrome_key
    if not _chrome_lock.acquire(blocking=False):
        logger.info("fb-scrape: Chrome encore utilisé, arrêt sans fermeture forcée.")
        return
    try:
        _quit_chrome_driver(_shared_chrome)
        _shared_chrome = None
        _shared_chrome_key = None
    finally:
        _chrome_lock.release()


def _find_cached_chromedriver() -> str | None:
    """ChromeDriver déjà téléchargé par webdriver-manager (évite un appel réseau à chaque scrape)."""
    wdm_root = Path.home() / ".wdm" / "drivers" / "chromedriver"
    if not wdm_root.exists():
        return None
    candidates = sorted(wdm_root.rglob("chromedriver.exe"), key=lambda p: p.stat().st_mtime, reverse=True)
    return str(candidates[0]) if candidates else None


def _build_chrome_service(
    Service: Any,
    ChromeDriverManager: Any,
    *,
    chromedriver_path: str = "",
) -> Any:
    explicit = (chromedriver_path or "").strip()
    if explicit and Path(explicit).is_file():
        return Service(explicit)

    cached = _find_cached_chromedriver()
    if cached:
        logger.debug("ChromeDriver cache: %s", cached)
        return Service(cached)

    last_err: Exception | None = None
    for attempt in range(2):
        try:
            return Service(ChromeDriverManager().install())
        except Exception as e:
            last_err = e
            if attempt == 0:
                time.sleep(1.0)
    logger.warning("ChromeDriverManager indisponible (%s), essai Selenium Manager.", last_err)
    return Service()


def _url_looks_like_reel_or_video(url: str) -> bool:
    u = (url or "").lower()
    return any(x in u for x in ("/reel/", "/reels/", "/watch/", "/videos/", "fb.watch"))


_FACEBOOK_DNS_HOSTS = ("www.facebook.com", "facebook.com", "m.facebook.com")


def _resolve_facebook_ipv4(host: str, *, attempts: int = 2, pause_sec: float = 0.25) -> str:
    """Résout un hôte Facebook en IPv4 avec quelques tentatives (DNS Windows parfois lent)."""
    last_err: socket.gaierror | None = None
    for attempt in range(max(1, attempts)):
        try:
            infos = socket.getaddrinfo(host, 443, family=socket.AF_INET, type=socket.SOCK_STREAM)
            if infos:
                return str(infos[0][4][0])
        except socket.gaierror as e:
            last_err = e
            if attempt + 1 < attempts:
                time.sleep(pause_sec)
    raise FacebookSeleniumError(
        f"Impossible de résoudre {host} sur cette machine (DNS). "
        "Vérifiez votre connexion Internet, le Wi‑Fi, ou le VPN."
    ) from last_err


def _facebook_dns_preflight() -> dict[str, str]:
    """
    Vérifie que facebook.com est joignable et retourne des IPv4 pour contourner
    les échecs Chrome ERR_NAME_NOT_RESOLVED (DoH / IPv6 / proxy profil).
    """
    global _facebook_dns_cache, _facebook_dns_cache_at
    now = time.monotonic()
    if _facebook_dns_cache and (now - _facebook_dns_cache_at) < _FACEBOOK_DNS_CACHE_TTL_SEC:
        return dict(_facebook_dns_cache)

    resolved: dict[str, str] = {}
    for host in _FACEBOOK_DNS_HOSTS:
        try:
            resolved[host] = _resolve_facebook_ipv4(host, attempts=2, pause_sec=0.2)
        except FacebookSeleniumError:
            continue
    if "www.facebook.com" not in resolved:
        raise FacebookSeleniumError(
            "Impossible de résoudre www.facebook.com sur cette machine (DNS). "
            "Vérifiez votre connexion Internet, le Wi‑Fi, ou le VPN."
        )
    fallback_ip = resolved["www.facebook.com"]
    for host in _FACEBOOK_DNS_HOSTS:
        resolved.setdefault(host, fallback_ip)
    _facebook_dns_cache = dict(resolved)
    _facebook_dns_cache_at = now
    logger.debug("facebook DNS preflight: %s", resolved)
    return resolved


def _chrome_host_resolver_rules(host_to_ip: dict[str, str]) -> str:
    return ", ".join(f"MAP {host} {ip}" for host, ip in host_to_ip.items())


def _facebook_url_host_alternatives(navigate_url: str) -> list[str]:
    """Variantes www / sans www / mobile si Chrome échoue sur une résolution DNS."""
    u = (navigate_url or "").strip()
    if not u:
        return []
    out = [u]
    pairs = (
        ("https://www.facebook.com", "https://facebook.com"),
        ("https://facebook.com", "https://www.facebook.com"),
        ("https://www.facebook.com", "https://m.facebook.com"),
        ("https://facebook.com", "https://m.facebook.com"),
    )
    for old, new in pairs:
        if u.startswith(old):
            alt = new + u[len(old) :]
            if alt not in out:
                out.append(alt)
    return out


def _to_mobile_facebook_url(url: str) -> str:
    """Version mobile : DOM des commentaires Reel souvent plus accessible."""
    u = (url or "").strip()
    if "m.facebook.com" in u.lower():
        return u
    u = re.sub(r"https?://(www\.|web\.)?facebook\.com", "https://m.facebook.com", u, count=1, flags=re.I)
    u = re.sub(r"https?://fb\.com", "https://m.facebook.com", u, count=1, flags=re.I)
    return u


def _facebook_shows_login_wall(driver: Any, By: Any, WebDriverException: type) -> bool:  # pragma: no cover - Selenium DOM adapter
    """Mur de connexion strict (évite les faux positifs sur les posts publics)."""
    try:
        cur = (driver.current_url or "").lower()
    except WebDriverException:
        return False
    if any(x in cur for x in ("login", "checkpoint", "two_step", "reg")):
        return True
    try:
        pwd = driver.find_elements(By.CSS_SELECTOR, "input[type='password'], input[name='pass']")
        articles = driver.find_elements(By.CSS_SELECTOR, "motion.div div[role='article'], div[role='article']")
        if pwd and len(articles) < 1:
            return True
        body = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
        login_hits = sum(1 for p in _LOGIN_UI_PHRASES if p in body)
        if login_hits >= 2:
            return True
        if login_hits >= 1 and "commenter en tant que" not in body and "comment as " not in body:
            if "commentaire" not in body and " comments" not in body:
                return True
    except WebDriverException:
        pass
    return False


def _wait_for_facebook_feed(  # pragma: no cover - Selenium wait behavior
    driver: Any, *, is_reel: bool, WebDriverWait: Any, EC: Any, By: Any, TimeoutException: type
) -> bool:
    """Attend le contenu utile via un poll JS court (évite 4 × WebDriverWait)."""
    deadline = time.perf_counter() + (3.0 if is_reel else 2.2)
    while time.perf_counter() < deadline:
        try:
            ready = bool(
                driver.execute_script(
                    """
                    return !!(
                      document.querySelector("div[role='article'], div[role='comment'], [role='dialog']")
                    );
                    """
                )
            )
        except Exception:
            ready = False
        if ready:
            return True
        time.sleep(0.12)
    return False


def _dedupe_web_elements(elements: list) -> list:  # pragma: no cover - Selenium WebElement adapter
    seen: set[int] = set()
    out: list = []
    for el in elements:
        key = id(el)
        if key in seen:
            continue
        seen.add(key)
        out.append(el)
    return out


def _collect_article_nodes_from_page(driver: Any, By: Any, WebDriverException: type) -> list:  # pragma: no cover - Selenium DOM adapter
    """Posts classiques + modale Reel / vidéo (dialog + role=comment)."""
    selectors = (
        "motion.div[role='dialog'] div[role='feed'] div[role='article']",
        "div[role='dialog'] div[role='feed'] div[role='article']",
        "motion.div[role='dialog'] div[role='article']",
        "motion.div[role='dialog'] div[role='comment']",
        "div[role='dialog'] div[role='article']",
        "motion.div div[role='comment']",
        "div[role='comment']",
        "div[role='feed'] div[role='article']",
        "div[role='article']",
    )
    found: list = []
    for sel in selectors:
        try:
            found.extend(driver.find_elements(By.CSS_SELECTOR, sel))
        except WebDriverException:
            continue
    return _dedupe_web_elements(found)


def _scroll_page_and_dialog(driver: Any) -> None:  # pragma: no cover - Selenium browser scrolling
    """Page entière + panneaux scrollables dans la modale (Reels / posts en overlay)."""
    driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
    driver.execute_script(
        """
        const dialog = document.querySelector('[role="dialog"]');
        if (!dialog) return;
        for (const el of dialog.querySelectorAll('*')) {
          const st = window.getComputedStyle(el);
          if (
            (st.overflowY === 'auto' || st.overflowY === 'scroll') &&
            el.scrollHeight > el.clientHeight + 60
          ) {
            el.scrollTop = el.scrollHeight;
          }
        }
        """
    )


def _try_expand_comments_ui(driver: Any, By: Any, WebDriverException: type) -> None:  # pragma: no cover - Selenium browser UI
    """Ouvre le fil de commentaires (Reel) via un clic JS unique."""
    try:
        opened = bool(
            driver.execute_script(
                """
                const labels = ['commenter','comment','commentaires','comments',
                  'voir plus de commentaires','view more comments','all comments','tous les commentaires'];
                const nodes = document.querySelectorAll(
                  "[role='dialog'] [aria-label*='Comment'], [role='dialog'] [aria-label*='commentaire']," +
                  "[role='dialog'] span, [role='dialog'] div[role='button'], [aria-label*='Comment']"
                );
                for (const el of nodes) {
                  const aria = (el.getAttribute('aria-label') || '').toLowerCase();
                  const t = (el.innerText || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                  if (aria.includes('comment') || /\\d+\\s*(commentaires?|comments?)/.test(t) || labels.includes(t)) {
                    try { el.click(); return true; } catch (e) {}
                  }
                }
                return false;
                """
            )
        )
        if opened:
            time.sleep(0.2)
    except WebDriverException:
        pass


def _expand_more_comments(driver: Any, By: Any, WebDriverException: type) -> int:  # pragma: no cover - Selenium browser UI
    """
    Clique « Voir plus » / réponses via un seul script JS (évite 100+ allers-retours Selenium).
    """
    try:
        clicked = int(
            driver.execute_script(
                """
                const words = ['more','plus','previous','précédent','precedent','view','voir','afficher'];
                const nodes = Array.from(document.querySelectorAll("div[role='button'], span[role='button']"));
                let n = 0;
                for (const el of nodes) {
                  const low = (el.innerText || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                  if (!low || low.length > 60) continue;
                  const wantsComments = (low.includes('comment') || low.includes('commentaire')) &&
                    words.some((w) => low.includes(w));
                  const wantsReplies = low.includes('replies') || low.includes('réponses') || low.includes('reponses');
                  if (!(wantsComments || wantsReplies)) continue;
                  try { el.click(); n += 1; } catch (e) {}
                  if (n >= 6) break;
                }
                return n;
                """
            )
            or 0
        )
    except WebDriverException:
        return 0
    if clicked:
        time.sleep(0.15)
        logger.info("fb-scrape: %d bouton(s) « voir plus » cliqué(s) (JS).", clicked)
    return clicked


def _select_all_comments_sort(driver: Any, By: Any, WebDriverException: type) -> bool:  # pragma: no cover - Selenium browser UI
    """
    Bascule « Most relevant » → « All comments » / « Newest » en un script JS.
    """
    try:
        selected = bool(
            driver.execute_script(
                """
                const triggers = ['Most relevant', 'Pertinents', 'Plus pertinents'];
                const targets = [
                  'All comments', 'Tous les commentaires', 'Toutes les commentaires',
                  'Newest', 'Les plus récents', 'Plus récents'
                ];
                const clickLabel = (labels) => {
                  const nodes = document.querySelectorAll('div[role="button"], span[role="button"], [role="menuitem"], span');
                  for (const el of nodes) {
                    const t = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                    if (!labels.includes(t)) continue;
                    try { el.click(); return true; } catch (e) {}
                  }
                  return false;
                };
                if (!clickLabel(triggers)) return false;
                return clickLabel(targets);
                """
            )
        )
    except WebDriverException:
        return False
    if selected:
        logger.info("fb-scrape: tri des commentaires basculé vers tous/récents (JS).")
        time.sleep(0.25)
    return selected


def _js_article_count(driver: Any) -> int:  # pragma: no cover - Selenium JS bridge
    try:
        return int(
            driver.execute_script(
                "return document.querySelectorAll(\"div[role='article'], div[role='comment']\").length;"
            )
            or 0
        )
    except Exception:
        return 0


def _js_body_text(driver: Any) -> str:  # pragma: no cover - Selenium JS bridge
    try:
        return str(driver.execute_script("return document.body ? (document.body.innerText || '') : '';") or "")
    except Exception:
        return ""


def _js_extract_article_rows(driver: Any, *, limit: int = 50) -> list[dict[str, Any]]:  # pragma: no cover - Selenium JS bridge
    """
    Extrait textes + profils des commentaires en un seul aller-retour JS.
    C’est le principal gain de vitesse vs `el.text` Selenium sur chaque article.
    """
    try:
        rows = driver.execute_script(
            """
            const limit = arguments[0];
            const selectors = [
              "div[role='dialog'] div[role='feed'] div[role='article']",
              "div[role='dialog'] div[role='article']",
              "div[role='dialog'] div[role='comment']",
              "div[role='feed'] div[role='article']",
              "div[role='article']",
              "div[role='comment']"
            ];
            const seen = new Set();
            const out = [];
            for (const sel of selectors) {
              for (const el of document.querySelectorAll(sel)) {
                if (seen.has(el)) continue;
                seen.add(el);
                const text = (el.innerText || '').trim();
                if (!text) continue;
                let author = '';
                let profileUrl = '';
                const hrefs = [];
                const candidates = [];
                for (const a of el.querySelectorAll('a[href]')) {
                  const href = a.href || '';
                  if (href) hrefs.push(href);
                  const name = (a.innerText || a.getAttribute('aria-label') || '')
                    .replace(/\\s+/g, ' ').trim();
                  if (!name || name.length > 160) continue;
                  const h = href.toLowerCase();
                  if (!h.includes('facebook.com') && !h.includes('fb.com')) continue;
                  if (h.includes('/posts/') || h.includes('/reel/') || h.includes('/watch') || h.includes('permalink')) continue;
                  // Groupe : ignorer le lien du groupe, garder /groups/.../user/<id> (profil membre).
                  if (h.includes('/groups/') && !/\\/groups\\/[^/]+\\/user\\/\\d+/i.test(h)) continue;
                  let score = 1;
                  if (/profile\\.php\\?id=\\d+/i.test(h)) score = 6;
                  else if (/\\/groups\\/[^/]+\\/user\\/\\d+/i.test(h)) score = 6;
                  else if (/\\/people\\/[^/]+\\/\\d+/i.test(h)) score = 5;
                  else if (!h.includes('/groups/')) score = 3;
                  candidates.push({ name, href, score });
                }
                candidates.sort((a, b) => b.score - a.score);
                if (candidates.length) {
                  author = candidates[0].name;
                  profileUrl = candidates[0].href;
                }
                out.push({text, author, profileUrl, hrefs});
                if (out.length >= limit) return out;
              }
            }
            return out;
            """,
            max(1, limit),
        )
    except Exception:
        return []
    if not isinstance(rows, list):
        return []
    cleaned: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        text = _preserve_visible_lines(str(row.get("text") or ""))
        if not text:
            continue
        cleaned.append(
            {
                "text": text,
                "author": _normalize_ws(str(row.get("author") or "")) or "",
                "profileUrl": str(row.get("profileUrl") or ""),
                "hrefs": [str(h) for h in (row.get("hrefs") or []) if h],
            }
        )
    return cleaned


_LINE_NOISE = frozenset(
    {
        "like",
        "love",
        "reply",
        "répondre",
        "partager",
        "share",
        "most relevant",
        "pertinents",
        "plus pertinents",
        "see more",
        "voir plus",
        "en ligne",
        "online",
    }
)


def _line_is_fb_ui_noise(line: str) -> bool:
    t = _normalize_ws(line)
    if not t:
        return True
    low = t.lower()
    if low in _LINE_NOISE or low in _NOISE_LINE:
        return True
    if re.fullmatch(r"\d+\s*[jhdmwsy]?", low, re.I):
        return True
    if re.fullmatch(r"\d+\s*sem\.?", low, re.I):
        return True
    if re.fullmatch(r"\d+[km]?", low, re.I) and len(t) <= 4:
        return True
    if re.search(r"replied|a répondu|répondu", low) and "reply" in low:
        return True
    if re.search(r"\d+\s*reply|\d+\s*réponse", low):
        return True
    if low.startswith("indicateur de statut"):
        return True
    if _text_looks_like_post_or_feed_block(t) and len(t) > 120:
        return True
    return False


def _line_looks_like_comment_author(line: str) -> bool:
    t = _normalize_ws(line)
    if not t or len(t) > 100 or _line_is_fb_ui_noise(t):
        return False
    if re.search(r"\d+\s*(commentaires?|comments?|partages?|shares?)", t.lower()):
        return False
    lat, ar = _script_letter_counts(t)
    if ar > lat and len(t) > 80:
        return False
    words = t.split()
    if len(words) > 5:
        return False
    if _first_two_tokens_look_like_given_name(words[0], words[1]) if len(words) >= 2 else False:
        return True
    if len(words) == 1 and _token_is_latin_display_name_part(words[0]):
        return True
    if len(words) <= 3 and lat >= 3 and ar == 0 and t[0].isupper():
        return True
    return False


def _extract_comments_from_flat_modal_text(
    raw_flat: str,
    *,
    min_comment_chars: int,
) -> list[str]:
    """
    Reels / modale : tout le fil est parfois un seul bloc texte (sans sous-articles).
    On reconstitue des paires auteur + commentaire ligne par ligne.
    """
    if not (raw_flat or "").strip():
        return []
    lines = [ln.strip() for ln in raw_flat.replace("\r", "\n").split("\n") if ln.strip()]
    blocks: list[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if _line_is_fb_ui_noise(ln):
            i += 1
            continue
        if i + 1 < len(lines) and _line_looks_like_comment_author(ln):
            nxt = lines[i + 1]
            if not _line_is_fb_ui_noise(nxt) and not _line_looks_like_comment_author(nxt):
                merged = _normalize_ws(f"{ln} {nxt}")
                if len(merged) >= min_comment_chars:
                    blocks.append(merged[:12000])
                i += 2
                continue
        lat, ar = _script_letter_counts(ln)
        if ar >= 2 and len(ln) >= min_comment_chars and not _text_looks_like_post_or_feed_block(ln):
            blocks.append(ln[:12000])
        i += 1
    return blocks


def _collect_dir_auto_comment_bubbles(  # pragma: no cover - Selenium dialog DOM
    driver: Any,
    By: Any,
    WebDriverException: type,
    *,
    min_comment_chars: int,
) -> list[str]:
    """Bulles de texte dir=auto dans la modale (souvent le corps du commentaire sur Reels)."""
    blocks: list[str] = []
    try:
        nodes = driver.find_elements(
            By.CSS_SELECTOR,
            "[role='dialog'] div[dir='auto'], [role='dialog'] span[dir='auto'], "
            "div[role='comment'] div[dir='auto'], div[role='comment'] span[dir='auto']",
        )
    except WebDriverException:
        return blocks
    for node in nodes[:80]:
        try:
            t = _normalize_ws(node.text or "")
        except WebDriverException:
            continue
        if len(t) < min_comment_chars or len(t) > 2000:
            continue
        if _line_is_fb_ui_noise(t):
            continue
        if _text_looks_like_post_or_feed_block(t):
            continue
        if _line_looks_like_comment_author(t) and len(t.split()) <= 3:
            continue
        blocks.append(t[:12000])
    return blocks


def _collect_dialog_inner_text_blocks(  # pragma: no cover - Selenium dialog DOM
    driver: Any,
    *,
    min_comment_chars: int,
) -> list[str]:
    """Texte complet de la modale Reel (innerText) puis découpe auteur + commentaire."""
    blocks: list[str] = []
    try:
        raw = driver.execute_script(
            """
            const d = document.querySelector('[role="dialog"]')
              || document.querySelector('motion.div[role="dialog"]');
            return d ? d.innerText : '';
            """
        )
        raw = _normalize_ws(raw or "")
        if raw:
            blocks.extend(_extract_comments_from_flat_modal_text(raw, min_comment_chars=min_comment_chars))
    except Exception:
        pass
    return blocks


def _collect_all_reel_comment_sources(  # pragma: no cover - Selenium dialog DOM
    driver: Any,
    By: Any,
    WebDriverException: type,
    *,
    min_comment_chars: int,
) -> list[str]:
    blocks: list[str] = []
    blocks.extend(_collect_dialog_inner_text_blocks(driver, min_comment_chars=min_comment_chars))
    blocks.extend(
        _collect_dir_auto_comment_bubbles(
            driver, By, WebDriverException, min_comment_chars=min_comment_chars
        )
    )
    blocks.extend(
        _collect_blocks_from_dialog_text_nodes(
            driver, By, WebDriverException, min_comment_chars=min_comment_chars
        )
    )
    seen: set[str] = set()
    out: list[str] = []
    for b in blocks:
        k = _normalize_ws(b)
        if len(k) >= min_comment_chars and k not in seen:
            seen.add(k)
            out.append(k)
    return out


def _collect_blocks_from_dialog_text_nodes(  # pragma: no cover - Selenium dialog DOM
    driver: Any,
    By: Any,
    WebDriverException: type,
    *,
    min_comment_chars: int,
) -> list[str]:
    """Dernier recours : paires nom + texte dans les bulles dir=auto de la modale."""
    try:
        dialog = driver.find_elements(By.CSS_SELECTOR, "[role='dialog']")
    except WebDriverException:
        dialog = []
    roots = dialog if dialog else [driver]
    blocks: list[str] = []
    for root in roots[:2]:
        try:
            nodes = root.find_elements(By.CSS_SELECTOR, "motion.div[role='article'], div[role='article']")
        except WebDriverException:
            nodes = []
        if not nodes:
            try:
                nodes = root.find_elements(By.CSS_SELECTOR, "div[dir='auto']")
            except WebDriverException:
                nodes = []
        for node in nodes[:40]:
            try:
                t = _normalize_ws(node.text or "")
            except WebDriverException:
                continue
            if len(t) < min_comment_chars or _line_is_fb_ui_noise(t):
                continue
            if _text_looks_like_post_or_feed_block(t) and len(t) > 200:
                sub = _extract_comments_from_flat_modal_text(t, min_comment_chars=min_comment_chars)
                blocks.extend(sub)
            elif not _text_looks_like_post_or_feed_block(t):
                blocks.append(t[:12000])
    return blocks


def _import_selenium():  # pragma: no cover - depends on optional browser runtime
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


def _scroll_feed_for_comments(  # pragma: no cover - Selenium browser scrolling
    driver: Any,
    *,
    collect_articles: Any,
    max_scrolls: int,
    scroll_pause_sec: float,
    idle_scrolls_to_stop: int,
    min_scrolls: int = 3,
    is_reel_or_video: bool = False,
    expand: Any = None,
) -> list:
    """
    Fait défiler le fil et s’arrête dès que plus aucun nouveau bloc « article » n’apparaît
    (évite 15 scrolls inutiles quand tout est déjà chargé).
    Sur Reels, le compteur d’articles ne bouge pas toujours : minimum de scrolls plus élevé.
    `expand` est un callback optionnel (driver -> int) qui déplie les commentaires
    masqués à chaque passage pour en charger davantage.
    """
    max_scrolls = max(1, max_scrolls)
    idle_limit = max(1, idle_scrolls_to_stop)
    pause = max(0.15, scroll_pause_sec)
    min_scrolls = max(1, min_scrolls)
    if is_reel_or_video:
        min_scrolls = max(min_scrolls, 2)
    prev_count = len(collect_articles(driver))
    idle = 0
    for i in range(max_scrolls):
        _scroll_page_and_dialog(driver)
        time.sleep(pause)
        expanded = 0
        # Expand only every other pass: clicking many « voir plus » buttons
        # dominates scrape time and often yields little new content.
        if expand is not None and i % 2 == 0:
            try:
                expanded = expand(driver) or 0
            except Exception:
                expanded = 0
        count = len(collect_articles(driver))
        # Un passage qui a cliqué « voir plus de commentaires » ne compte pas
        # comme inactif : le contenu se charge parfois au passage suivant.
        if count <= prev_count and not expanded:
            idle += 1
            if (i + 1) >= min_scrolls and idle >= idle_limit:
                break
        else:
            idle = 0
            prev_count = max(prev_count, count)
    return collect_articles(driver)


def scrape_facebook_post_comments_selenium(  # pragma: no cover - end-to-end browser integration
    post_url: str,
    *,
    headless: bool = True,
    max_scrolls: int = 1,
    scroll_pause_sec: float = 0.2,
    initial_wait_sec: float = 0.15,
    idle_scrolls_to_stop: int = 1,
    skip_first_article: bool = True,
    page_load_timeout_sec: int = 8,
    chrome_user_data_dir: str = "",
    chromedriver_path: str = "",
    min_comment_chars: int = 2,
    post_only: bool = False,
    fast_mode: bool = True,
) -> tuple[SeleniumPostPreview | None, list[str], dict[str, str]]:
    """
    Ouvre l’URL d’un post Facebook, fait défiler pour charger du contenu, extrait les textes des blocs
    `div[role='article']` (souvent : 1er = publication, suivants = commentaires / sous-arbres).

    Retourne l’aperçu, les textes uniques et les liens de profils indexés par nom affiché
    lorsqu’ils sont visibles dans le DOM.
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

    def _collect_article_nodes(driver: Any) -> list:
        return _collect_article_nodes_from_page(driver, By, WebDriverException)

    url = _normalize_facebook_post_url(post_url or "")
    if not url:
        raise FacebookSeleniumError("URL vide.")
    if not _allowed_facebook_url(url):
        raise FacebookSeleniumError(
            "URL non Facebook ou mal formée. Utilisez un lien complet, par ex. "
            "https://www.facebook.com/reel/… ou https://www.facebook.com/…/posts/…"
        )
    is_reel = _url_looks_like_reel_or_video(url)
    urls_to_try = [url]
    # En mode rapide on évite le 2e chargement mobile (double le temps).
    if is_reel and not fast_mode:
        mobile = _to_mobile_facebook_url(url)
        if mobile != url:
            urls_to_try.append(mobile)

    scrape_started = time.perf_counter()
    facebook_dns = _facebook_dns_preflight()
    host_resolver_rules = _chrome_host_resolver_rules(facebook_dns)
    invalidate_chrome = False
    driver = None

    try:
        # Réutilise Chrome entre les clics (le cold start est le vrai goulot).
        driver = acquire_shared_chrome_driver(
            webdriver,
            Service,
            ChromeDriverManager,
            Options,
            headless=headless,
            host_rules=host_resolver_rules,
            chrome_user_data_dir=chrome_user_data_dir,
            chromedriver_path=chromedriver_path,
            page_load_timeout_sec=page_load_timeout_sec,
        )
    except FacebookSeleniumError:
        raise
    except Exception as e:
        raise FacebookSeleniumError(f"Impossible de démarrer Chrome : {e}") from e

    try:
        def _load_facebook_url(navigate_url: str) -> None:
            nav_started = time.perf_counter()
            candidates = _facebook_url_host_alternatives(navigate_url)
            last_err: WebDriverException | None = None
            for candidate in candidates:
                try:
                    # stop() évite d’attendre un chargement Facebook interminable.
                    try:
                        driver.execute_script("window.stop();")
                    except Exception:
                        pass
                    driver.get(candidate)
                    last_err = None
                    break
                except TimeoutException as e:
                    # page_load_strategy=none + timeout : on continue si le DOM existe déjà.
                    last_err = e
                    try:
                        if driver.execute_script("return !!document.body"):
                            last_err = None
                            break
                    except Exception:
                        pass
                    break
                except WebDriverException as e:
                    last_err = e
                    if "ERR_NAME_NOT_RESOLVED" not in str(e):
                        break
                    time.sleep(0.2)
            if last_err is not None:
                err = str(last_err)
                if "ERR_NAME_NOT_RESOLVED" in err:
                    profile_hint = _resolve_selenium_chrome_profile(chrome_user_data_dir)[0]
                    extra = (
                        f" Profil Chrome : {profile_hint}. "
                        "Essayez de commenter FACEBOOK_SELENIUM_CHROME_USER_DATA_DIR dans .env "
                        "si le problème persiste (proxy enregistré dans le profil)."
                        if profile_hint
                        else ""
                    )
                    raise FacebookSeleniumError(
                        "Chrome n’a pas pu joindre Facebook (DNS). "
                        f"URLs testées : {', '.join(candidates[:3])}.{extra}"
                    ) from last_err
                if "ERR_INTERNET_DISCONNECTED" in err or "ERR_CONNECTION" in err:
                    raise FacebookSeleniumError(
                        f"Chrome n’a pas pu charger Facebook (réseau). Détail : {err[:200]}"
                    ) from last_err
                raise FacebookSeleniumError(f"Impossible d’ouvrir l’URL Facebook : {err[:300]}") from last_err
            # Poll court : pas de WebDriverWait 5s bloquant.
            body_deadline = time.perf_counter() + 3.0
            while time.perf_counter() < body_deadline:
                try:
                    if driver.execute_script("return !!document.body"):
                        break
                except Exception:
                    pass
                time.sleep(0.1)
            else:
                raise FacebookSeleniumError("Timeout: page non chargée.")
            msg = f"fb-scrape: navigation OK en {time.perf_counter() - nav_started:.1f}s"
            logger.info(msg)
            print(msg, flush=True)

        def _collect_comments_on_current_page() -> tuple[SeleniumPostPreview | None, list[str], dict[str, str]]:
            phase = time.perf_counter()
            _wait_for_facebook_feed(
                driver,
                is_reel=is_reel,
                WebDriverWait=WebDriverWait,
                EC=EC,
                By=By,
                TimeoutException=TimeoutException,
            )
            wait_sec = max(0.2, initial_wait_sec) if is_reel else max(0.1, initial_wait_sec)
            time.sleep(wait_sec)
            # Mode rapide : on scrape le DOM déjà visible, sans menus / expand lents.
            if not fast_mode:
                if is_reel:
                    _try_expand_comments_ui(driver, By, WebDriverException)
                    time.sleep(0.15)
                else:
                    _select_all_comments_sort(driver, By, WebDriverException)

            # Compteur JS léger pendant le scroll (évite find_elements à chaque passe).
            def _count_proxy(_driver: Any) -> list:
                return [None] * _js_article_count(_driver)

            if fast_mode:
                # Mode rapide : peu de scrolls, pas d’expand « voir plus ».
                effective_scrolls = 2 if is_reel else max(1, min(max_scrolls, 2))
                expand_cb = None
            else:
                # Mode complet : charger davantage le fil + cliquer « voir plus ».
                effective_scrolls = (
                    min(max(max_scrolls, 5), 10) if is_reel else min(max(3, max_scrolls), 12)
                )
                expand_cb = lambda d: _expand_more_comments(d, By, WebDriverException)
            _scroll_feed_for_comments(
                driver,
                collect_articles=_count_proxy,
                max_scrolls=effective_scrolls,
                scroll_pause_sec=scroll_pause_sec,
                idle_scrolls_to_stop=idle_scrolls_to_stop,
                min_scrolls=1,
                is_reel_or_video=is_reel,
                expand=expand_cb,
            )
            logger.info(
                "fb-scrape: feed prêt en %.1fs (fast_mode=%s, scrolls=%s)",
                time.perf_counter() - phase,
                fast_mode,
                effective_scrolls,
            )

            rows = _js_extract_article_rows(driver, limit=120)
            texts = [str(row["text"]) for row in rows if row.get("text")]
            profile_urls: dict[str, str] = {}
            for row in rows:
                author = str(row.get("author") or "")
                profile_url = _public_facebook_profile_url(str(row.get("profileUrl") or ""))
                if _is_facebook_group_non_member_href(str(row.get("profileUrl") or "")):
                    continue
                if not author or not profile_url:
                    continue
                author_key = selenium_author_profile_key(author)
                if author_key not in profile_urls or not profile_urls[author_key]:
                    profile_urls[author_key] = profile_url

            logger.info(
                "fb-scrape: extraction JS %d bloc(s) en %.1fs.",
                len(texts),
                time.perf_counter() - phase,
            )

            page_text = _js_body_text(driver)
            page_preview = _post_preview_from_page_text(page_text) if page_text else None
            post_preview: SeleniumPostPreview | None = page_preview
            post_article_index: int | None = None

            if skip_first_article and texts:
                post_index = 0
                post_found_in_articles = False
                post_id_match = re.search(r"/(?:posts|permalink)/(\d+)", urlparse(url).path, re.I)
                if post_id_match:
                    post_id = post_id_match.group(1)
                    for index, row in enumerate(rows):
                        hrefs = row.get("hrefs") or []
                        if any(post_id in str(href) for href in hrefs):
                            post_index = index
                            post_found_in_articles = True
                            break
                raw_flat = texts[post_index] if post_index < len(texts) else texts[0]
                row = rows[post_index] if post_index < len(rows) else {}
                js_author = _normalize_ws(str(row.get("author") or "")) or None
                js_profile_raw = str(row.get("profileUrl") or "")
                if js_author and _is_facebook_group_non_member_href(js_profile_raw):
                    js_author = None
                if not post_preview or not post_preview.body:
                    # Préférer l’auteur JS (lien profil, hors groupe) + corps article / DOM.
                    built = _preview_from_article_row(js_author, raw_flat)
                    try:
                        articles = driver.find_elements(By.CSS_SELECTOR, "div[role='article']")
                        if post_index < len(articles):
                            dom_built = _finalize_selenium_preview(
                                articles[post_index], raw_flat, By, WebDriverException
                            )
                            author = js_author or dom_built.author or built.author
                            body = dom_built.body or built.body
                            if len(built.body or "") > len(body or ""):
                                body = built.body
                            if author:
                                built = _preview_from_known_author(author, body or raw_flat)
                            elif body:
                                built = SeleniumPostPreview(None, body)
                    except WebDriverException:
                        pass
                    post_preview = _sanitize_post_preview(built)
                    if not post_preview or not post_preview.body:
                        post_preview = _sanitize_post_preview(_split_collapsed_author_comment(raw_flat))
                elif post_preview:
                    post_preview = _sanitize_post_preview(post_preview)
                # Toujours résoudre le profil de l’auteur du post (même si le preview page était déjà OK).
                if post_preview and post_preview.author:
                    final_key = selenium_author_profile_key(post_preview.author)
                    if final_key and not profile_urls.get(final_key):
                        js_profile = None
                        # 1) Lien JS uniquement si le libellé auteur du row = auteur du post
                        if js_author and _author_names_match(js_author, post_preview.author):
                            js_profile = _public_facebook_profile_url(js_profile_raw)
                        # 2) Lien DOM dont le texte = nom exact
                        if not js_profile:
                            js_profile = _js_find_author_profile(driver, post_preview.author)
                        # 3) Article Selenium, nom exact
                        if not js_profile:
                            try:
                                articles = driver.find_elements(By.CSS_SELECTOR, "div[role='article']")
                                if post_index < len(articles):
                                    got = _author_profile_from_article(
                                        articles[post_index],
                                        By,
                                        WebDriverException,
                                        expected_author=post_preview.author,
                                    )
                                    if got and got[1]:
                                        js_profile = got[1]
                            except WebDriverException:
                                pass
                        # 4) JSON HTML strict name↔id (pas un id voisin quelconque)
                        if not js_profile:
                            try:
                                page_html = driver.page_source or ""
                                js_profile = _profile_url_from_facebook_html(
                                    page_html, post_preview.author
                                )
                            except WebDriverException:
                                js_profile = None
                        if js_profile:
                            profile_urls[final_key] = js_profile
                            logger.info(
                                "fb-scrape: profil post résolu pour %r -> %s",
                                post_preview.author,
                                js_profile,
                            )
                        else:
                            logger.warning(
                                "fb-scrape: profil introuvable pour l’auteur %r "
                                "(aucun lien au nom exact).",
                                post_preview.author,
                            )

                if post_found_in_articles:
                    post_article_index = post_index
                elif (
                    page_preview
                    and page_preview.body
                    and post_index < len(texts)
                    and _block_contains_post_body(texts[post_index], page_preview.body)
                ):
                    post_article_index = post_index

            # Chemin rapide : pas d’inspection WebElement par article.
            comment_blocks: list[str] = []
            for index, raw in enumerate(texts):
                if post_article_index is not None and index == post_article_index:
                    comment_blocks.extend(
                        _extract_comments_from_flat_modal_text(raw, min_comment_chars=min_comment_chars)
                    )
                    continue
                if _should_keep_as_comment(
                    raw, post_preview=post_preview, first_article_raw=texts[0] if texts else None
                ):
                    comment_blocks.append(raw)
                author = selenium_profile_author_for_block(raw, profile_urls)
                if author and profile_urls.get(selenium_author_profile_key(author)):
                    comment_blocks.append(raw)

            if not comment_blocks and texts:
                for raw in texts:
                    comment_blocks.extend(
                        _extract_comments_from_flat_modal_text(raw, min_comment_chars=min_comment_chars)
                    )

            if is_reel and len(comment_blocks) < 2:
                comment_blocks.extend(
                    _collect_all_reel_comment_sources(
                        driver,
                        By,
                        WebDriverException,
                        min_comment_chars=min_comment_chars,
                    )
                )

            if not comment_blocks:
                comment_blocks = _collect_blocks_from_dialog_text_nodes(
                    driver,
                    By,
                    WebDriverException,
                    min_comment_chars=min_comment_chars,
                )

            comment_blocks = [
                b
                for b in comment_blocks
                if _should_keep_as_comment(
                    b, post_preview=post_preview, first_article_raw=texts[0] if texts else None
                )
            ]

            seen: set[str] = set()
            out: list[str] = []
            for block in comment_blocks:
                key = _normalize_ws(block)
                if len(key) < min_comment_chars or key in seen:
                    continue
                seen.add(key)
                out.append((_preserve_visible_lines(block) or key)[:12000])
            logger.info(
                "fb-scrape: %d commentaire(s) extrait(s), %d profil(s) détecté(s).",
                len(out),
                len([u for u in profile_urls.values() if u]),
            )
            return post_preview, out, profile_urls

        best_preview: SeleniumPostPreview | None = None
        best_out: list[str] = []
        best_profile_urls: dict[str, str] = {}
        for nav_idx, navigate_url in enumerate(urls_to_try):
            _load_facebook_url(navigate_url)
            if nav_idx > 0 and _facebook_shows_login_wall(driver, By, WebDriverException):
                continue
            if post_only:
                time.sleep(max(0.25, initial_wait_sec))
                preview = _post_preview_from_page_text(
                    driver.find_element(By.TAG_NAME, "body").text or ""
                )
                if preview and preview.body:
                    post_profiles: dict[str, str] = {}
                    if preview.author:
                        try:
                            for link in driver.find_elements(By.CSS_SELECTOR, "a[href]"):
                                author = _normalize_ws(link.text or "")
                                profile_url = _public_facebook_profile_url(link.get_attribute("href") or "")
                                if (
                                    profile_url
                                    and selenium_author_profile_key(author)
                                    == selenium_author_profile_key(preview.author)
                                ):
                                    post_profiles[selenium_author_profile_key(preview.author)] = profile_url
                                    break
                        except WebDriverException:
                            pass
                    return preview, [], post_profiles
            preview, out, profile_urls = _collect_comments_on_current_page()
            out = filter_scraped_comment_blocks(out)
            if len(out) > len(best_out):
                best_out = out
                best_preview = preview
                best_profile_urls = profile_urls
            elif preview and best_preview is None:
                best_preview = preview
            if len(best_out) >= 3:
                break

        best_out = filter_scraped_comment_blocks(best_out)

        if is_reel and not best_out:
            raise FacebookSeleniumError(
                "Reel : les commentaires ne sont pas accessibles sans session Facebook. "
                "Configurez FACEBOOK_SELENIUM_CHROME_USER_DATA_DIR avec un profil Chrome déjà connecté, "
                "ou utilisez une URL de type …/posts/… si disponible."
            )

        if not best_out and _facebook_shows_login_wall(driver, By, WebDriverException):
            invalidate_chrome = True
            raise FacebookSeleniumError(
                "Facebook affiche la page de connexion — aucun commentaire récupéré. "
                "Connectez-vous via le profil Chrome Selenium ou utilisez une URL de post public."
            )

        msg = (
            f"fb-scrape: terminé en {time.perf_counter() - scrape_started:.1f}s "
            f"({len(best_out)} commentaire(s))."
        )
        logger.info(msg)
        print(msg, flush=True)
        return best_preview, best_out, best_profile_urls
    except WebDriverException:
        invalidate_chrome = True
        raise
    finally:
        release_shared_chrome_driver(invalidate=invalidate_chrome)


def selenium_comment_external_ref(message: str) -> str:
    h = hashlib.sha256(_normalize_ws(message).encode("utf-8")).hexdigest()
    return f"fb_sel:{h}"


def _public_facebook_post_url(href: str) -> str | None:
    """Conserve les URLs canoniques de publications Facebook et retire le tracking."""
    raw = (href or "").strip()
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").rstrip("/")
    if host not in {"facebook.com", "www.facebook.com", "m.facebook.com"} or not path:
        return None
    if path.lower() == "/permalink.php":
        query = parse_qs(parsed.query)
        story_id = (query.get("story_fbid") or query.get("fbid") or [""])[0]
        owner_id = (query.get("id") or [""])[0]
        if story_id and owner_id:
            return f"https://www.facebook.com/permalink.php?story_fbid={quote(story_id)}&id={quote(owner_id)}"
    is_group_post = bool(re.match(r"^/groups/[^/]+/(?:posts|permalink)/[^/]+$", path, re.I))
    is_page_post = bool(re.match(r"^/[^/]+/posts/[^/]+$", path, re.I))
    if not (is_group_post or is_page_post):
        return None
    return f"https://www.facebook.com{path}"


def _facebook_post_urls_from_html(page_source: str, group_source_url: str) -> list[str]:
    """
    Facebook affiche parfois le résultat comme une carte cliquable sans <a href>.
    Les permaliens restent néanmoins dans les données React présentes dans le HTML.
    """
    html = (page_source or "").replace("\\/", "/")
    urls: list[str] = []
    for match in re.finditer(r"/groups/([^/\"?\\]+)/(?:posts|permalink)/([^/?\"\\]+)", html, re.I):
        urls.append(f"https://www.facebook.com/groups/{match.group(1)}/posts/{match.group(2)}")

    group_match = re.search(r"/groups/([^/?#]+)", urlparse(group_source_url).path, re.I)
    group_id = group_match.group(1) if group_match else ""
    if group_id:
        for post_id in re.findall(r"[?&]multi_permalinks=(\d+)", html, re.I):
            urls.append(f"https://www.facebook.com/groups/{group_id}/posts/{post_id}")
        for post_id in re.findall(r'"(?:story_fbid|post_id)"\s*:\s*"(\d+)"', html, re.I):
            urls.append(f"https://www.facebook.com/groups/{group_id}/posts/{post_id}")

    unique: list[str] = []
    for candidate in urls:
        if candidate not in unique:
            unique.append(candidate)
    return unique


def _watch_keywords_in_text(text: str, keywords: list[str]) -> list[str]:
    """Retient les mots-clés présents sous une forme insensible à la casse."""
    haystack = _normalize_ws(text).casefold()
    return [keyword for keyword in keywords if _normalize_ws(keyword).casefold() in haystack]


def _watch_post_excerpt_from_page(text: str, keyword: str) -> str:
    """Extrait le bloc visible autour du mot-clé sur la page directe du post."""
    lines = [line.strip() for line in _preserve_visible_lines(text).splitlines() if line.strip()]
    ignored = {
        "facebook",
        "menu",
        "friends",
        "groups",
        "see more",
        "create a post",
        "what's on your mind",
        "feed posts",
        "reply",
        "share",
    }
    candidates: list[str] = []
    key = keyword.casefold()
    for index, line in enumerate(lines):
        if key not in line.casefold():
            continue
        start = max(0, index - 3)
        end = min(len(lines), index + 12)
        excerpt_lines = [
            candidate
            for candidate in lines[start:end]
            if candidate.casefold() not in ignored and not re.fullmatch(r"\d+[hmwd]", candidate, re.I)
        ]
        excerpt = "\n".join(excerpt_lines)
        if len(_normalize_ws(excerpt)) >= 35:
            candidates.append(excerpt[:1500])
    return max(candidates, key=len, default="")


def _is_facebook_group_non_member_href(href: str) -> bool:
    """True pour un lien /groups/... qui n'est pas un profil membre /groups/.../user/<id>."""
    raw = (href or "").strip().lower()
    if "/groups/" not in raw:
        return False
    path = urlparse(raw if "://" in raw else f"https://www.facebook.com{raw}").path or ""
    if re.fullmatch(r"/groups/[^/]+/user/\d+", path.rstrip("/"), flags=re.I):
        return False
    return True


def _is_post_author_marker_line(line: str) -> bool:
    """Ligne Facebook marquant le début de la publication (EN/FR)."""
    s = (line or "").strip()
    if not s:
        return False
    if re.match(r"^.+['’]s post$", s, re.I):
        return True
    if re.match(r"^.+\s+a publié(?:\s|$)", s, re.I):
        return True
    if re.match(r"^.+\s+posted in\b", s, re.I):
        return True
    if re.match(r"^publication de\s+.+$", s, re.I):
        return True
    return False


def _author_from_post_marker_line(line: str) -> str | None:
    s = (line or "").strip()
    s = re.sub(r"['’]s post$", "", s, flags=re.I).strip()
    s = re.sub(r"\s+a publié(?:\s.*)?$", "", s, flags=re.I).strip()
    s = re.sub(r"\s+posted in\b.*$", "", s, flags=re.I).strip()
    m = re.match(r"^publication de\s+(.+)$", s, re.I)
    if m:
        s = m.group(1).strip()
    return s[:500] or None


def _post_preview_from_page_text(text: str) -> SeleniumPostPreview | None:
    """Extrait la publication avant le premier commentaire du fil Facebook."""
    lines = [line.strip() for line in _preserve_visible_lines(text).splitlines() if line.strip()]
    comment_start = next(
        (
            index
            for index, line in enumerate(lines)
            if line.casefold() in {"most relevant", "pertinents", "plus pertinents"}
        ),
        len(lines),
    )
    post_marker = next(
        (
            index
            for index in range(comment_start - 1, -1, -1)
            if _is_post_author_marker_line(lines[index])
        ),
        None,
    )
    author: str | None = None
    candidates: list[str]
    if post_marker is not None:
        author = _author_from_post_marker_line(lines[post_marker])
        candidates = lines[post_marker + 1 : comment_start]
    else:
        # UI groupe FR : pas de « Name's post » — chercher le corps puis le poster juste au-dessus.
        candidates = lines[:comment_start]
        start_probe = next(
            (
                index
                for index, line in enumerate(candidates)
                if len(_normalize_ws(line)) >= 12
                and not re.fullmatch(r"\d+|[·.]+|\d+\s*[hdwmy]", line, re.I)
                and not _looks_like_display_name_line(line)
                and line.casefold() not in _NOISE_LINE
            ),
            None,
        )
        if start_probe is None:
            return None
        for index in range(start_probe - 1, -1, -1):
            if _looks_like_display_name_line(candidates[index]):
                author = candidates[index][:500]
                candidates = candidates[index + 1 :]
                break
        else:
            return None

    # Facebook injecte parfois des caractères isolés avant le vrai texte.
    # Pour les publications détectées par la veille Orange, la première mention
    # Orange est le début fiable du message, après le nom du groupe et les
    # lettres cassées injectées par le rendu Facebook.
    start = next(
        (index for index, line in enumerate(candidates) if "orange" in line.casefold()),
        None,
    )
    if start is None:
        start = next(
            (
                index
                for index, line in enumerate(candidates)
                if len(_normalize_ws(line)) >= 12
                and not re.fullmatch(r"\d+|[·.]+|\d+\s*[hdwmy]", line, re.I)
                and not _looks_like_display_name_line(line)
            ),
            None,
        )
    if start is None:
        return SeleniumPostPreview(author, None)
    body_lines = [
        line
        for line in candidates[start:]
        if not re.fullmatch(r"\d+|[·.]+|\d+\s*[hdwmy]", line, re.I)
        and line.casefold() not in _NOISE_LINE
        and not re.fullmatch(
            r"(?:no comments yet|be the first to comment\.?|answer as .+|"
            r"aucun commentaire pour le moment|soyez le premier à commenter\.?|répondre en tant que .+)",
            line,
            re.I,
        )
    ]
    body = "\n".join(body_lines).strip()
    return SeleniumPostPreview(author, body[:12000] or None)


def clean_facebook_watch_text(text: str) -> str:
    """
    Retire le bruit injecté par les résultats de groupes Facebook : suggestions
    de membres, boutons et compteurs. Utilisé avant l'affichage *et* avant
    l'enregistrement pour que les futures alertes restent propres.
    """
    raw_lines = [line.strip() for line in _preserve_visible_lines(text).splitlines() if line.strip()]
    clean: list[str] = []
    member_suggestion = re.compile(r"^(?:and|et)\s+\d+\s+(?:friends|amis)\s+(?:are|sont)\s+members?\.?$", re.I)
    for index, line in enumerate(raw_lines):
        next_line = raw_lines[index + 1] if index + 1 < len(raw_lines) else ""
        if len(line) <= 2 or line.isdigit():
            continue
        if member_suggestion.fullmatch(line) or member_suggestion.fullmatch(next_line):
            continue
        if re.fullmatch(r"(?:\d+\s+)?followers?", line, re.I):
            continue
        if re.fullmatch(r"\d+\s+mutual friends?", line, re.I):
            continue
        if re.match(r"^comment as\b", line, re.I):
            break
        if re.match(r"^(add friend|reply|share)\b", line, re.I):
            continue
        line = re.sub(r"\s*…\s*see more\s*$", "", line, flags=re.I).strip()
        if line:
            clean.append(line)
    return "\n".join(clean)


def scan_facebook_source_posts_selenium(  # pragma: no cover - end-to-end browser integration
    source_url: str,
    *,
    headless: bool = True,
    chrome_user_data_dir: str = "",
    chromedriver_path: str = "",
    max_scrolls: int = 3,
    keywords: list[str] | None = None,
) -> tuple[int, list[SeleniumWatchPost]]:
    """
    Lit les publications visibles d'une Page ou d'un groupe Facebook déjà accessible
    dans Chrome, puis retourne uniquement celles contenant les mots-clés demandés.

    Aucun message n'est envoyé et aucune donnée n'est enregistrée : l'utilisateur
    décide ensuite s'il veut scraper les commentaires d'une publication détectée.
    """
    url = _normalize_facebook_post_url(source_url or "")
    if not url or not _allowed_facebook_url(url):
        raise FacebookSeleniumError("URL Facebook de veille invalide.")
    if "/groups/" not in urlparse(url).path.lower() and urlparse(url).path.count("/") > 2:
        raise FacebookSeleniumError("Utilisez l'URL d'une Page Facebook ou d'un groupe Facebook.")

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
    host_rules = _chrome_host_resolver_rules(_facebook_dns_preflight())
    driver = None
    try:
        driver = _start_chrome_driver(
            webdriver,
            Service,
            ChromeDriverManager,
            Options,
            headless=headless,
            host_rules=host_rules,
            chrome_user_data_dir=chrome_user_data_dir,
            chromedriver_path=chromedriver_path,
        )
        driver.get(url)
        WebDriverWait(driver, 12).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
        if _facebook_shows_login_wall(driver, By, WebDriverException):
            raise FacebookSeleniumError(
                "Facebook demande une connexion pour cette source. Connectez le profil Chrome Selenium, puis réessayez."
            )

        wanted = keywords or ["orange", "orange tunisie", "orangetn"]
        # Groupe : recherche explicite de chaque mention demandée. Facebook ne
        # traite pas toujours « OrangeTN » et « Orange Tunisie » comme « Orange ».
        if "/groups/" in urlparse(url).path.lower():
            search_terms = sorted(
                {_normalize_ws(term) for term in wanted if _normalize_ws(term)},
                key=len,
                reverse=True,
            )
            mentions_by_url: dict[str, list[str]] = {}
            for term in search_terms:
                search_url = f"{url.rstrip('/')}/search/?q={quote(term)}"
                driver.get(search_url)
                WebDriverWait(driver, 12).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
                time.sleep(2)
                # Plusieurs lots par terme, sans rendre le scan trop long.
                for _ in range(8):
                    for post_url in _facebook_post_urls_from_html(driver.page_source, url):
                        mentions = mentions_by_url.setdefault(post_url, [])
                        if term not in mentions:
                            mentions.append(term)
                        if len(mentions_by_url) >= 60:
                            break
                    if len(mentions_by_url) >= 60:
                        break
                    driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
                    time.sleep(0.8)
                if len(mentions_by_url) >= 60:
                    break
            results: list[SeleniumWatchPost] = []
            for post_url, matched_mentions in mentions_by_url.items():
                try:
                    driver.get(post_url)
                    WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
                    time.sleep(0.8)
                    body_text = driver.find_element(By.TAG_NAME, "body").text or ""
                    post_text = ""
                    for mention in matched_mentions or ["Orange"]:
                        post_text = _watch_post_excerpt_from_page(body_text, mention)
                        if post_text:
                            break
                except (TimeoutException, WebDriverException):
                    continue
                if not post_text:
                    post_text = f"Publication Facebook détectée contenant Orange.\nRéférence : {post_url.rsplit('/', 1)[-1]}"
                results.append(
                    SeleniumWatchPost(
                        post_url=post_url,
                        text=post_text,
                        matched_keywords=matched_mentions,
                        direct_post_url=True,
                    )
                )
            return len(results), results

        for _ in range(max(1, min(max_scrolls, 6))):
            driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
            time.sleep(0.8)

        candidate_urls: list[str] = []
        seen_urls: set[str] = set()
        for link in driver.find_elements(By.CSS_SELECTOR, "a[href]"):
            try:
                post_url = _public_facebook_post_url(link.get_attribute("href") or "")
            except WebDriverException:
                continue
            if not post_url or post_url in seen_urls:
                continue
            seen_urls.add(post_url)
            candidate_urls.append(post_url)
            if len(candidate_urls) >= 12:
                break

        found: list[SeleniumWatchPost] = []
        for post_url in candidate_urls:
            try:
                driver.get(post_url)
                WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
                articles = _collect_article_nodes_from_page(driver, By, WebDriverException)
            except (TimeoutException, WebDriverException):
                continue
            if not articles:
                continue
            raw_text = _preserve_visible_lines(articles[0].text or "")
            if not raw_text:
                continue
            try:
                preview = _finalize_selenium_preview(articles[0], raw_text, By, WebDriverException)
            except WebDriverException:
                preview = SeleniumPostPreview(None, None)
            post_text = (preview.body or raw_text).strip()
            matches = _watch_keywords_in_text(post_text, wanted)
            if not matches:
                continue
            found.append(
                SeleniumWatchPost(
                    post_url=post_url,
                    text=_clean_scraped_comment_line(post_text)[:1500],
                    author=preview.author,
                    matched_keywords=matches,
                    direct_post_url=True,
                )
            )
            if len(found) >= 20:
                break
        return len(candidate_urls), found
    except FacebookSeleniumError:
        raise
    except (TimeoutException, WebDriverException) as e:
        raise FacebookSeleniumError(f"Impossible de vérifier la source Facebook : {e!s}") from e
    finally:
        if driver is not None:
            try:
                driver.quit()
            except Exception:
                pass
