#!/usr/bin/env python3
"""Tag scraped videos with a cheap OpenAI model, one video at a time.

Usage:
    python tag_videos.py --test 3      # tag just 3 videos, then stop and check the CSV
    python tag_videos.py               # tag every pending video
    python tag_videos.py --redo-review # also retry rows marked needs_review
    python tag_videos.py --redo-all    # re-tag everything from scratch

Each video is sent in its own tiny API call (title + transcript) so the model
never gets confused between videos. The model must answer with a small JSON
object; every value is checked against tags.json. Anything the model says
that is invalid or extra goes into the ai_extra overflow column instead of
breaking the real columns. Rows the model messed up get tag_status=needs_review.
"""

import argparse
import json
import os
import re
import sys
import time

from dotenv import load_dotenv
from openai import OpenAI

from store import (
    BASE_DIR,
    LIST_SEPARATOR,
    load_rows,
    read_transcript,
    save_rows,
)


def load_json(name):
    with open(os.path.join(BASE_DIR, name), encoding="utf-8") as f:
        return json.load(f)


def build_prompt(template, tags, title, transcript):
    # .replace instead of .format because the template contains JSON braces.
    return (
        template
        .replace("{SUBJECTS}", ", ".join(tags["subjects"]))
        .replace("{AGE_RANGES}", ", ".join(tags["age_ranges"]))
        .replace("{COMMON_ITEMS}", ", ".join(tags["common_items"]))
        .replace("{SETTINGS}", ", ".join(tags["setting_tags"]))
        .replace("{TITLE}", title)
        .replace("{TRANSCRIPT}", transcript)
    )


def call_model(client, model, prompt):
    kwargs = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
    }
    try:
        resp = client.chat.completions.create(
            response_format={"type": "json_object"}, **kwargs
        )
    except Exception as exc:
        # Some models reject response_format — retry without it, we parse anyway.
        if "response_format" not in str(exc):
            raise
        resp = client.chat.completions.create(**kwargs)
    return resp.choices[0].message.content or ""


def extract_json(text):
    """Parse the model's reply into a dict, tolerating stray text around the JSON."""
    try:
        result = json.loads(text)
        return result if isinstance(result, dict) else None
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            result = json.loads(match.group(0))
            return result if isinstance(result, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def as_list(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in re.split(r"[;,]", value) if part.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value)]


def norm(value):
    return str(value).strip().lower()


def validate(result, tags):
    """Split the model's answer into (clean column values, overflow dict, needs_review).

    Only exact allowed values reach the real columns. Everything invalid or
    unexpected is kept in the overflow dict so nothing is silently lost.
    """
    extra = {}
    needs_review = False
    clean = {
        "subject": "",
        "subject_2": "",
        "age_ranges": "",
        "common_items": "",
        "uncommon_items": "",
        "uncommon_items_cost_usd": "",
        "setting": "",
    }

    subjects = {norm(s): s for s in tags["subjects"]}

    value = norm(result.pop("subject", ""))
    if value in subjects:
        clean["subject"] = subjects[value]
    else:
        needs_review = True
        if value:
            extra["invalid_subject"] = value

    value = norm(result.pop("subject_2", ""))
    if value in subjects and subjects[value] != clean["subject"]:
        clean["subject_2"] = subjects[value]
    elif value not in ("", "none", "n/a", "null"):
        extra["invalid_subject_2"] = value

    allowed_ages = set(tags["age_ranges"])
    good, bad = [], []
    for age in as_list(result.pop("age_ranges", [])):
        (good if age in allowed_ages else bad).append(age)
    clean["age_ranges"] = LIST_SEPARATOR.join(good)
    if bad:
        extra["invalid_age_ranges"] = bad
    if not good:
        needs_review = True

    common = {norm(c): c for c in tags["common_items"]}
    good, bad = [], []
    for item in as_list(result.pop("common_items", [])):
        if norm(item) in common:
            good.append(common[norm(item)])
        else:
            bad.append(item)
    clean["common_items"] = LIST_SEPARATOR.join(good)
    if bad:
        extra["invalid_common_items"] = bad

    clean["uncommon_items"] = LIST_SEPARATOR.join(as_list(result.pop("uncommon_items", [])))

    cost = result.pop("uncommon_items_cost_usd", "")
    try:
        number = float(str(cost).replace("$", "").replace(",", "").strip() or 0)
        clean["uncommon_items_cost_usd"] = f"{number:g}"
    except ValueError:
        extra["invalid_cost"] = cost
        needs_review = True

    settings = {norm(s): s for s in tags["setting_tags"]}
    good, bad = [], []
    for item in as_list(result.pop("setting", [])):
        if norm(item) in settings:
            good.append(settings[norm(item)])
        else:
            bad.append(item)
    clean["setting"] = LIST_SEPARATOR.join(good)
    if bad:
        extra["invalid_setting"] = bad

    notes = str(result.pop("notes", "") or "").strip()
    if notes:
        extra["notes"] = notes

    if result:  # any keys the model invented beyond the prompt
        extra["unexpected_keys"] = result

    return clean, extra, needs_review


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test", type=int, metavar="N",
                        help="only tag the first N untagged videos, then stop")
    parser.add_argument("--redo-review", action="store_true",
                        help="also retry rows marked needs_review")
    parser.add_argument("--redo-all", action="store_true",
                        help="re-tag every video, including already-tagged ones")
    parser.add_argument("--model", help="override the model in config.json")
    args = parser.parse_args()

    load_dotenv(os.path.join(BASE_DIR, ".env"))
    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key or "paste" in api_key.lower():
        sys.exit("No API key found. Copy .env.example to .env and paste your OpenAI key into it.")

    config = load_json("config.json")
    tags = load_json("tags.json")
    with open(os.path.join(BASE_DIR, "prompt.txt"), encoding="utf-8") as f:
        template = f.read()

    model = args.model or config["openai_model"]
    max_chars = config.get("max_transcript_chars", 12000)
    delay = config.get("seconds_between_api_calls", 1)
    max_errors = config.get("max_consecutive_api_errors", 3)

    rows = load_rows()
    if not rows:
        sys.exit("data/videos.csv is empty — run scrape.py first.")

    wanted = {"pending", ""}
    if args.redo_review:
        wanted.add("needs_review")
    if args.redo_all:
        todo = list(rows)
    else:
        todo = [r for r in rows if r.get("tag_status", "") in wanted]
    if args.test:
        todo = todo[: args.test]
    if not todo:
        print("Nothing to tag. (Use --redo-review or --redo-all to retry old rows.)")
        return

    print(f"Tagging {len(todo)} videos with {model}, one at a time...\n")
    client = OpenAI(api_key=api_key)
    consecutive_errors = 0
    counts = {"tagged": 0, "needs_review": 0}

    for i, row in enumerate(todo, 1):
        transcript = read_transcript(row["video_id"])[:max_chars]
        if not transcript:
            transcript = "(no transcript available — judge from the title alone)"
        prompt = build_prompt(template, tags, row["title"], transcript)

        try:
            reply = call_model(client, model, prompt)
            consecutive_errors = 0
        except Exception as exc:
            consecutive_errors += 1
            print(f"[{i}/{len(todo)}] API ERROR on {row['video_id']}: {exc}")
            if consecutive_errors >= max_errors:
                sys.exit(f"\nStopping after {max_errors} API errors in a row — "
                         "check your key, billing, or model name. "
                         "Progress so far is saved; just re-run this script.")
            time.sleep(delay)
            continue

        result = extract_json(reply)
        if result is None:
            # Model ignored the format completely — park its raw reply in the
            # overflow column so the table stays intact.
            row["ai_extra"] = json.dumps({"raw_reply": reply[:2000]}, ensure_ascii=False)
            row["tag_status"] = "needs_review"
        else:
            clean, extra, needs_review = validate(result, tags)
            row.update(clean)
            row["ai_extra"] = json.dumps(extra, ensure_ascii=False) if extra else ""
            row["tag_status"] = "needs_review" if needs_review else "tagged"

        counts[row["tag_status"]] += 1
        save_rows(rows)  # save after every video so progress is never lost
        print(f"[{i}/{len(todo)}] {row['tag_status']:>12}  {row['title'][:55]}")
        print(f"              {row['subject'] or '?'}"
              + (f" + {row['subject_2']}" if row.get("subject_2") else "")
              + f" | ages {row['age_ranges'] or '?'}"
              + f" | ~${row['uncommon_items_cost_usd'] or '0'} in extra items")
        time.sleep(delay)

    print(f"\nDone. {counts['tagged']} tagged cleanly, {counts['needs_review']} need review.")
    if counts["needs_review"]:
        print('Check rows with tag_status=needs_review — the AI\'s raw answer is in the ai_extra column.')


if __name__ == "__main__":
    main()
