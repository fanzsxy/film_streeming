"""Secure, review-only upload of locally scanned catalog metadata to GitHub."""
import base64
import hmac
import json
import os
import re
import logging
import unicodedata
from datetime import datetime, timezone
from uuid import uuid4
from urllib.parse import urlparse

import requests
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)
router = APIRouter()
REPO = "fanzsxy/film_streeming"
HOSTS = {"movie": {"tv12.lk21official.cc"},
         "series": {"tv.lk21online.de", "tv9.nontondrama.my", "tv.nontondrama.vip"}}
# Source genres are passed through to reviewed GitHub import files only.
# This whitelist deliberately mirrors the Android catalog scanner.
GENRE_LABELS = frozenset({
    "Action", "Adventure", "Animation", "Biography", "Comedy", "Crime",
    "Documentary", "Drama", "Family", "Fantasy", "History", "Horror",
    "Musical", "Music", "Mystery", "Romance", "Sci-Fi", "Science Fiction",
    "Sport", "Short", "Thriller", "War", "Western", "Reality", "Soap", "Kids",
    "TV Movie", "War & Politics", "Action & Adventure", "Sci-Fi & Fantasy",
})
_GENRE_BY_LOWER = {value.casefold(): value for value in GENRE_LABELS}


def valid_source_genres(raw):
    """Keep only supported source-page labels, in their observed order."""
    if not isinstance(raw, list) or len(raw) > 20:
        return []
    cleaned = []
    for value in raw:
        if not isinstance(value, str):
            continue
        label = _GENRE_BY_LOWER.get(value.strip().casefold())
        if label and label not in cleaned:
            cleaned.append(label)
        if len(cleaned) >= 10:
            break
    return cleaned


class PhoneImport(BaseModel):
    items: list[dict] = Field(min_length=1, max_length=100)


def github(method, path, token, **kwargs):
    response = requests.request(
        method, "https://api.github.com" + path,
        headers={"Authorization": "Bearer " + token,
                 "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28"},
        timeout=25, **kwargs,
    )
    if not response.ok:
        logger.error("Catalog GitHub operation failed: %s %s status=%s", method, path.split("?")[0], response.status_code)
        raise HTTPException(502, f"GitHub catalog operation failed: HTTP {response.status_code}")
    return response.json()


def catalog_title_identity(row):
    """Stable cross-domain identity: content type + year + normalized title."""
    kind = row.get("type")
    if kind == "tv":
        kind = "series"
    if kind not in HOSTS:
        return None
    title = unicodedata.normalize("NFKD", str(row.get("title") or ""))
    title = "".join(ch for ch in title if not unicodedata.combining(ch))
    title = re.sub(r"[^a-z0-9]+", "", title.casefold())
    try:
        year = int(row.get("year"))
    except (TypeError, ValueError):
        return None
    if not title or not 1900 <= year <= datetime.now(timezone.utc).year + 2:
        return None
    return ("title", kind, year, title)


def identity_keys(row):
    """Use title identity across domain changes, with source path as fallback."""
    keys = []
    title_key = catalog_title_identity(row)
    source_key = source_identity(row)
    if title_key:
        keys.append(title_key)
    if source_key:
        keys.append(source_key)
    return keys


def tmdb_title(value):
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def enrich_with_tmdb(item):
    """Attach an ID only for one unambiguous exact title + exact year result."""
    token = os.environ.get("TMDB_TOKEN", "").strip()
    if not token:
        return item
    endpoint = "search/movie" if item["type"] == "movie" else "search/tv"
    year_field = "year" if item["type"] == "movie" else "first_air_date_year"
    try:
        response = requests.get(
            "https://api.themoviedb.org/3/" + endpoint,
            params={"query": item["title"], year_field: item["year"],
                    "include_adult": "false", "language": "en-US"},
            headers={"Authorization": "Bearer " + token,
                     "Accept": "application/json"},
            timeout=12,
        )
        if not response.ok:
            logger.warning("TMDB lookup skipped: HTTP %s", response.status_code)
            return item
        results = response.json().get("results", [])
        wanted = tmdb_title(item["title"])
        matches = []
        for candidate in results:
            titles = (candidate.get("title"), candidate.get("original_title"),
                      candidate.get("name"), candidate.get("original_name"))
            if wanted not in {tmdb_title(value) for value in titles if value}:
                continue
            date = candidate.get("release_date") or candidate.get("first_air_date") or ""
            if date[:4] != str(item["year"]):
                continue
            if isinstance(candidate.get("id"), int) and candidate["id"] > 0:
                matches.append(candidate)
        if len(matches) != 1:
            item["tmdb_match_status"] = "unmatched" if not matches else "ambiguous"
            return item
        match = matches[0]
        item["tmdb_id"] = match["id"]
        item["tmdb_type"] = "movie" if item["type"] == "movie" else "tv"
        poster = match.get("poster_path")
        if isinstance(poster, str) and re.fullmatch(r"/[A-Za-z0-9._/-]+", poster):
            item["tmdb_poster_path"] = poster
        item["tmdb_match_status"] = "matched"
    except (requests.RequestException, ValueError, TypeError, KeyError) as error:
        logger.warning("TMDB lookup unavailable; import continues without ID: %s",
                       type(error).__name__)
    return item


def source_identity(row):
    """Identity comes from the source URL, never a title/poster guess.

    Series aliases on the three supported hosts share one identity when
    their paths match. Movie identities use the actual movie source path.
    """
    kind = row.get("type")
    if kind == "tv":
        kind = "series"
    if kind not in HOSTS:
        return None
    try:
        uri = urlparse(str(row.get("url") or "").strip())
        if (uri.scheme != "https" or uri.hostname not in HOSTS[kind] or
                uri.username or uri.password or uri.port is not None or
                uri.query or uri.fragment or uri.params or
                not uri.path or uri.path == "/"):
            return None
        return kind, uri.path.rstrip("/").lower()
    except (TypeError, ValueError):
        return None


def known_source_identities(token):
    """Read main catalog + currently open scanner submissions.

    Fail closed if GitHub cannot be reached: do not generate duplicate PRs
    when upstream state is unknown.
    """
    raw = requests.get(
        f"https://raw.githubusercontent.com/{REPO}/main/assets/catalog/filmstream_catalog.json",
        timeout=35)
    if not raw.ok:
        raise HTTPException(502, "Cannot check current catalog before PR submission")
    try:
        catalog = raw.json()
        items = catalog["items"]
        if not isinstance(items, list):
            raise ValueError("Invalid catalog")
    except (ValueError, KeyError, TypeError):
        raise HTTPException(502, "Cannot decode current catalog")
    seen = set()
    for row in items:
        if isinstance(row, dict):
            key = source_identity(row)
            if key:
                seen.add(key)

    # Check all open scanner PRs, including submissions not yet in main.
    for page in range(1, 11):
        prs = github("GET", f"/repos/{REPO}/pulls", token,
                     params={"state": "open", "per_page": 100, "page": page})
        if not isinstance(prs, list):
            raise HTTPException(502, "Cannot enumerate open scan PRs")
        for pr in prs:
            head = pr.get("head") or {}
            name = head.get("ref", "")
            if not name.startswith("automation/phone-catalog-"):
                continue
            # The service writes one import file named after branch suffix.
            suffix = name.rsplit("-", 1)[-1]
            if not re.fullmatch(r"[a-f0-9]{12}", suffix):
                continue
            filename = f"crawler/imports/phone_{suffix}.json"
            file = github("GET", f"/repos/{REPO}/contents/{filename}",
                          token, params={"ref": name})
            try:
                decoded = base64.b64decode(file["content"]).decode("utf-8")
                pending = json.loads(decoded)["items"]
                if not isinstance(pending, list):
                    raise ValueError("Invalid PR import")
            except (KeyError, ValueError, TypeError):
                raise HTTPException(502, "Cannot inspect an open scan PR")
            for row in pending:
                if isinstance(row, dict):
                    key = source_identity(row)
                    if key:
                        seen.add(key)
                    seen.update(identity_keys(row))
        if len(prs) < 100:
            break
    else:
        raise HTTPException(503, "Too many open PRs to verify safely")
    return seen


@router.post("/catalog/submit")
def submit_catalog(payload: PhoneImport, x_filmstream_sync_key: str = Header(default="")):
    configured = os.environ.get("FILMSTREAM_SYNC_KEY", "")
    token = os.environ.get("FILMSTREAM_GITHUB_TOKEN", "")
    if not configured or not token:
        raise HTTPException(503, "Catalog sync not configured on server")
    if not hmac.compare_digest(x_filmstream_sync_key, configured):
        raise HTTPException(401, "Invalid sync key")
    result = []
    used = set()
    for row in payload.items:
        kind = row.get("type")
        if kind not in HOSTS:
            continue
        title = re.sub(r"\s+", " ", str(row.get("title") or "")).strip()
        url = str(row.get("url") or "").strip()
        try:
            year = int(row.get("year"))
        except (ValueError, TypeError):
            continue
        if len(url) > 700:
            continue
        parsed = urlparse(url)
        if (not title or len(title) > 180 or not 1900 <= year <= datetime.now(timezone.utc).year + 2
            or parsed.scheme != "https" or parsed.hostname not in HOSTS[kind] or parsed.port is not None
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.params or not parsed.path.startswith("/")):
            continue
        item = {"title": title, "year": year, "url": url, "type": kind}
        keys = identity_keys(item)
        if not keys or any(key in used for key in keys):
            continue
        used.update(keys)
        poster = str(row.get("poster_url") or "")
        try:
            img = urlparse(poster) if len(poster) <= 900 else urlparse("")
            poster_ok = (img.scheme == "https" and bool(img.hostname)
                         and not img.username and not img.password
                         and img.port is None and not img.query and not img.fragment)
        except ValueError:
            poster_ok = False
        if poster_ok:
            item["poster_url"] = poster
        rating = row.get("rating")
        if isinstance(rating, (int, float)) and not isinstance(rating, bool) and 0 < rating <= 10:
            item["rating"] = rating
        genres = valid_source_genres(row.get("genres"))
        if genres:
            item["genres"] = genres
            item["genre_data_source"] = "lk21_source"
        result.append(item)
    if not result:
        raise HTTPException(422, "No valid catalog entries")
    known = known_source_identities(token)
    missing = [row for row in result
               if not any(key in known for key in identity_keys(row))]
    # Spend TMDB requests only on genuinely new items, never on already-known
    # titles encountered again after an LK21 domain rotation.
    missing = [enrich_with_tmdb(row) for row in missing]
    if not missing:
        return {"status": "already_known", "submitted": 0,
                "skipped": len(result), "pull_request_url": None}
    skipped = len(result) - len(missing)
    result = missing
    head = github("GET", f"/repos/{REPO}/git/ref/heads/main", token)["object"]["sha"]
    branch = "automation/phone-catalog-" + uuid4().hex[:12]
    github("POST", f"/repos/{REPO}/git/refs", token,
           json={"ref": "refs/heads/" + branch, "sha": head})
    filename = "crawler/imports/phone_" + branch.rsplit("-", 1)[1] + ".json"
    content = json.dumps({"version": 1, "source": "FilmStream Android WebView",
                          "items": result}, ensure_ascii=False, indent=2).encode()
    github("PUT", f"/repos/{REPO}/contents/{filename}", token,
           json={"message": "catalog: submit Android scanned titles for review",
                 "content": base64.b64encode(content).decode(), "branch": branch})
    pr = github("POST", f"/repos/{REPO}/pulls", token,
        json={"title": f"Review {len(result)} scanned FilmStream catalog titles",
              "head": branch, "base": "main",
              "body": "Phone scanner metadata submission. Review title, year, type, URLs, posters and source genres before merging. After the import PR is merged, the catalog unification workflow opens a follow-up catalog PR automatically; merge that PR to update the canonical JSON."})
    return {"status": "review_required", "submitted": len(result),
            "skipped": skipped, "pull_request_url": pr["html_url"]}
