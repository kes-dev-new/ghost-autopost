#!/usr/bin/env python3
"""Post today's ghost-story Reel to Instagram Reels and YouTube Shorts.

Runs inside GitHub Actions (see .github/workflows/daily-post.yml).
Secrets come only from environment variables (GitHub Secrets):
  IG_ACCESS_TOKEN                      Instagram long-lived token (Instagram API with Instagram Login)
  YT_CLIENT_ID, YT_CLIENT_SECRET,
  YT_REFRESH_TOKEN                     Google OAuth client + refresh token (scope youtube.upload)
Settings (GitHub Variables or workflow env, optional):
  POST_TZ      time zone whose calendar date picks the entry (default America/New_York)
  IG_ENABLED   "true"/"false" (default true)
  YT_ENABLED   "true"/"false" (default false until the YouTube API audit is approved)
  YT_PRIVACY   public | unlisted | private (default public)
  VIDEO_BASE_URL  public address of the videos/ folder (default: this repo's GitHub Pages site)

Usage:
  python post.py                      # post the entry for today's date in POST_TZ
  python post.py --date 2026-12-09    # post a specific date's entry
  python post.py --dry-run            # check everything, post nothing
  python post.py refresh-ig-token     # print a refreshed IG token to the file given by --out
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent
SCHEDULE = ROOT / "schedule.json"
POSTED_DIR = ROOT / "posted"
IG_VER = os.environ.get("IG_API_VERSION", "v24.0")
IG_API = f"https://graph.instagram.com/{IG_VER}"
TIMEOUT = 60


def flag(name, default):
    v = os.environ.get(name, "").strip().lower()
    return default if v == "" else v in ("1", "true", "yes", "on")


def need(name):
    v = os.environ.get(name, "").strip()
    if not v:
        raise SystemExit(f"Missing secret {name}. Add it in GitHub: Settings > Secrets and variables > Actions.")
    return v


def die_http(what, r):
    # Never print request URLs or headers: they can contain tokens.
    try:
        body = r.json()
    except ValueError:
        body = r.text[:500]
    raise RuntimeError(f"{what} failed (HTTP {r.status_code}): {body}")


# ---------------------------------------------------------------- Instagram

def ig_user_id(token):
    r = requests.get(f"{IG_API}/me", params={"fields": "user_id,username", "access_token": token}, timeout=TIMEOUT)
    if not r.ok:
        die_http("Instagram /me", r)
    j = r.json()
    print(f"  Instagram account: @{j.get('username')}")
    return j.get("user_id") or j["id"]


def video_url(entry):
    base = os.environ.get("VIDEO_BASE_URL", "").strip().rstrip("/")
    if not base:
        repo = os.environ.get("GITHUB_REPOSITORY", "")
        if "/" not in repo:
            raise SystemExit("Set VIDEO_BASE_URL (GitHub Pages address of the videos folder).")
        owner, name = repo.split("/", 1)
        base = f"https://{owner.lower()}.github.io/{name}/videos"
    return f"{base}/{entry['file']}"


def check_public(url):
    r = requests.head(url, allow_redirects=True, timeout=TIMEOUT)
    if r.status_code != 200:
        raise RuntimeError(f"Video is not public yet at {url} (HTTP {r.status_code}). "
                           "Is GitHub Pages turned on and has it finished deploying?")
    print(f"  public video OK: {url} ({r.headers.get('Content-Type')})")


def post_instagram(entry, video, dry):
    token = need("IG_ACCESS_TOKEN")
    uid = ig_user_id(token)
    caption = entry["caption"] + "\n\n" + entry["hashtags"]
    url = video_url(entry)
    check_public(url)
    if dry:
        print(f"  [dry-run] would publish {entry['file']} as a Reel")
        return "dry-run"
    # 1. create a Reels container; Instagram downloads the video from the public URL
    r = requests.post(f"{IG_API}/{uid}/media", data={
        "media_type": "REELS", "video_url": url, "caption": caption,
        "share_to_feed": "true", "access_token": token}, timeout=TIMEOUT)
    if not r.ok:
        die_http("Instagram create container", r)
    cid = r.json()["id"]
    # 2. wait until Instagram has fetched and processed it
    for _ in range(60):
        time.sleep(10)
        r = requests.get(f"{IG_API}/{cid}", params={"fields": "status_code,status", "access_token": token}, timeout=TIMEOUT)
        if not r.ok:
            die_http("Instagram status check", r)
        st = r.json().get("status_code")
        print(f"  processing: {st}")
        if st == "FINISHED":
            break
        if st in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram could not process the video: {r.json().get('status')}")
    else:
        raise RuntimeError("Instagram processing took longer than 10 minutes")
    # 3. publish
    r = requests.post(f"{IG_API}/{uid}/media_publish", data={"creation_id": cid, "access_token": token}, timeout=TIMEOUT)
    if not r.ok:
        die_http("Instagram publish", r)
    mid = r.json()["id"]
    print(f"  published Reel id {mid}")
    return mid


def refresh_ig_token(out):
    token = need("IG_ACCESS_TOKEN")
    r = requests.get("https://graph.instagram.com/refresh_access_token",
                     params={"grant_type": "ig_refresh_token", "access_token": token}, timeout=TIMEOUT)
    if not r.ok:
        die_http("Instagram token refresh", r)
    j = r.json()
    Path(out).write_text(j["access_token"])
    days = int(j.get("expires_in", 0)) // 86400
    print(f"Token refreshed; valid for about {days} more days.")


# ---------------------------------------------------------------- YouTube

def yt_access_token():
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": need("YT_CLIENT_ID"), "client_secret": need("YT_CLIENT_SECRET"),
        "refresh_token": need("YT_REFRESH_TOKEN"), "grant_type": "refresh_token"}, timeout=TIMEOUT)
    if not r.ok:
        die_http("Google token refresh (if it says invalid_grant, make a new refresh token)", r)
    return r.json()["access_token"]


def post_youtube(entry, video, dry):
    access = yt_access_token()
    privacy = os.environ.get("YT_PRIVACY", "public").strip() or "public"
    tags = [t.lstrip("#") for t in entry["hashtags"].split()] + ["shorts"]
    meta = {
        "snippet": {
            "title": entry["yt_title"][:100],
            "description": entry["caption"] + "\n\n" + entry["hashtags"] + " #shorts",
            "tags": tags,
            "categoryId": "24",  # Entertainment
        },
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    if dry:
        print(f"  [dry-run] would upload {video.name} as '{meta['snippet']['title']}' ({privacy})")
        return "dry-run"
    size = video.stat().st_size
    r = requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos",
        params={"uploadType": "resumable", "part": "snippet,status"},
        headers={"Authorization": f"Bearer {access}", "Content-Type": "application/json; charset=UTF-8",
                 "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
        data=json.dumps(meta), timeout=TIMEOUT)
    if not r.ok:
        die_http("YouTube start upload", r)
    url = r.headers["Location"]
    with open(video, "rb") as f:
        r = requests.put(url, data=f, timeout=900, headers={
            "Authorization": f"Bearer {access}", "Content-Type": "video/mp4", "Content-Length": str(size)})
    if not r.ok:
        die_http("YouTube upload", r)
    vid = r.json()["id"]
    print(f"  uploaded Short https://youtube.com/shorts/{vid}")
    return vid


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="post", choices=["post", "refresh-ig-token"])
    ap.add_argument("--date", help="YYYY-MM-DD (default: today in POST_TZ)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", choices=["instagram", "youtube"])
    ap.add_argument("--out", default="new_token.txt")
    a = ap.parse_args()

    if a.cmd == "refresh-ig-token":
        refresh_ig_token(a.out)
        return 0

    tz = os.environ.get("POST_TZ", "America/New_York")
    day = a.date or dt.datetime.now(ZoneInfo(tz)).date().isoformat()
    entries = {e["date"]: e for e in json.loads(SCHEDULE.read_text(encoding="utf-8"))}
    entry = entries.get(day)
    if not entry:
        print(f"No entry in schedule.json for {day} ({tz}). Nothing to post.")
        return 0
    print(f"{day}: Day {entry['day']} - {entry['story']}")

    video = ROOT / "videos" / entry["file"]
    if not video.exists():
        print(f"ERROR: video file videos/{entry['file']} is not in the repo yet.")
        return 1

    log_path = POSTED_DIR / f"{day}.json"
    log = json.loads(log_path.read_text()) if log_path.exists() else {}
    platforms = []
    if flag("IG_ENABLED", True):
        platforms.append(("instagram", post_instagram))
    if flag("YT_ENABLED", False):
        platforms.append(("youtube", post_youtube))
    if a.only:
        platforms = [p for p in platforms if p[0] == a.only]

    failed = False
    for name, fn in platforms:
        if log.get(name):
            print(f"{name}: already posted ({log[name]}), skipping")
            continue
        print(f"{name}:")
        try:
            rid = fn(entry, video, a.dry_run)
            if not a.dry_run:
                log[name] = rid
                POSTED_DIR.mkdir(exist_ok=True)
                log_path.write_text(json.dumps(log, indent=2))
        except Exception as e:  # keep going so the other platform still posts
            failed = True
            print(f"  ERROR: {e}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
