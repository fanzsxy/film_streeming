"""Incremental crawler that records only movies missing from the app catalog.

Reads the canonical Flutter catalog on disk, scans the public latest-movies
listing, and appends unseen title/year identities to crawler/data/new_movies.json.
It does not fetch player pages or media. Respect robots.txt and stop on blocks.
"""
import argparse
import json
import os
import re
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

CATALOG = Path("assets/catalog/filmstream_catalog.json")
OUT = Path("crawler/data/new_movies.json")
DEFAULT_BASE = "https://tv12.lk21official.cc"
UA = "FilmStreamNewMovieCatalogBot/1.0 (+metadata-only; contact repository maintainer)"
YEAR_SLUG = re.compile(r"-(19\\d{2}|20\\d{2})/?$")


def normalize_title(value):
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def identity(row):
    kind = row.get("type")
    if kind == "tv":
        kind = "series"
    try:
        year = int(row.get("year"))
    except (TypeError, ValueError):
        return None
    title = normalize_title(row.get("title"))
    if kind not in ("movie", "series") or not title or not 1900 <= year <= 2100:
        return None
    return kind, year, title


def read_items(path):
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, json.JSONDecodeError):
        return []
    if isinstance(doc, dict) and isinstance(doc.get("items"), list):
        return [row for row in doc["items"] if isinstance(row, dict)]
    if isinstance(doc, dict):
        return [row for row in doc.values() if isinstance(row, dict)]
    return [row for row in doc if isinstance(row, dict)] if isinstance(doc, list) else []


def parse_listing(html, page_url, source_host, today_year=None):
    """Extract dated movie cards; return one row per canonical title URL."""
    today_year = today_year or datetime.now(timezone.utc).year
    soup = BeautifulSoup(html, "html.parser")
    rows, seen_urls = [], set()
    for anchor in soup.select("a[href]"):
        href = urljoin(page_url, anchor.get("href", ""))
        parsed = urlparse(href)
        if (parsed.scheme != "https" or parsed.hostname != source_host or
                parsed.username or parsed.password or parsed.port is not None or
                parsed.query or parsed.fragment):
            continue
        path = parsed.path.rstrip("/")
        slug = path.rsplit("/", 1)[-1]
        match = YEAR_SLUG.search(slug)
        if not match or href in seen_urls:
            continue
        year = int(match.group(1))
        if year < 1900 or year > today_year + 2:
            continue
        card = anchor.find_parent(["article", "li"]) or anchor
        title_node = card.select_one("h2,h3,h4,.title,.poster-title")
        title = (title_node.get_text(" ", strip=True) if title_node else
                 anchor.get("title") or anchor.get_text(" ", strip=True) or
                 slug.rsplit("-", 1)[0].replace("-", " ")).strip()
        title = re.sub(r"\\s+", " ", title)
        if not title or len(title) > 180:
            continue
        seen_urls.add(href)
        rows.append({"title": title, "year": year, "url": href, "type": "movie"})
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pages", type=int, default=8,
                        help="latest listing pages to check each run (1-20)")
    parser.add_argument("--delay", type=float, default=3,
                        help="seconds between page requests (minimum 2)")
    parser.add_argument("--base-url", default=os.environ.get("LK21_MOVIE_BASE_URL", DEFAULT_BASE))
    args = parser.parse_args()
    if not 1 <= args.pages <= 20 or args.delay < 2:
        parser.error("Use --pages 1-20 and --delay >= 2 seconds")
    base = args.base_url.rstrip("/")
    base_uri = urlparse(base)
    if base_uri.scheme != "https" or not base_uri.hostname or base_uri.username or base_uri.password or base_uri.port:
        parser.error("--base-url must be a plain HTTPS origin")
    host = base_uri.hostname

    # Fail closed if the canonical catalog cannot be read.
    catalog = read_items(CATALOG)
    if not catalog:
        raise SystemExit("Canonical catalog is missing or empty; refusing to crawl")
    known = {key for row in catalog if (key := identity(row))}

    pending = read_items(OUT)
    pending_by_identity = {}
    for row in pending:
        key = identity(row)
        if key and key not in known:
            pending_by_identity[key] = row

    robots_url = base + "/robots.txt"
    robot_parser = RobotFileParser()
    try:
        response = requests.get(robots_url, headers={"User-Agent": UA}, timeout=15)
        if not response.ok:
            print(f"robots.txt HTTP {response.status_code}; stopping")
            return
        robot_parser.set_url(robots_url)
        robot_parser.parse(response.text.splitlines())
    except requests.RequestException as error:
        print(f"robots.txt unavailable; stopping: {type(error).__name__}")
        return

    session = requests.Session()
    session.headers.update({"User-Agent": UA})
    fetched = 0
    for page in range(1, args.pages + 1):
        path = "/latest" if page == 1 else f"/latest/page/{page}"
        page_url = base + path
        if not robot_parser.can_fetch(UA, page_url):
            print(f"robots.txt disallows {page_url}; stopping")
            break
        try:
            response = session.get(page_url, timeout=20)
            if response.status_code in (403, 429):
                print(f"Source restricted requests ({response.status_code}); stopping")
                break
            response.raise_for_status()
        except requests.RequestException as error:
            print(f"Listing request failed; stopping: {type(error).__name__}")
            break
        text = response.text[:3000].lower()
        if any(term in text for term in ("captcha", "verify you are human", "access denied")):
            print("Source verification/restriction page detected; stopping")
            break
        rows = parse_listing(response.text, page_url, host)
        if not rows:
            print(f"No dated movie links on page {page}; stopping (layout may have changed)")
            break
        new_on_page = 0
        for row in rows:
            key = identity(row)
            if key in known or key in pending_by_identity:
                continue
            row["first_seen"] = datetime.now(timezone.utc).date().isoformat()
            pending_by_identity[key] = row
            new_on_page += 1
        fetched += 1
        print(f"Page {page}: {len(rows)} movie links; {new_on_page} new; pending total {len(pending_by_identity)}")
        if page < args.pages:
            time.sleep(args.delay)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"items": list(pending_by_identity.values())},
                              ensure_ascii=False, indent=2) + "\\n",
                   encoding="utf-8")
    print(f"Finished: {fetched} pages; {len(pending_by_identity)} not-yet-cataloged movies")


if __name__ == "__main__":
    main()
