#!/usr/bin/env python3
"""Desktop LK21 listing scanner using a real headed Chromium browser (Playwright).

This is independent from the Film Streaming app. It does not use requests or
attempt to bypass access checks; if LK21 displays a verification/access page,
the scan stops and leaves the catalog unchanged.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlunparse

from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

DEFAULT_START = "https://tv12.lk21official.cc/latest"
YEAR_RE = re.compile(r"-(19\d{2}|20\d{2})/?$")
BLOCKED_TERMS = (
    "access denied", "verify you are human", "checking your browser",
    "captcha", "temporarily blocked", "security check",
)


def normalized_title(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def canonical_url(value: str) -> str:
    parsed = urlparse(value)
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), "", "", ""))


def extract_page(page, base_url: str) -> list[dict]:
    return page.evaluate(
        """(baseUrl) => {
          const yearPattern = /-(19\\d{2}|20\\d{2})\\/?$/;
          const seen = new Set();
          const output = [];
          for (const link of document.querySelectorAll('a[href]')) {
            let u;
            try { u = new URL(link.getAttribute('href'), location.href); } catch (_) { continue; }
            if (u.protocol !== 'https:' || u.host !== location.host || u.search || u.hash) continue;
            const path = u.pathname.replace(/\\/$/, '');
            const yearMatch = path.match(yearPattern);
            if (!yearMatch || seen.has(path)) continue;
            let card = link.closest('article,li,.item,.poster,.movie,.film,[class*="item"],[class*="poster"],[class*="movie"]');
            if (!card) {
              let parent = link;
              for (let depth = 0; parent && depth < 5; depth++, parent = parent.parentElement) {
                const dated = [...parent.querySelectorAll('a[href]')].filter(a => {
                  try { const p = new URL(a.href, location.href).pathname; return yearPattern.test(p); } catch (_) { return false; }
                });
                const paths = new Set(dated.map(a => new URL(a.href, location.href).pathname.replace(/\\/$/, '')));
                if (paths.size === 1 && paths.has(path)) { card = parent; break; }
                if (paths.size > 1) break;
              }
            }
            if (!card) continue;
            const heading = card.querySelector('h1,h2,h3,h4,[class*="title"]');
            const img = card.querySelector('img');
            const title = (heading?.textContent || link.getAttribute('title') || img?.alt || link.textContent || '')
              .replace(/\\s+/g, ' ').trim();
            if (!title || title.length > 180) continue;
            let poster = '';
            const image = img?.getAttribute('data-src') || img?.getAttribute('data-original') ||
              img?.getAttribute('data-lazy-src') || img?.getAttribute('src') || '';
            try { const p = new URL(image, location.href); if (p.protocol === 'https:') poster = p.href; } catch (_) {}
            const ratingNodes = card.querySelectorAll('[class*="rating"],[class*="score"],[data-rating],[itemprop="ratingValue"]');
            let rating = null;
            for (const node of ratingNodes) {
              const raw = node.getAttribute('data-rating') || node.getAttribute('content') || node.textContent || '';
              const m = raw.trim().match(/^(?:[★☆⭐]\\s*)?(10(?:\\.0+)?|[0-9](?:\\.\\d{1,2})?)(?:\\s*\\/\\s*10)?$/);
              if (m) { const n = Number(m[1]); if (n > 0 && n <= 10) { rating = n; break; } }
            }
            const genres = [];
            const genreWords = new Set(['action','adventure','animation','biography','comedy','crime','documentary','drama','family','fantasy','history','horror','music','musical','mystery','romance','sci-fi','science fiction','sport','thriller','war','western']);
            for (const node of card.querySelectorAll('[class*="genre"],[class*="Genre"]')) {
              for (const a of node.querySelectorAll('a')) {
                const name = a.textContent.trim();
                if (genreWords.has(name.toLowerCase()) && !genres.includes(name)) genres.push(name);
              }
            }
            seen.add(path);
            output.push({title, year:Number(yearMatch[1]), url:u.origin + u.pathname,
              type:'movie', poster_url:poster, rating, genres});
          }
          return output;
        }""",
        base_url,
    )


def page_is_blocked(page) -> bool:
    text = (page.locator("body").inner_text(timeout=5000) or "").lower()[:5000]
    return any(term in text for term in BLOCKED_TERMS)


def main() -> int:
    parser = argparse.ArgumentParser(description="Scan LK21 movie listings from your laptop with Chromium.")
    parser.add_argument("--start-url", default=DEFAULT_START, help="LK21 movie listing URL")
    parser.add_argument("--pages", type=int, default=5, help="number of listing pages to scan")
    parser.add_argument("--catalog", type=Path, help="optional catalog JSON to merge into (backup is created)")
    parser.add_argument("--output", type=Path, default=Path("lk21_new_movies.json"), help="JSON output for newly found movies")
    parser.add_argument("--headless", action="store_true", help="run Chromium without showing its window")
    args = parser.parse_args()
    if args.pages < 1 or args.pages > 500:
        parser.error("--pages must be between 1 and 500")

    found: list[dict] = []
    visited: set[str] = set()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=args.headless)
        context = browser.new_context(locale="id-ID", viewport={"width": 1365, "height": 900})
        page = context.new_page()
        for number in range(1, args.pages + 1):
            if number == 1:
                url = args.start_url
            else:
                parsed = urlparse(args.start_url)
                base_path = parsed.path.rstrip("/")
                url = urlunparse((parsed.scheme, parsed.netloc, f"{base_path}/page/{number}", "", "", ""))
            print(f"[{number}/{args.pages}] Membuka {url}")
            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(1800)
            except PlaywrightTimeoutError:
                print("  Timeout saat membuka halaman; scan dihentikan.", file=sys.stderr)
                break
            if response and response.status >= 400:
                print(f"  HTTP {response.status}; scan dihentikan.", file=sys.stderr)
                break
            if page_is_blocked(page):
                print("  Halaman verifikasi/akses terbatas terdeteksi. Selesaikan di browser atau coba nanti; tidak ada data yang ditulis.")
                break
            rows = extract_page(page, url)
            if not rows:
                print("  Tidak menemukan kartu film pada halaman ini; scan dihentikan.")
                break
            for row in rows:
                key = canonical_url(row["url"])
                if key not in visited:
                    visited.add(key)
                    found.append(row)
            print(f"  {len(rows)} item ditemukan; total unik {len(found)}")
            time.sleep(0.8)
        context.close()
        browser.close()

    existing: list[dict] = []
    catalog_doc = None
    if args.catalog:
        if not args.catalog.exists():
            print(f"Katalog tidak ditemukan: {args.catalog}", file=sys.stderr)
            return 2
        catalog_doc = json.loads(args.catalog.read_text(encoding="utf-8"))
        existing = catalog_doc if isinstance(catalog_doc, list) else catalog_doc.get("items", [])
    known_urls = {canonical_url(str(row.get("url", ""))) for row in existing if row.get("url")}
    known_names = {
        (normalized_title(str(row.get("title", ""))), str(row.get("year", "")), str(row.get("type", "movie")))
        for row in existing
    }
    new_rows = []
    for row in found:
        name_key = (normalized_title(row["title"]), str(row["year"]), "movie")
        if canonical_url(row["url"]) in known_urls or name_key in known_names:
            continue
        new_rows.append(row)
        known_urls.add(canonical_url(row["url"]))
        known_names.add(name_key)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(new_rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Film baru: {len(new_rows)}. Hasil: {args.output.resolve()}")

    if args.catalog and catalog_doc is not None and new_rows:
        backup = args.catalog.with_suffix(args.catalog.suffix + ".bak")
        backup.write_bytes(args.catalog.read_bytes())
        if isinstance(catalog_doc, list):
            catalog_doc.extend(new_rows)
        else:
            catalog_doc.setdefault("items", []).extend(new_rows)
        args.catalog.write_text(json.dumps(catalog_doc, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        print(f"Katalog diperbarui; backup: {backup.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
