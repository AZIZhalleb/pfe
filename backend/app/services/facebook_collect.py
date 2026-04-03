"""Collecte des commentaires du dernier post page via l'API Graph Meta (pas de scraping HTML)."""

from __future__ import annotations

import httpx

GRAPH = "https://graph.facebook.com/v19.0"


class FacebookGraphError(Exception):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


def _get(path: str, token: str, extra: dict | None = None) -> dict:
    params = {"access_token": token}
    if extra:
        params.update(extra)
    url = f"{GRAPH}/{path.lstrip('/')}"
    r = httpx.get(url, params=params, timeout=45.0)
    data = r.json()
    if r.status_code != 200 and data.get("error"):
        err = data["error"]
        raise FacebookGraphError(err.get("message", r.text), err.get("code"))
    if r.status_code != 200:
        raise FacebookGraphError(data.get("error", {}).get("message", r.text) or r.text)
    return data


def fetch_latest_published_post(page_id: str, token: str) -> dict | None:
    """Dernier post publié par la page (published_posts, le plus récent en premier)."""
    out = _get(
        f"{page_id}/published_posts",
        token,
        {"fields": "id,message,created_time", "limit": "1"},
    )
    items = out.get("data") or []
    return items[0] if items else None


def iter_comment_messages(post_id: str, token: str, max_pages: int = 5):
    """Itère sur les commentaires (texte non vide)."""
    url = f"{post_id}/comments"
    params = {"fields": "id,message,created_time", "limit": "100"}
    pages = 0
    while url and pages < max_pages:
        if url.startswith("http"):
            r = httpx.get(url, timeout=45.0)
            data = r.json() if r.content else {}
            if r.status_code != 200:
                err = data.get("error") or {}
                raise FacebookGraphError(err.get("message", r.text), err.get("code"))
            if "error" in data:
                err = data["error"]
                raise FacebookGraphError(err.get("message", str(data)), err.get("code"))
        else:
            data = _get(url, token, params)
        for c in data.get("data") or []:
            msg = (c.get("message") or "").strip()
            cid = c.get("id")
            if msg and cid:
                yield cid, msg
        paging = data.get("paging") or {}
        url = (paging.get("next") or "").strip()
        pages += 1
