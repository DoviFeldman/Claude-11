"""Shared CSV storage for AllScienceExperiments.com.

data/videos.csv is the single "database" the website plugs into.
Every script reads and writes it through the helpers in this file, so the
column layout only lives in one place. To add a new column, add it to
COLUMNS below — old rows just get an empty value for it.
"""

import csv
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
CSV_PATH = os.path.join(DATA_DIR, "videos.csv")
TRANSCRIPT_DIR = os.path.join(DATA_DIR, "transcripts")

# The CSV columns, in order.
#   video_id           — YouTube video id. Full URL = https://www.youtube.com/watch?v=<id>
#                        Thumbnail  = https://i.ytimg.com/vi/<id>/hqdefault.jpg
#   ai_extra           — overflow column: anything the AI said that didn't fit the
#                        real columns lands here as JSON, so it can never corrupt
#                        the table.
#   tag_status         — pending | tagged | needs_review
#   transcript_status  — ok | missing | error | (empty = not fetched yet)
COLUMNS = [
    "video_id",
    "title",
    "channel",
    "duration_seconds",
    "subject",
    "subject_2",
    "age_ranges",
    "common_items",
    "uncommon_items",
    "uncommon_items_cost_usd",
    "setting",
    "ai_extra",
    "tag_status",
    "transcript_status",
]

# Multi-value cells (age_ranges, common_items, setting, ...) are joined with this.
LIST_SEPARATOR = "; "


def load_rows():
    """Read data/videos.csv into a list of dicts. Empty list if it doesn't exist."""
    if not os.path.exists(CSV_PATH):
        return []
    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save_rows(rows):
    """Write all rows back to data/videos.csv atomically (write temp file, then rename)."""
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp_path = CSV_PATH + ".tmp"
    with open(tmp_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in COLUMNS})
    os.replace(tmp_path, CSV_PATH)


def transcript_path(video_id):
    return os.path.join(TRANSCRIPT_DIR, video_id + ".txt")


def read_transcript(video_id):
    """Return the saved transcript text for a video, or '' if there isn't one."""
    path = transcript_path(video_id)
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8") as f:
        return f.read().strip()
