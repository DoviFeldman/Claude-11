# AllScienceExperiments.com — Backend

The backend for a site that helps homeschooling parents and teachers find YouTube
science experiments their kids can actually do — right age, right price, right
equipment — without watching every video first.

**The entire "database" is one file: `data/videos.csv`.** The website reads that
CSV, shows thumbnails + titles, and filters by the tag columns. No server, no
database software.

## How it works

```
channels.txt ──▶ scrape.py ──▶ data/videos.csv  (titles + video ids)
                          └──▶ data/transcripts/<video_id>.txt

data/videos.csv + transcripts ──▶ tag_videos.py ──▶ AI fills in the tag columns
```

1. **`scrape.py`** reads `channels.txt`, lists every video on each channel with
   yt-dlp, and appends new ones to the CSV. It also downloads each video's
   English transcript (captions) as plain text. Re-running it only picks up new
   uploads — nothing is duplicated.
2. **`tag_videos.py`** sends each untagged video to a cheap OpenAI model
   (**one video per API call** — small prompt, no cross-video confusion, cheap).
   The model returns a small JSON object; every value is checked against
   `tags.json` before it's allowed into the CSV.

## Setup (one time)

```bash
./setup.sh          # creates the Python environment and a .env file
nano .env           # paste your OpenAI API key in
```

**You also need a `cookies.txt` file** (already confirmed on this VPS: YouTube
blocks the server's IP without one). Two-minute job:

1. On your own computer, in Chrome, log in to youtube.com (a throwaway Google
   account is safest — YouTube occasionally flags accounts used this way).
2. Install the Chrome extension **"Get cookies.txt LOCALLY"**.
3. On youtube.com, click the extension → Export → it downloads `cookies.txt`
   in Netscape format.
4. Upload it to this folder on the VPS:
   `scp cookies.txt root@YOUR-VPS-IP:/root/Claude-11/cookies.txt`

`scrape.py` picks it up automatically. It's in `.gitignore`, so it can never
be pushed to GitHub by accident.

## Test first (a few videos)

```bash
./test_run.sh       # scrapes 3 videos per channel, AI-tags 3 of them
```

Then open `data/videos.csv` and check the AI followed the rules. When you're
happy:

```bash
venv/bin/python scrape.py         # scrape ALL videos from every channel
venv/bin/python tag_videos.py     # tag everything that's untagged
```

Both scripts save progress after every video, so you can stop them (Ctrl-C) and
re-run any time — they pick up where they left off.

## The CSV columns

| Column | What it holds |
|---|---|
| `video_id` | YouTube id only. Full link = `https://www.youtube.com/watch?v=<id>`, thumbnail = `https://i.ytimg.com/vi/<id>/hqdefault.jpg` |
| `title` | Video title |
| `channel` | Channel name (for the channel filter) |
| `duration_seconds` | Video length |
| `subject` | Main subject — one of the list in `tags.json` |
| `subject_2` | Second subject, only when a video genuinely spans two |
| `age_ranges` | 1–2 age brackets, `; `-separated (e.g. `7-11; 12-15`) |
| `common_items` | Big reusable equipment used, only from the fixed list (vacuum pump, laser, microscope…), `; `-separated |
| `uncommon_items` | Small things you'd have to buy for this experiment (iron filings, polarized filters…), `; `-separated |
| `uncommon_items_cost_usd` | Rough cost of the uncommon items only — big equipment is deliberately NOT priced in |
| `setting` | Zero or more of: `kitchen`, `computer`, `pencil-and-paper` |
| `ai_extra` | **Overflow column.** Anything the AI said that was invalid, extra, or off-script lands here as JSON — it can never corrupt the real columns |
| `tag_status` | `pending` → `tagged`, or `needs_review` if the AI misbehaved |
| `transcript_status` | `ok`, `missing` (video has no captions), or `error` (retried on next scrape) |

Multi-value cells use `; ` as the separator. The frontend filter logic:
split on `; `, then include/exclude.

## Changing tags and filters

- **Add/remove a subject, age range, common item, or setting tag** → edit
  `tags.json`. The AI prompt is built from that file automatically.
- **Change how the AI decides** → edit `prompt.txt` (plain English).
- **Change the model, transcript length limit, or pacing** → edit `config.json`.
- **Add a channel** → add one line to `channels.txt`, re-run `scrape.py`.
- **Add a CSV column** → add it to `COLUMNS` in `store.py`.

After changing tags or the prompt, re-tag with:
`venv/bin/python tag_videos.py --redo-all` (or `--redo-review` for just the flagged rows).

## Costs

With `gpt-4o-mini` (~$0.15 per million input tokens) and transcripts capped at
12,000 characters, tagging costs roughly **$1 per ~2,000 videos**. Change
`openai_model` in `config.json` to try other cheap models (e.g. `gpt-4.1-mini`,
`gpt-5-mini`).

## Troubleshooting

- **"Sign in to confirm you're not a bot"**: your `cookies.txt` is missing or
  expired — export a fresh one (see Setup above). Also keep yt-dlp current:
  `venv/bin/pip install -U yt-dlp`. If it keeps happening, slow down with
  `--delay 5`. Rows marked `transcript_status=error` are retried automatically
  the next time you run `scrape.py`.
- **A video has no transcript** (`transcript_status=missing`): the AI tags it
  from the title alone and says so in `ai_extra` notes.
- **API errors**: the tagger stops after 3 failures in a row (bad key, no
  billing, wrong model name). Fix the cause and just re-run — nothing is lost.
