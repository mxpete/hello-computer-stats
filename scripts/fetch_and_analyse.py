"""
fetch_and_analyse.py

Pulls every post from Hello Computer (pete.news) via the Ghost Content API,
computes per-issue and aggregate stats, and writes data/stats.json.

Requires:
    pip install requests beautifulsoup4 textstat

Environment variable required:
    GHOST_CONTENT_KEY   -- your Ghost Content API key (read-only)

Run locally with a small limit first to sanity check:
    GHOST_CONTENT_KEY=xxxx python scripts/fetch_and_analyse.py --limit 5

Then run the full thing:
    GHOST_CONTENT_KEY=xxxx python scripts/fetch_and_analyse.py
"""

import os
import sys
import json
import argparse
from datetime import datetime, timezone
from collections import Counter

import requests
from bs4 import BeautifulSoup
import textstat

GHOST_API_URL = "https://pete.news/ghost/api/content/posts/"
OUTPUT_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "stats.json")


def fetch_all_posts(api_key: str, page_limit: str = "all") -> list:
    """Fetch every post from the Ghost Content API, following pagination."""
    posts = []
    page = 1

    while True:
        params = {
            "key": api_key,
            "limit": 15 if page_limit == "all" else page_limit,
            "page": page,
            "include": "tags",
            "formats": "html,plaintext",
            "order": "published_at asc",
        }
        resp = requests.get(GHOST_API_URL, params=params, timeout=30)
        resp.raise_for_status()
        data = resp.json()

        batch = data.get("posts", [])
        posts.extend(batch)

        meta = data.get("meta", {}).get("pagination", {})
        next_page = meta.get("next")

        if not next_page or page_limit != "all":
            break
        page = next_page

    return posts


def is_hello_computer(post: dict) -> bool:
    """Filter out sister newsletters (Stargazer, Wave) sharing the same Ghost instance."""
    url = post.get("url") or ""
    if "/hellocomputer/" in url:
        return True
    tag_names = [t["name"] for t in (post.get("tags") or [])]
    return "HelloComputer" in tag_names


def analyse_post(post: dict) -> dict:
    """Compute per-post stats from a single Ghost post object."""
    html = post.get("html") or ""
    plaintext = post.get("plaintext") or BeautifulSoup(html, "html.parser").get_text(" ")
    soup = BeautifulSoup(html, "html.parser")

    words = plaintext.split()
    word_count = len(words)

    # Ghost gives reading_time in some API versions; fall back to a ~200wpm estimate
    reading_time = post.get("reading_time") or max(1, round(word_count / 200))

    links = soup.find_all("a")
    images = soup.find_all("img")

    flesch = None
    if word_count > 30:
        try:
            flesch = round(textstat.flesch_reading_ease(plaintext), 1)
        except Exception as e:
            print(f"  (readability calc failed for '{post.get('title')}': {e})")

    # Skip Ghost's internal/organisational tags (start with '#') -- keep real content tags only
    tags = [
        t["name"] for t in (post.get("tags") or [])
        if not t["name"].startswith("#")
    ]

    return {
        "id": post.get("id"),
        "title": post.get("title"),
        "slug": post.get("slug"),
        "url": post.get("url"),
        "published_at": post.get("published_at"),
        "word_count": word_count,
        "reading_time_minutes": reading_time,
        "tags": tags,
        "link_count": len(links),
        "image_count": len(images),
        "flesch_reading_ease": flesch,
    }


def compute_aggregates(issues: list) -> dict:
    """Roll individual issue stats up into archive-wide numbers."""
    if not issues:
        return {}

    word_counts = [i["word_count"] for i in issues]
    dates = sorted(
        datetime.fromisoformat(i["published_at"].replace("Z", "+00:00"))
        for i in issues if i.get("published_at")
    )

    # gaps between consecutive issues, in days
    gaps = [
        (dates[i + 1] - dates[i]).days
        for i in range(len(dates) - 1)
    ]

    tag_counter = Counter(tag for i in issues for tag in i["tags"])

    return {
        "total_issues": len(issues),
        "date_range": {
            "first": dates[0].isoformat() if dates else None,
            "last": dates[-1].isoformat() if dates else None,
        },
        "word_count": {
            "min": min(word_counts),
            "max": max(word_counts),
            "avg": round(sum(word_counts) / len(word_counts)),
            "total": sum(word_counts),
        },
        "avg_reading_time_minutes": round(
            sum(i["reading_time_minutes"] for i in issues) / len(issues), 1
        ),
        "publishing_gaps_days": {
            "avg": round(sum(gaps) / len(gaps), 1) if gaps else None,
            "max": max(gaps) if gaps else None,
            "longest_gap_ended": (
                dates[gaps.index(max(gaps)) + 1].isoformat() if gaps else None
            ),
        },
        "top_tags": tag_counter.most_common(10),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", default="all", help="Ghost API page limit, or a number for testing")
    args = parser.parse_args()

    api_key = os.environ.get("GHOST_CONTENT_KEY")
    if not api_key:
        sys.exit("Error: set the GHOST_CONTENT_KEY environment variable first.")

    print(f"Fetching posts from {GHOST_API_URL} (limit={args.limit})...")
    raw_posts = fetch_all_posts(api_key, page_limit=args.limit)
    print(f"Fetched {len(raw_posts)} posts.")

    hc_posts = [p for p in raw_posts if is_hello_computer(p)]
    excluded = len(raw_posts) - len(hc_posts)
    if excluded:
        print(f"Excluding {excluded} posts from sister newsletters (Stargazer, Wave, etc).")

    issues = [analyse_post(p) for p in hc_posts]
    aggregates = compute_aggregates(issues)

    output = {
        "aggregates": aggregates,
        "issues": issues,
    }

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print(f"Wrote {OUTPUT_PATH}")


if __name__ == "__main__":
    main()