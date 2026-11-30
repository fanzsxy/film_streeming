"""Import a user-reviewed FilmStream Android export into the main catalog."""
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from unify_crawler_catalog import CATALOG, canonical, norm_title

# Only a reviewed source-metadata list of known genre labels is imported.
# The scanner's older records may not contain genres; they remain valid.
GENRE_LABELS = frozenset({
    "Action", "Adventure", "Animation", "Biography", "Comedy", "Crime",
    "Documentary", "Drama", "Family", "Fantasy", "History", "Horror",
    "Musical", "Music", "Mystery", "Romance", "Sci-Fi", "Science Fiction",
    "Sport", "Short", "Thriller", "War", "Western", "Reality", "Soap", "Kids",
    "TV Movie", "War & Politics", "Action & Adventure", "Sci-Fi & Fantasy",
})
_GENRE_BY_LOWER = {genre.casefold(): genre for genre in GENRE_LABELS}


def reviewed_genres(row):
    raw = row.get("genres")
    if not isinstance(raw, list) or len(raw) > 20:
        return []
    result = []
    for name in raw:
        if isinstance(name, str):
            label = _GENRE_BY_LOWER.get(name.strip().casefold())
            if label and label not in result:
                result.append(label)
        if len(result) >= 10:
            break
    return result


INPUT = Path("crawler/imports/phone_catalog.json")

def main():
    sources = sorted(INPUT.parent.glob("phone_*.json")) + ([INPUT] if INPUT.exists() else [])
    if not sources:
        print("No phone imports present.")
        return
    rows = []
    for source in sources:
        incoming = json.loads(source.read_text(encoding="utf-8-sig"))
        if not isinstance(incoming, dict) or not isinstance(incoming.get("items"), list):
            raise ValueError(f"Invalid phone import: {source}")
        if len(incoming["items"]) > 5000:
            raise ValueError(f"Phone export too large: {source}")
        rows.extend(incoming["items"])
    doc = json.loads(CATALOG.read_text(encoding="utf-8-sig"))
    original = doc["items"]
    urls = {(r.get("type"), str(r.get("url","")).rstrip("/")) for r in original}
    identities = {(r.get("type"), str(r.get("year")), norm_title(str(r.get("title","")))) for r in original}
    added = 0
    skipped = 0
    for row in rows:
        if not isinstance(row, dict):
            skipped += 1
            continue
        kind = row.get("type")
        if kind == "tv":
            kind = "series"
        if kind not in ("movie", "series"):
            skipped += 1
            continue
        item = canonical(row, kind)
        if item is None or urlsplit(item["url"]).hostname not in ("tv12.lk21official.cc", "tv.lk21online.de"):
            skipped += 1
            continue
        urlkey = (kind, item["url"].rstrip("/"))
        identity = (kind, str(item["year"]), norm_title(item["title"]))
        if urlkey in urls or identity in identities:
            skipped += 1
            continue
        poster = str(row.get("poster_url") or "")
        if urlsplit(poster).scheme == "https":
            item["poster_url"] = poster
        rating = row.get("rating")
        if isinstance(rating, (float, int)) and not isinstance(rating, bool) and 0 < rating <= 10:
            item["rating"] = rating
        genres = reviewed_genres(row)
        if genres:
            item["genres"] = genres
            item["genre_data_source"] = "lk21_source"
        # Only carry server-verified TMDB metadata from the reviewed import.
        tmdb_id = row.get("tmdb_id")
        expected_tmdb_type = "movie" if kind == "movie" else "tv"
        if (isinstance(tmdb_id, int) and not isinstance(tmdb_id, bool)
                and tmdb_id > 0
                and row.get("tmdb_type") == expected_tmdb_type
                and row.get("tmdb_match_status") == "matched"):
            item["tmdb_id"] = tmdb_id
            item["tmdb_type"] = expected_tmdb_type
            poster_path = row.get("tmdb_poster_path")
            if isinstance(poster_path, str) and re.fullmatch(
                    r"/[A-Za-z0-9._/-]+", poster_path):
                item["tmdb_poster_path"] = poster_path
        urls.add(urlkey)
        identities.add(identity)
        original.append(item)
        added += 1
    if added:
        CATALOG.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(json.dumps({"phone_added": added, "phone_skipped": skipped, "catalog_total": len(original)}))

if __name__ == "__main__":
    main()
