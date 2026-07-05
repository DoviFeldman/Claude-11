#!/usr/bin/env python3
"""Scrape YouTube channels into data/videos.csv and download transcripts.

Usage:
    python scrape.py                  # scrape every channel listed in channels.txt
    python scrape.py --limit 3        # only the 3 newest videos per channel (testing)
    python scrape.py --channel URL    # scrape one channel instead of channels.txt
    python scrape.py --skip-transcripts

New videos are appended to data/videos.csv with tag_status=pending.
Videos already in the CSV are skipped, so re-running only picks up new uploads.
Transcripts are saved as plain text in data/transcripts/<video_id>.txt.
"""

import argparse
import json
import os
import sys
import time

import yt_dlp

from store import (
    BASE_DIR,
    TRANSCRIPT_DIR,
    load_rows,
    save_rows,
    transcript_path,
)

CHANNELS_FILE = os.path.join(BASE_DIR, "channels.txt")

# YouTube blocks most VPS/datacenter IPs ("Sign in to confirm you're not a bot").
# Fix: export cookies from a browser that's logged in to YouTube and save them
# as cookies.txt in this folder — see README. If the file exists, we use it.
COOKIES_FILE = os.path.join(BASE_DIR, "cookies.txt")


def base_ydl_opts():
    opts = {"quiet": True, "no_warnings": True, "skip_download": True}
    if os.path.exists(COOKIES_FILE):
        opts["cookiefile"] = COOKIES_FILE
    return opts


def normalize_channel_url(raw):
    """Accept '@handle', 'youtube.com/@handle', full URLs, etc. → the /videos tab."""
    url = raw.strip()
    if url.startswith("@"):
        url = "https://www.youtube.com/" + url
    if "youtube.com" in url and not url.rstrip("/").endswith("/videos"):
        url = url.rstrip("/") + "/videos"
    return url


def list_channel_videos(channel_url, limit=None):
    """Return (channel_name, [{video_id, title, duration_seconds}, ...])."""
    opts = base_ydl_opts()
    opts["extract_flat"] = "in_playlist"
    if limit:
        opts["playlist_items"] = f"1:{limit}"
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(channel_url, download=False)

    channel_name = info.get("channel") or info.get("uploader") or info.get("title") or ""
    channel_name = channel_name.removesuffix(" - Videos")

    videos = []
    for entry in info.get("entries") or []:
        if not entry or not entry.get("id"):
            continue
        videos.append({
            "video_id": entry["id"],
            "title": entry.get("title") or "",
            "duration_seconds": int(entry["duration"]) if entry.get("duration") else "",
        })
    return channel_name, videos


def pick_caption_track(info):
    """Prefer real (uploader-made) subtitles, fall back to YouTube auto-captions."""
    for source in ("subtitles", "automatic_captions"):
        tracks = info.get(source) or {}
        for lang in ("en", "en-US", "en-GB", "en-orig"):
            if lang in tracks:
                return tracks[lang]
        for lang in tracks:
            if lang.startswith("en"):
                return tracks[lang]
    return None


def json3_to_text(payload):
    """Turn YouTube's json3 caption format into one block of plain text."""
    data = json.loads(payload)
    parts = []
    for event in data.get("events") or []:
        for seg in event.get("segs") or []:
            parts.append(seg.get("utf8", ""))
    return " ".join("".join(parts).split())


def fetch_transcript(video_id):
    """Return transcript text for one video, or None if it has no captions."""
    with yt_dlp.YoutubeDL(base_ydl_opts()) as ydl:
        info = ydl.extract_info(
            f"https://www.youtube.com/watch?v={video_id}", download=False
        )
        track = pick_caption_track(info)
        if not track:
            return None
        fmt = next((f for f in track if f.get("ext") == "json3" and f.get("url")), None)
        if fmt is None:
            return None
        # Download the caption file through yt-dlp so cookies/headers carry over.
        payload = ydl.urlopen(fmt["url"]).read().decode("utf-8", errors="replace")
    return json3_to_text(payload) or None


def read_channels_file():
    if not os.path.exists(CHANNELS_FILE):
        sys.exit(f"No {CHANNELS_FILE} found. Add one channel URL per line.")
    with open(CHANNELS_FILE, encoding="utf-8") as f:
        lines = [line.strip() for line in f]
    return [line for line in lines if line and not line.startswith("#")]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, help="max videos per channel (newest first)")
    parser.add_argument("--channel", help="scrape this one channel instead of channels.txt")
    parser.add_argument("--skip-transcripts", action="store_true")
    parser.add_argument("--delay", type=float, default=2.0,
                        help="seconds to wait between transcript downloads (default 2)")
    args = parser.parse_args()

    channel_urls = [args.channel] if args.channel else read_channels_file()

    if not os.path.exists(COOKIES_FILE):
        print("NOTE: no cookies.txt found. YouTube blocks most VPS addresses, so")
        print("      transcript downloads will probably fail until you add one — see README.\n")

    rows = load_rows()
    known_ids = {row["video_id"] for row in rows}
    added = 0

    for raw_url in channel_urls:
        url = normalize_channel_url(raw_url)
        print(f"Listing videos from {url}")
        try:
            channel_name, videos = list_channel_videos(url, args.limit)
        except Exception as exc:
            print(f"  ERROR listing channel: {exc}")
            continue
        new = 0
        for video in videos:
            if video["video_id"] in known_ids:
                continue
            rows.append({
                **video,
                "channel": channel_name,
                "tag_status": "pending",
            })
            known_ids.add(video["video_id"])
            new += 1
        added += new
        print(f"  {channel_name}: {len(videos)} videos listed, {new} new")
        save_rows(rows)

    if not args.skip_transcripts:
        os.makedirs(TRANSCRIPT_DIR, exist_ok=True)
        todo = [r for r in rows if r.get("transcript_status", "") not in ("ok", "missing")]
        print(f"\nFetching transcripts for {len(todo)} videos...")
        for i, row in enumerate(todo, 1):
            vid = row["video_id"]
            path = transcript_path(vid)
            if os.path.exists(path) and os.path.getsize(path) > 0:
                row["transcript_status"] = "ok"
                save_rows(rows)
                continue
            try:
                text = fetch_transcript(vid)
            except Exception as exc:
                print(f"  [{i}/{len(todo)}] ERROR {vid}: {exc}")
                row["transcript_status"] = "error"
                save_rows(rows)
                time.sleep(args.delay)
                continue
            if text:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                row["transcript_status"] = "ok"
            else:
                row["transcript_status"] = "missing"
            print(f"  [{i}/{len(todo)}] {row['transcript_status']:>7}  {row['title'][:60]}")
            save_rows(rows)
            time.sleep(args.delay)

    save_rows(rows)
    total = len(rows)
    pending = sum(1 for r in rows if r.get("tag_status") == "pending")
    print(f"\nDone. {added} new videos added. CSV now has {total} videos ({pending} waiting to be tagged).")
    print("Next step: python tag_videos.py --test 3")


if __name__ == "__main__":
    main()
