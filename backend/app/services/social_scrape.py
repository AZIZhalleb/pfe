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
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

logger = logging.getLogger(__name__)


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
    if n >= len(words):
        return min(len(words), 3)
    return n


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
    words = _strip_leading_body_noise_words(_trim_trailing_meta_tokens(s.split()))
    if not words:
        return SeleniumPostPreview(None, None)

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
    # Première ligne courte = souvent le nom affiché ; le reste = contenu
    if len(filtered[0]) <= 120:
        rest = _clean_scraped_comment_line(_normalize_ws(" ".join(filtered[1:])))
        return SeleniumPostPreview(filtered[0], rest[:2000] if rest else None)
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


def split_scraped_block_for_display(raw: str, *, author_override: str | None = None) -> SeleniumPostPreview:
    """Nom + texte pour l’affichage d’un bloc commentaire scrapé (sans élément DOM)."""
    if not (raw or "").strip():
        return SeleniumPostPreview(None, None)
    known_author = _normalize_ws(author_override or "")
    clean_raw = _clean_scraped_comment_line(raw)
    if known_author and clean_raw.casefold().startswith(known_author.casefold()):
        body = _normalize_ws(clean_raw[len(known_author) :])
        body = _clean_scraped_comment_line(body) if body else ""
        return _refine_scraped_author_body(
            known_author[:500],
            body[:12000] or None,
            raw,
        )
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
    return _refine_scraped_author_body(out.author, out.body, raw)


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
    # Dans les groupes, Facebook ne donne pas toujours /profile.php?id=… :
    # le nom du commentateur pointe vers /groups/<groupe>/user/<identifiant>.
    # Cet identifiant est bien celui du profil membre et permet de construire
    # une URL de profil exploitable pour le workflow.
    group_member = re.fullmatch(r"/groups/\d+/user/(\d+)", path, flags=re.I)
    if group_member:
        return f"https://www.facebook.com/profile.php?id={group_member.group(1)}"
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
    )
    if path.lower().startswith(blocked_prefixes):
        return None
    if path.lower() == "/profile.php":
        match = re.search(r"(?:^|&)id=(\d+)(?:&|$)", parsed.query)
        return f"https://www.facebook.com/profile.php?id={match.group(1)}" if match else None
    if path.count("/") != 1:
        return None
    return f"https://www.facebook.com{path}"


def _author_profile_from_article(
    article: Any,
    By: Any,
    WebDriverException: type,
) -> tuple[str, str | None] | None:
    """Extrait le href cliquable du nom d'auteur visible dans un commentaire."""
    try:
        for link in article.find_elements(By.CSS_SELECTOR, "a[href]"):
            try:
                author = _normalize_ws(link.text or "")
                href = link.get_attribute("href") or ""
                profile_url = _public_facebook_profile_url(href)
            except WebDriverException:
                continue
            if not author or len(author) > 160 or _is_fb_badge_label(author):
                continue
            if profile_url:
                return author, profile_url
            # Un nom visible sans URL vérifiable reste volontairement exclu :
            # il peut s'agir d'un pseudonyme Facebook, impossible à recontacter.
    except WebDriverException:
        pass
    return None


def _validated_comment_profile_urls(
    driver: Any,
    profile_urls: dict[str, str],
    WebDriverException: type,
) -> dict[str, str]:
    """
    Garde uniquement les profils réellement consultables.

    Dans un groupe, /groups/<id>/user/<id> peut pointer soit vers le profil
    public du membre, soit vers l'identité temporaire d'un participant anonyme.
    On suit donc le lien dans un onglet séparé et on exclut les pages
    « contenu indisponible », plutôt que de décider sur la forme du nom.
    """
    unavailable_markers = (
        "this content isn't available",
        "content isn't available",
        "ce contenu n’est pas disponible",
        "ce contenu n'est pas disponible",
        "page not available",
        "page indisponible",
    )
    valid: dict[str, str] = {}
    source_handle = driver.current_window_handle

    for author_key, profile_url in profile_urls.items():
        if not profile_url:
            continue
        profile_handle: str | None = None
        try:
            driver.execute_script("window.open('about:blank', '_blank');")
            profile_handle = next(
                handle for handle in driver.window_handles if handle != source_handle
            )
            driver.switch_to.window(profile_handle)
            driver.get(profile_url)
            time.sleep(0.35)
            body = _normalize_ws(driver.find_element("tag name", "body").text or "").casefold()
            resolved_url = _public_facebook_profile_url(driver.current_url)
            # Un vrai profil affiche le nom de l'auteur. Une identité anonyme
            # renvoie au contraire une page Facebook indisponible.
            if (
                resolved_url
                and author_key
                and author_key in body
                and not any(marker in body for marker in unavailable_markers)
            ):
                valid[author_key] = resolved_url
        except WebDriverException:
            continue
        finally:
            try:
                if profile_handle and profile_handle in driver.window_handles:
                    driver.close()
                driver.switch_to.window(source_handle)
            except WebDriverException:
                pass

    return valid


def _try_dom_author_body(article: Any, By: Any, WebDriverException: type) -> SeleniumPostPreview:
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


def _collect_comment_blocks_from_articles(
    articles: list,
    texts: list[str],
    *,
    skip_first_article: bool,
    post_preview: SeleniumPostPreview | None,
    min_comment_chars: int,
    By: Any,
    WebDriverException: type,
) -> list[str]:
    """Ne garde que des blocs commentaire (pas la légende du post ni le panneau global)."""
    blocks: list[str] = []
    first_raw = texts[0] if texts else None

    if skip_first_article and articles and texts:
        blocks.extend(
            _extract_nested_article_texts(
                articles[0],
                parent_flat_text=first_raw or "",
                min_comment_chars=min_comment_chars,
                By=By,
                WebDriverException=WebDriverException,
            )
        )
        if not blocks:
            blocks.extend(_extra_tail_after_post_body(first_raw or "", post_preview or SeleniumPostPreview(None, None), min_comment_chars))

    start = 1 if skip_first_article and len(articles) > 1 else 0
    for idx in range(start, len(articles)):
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

    return [
        b
        for b in blocks
        if _should_keep_as_comment(b, post_preview=post_preview, first_article_raw=first_raw)
    ]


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
            t = _preserve_visible_lines(el.text or "")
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


def _start_chrome_driver(
    webdriver: Any,
    Service: Any,
    ChromeDriverManager: Any,
    Options: Any,
    *,
    headless: bool,
    host_rules: str,
    chrome_user_data_dir: str = "",
    chromedriver_path: str = "",
) -> Any:
    """Démarre Chrome avec retries si le profil Selenium est verrouillé."""
    user_data_dir, profile_dir = _resolve_selenium_chrome_profile(chrome_user_data_dir)
    last_error: Exception | None = None
    for attempt in range(2):
        opts = Options()
        opts.page_load_strategy = "eager"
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
            if attempt == 0:
                _kill_chrome_using_profile(user_data_dir)
                _clear_chrome_profile_locks(user_data_dir)
            opts.add_argument(f"--user-data-dir={user_data_dir}")
            opts.add_argument(f"--profile-directory={profile_dir}")
        try:
            service = _build_chrome_service(Service, ChromeDriverManager, chromedriver_path=chromedriver_path)
            driver = webdriver.Chrome(service=service, options=opts)
            driver.set_page_load_timeout(35)
            return driver
        except Exception as e:
            last_error = e
            message = str(e).casefold()
            if "devtoolsactiveport" in message or "chrome failed to start" in message or "crashed" in message:
                if user_data_dir:
                    _kill_chrome_using_profile(user_data_dir)
                    _clear_chrome_profile_locks(user_data_dir)
                time.sleep(1.2)
                continue
            raise FacebookSeleniumError(f"Impossible de démarrer Chrome Selenium : {e!s}") from e
    raise FacebookSeleniumError(
        "Chrome Selenium a planté (profil verrouillé). Fermez les fenêtres Chrome du profil "
        "ClientFeedbackSelenium, puis réessayez."
    ) from last_error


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


def _resolve_facebook_ipv4(host: str, *, attempts: int = 3, pause_sec: float = 0.75) -> str:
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
                time.sleep(pause_sec * (attempt + 1))
    raise FacebookSeleniumError(
        f"Impossible de résoudre {host} sur cette machine (DNS). "
        "Vérifiez votre connexion Internet, le Wi‑Fi, ou le VPN."
    ) from last_err


def _facebook_dns_preflight() -> dict[str, str]:
    """
    Vérifie que facebook.com est joignable et retourne des IPv4 pour contourner
    les échecs Chrome ERR_NAME_NOT_RESOLVED (DoH / IPv6 / proxy profil).
    """
    resolved: dict[str, str] = {}
    for host in _FACEBOOK_DNS_HOSTS:
        try:
            resolved[host] = _resolve_facebook_ipv4(host, attempts=2, pause_sec=0.5)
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


def _facebook_shows_login_wall(driver: Any, By: Any, WebDriverException: type) -> bool:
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


def _wait_for_facebook_feed(
    driver: Any, *, is_reel: bool, WebDriverWait: Any, EC: Any, By: Any, TimeoutException: type
) -> bool:
    """Attend le contenu sans faire échouer tout le scrape."""
    selectors = (
        "motion.div div[role='article']",
        "div[role='article']",
        "[role='dialog']",
        "div[role='comment']",
    )
    timeout = 6 if is_reel else 5
    for sel in selectors:
        try:
            WebDriverWait(driver, timeout).until(EC.presence_of_element_located((By.CSS_SELECTOR, sel)))
            return True
        except TimeoutException:
            continue
    return False


def _dedupe_web_elements(elements: list) -> list:
    seen: set[int] = set()
    out: list = []
    for el in elements:
        key = id(el)
        if key in seen:
            continue
        seen.add(key)
        out.append(el)
    return out


def _collect_article_nodes_from_page(driver: Any, By: Any, WebDriverException: type) -> list:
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


def _scroll_page_and_dialog(driver: Any) -> None:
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


def _try_expand_comments_ui(driver: Any, By: Any, WebDriverException: type) -> None:
    """Ouvre ou met le focus sur le fil de commentaires (modale Reel, compteur « 25 comments »)."""
    try:
        for el in driver.find_elements(
            By.XPATH,
            "//*[@role='dialog' or @role='main' or @role='feed']"
            "//*[contains(@aria-label,'Comment') or contains(@aria-label,'commentaire')"
            " or contains(@aria-label,'Commenter')]",
        )[:12]:
            try:
                el.click()
                time.sleep(0.5)
            except WebDriverException:
                continue
    except WebDriverException:
        pass

    scopes = (
        "[role='dialog'] span, [role='dialog'] a, [role='dialog'] div[role='button']",
        "span, a, div[role='button']",
    )
    for scope in scopes:
        try:
            candidates = driver.find_elements(By.CSS_SELECTOR, scope)
        except WebDriverException:
            continue
        for el in candidates[:120]:
            try:
                t = _normalize_ws(el.text or "")
            except WebDriverException:
                continue
            if not t:
                continue
            low = t.lower()
            if re.search(r"\d+\s*(commentaires?|comments?)", low) or low in {
                "commenter",
                "comment",
                "commentaires",
                "comments",
                "voir plus de commentaires",
                "view more comments",
                "all comments",
                "tous les commentaires",
            }:
                try:
                    el.click()
                    time.sleep(0.7)
                    return
                except WebDriverException:
                    continue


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


def _collect_dir_auto_comment_bubbles(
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


def _collect_dialog_inner_text_blocks(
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


def _collect_all_reel_comment_sources(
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


def _collect_blocks_from_dialog_text_nodes(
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


def _scroll_feed_for_comments(
    driver: Any,
    *,
    collect_articles: Any,
    max_scrolls: int,
    scroll_pause_sec: float,
    idle_scrolls_to_stop: int,
    min_scrolls: int = 3,
    is_reel_or_video: bool = False,
) -> list:
    """
    Fait défiler le fil et s’arrête dès que plus aucun nouveau bloc « article » n’apparaît
    (évite 15 scrolls inutiles quand tout est déjà chargé).
    Sur Reels, le compteur d’articles ne bouge pas toujours : minimum de scrolls plus élevé.
    """
    max_scrolls = max(1, max_scrolls)
    idle_limit = max(1, idle_scrolls_to_stop)
    pause = max(0.25, scroll_pause_sec)
    min_scrolls = max(2, min_scrolls)
    if is_reel_or_video:
        min_scrolls = max(min_scrolls, 3)
    prev_count = len(collect_articles(driver))
    idle = 0
    for i in range(max_scrolls):
        _scroll_page_and_dialog(driver)
        time.sleep(pause)
        count = len(collect_articles(driver))
        if count <= prev_count:
            idle += 1
            if (i + 1) >= min_scrolls and idle >= idle_limit:
                break
        else:
            idle = 0
            prev_count = count
    return collect_articles(driver)


def scrape_facebook_post_comments_selenium(
    post_url: str,
    *,
    headless: bool = True,
    max_scrolls: int = 8,
    scroll_pause_sec: float = 0.85,
    initial_wait_sec: float = 1.0,
    idle_scrolls_to_stop: int = 2,
    skip_first_article: bool = True,
    page_load_timeout_sec: int = 35,
    chrome_user_data_dir: str = "",
    chromedriver_path: str = "",
    min_comment_chars: int = 2,
    post_only: bool = False,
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

    def _build_chrome(
        *,
        headless_: bool,
        user_data_dir: str,
        host_resolver_rules: str = "",
    ) -> Any:
        opts = Options()
        opts.page_load_strategy = "eager"
        if headless_:
            opts.add_argument("--headless=new")
        opts.add_argument("--window-size=1400,1000")
        opts.add_argument("--disable-gpu")
        opts.add_argument("--no-sandbox")
        opts.add_argument("--disable-dev-shm-usage")
        opts.add_argument("--disable-extensions")
        opts.add_argument("--disable-notifications")
        # Ne pas forcer --no-proxy-server : sur certains réseaux Windows, Chrome doit
        # utiliser le proxy système pour joindre Internet (sinon ERR_NAME_NOT_RESOLVED).
        opts.add_argument("--disable-features=DnsOverHttps,AsyncDns,UseDnsHttpsSvcb")
        opts.add_argument("--disable-ipv6")
        if host_resolver_rules:
            opts.add_argument(f"--host-resolver-rules={host_resolver_rules}")
        opts.add_argument("--lang=fr-FR,fr")
        opts.add_argument(
            "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        opts.add_argument("--blink-settings=imagesEnabled=false")
        opts.add_argument("--disable-blink-features=AutomationControlled")
        opts.add_experimental_option("excludeSwitches", ["enable-automation"])
        opts.add_experimental_option("useAutomationExtension", False)
        ud, profile_dir = _resolve_selenium_chrome_profile(user_data_dir)
        if ud:
            opts.add_argument(f"--user-data-dir={ud}")
            opts.add_argument(f"--profile-directory={profile_dir}")
        svc = _build_chrome_service(
            Service,
            ChromeDriverManager,
            chromedriver_path=chromedriver_path,
        )
        try:
            return webdriver.Chrome(service=svc, options=opts)
        except WebDriverException as e:
            low = str(e).lower()
            if "could not reach host" in low or "offline" in low:
                logger.warning("Echec ChromeDriver explicite (%s), retry Selenium Manager.", e)
                try:
                    return webdriver.Chrome(options=opts)
                except WebDriverException as e2:
                    raise FacebookSeleniumError(
                        "Impossible de démarrer Chrome (réseau ou ChromeDriver). "
                        "Vérifiez Internet/VPN, fermez Chrome, ou définissez "
                        "FACEBOOK_SELENIUM_CHROMEDRIVER_PATH dans backend/.env."
                    ) from e2
            if any(
                x in low
                for x in (
                    "user data directory",
                    "already in use",
                    "session not created",
                    "cannot create default profile",
                    "devtoolsactiveport",
                )
            ):
                raise FacebookSeleniumError(
                    "Chrome n’a pas pu démarrer (profil verrouillé ou déjà utilisé). "
                    "Fermez toutes les fenêtres Chrome, attendez quelques secondes, puis réessayez. "
                    f"Dossier profil Selenium : {ud}."
                ) from e
            raise FacebookSeleniumError(f"Impossible de démarrer Chrome : {e}") from e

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
    if is_reel:
        mobile = _to_mobile_facebook_url(url)
        if mobile != url:
            urls_to_try.append(mobile)

    facebook_dns = _facebook_dns_preflight()
    host_resolver_rules = _chrome_host_resolver_rules(facebook_dns)

    try:
        # Chemin de démarrage unique : il gère les profils Chrome verrouillés
        # et ne peut pas renvoyer un driver nul.
        driver = _start_chrome_driver(
            webdriver,
            Service,
            ChromeDriverManager,
            Options,
            headless=headless,
            host_rules=host_resolver_rules,
            chrome_user_data_dir=chrome_user_data_dir,
            chromedriver_path=chromedriver_path,
        )
    except FacebookSeleniumError:
        raise
    except Exception as e:
        raise FacebookSeleniumError(f"Impossible de démarrer Chrome : {e}") from e

    try:
        driver.set_page_load_timeout(page_load_timeout_sec)

        def _load_facebook_url(navigate_url: str) -> None:
            candidates = _facebook_url_host_alternatives(navigate_url)
            last_err: WebDriverException | None = None
            for candidate in candidates:
                try:
                    driver.get(candidate)
                    last_err = None
                    break
                except WebDriverException as e:
                    last_err = e
                    if "ERR_NAME_NOT_RESOLVED" not in str(e):
                        break
                    time.sleep(0.75)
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
            try:
                WebDriverWait(driver, 12).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
            except TimeoutException as e:
                raise FacebookSeleniumError("Timeout: page non chargée.") from e

        def _collect_comments_on_current_page() -> tuple[SeleniumPostPreview | None, list[str], dict[str, str]]:
            _wait_for_facebook_feed(
                driver,
                is_reel=is_reel,
                WebDriverWait=WebDriverWait,
                EC=EC,
                By=By,
                TimeoutException=TimeoutException,
            )
            wait_sec = max(0.8, initial_wait_sec) if is_reel else max(0.35, initial_wait_sec)
            time.sleep(wait_sec)
            if is_reel:
                _try_expand_comments_ui(driver, By, WebDriverException)
                time.sleep(0.35)
            articles = _scroll_feed_for_comments(
                driver,
                collect_articles=_collect_article_nodes,
                max_scrolls=max_scrolls,
                scroll_pause_sec=scroll_pause_sec,
                idle_scrolls_to_stop=idle_scrolls_to_stop,
                is_reel_or_video=is_reel,
            )
            texts: list[str] = []
            profile_urls: dict[str, str] = {}
            for el in articles[:28]:
                try:
                    t = _preserve_visible_lines(el.text or "")
                except WebDriverException:
                    continue
                if t:
                    texts.append(t)
                profile = _author_profile_from_article(el, By, WebDriverException)
                if profile:
                    author, profile_url = profile
                    author_key = selenium_author_profile_key(author)
                    # Un lien réel remplace une entrée précédente qui ne contenait
                    # que le nom, car Facebook peut rendre le href différemment
                    # entre les blocs imbriqués d'un même commentaire.
                    if author_key not in profile_urls or (profile_url and not profile_urls[author_key]):
                        profile_urls[author_key] = profile_url or ""
            # Ne pas examiner les liens de navigation de toute la page : ils ne
            # prouvent pas que l'auteur d'un commentaire possède ce profil.

            post_preview: SeleniumPostPreview | None = None
            if skip_first_article and articles and texts:
                # Sur une URL /posts/<id>, Facebook peut placer un commentaire
                # avant la publication dans la liste des articles. On sélectionne
                # donc le bloc qui contient le permalien exact de la publication.
                post_index = 0
                post_id_match = re.search(r"/(?:posts|permalink)/(\d+)", urlparse(url).path, re.I)
                if post_id_match:
                    post_id = post_id_match.group(1)
                    for index, article in enumerate(articles):
                        try:
                            hrefs = [
                                link.get_attribute("href") or ""
                                for link in article.find_elements(By.CSS_SELECTOR, "a[href]")
                            ]
                        except WebDriverException:
                            continue
                        if any(post_id in href for href in hrefs):
                            post_index = index
                            break
                raw_flat = texts[post_index] if post_index < len(texts) else texts[0]
                try:
                    post_preview = _finalize_selenium_preview(
                        articles[post_index],
                        raw_flat,
                        By,
                        WebDriverException,
                    )
                except WebDriverException:
                    post_preview = _split_collapsed_author_comment(raw_flat)
                post_preview = _sanitize_post_preview(post_preview)
                # Les posts de groupe sont parfois absents de role=article :
                # le premier article est alors le premier commentaire. Le texte
                # complet de page permet de récupérer la publication avant
                # « Most relevant » / « Pertinents ».
                try:
                    page_preview = _post_preview_from_page_text(
                        driver.find_element(By.TAG_NAME, "body").text or ""
                    )
                except WebDriverException:
                    page_preview = None
                if page_preview and page_preview.body:
                    post_preview = page_preview

            comment_blocks = _collect_comment_blocks_from_articles(
                articles,
                texts,
                skip_first_article=skip_first_article,
                post_preview=post_preview,
                min_comment_chars=min_comment_chars,
                By=By,
                WebDriverException=WebDriverException,
            )

            if not comment_blocks and texts:
                for raw in texts:
                    comment_blocks.extend(
                        _extract_comments_from_flat_modal_text(raw, min_comment_chars=min_comment_chars)
                    )
                comment_blocks = [
                    b
                    for b in comment_blocks
                    if _should_keep_as_comment(
                        b, post_preview=post_preview, first_article_raw=texts[0] if texts else None
                    )
                ]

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
            profile_urls = _validated_comment_profile_urls(
                driver,
                profile_urls,
                WebDriverException,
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
                time.sleep(max(0.5, initial_wait_sec))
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
            raise FacebookSeleniumError(
                "Facebook affiche la page de connexion — aucun commentaire récupéré. "
                "Connectez-vous via le profil Chrome Selenium ou utilisez une URL de post public."
            )

        return best_preview, best_out, best_profile_urls
    finally:
        try:
            driver.quit()
        except Exception:
            pass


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


def _open_facebook_search_result_permalink(
    driver: Any,
    By: Any,
    WebDriverException: type,
    search_url: str,
    excerpt: str,
    keyword: str,
) -> str | None:
    """
    Clique la carte du résultat comme l'utilisateur. Facebook ouvre alors le post
    et remplace l'URL par /permalink/... ou /posts/... .
    """
    try:
        if "/search/" not in (driver.current_url or "").lower():
            driver.get(search_url)
            time.sleep(1.5)
        ignored_words = {
            "orange",
            "tunisie",
            "facebook",
            "posts",
            "post",
            "posted",
            "date",
            "you",
            "seen",
            "reply",
            "share",
        }
        excerpt_words = [
            word.casefold()
            for word in re.findall(r"[\wÀ-ÿ]{4,}", _normalize_ws(excerpt))
            if word.casefold() not in ignored_words
        ][:18]
        candidates: list[tuple[int, Any]] = []
        for article in driver.find_elements(By.CSS_SELECTOR, "div[role='article']"):
            try:
                article_text = _normalize_ws(_preserve_visible_lines(article.text or ""))
            except WebDriverException:
                continue
            article_folded = article_text.casefold()
            if keyword.casefold() not in article_folded:
                continue
            score = sum(word in article_folded for word in excerpt_words)
            if excerpt_words and score == 0:
                continue
            candidates.append((score, article))
        for _, article in sorted(candidates, key=lambda candidate: candidate[0], reverse=True):
            try:
                driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", article)
                # Le clic sur le post (ou son horodatage) fait apparaître le permalien.
                click_targets = [article]
                try:
                    click_targets.extend(
                        article.find_elements(
                            By.CSS_SELECTOR,
                            "a[href*='/posts/'], a[href*='/permalink/'], a[href*='multi_permalinks'], a[role='link']",
                        )[:6]
                    )
                except WebDriverException:
                    pass
                for target in click_targets:
                    try:
                        target.click()
                    except WebDriverException:
                        try:
                            driver.execute_script("arguments[0].click();", target)
                        except WebDriverException:
                            continue
                    for _ in range(12):
                        time.sleep(0.3)
                        permalink = _public_facebook_post_url(driver.current_url)
                        if permalink:
                            return permalink
                        # Certains clics mettent le permalien dans le HTML avant l'URL.
                        for candidate in _facebook_post_urls_from_html(driver.page_source, search_url):
                            return candidate
                # Fermer une éventuelle modale avant d'essayer la carte suivante.
                try:
                    driver.find_element(By.TAG_NAME, "body").send_keys("\ue00c")  # ESC
                except WebDriverException:
                    pass
            except WebDriverException:
                continue
    except WebDriverException:
        return None
    return None


def _is_facebook_profile_suggestion(text: str) -> bool:
    """Ignore les cartes profil (ex. invitation ami) hors publications."""
    folded = (text or "").casefold()
    if re.search(r"\b(add friend|ajouter|followers?|mutual friends?|amis en commun)\b", folded):
        return True
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not lines:
        return True
    # Nom seul, sans contenu de publication.
    if len(lines) == 1 and len(lines[0]) < 40:
        return True
    return False


def _permalink_from_article_element(article: Any, group_source_url: str, By: Any, WebDriverException: type) -> str | None:
    """Lit d'abord les liens déjà présents dans la carte, sans clic."""
    try:
        for link in article.find_elements(By.CSS_SELECTOR, "a[href]"):
            href = link.get_attribute("href") or ""
            post_url = _public_facebook_post_url(href)
            if post_url:
                return post_url
            if "multi_permalinks=" in href:
                parsed = urlparse(href)
                post_id = (parse_qs(parsed.query).get("multi_permalinks") or [""])[0]
                group_match = re.search(r"/groups/([^/?#]+)", urlparse(group_source_url).path, re.I)
                if post_id and group_match:
                    return f"https://www.facebook.com/groups/{group_match.group(1)}/posts/{post_id}"
        html = article.get_attribute("outerHTML") or ""
        urls = _facebook_post_urls_from_html(html, group_source_url)
        if urls:
            return urls[0]
    except WebDriverException:
        return None
    return None


def _scan_group_search_articles_for_permalinks(
    driver: Any,
    By: Any,
    WebDriverException: type,
    search_url: str,
    keyword: str,
    seen_post_urls: set[str],
    limit: int = 12,
) -> list[SeleniumWatchPost]:
    """
    Dans la recherche de groupe, Facebook expose les permaliens dans le HTML.
    On ouvre chaque post et on vérifie le mot-clé dans le texte de la page
    (le contenu n'est pas toujours dans le premier role=article).
    """
    from selenium.common.exceptions import TimeoutException
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait

    results: list[SeleniumWatchPost] = []
    try:
        driver.get(search_url)
        time.sleep(3)
        for _ in range(5):
            try:
                driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
            except WebDriverException:
                break
            time.sleep(0.9)
        candidate_urls = [
            url for url in _facebook_post_urls_from_html(driver.page_source, search_url) if url not in seen_post_urls
        ]
    except WebDriverException:
        return results

    for post_url in candidate_urls:
        if len(results) >= limit:
            break
        if post_url in seen_post_urls:
            continue
        try:
            driver.get(post_url)
            WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
            time.sleep(1.5)
            body_text = _preserve_visible_lines(driver.find_element(By.TAG_NAME, "body").text or "")
            if keyword.casefold() not in body_text.casefold():
                continue

            post_text = ""
            author = None
            articles = driver.find_elements(By.CSS_SELECTOR, "div[role='article']")
            for article in articles:
                try:
                    raw = clean_facebook_watch_text(_preserve_visible_lines(article.text or ""))
                except WebDriverException:
                    continue
                if not raw or keyword.casefold() not in raw.casefold():
                    continue
                if _is_facebook_profile_suggestion(raw):
                    continue
                try:
                    preview = _finalize_selenium_preview(article, raw, By, WebDriverException)
                    post_text = clean_facebook_watch_text((preview.body or raw).strip())
                    author = preview.author
                except WebDriverException:
                    post_text = raw
                if post_text:
                    break

            if not post_text:
                excerpts = _watch_search_excerpts(body_text, keyword)
                for excerpt in excerpts:
                    if _is_facebook_profile_suggestion(excerpt):
                        continue
                    if len(_normalize_ws(excerpt)) < 40:
                        continue
                    post_text = excerpt
                    break
            if not post_text:
                continue

            seen_post_urls.add(post_url)
            results.append(
                SeleniumWatchPost(
                    post_url=post_url,
                    text=post_text[:1500],
                    author=author,
                    matched_keywords=[keyword],
                    direct_post_url=True,
                )
            )
        except (TimeoutException, WebDriverException):
            continue
    return results


def _watch_keywords_in_text(text: str, keywords: list[str]) -> list[str]:
    """Retient les mots-clés présents sous une forme insensible à la casse."""
    haystack = _normalize_ws(text).casefold()
    return [keyword for keyword in keywords if _normalize_ws(keyword).casefold() in haystack]


def _watch_search_excerpts(text: str, keyword: str) -> list[str]:
    """Extrait les résultats autour de chaque mention trouvée dans une recherche de groupe."""
    lines = [line for line in clean_facebook_watch_text(text).splitlines() if line.strip()]
    key = _normalize_ws(keyword).casefold()
    excerpts: list[str] = []
    seen: set[str] = set()
    for index, line in enumerate(lines):
        if key in line.casefold():
            start = max(0, index - 2)
            end = min(len(lines), index + 7)
            excerpt = clean_facebook_watch_text("\n".join(lines[start:end]))[:1500]
            excerpt_key = _normalize_ws(excerpt)
            if excerpt_key and excerpt_key not in seen:
                seen.add(excerpt_key)
                excerpts.append(excerpt)
    return excerpts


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
            if re.match(r"^.+['’]s post$", lines[index], re.I)
        ),
        None,
    )
    if post_marker is None:
        return None

    author = re.sub(r"['’]s post$", "", lines[post_marker], flags=re.I).strip() or None
    candidates = lines[post_marker + 1 : comment_start]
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


def scan_facebook_source_posts_selenium(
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
                    post_text = _watch_post_excerpt_from_page(body_text, "Orange")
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
