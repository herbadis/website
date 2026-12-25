#!/usr/bin/env python3
"""Generate a record list HTML page from a Discogs collection."""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
import html
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict

API_BASE = "https://api.discogs.com"
DEFAULT_USER_AGENT = "herbadis-website-discogs-sync/1.0"
BUCKET_ORDER = ['5"', '7"', '8"', '9"', '10"', '11"', '12"', "CD", "Cassette", "Other"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync Discogs collection data into a static HTML record list."
    )
    parser.add_argument("--username", help="Discogs username")
    parser.add_argument(
        "--folder-id",
        type=int,
        default=0,
        help="Discogs collection folder id (0 is the All folder)",
    )
    parser.add_argument("--token", nargs="?", const="", help="Prompt for a Discogs token or use the supplied value")
    parser.add_argument(
        "--user-agent",
        default=DEFAULT_USER_AGENT,
        help="User-Agent header for Discogs API requests",
    )
    parser.add_argument(
        "--per-page",
        type=int,
        default=100,
        help="Items to fetch per page from Discogs API",
    )
    parser.add_argument(
        "--sleep-seconds",
        type=float,
        default=1.1,
        help="Delay between paginated API calls",
    )
    parser.add_argument(
        "--input-json",
        help=(
            "Use local JSON instead of API. Accepts either a full Discogs page payload "
            "with 'releases' or a raw release list."
        ),
    )
    parser.add_argument(
        "--output",
        default="recordList.html",
        help="Output HTML path",
    )
    return parser.parse_args()


def discogs_ssl_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    # Some Homebrew installs have an empty trust store even when macOS has a CA bundle.
    if (
        sys.platform == "darwin"
        and not context.cert_store_stats()["x509_ca"]
        and "SSL_CERT_FILE" not in os.environ
        and "SSL_CERT_DIR" not in os.environ
        and os.path.isfile("/etc/ssl/cert.pem")
    ):
        context.load_verify_locations(cafile="/etc/ssl/cert.pem")
    return context


def request_json(url: str, user_agent: str, token: str | None, context: ssl.SSLContext) -> dict:
    headers = {"User-Agent": user_agent}
    if token:
        headers["Authorization"] = f"Discogs token={token}"

    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30, context=context) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        if exc.code == 404 and "User does not exist" in body:
            raise RuntimeError(
                "Discogs user was not found. Pass the exact Discogs username."
            ) from exc
        raise RuntimeError(f"Discogs API error {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, ssl.SSLCertVerificationError):
            raise RuntimeError(
                "Could not verify the Discogs TLS certificate. Check your Python CA "
                "bundle or set SSL_CERT_FILE to a trusted CA bundle."
            ) from exc
        raise RuntimeError(f"Network error: {exc}") from exc


def fetch_collection_releases(
    username: str,
    folder_id: int,
    token: str | None,
    user_agent: str,
    per_page: int,
    sleep_seconds: float,
) -> list[dict]:
    releases: list[dict] = []
    page = 1
    total_pages = 1
    context = discogs_ssl_context()

    while page <= total_pages:
        query = urllib.parse.urlencode({"per_page": per_page, "page": page})
        path = (
            f"/users/{urllib.parse.quote(username)}/collection/folders/"
            f"{folder_id}/releases?{query}"
        )
        payload = request_json(f"{API_BASE}{path}", user_agent=user_agent, token=token, context=context)
        releases.extend(payload.get("releases", []))
        pagination = payload.get("pagination", {})
        total_pages = int(pagination.get("pages", 1))
        page += 1
        if page <= total_pages:
            time.sleep(sleep_seconds)

    return releases


def load_releases_from_json(path: str) -> list[dict]:
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)

    if isinstance(data, dict) and "releases" in data and isinstance(data["releases"], list):
        return data["releases"]
    if isinstance(data, list):
        return data
    raise RuntimeError("Unsupported JSON structure. Expected releases list or payload with releases.")


def normalize_artist_name(name: str) -> str:
    # Discogs often appends disambiguation like "Artist (3)".
    return re.sub(r"\s+\(\d+\)$", "", name).strip()


def build_artist_string(artists: list[dict]) -> str:
    if not artists:
        return "Unknown Artist"
    names = [normalize_artist_name(a.get("name", "")) for a in artists]
    names = [n for n in names if n]
    return ", ".join(names) if names else "Unknown Artist"


def format_details(format_rows: list[dict]) -> tuple[list[str], list[str]]:
    tokens: list[str] = []
    formatted: list[str] = []

    for entry in format_rows:
        name = (entry.get("name") or "").strip()
        qty = (entry.get("qty") or "").strip()
        descriptions = [d.strip() for d in (entry.get("descriptions") or []) if d]

        if name:
            tokens.append(name.lower())
        tokens.extend(d.lower() for d in descriptions)

        parts: list[str] = []
        if qty and qty != "1":
            parts.append(f"{qty}x")
        if name:
            parts.append(name)
        if descriptions:
            parts.append(", ".join(descriptions))
        if parts:
            formatted.append(" ".join(parts))

    return tokens, formatted


def detect_bucket(tokens: list[str]) -> str:
    joined = " ".join(tokens)

    for inch in ['5"', '7"', '8"', '9"', '10"', '11"', '12"']:
        if inch.lower() in joined:
            return inch

    inch_match = re.search(r"(\d{1,2})\s*(?:\"|in)", joined)
    if inch_match:
        inferred = f'{inch_match.group(1)}"'
        if inferred in BUCKET_ORDER:
            return inferred

    if "lp" in joined:
        return '12"'
    if "cd" in joined:
        return "CD"
    if "cassette" in joined or "tape" in joined:
        return "Cassette"
    return "Other"


def build_discogs_url(release: dict, basic: dict) -> str | None:
    uri = basic.get("uri") or release.get("uri")
    if isinstance(uri, str) and uri.strip():
        clean_uri = uri.strip()
        if clean_uri.startswith("http://") or clean_uri.startswith("https://"):
            return clean_uri
        if clean_uri.startswith("/"):
            return f"https://www.discogs.com{clean_uri}"
        return f"https://www.discogs.com/{clean_uri}"

    resource_url = basic.get("resource_url") or release.get("resource_url")
    if isinstance(resource_url, str):
        match = re.search(r"/(releases|masters)/(\d+)", resource_url)
        if match:
            singular = "release" if match.group(1) == "releases" else "master"
            return f"https://www.discogs.com/{singular}/{match.group(2)}"

    basic_id = basic.get("id") or release.get("id")
    if isinstance(basic_id, int):
        return f"https://www.discogs.com/release/{basic_id}"
    if isinstance(basic_id, str) and basic_id.isdigit():
        return f"https://www.discogs.com/release/{basic_id}"
    return None


def normalize_release(release: dict) -> dict:
    basic = release.get("basic_information", {})
    artist = build_artist_string(basic.get("artists") or [])
    title = (basic.get("title") or "Untitled").strip()
    year = basic.get("year")
    labels = [x.get("name", "").strip() for x in (basic.get("labels") or []) if x.get("name")]
    tokens, formatted_formats = format_details(basic.get("formats") or [])
    bucket = detect_bucket(tokens)
    discogs_url = build_discogs_url(release, basic)

    return {
        "artist": artist,
        "title": title,
        "year": int(year) if isinstance(year, int) and year > 0 else None,
        "labels": labels,
        "formats": formatted_formats,
        "bucket": bucket,
        "discogs_url": discogs_url,
    }


def list_line(item: dict) -> str:
    parts = [item["artist"], item["title"]]
    if item["labels"]:
        parts.append(", ".join(item["labels"]))
    if item["formats"]:
        parts.append("; ".join(item["formats"]))
    if item["year"]:
        parts.append(str(item["year"]))
    return " / ".join(parts)


def render_html(synced: str, groups: dict[str, list[tuple[str, str | None]]]) -> str:
    links = []
    sections = []
    total = sum(len(rows) for rows in groups.values())

    for bucket in BUCKET_ORDER:
        rows = groups.get(bucket)
        if not rows:
            continue
        anchor = bucket.lower().replace('"', '-inch')
        label = html.escape(bucket)
        links.append(f'<a href="#{anchor}">{label}</a>')
        count = f"{len(rows)} {'release' if len(rows) == 1 else 'releases'}"
        sections.extend([
            f'<section id="{anchor}" tabindex="-1">',
            f'  <h2>{label} <small>{count}</small> <a href="#formats">Formats</a> '
            '<a href="#top" aria-label="Return to top">&uarr; Top</a></h2>',
            '  <ul>',
        ])
        for text, url in rows:
            line = html.escape(text)
            if url:
                line = f'<a href="{html.escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">{line}</a>'
            else:
                line = f'<span>{line}</span>'
            sections.append(f'    <li>{line}</li>')
        sections.extend(['  </ul>', '</section>'])

    content = "\n".join(sections)
    return f"""<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Record List | Herb Adis</title>
    <link rel="icon" href="assets/images/icons/recordList64.png">
    <link rel="stylesheet" href="css/records.css">
</head>
<body id="top" tabindex="-1">
<main>
    <header>
        <a href="index.html">Herb Adis</a>
        <h1>Record List</h1>
        <p>Synced: {html.escape(synced)} &middot; {total} records</p>
        <nav id="formats" aria-label="Jump to format" tabindex="-1">{' '.join(links)}</nav>
    </header>
{content}
</main>
</body>
</html>
"""


def render_collection(releases: list[dict]) -> str:
    groups = defaultdict(list)
    items = [normalize_release(release) for release in releases]
    items.sort(key=lambda item: (item["artist"].casefold(), item["title"].casefold()))
    for item in items:
        groups[item["bucket"]].append((list_line(item), item["discogs_url"]))
    synced = dt.date.today().strftime("%B %d, %Y")
    return render_html(synced, groups)


def main() -> int:
    args = parse_args()
    try:
        if args.input_json:
            releases = load_releases_from_json(args.input_json)
        else:
            if not args.username:
                print("error: --username is required unless --input-json is used", file=sys.stderr)
                return 2
            releases = fetch_collection_releases(
                username=args.username,
                folder_id=args.folder_id,
                token=getpass.getpass("Discogs token: ") if args.token == "" else args.token,
                user_agent=args.user_agent,
                per_page=args.per_page,
                sleep_seconds=args.sleep_seconds,
            )

        html_output = render_collection(releases)
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(html_output)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"error: could not write output file '{args.output}': {exc}", file=sys.stderr)
        return 1

    print(f"Wrote {args.output} with {len(releases)} release(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
