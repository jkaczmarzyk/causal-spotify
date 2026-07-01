#!/usr/bin/env python3
"""
Pull historical New Music Friday US track IDs from the spotify-playlist-archive.
Archive: https://github.com/mackorone/spotify-playlist-archive

Output: nmf_us_historical_tracks.csv
  - snapshot_date: the Friday the playlist was captured
  - track_id: Spotify track ID
  - track_name: track title
  - artist_name: primary artist

Requirements: pip install requests
Optional: set GITHUB_TOKEN to avoid the 60 req/hr unauthenticated rate limit.
"""

import requests
import json
import csv
import time
import base64
from datetime import datetime, timedelta, timezone

NMF_US_ID = "37i9dQZF1DX4JAvHpjipBk"
REPO = "mackorone/spotify-playlist-archive"
GITHUB_API = "https://api.github.com"

# Set to a personal access token to get 5000 req/hr instead of 60
# Generate one at https://github.com/settings/tokens (no scopes needed)
GITHUB_TOKEN = None


def headers():
    h = {"Accept": "application/vnd.github.v3+json"}
    if GITHUB_TOKEN:
        h["Authorization"] = f"token {GITHUB_TOKEN}"
    return h


def find_playlist_file():
    """Try known paths in the archive repo, fall back to code search."""
    candidates = [
        f"playlists/pretty/{NMF_US_ID}.json",
        f"playlists/{NMF_US_ID}.json",
        f"playlists/log/{NMF_US_ID}.json",
    ]
    for path in candidates:
        r = requests.get(f"{GITHUB_API}/repos/{REPO}/contents/{path}", headers=headers())
        if r.status_code == 200:
            print(f"Found playlist file at: {path}")
            return path

    # Fall back to GitHub code search
    r = requests.get(
        f"{GITHUB_API}/search/code",
        params={"q": f"{NMF_US_ID} repo:{REPO}", "per_page": 5},
        headers=headers(),
    )
    if r.status_code == 200:
        items = r.json().get("items", [])
        if items:
            path = items[0]["path"]
            print(f"Found via search: {path}")
            return path

    return None


def get_weekly_commits(file_path, since):
    """
    Fetch commit history for file_path since `since` date.
    Returns one commit SHA per ISO week (the earliest commit that week).
    """
    all_commits = []
    page = 1
    since_str = since.strftime("%Y-%m-%dT%H:%M:%SZ")

    while True:
        r = requests.get(
            f"{GITHUB_API}/repos/{REPO}/commits",
            params={"path": file_path, "since": since_str, "per_page": 100, "page": page},
            headers=headers(),
        )
        if r.status_code != 200:
            print(f"  Warning: commits endpoint returned {r.status_code}")
            break
        batch = r.json()
        if not batch:
            break
        all_commits.extend(batch)
        if len(batch) < 100:
            break
        page += 1
        time.sleep(0.3)

    # Keep one commit per ISO week
    weekly = {}
    for commit in all_commits:
        date_str = commit["commit"]["committer"]["date"]
        date = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        week = date.isocalendar()[:2]  # (year, week_number)
        if week not in weekly:
            weekly[week] = (date, commit["sha"])

    return sorted(weekly.values(), key=lambda x: x[0])


def fetch_file_at_sha(file_path, sha):
    """Return decoded file contents at a specific commit SHA."""
    r = requests.get(
        f"{GITHUB_API}/repos/{REPO}/contents/{file_path}",
        params={"ref": sha},
        headers=headers(),
    )
    if r.status_code != 200:
        return None
    raw = r.json().get("content", "")
    return base64.b64decode(raw).decode("utf-8")


def parse_tracks(content, snapshot_date):
    """
    Parse track rows from a playlist JSON snapshot.
    Handles both the Spotify API nested format and any flattened variants
    the archive might use.
    """
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return []

    # Navigate to the list of track items
    items = []
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        for key in ("tracks", "items", "songs"):
            candidate = data.get(key, None)
            if isinstance(candidate, list):
                items = candidate
                break
            elif isinstance(candidate, dict):
                items = candidate.get("items", [])
                if items:
                    break

    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        # Spotify API wraps the track under a "track" key
        track = item.get("track") or item
        if not track or not isinstance(track, dict):
            continue
        track_id = track.get("id", "").strip()
        if not track_id:
            continue
        artists = track.get("artists", [])
        rows.append({
            "snapshot_date": snapshot_date,
            "track_id": track_id,
            "track_name": track.get("name", ""),
            "artist_name": artists[0].get("name", "") if artists else "",
        })

    return rows


def main():
    two_years_ago = datetime.now(timezone.utc) - timedelta(days=730)

    print("Step 1: Locating NMF US file in the archive repo...")
    file_path = find_playlist_file()
    if not file_path:
        print("ERROR: Could not locate the playlist file. The archive structure may have changed.")
        print(f"Browse manually: https://github.com/{REPO}")
        return

    print(f"\nStep 2: Fetching commit history since {two_years_ago.date()}...")
    weekly_commits = get_weekly_commits(file_path, two_years_ago)
    print(f"Found {len(weekly_commits)} weekly snapshots to fetch.")

    if not GITHUB_TOKEN and len(weekly_commits) > 50:
        print(
            f"\nWarning: {len(weekly_commits)} API calls needed but you are unauthenticated "
            f"(60 req/hr limit). Set GITHUB_TOKEN at the top of this script to avoid hitting "
            f"the rate limit. Continuing anyway — the script will slow down if limited.\n"
        )

    print("\nStep 3: Downloading and parsing each snapshot...")
    all_rows = []
    for i, (date, sha) in enumerate(weekly_commits):
        label = date.date()
        print(f"  [{i + 1:3d}/{len(weekly_commits)}] {label}  sha={sha[:7]}", end="", flush=True)
        content = fetch_file_at_sha(file_path, sha)
        if content is None:
            print("  — skipped (fetch failed)")
            continue
        rows = parse_tracks(content, str(label))
        print(f"  — {len(rows)} tracks")
        all_rows.extend(rows)
        time.sleep(1.0)  # stay well under rate limits

    if not all_rows:
        print("\nNo tracks were parsed. The JSON structure may differ from expectations.")
        print("Tip: manually fetch one snapshot and inspect its structure:")
        if weekly_commits:
            _, sha = weekly_commits[0]
            print(f"  https://raw.githubusercontent.com/{REPO}/{sha}/{file_path}")
        return

    output = "nmf_us_historical_tracks.csv"
    with open(output, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f, fieldnames=["snapshot_date", "track_id", "track_name", "artist_name"]
        )
        writer.writeheader()
        writer.writerows(all_rows)

    unique = len({r["track_id"] for r in all_rows})
    print(f"\nDone. Wrote {len(all_rows)} rows ({unique} unique track IDs) to {output}")


if __name__ == "__main__":
    main()
