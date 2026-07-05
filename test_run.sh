#!/usr/bin/env bash
# Small end-to-end test: scrape the 3 newest videos from each channel in
# channels.txt, then have the AI tag 3 videos. Check data/videos.csv after.
set -e
cd "$(dirname "$0")"

venv/bin/python scrape.py --limit 3
venv/bin/python tag_videos.py --test 3

echo
echo "Test finished. Open data/videos.csv and check whether the AI followed the rules."
echo "If it looks good, run the full pipeline:"
echo "    venv/bin/python scrape.py"
echo "    venv/bin/python tag_videos.py"
