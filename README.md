# Cybersecurity Internship Finder

Finds cybersecurity internships in Massachusetts, Washington DC, Connecticut, Rhode Island, or
remote, and sorts them by whether a 2029 graduate looks eligible.

## Setup
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    cp config.example.json config.json   # first time only; add your webhook here
    python job_bot.py

Results print to the terminal, append to `matches.csv`, and (optionally) post to Discord.
`seen.json` remembers postings so each run only shows new ones. Use `--all` to see everything.

## Statuses
- **eligible**: the posting mentions sophomores/underclassmen, or its graduation-year range includes 2029
- **unclear**: no class-year requirement found (or no description, e.g. Simplify list). Read the posting.
- **excluded** (hidden): requires juniors/seniors, or graduation years end before 2029

This is keyword matching, not understanding. Always read the actual posting before applying.

## Locations
A posting is kept if any of its locations is allowed:
- **In an allowed place**: matches `state_codes` (MA, DC, CT, RI) or `place_names` (state names and
  cities like Boston, Providence, Hartford) in config.json. "Washington" alone doesn't count, so
  Seattle, WA jobs aren't mistaken for DC.
- **Remote**: the location says Remote or Distributed, or Lever/Ashby mark the job as remote.
  Remote jobs limited to another country ("Remote - Canada", "Remote in UK") are dropped.

Places outside the US are never matched, so "Cambridge, UK" doesn't pass as Cambridge, MA.
Postings with no location are dropped unless `keep_unknown_location` is true.
Each run prints how many postings were dropped for location.

DC suburbs (Arlington, Reston, McLean, Vienna VA; Bethesda, Laurel MD) are excluded. To include
them, add the city names to `place_names`.

## Adding companies
Find the company's careers page and look at the URL:
- `boards.greenhouse.io/<slug>` or `job-boards.greenhouse.io/<slug>` → add `<slug>` under "greenhouse"
- `jobs.lever.co/<slug>` → add under "lever"
- `jobs.ashbyhq.com/<slug>` → add under "ashby"

A wrong slug is skipped with a warning.
Companies on Workday, iCIMS, or LinkedIn-only postings aren't supported.

## Discord alerts
Paste a Discord webhook URL into "discord_webhook" in config.json. config.json is git-ignored so
the webhook stays out of the repo; config.example.json is the copy that gets committed. When you
change a setting you want saved in Git, change it in both.

## Run daily (macOS/Linux cron)
    crontab -e
    0 9 * * * cd /path/to/Internship-bot && .venv/bin/python job_bot.py >> bot.log 2>&1

## Why APIs instead of scraping LinkedIn/Indeed
Those sites prohibit scraping in their terms and actively block bots. Greenhouse, Lever, and Ashby
publish these job-board endpoints for exactly this purpose, so the bot uses them instead.
