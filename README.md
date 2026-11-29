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
A run takes about 75 seconds and downloads about 85 MB.

## Sources
- **Company job boards**: about 140 companies on Greenhouse, Lever, and Ashby, listed under
  "companies" in config.json. Mostly security companies, plus companies with offices in your
  states and tech companies with big intern programs.
- **SimplifyJobs and vanshb03 lists**: community-maintained internship lists on GitHub. Simplify
  includes off-season terms; pick which ones in `simplify_terms`.
- **Himalayas**: a remote-only job board, searched for internships open to US applicants. Most of
  the remote security internships come from here, many from small companies, so check that a
  posting is paid before applying.
- **USAJobs**: federal internships, including Pathways (posted as "Student Trainee"). Off until you
  add a free API key:
  1. Request a key at https://developer.usajobs.gov (API Request). It arrives by email.
  2. Put the email you registered with in `usajobs_email` and the key in `usajobs_api_key`.

Turn a source off with `use_simplify`, `use_vanshb03`, or `use_himalayas` set to false.
When the same posting comes from two sources, the copy from the employer's own board is kept.

Not covered: companies hiring through Workday, iCIMS, or Taleo (CrowdStrike, Palo Alto Networks,
Rapid7, MITRE, most defense contractors and banks) unless they show up in the lists, and jobs posted
only on LinkedIn or Handshake. Use LinkedIn job alerts and Northeastern's co-op office for those.

## Statuses
- **eligible**: the posting mentions sophomores/underclassmen, or its graduation-year range includes 2029
- **unclear**: no class-year requirement found (or no description, e.g. the GitHub lists). Read the posting.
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

DC suburbs (Arlington, Reston, McLean, Vienna VA; Bethesda, Laurel, Fort Meade MD) are excluded.
To include them, add the city names to `place_names`.

## Adding companies
Find the company's careers page and look at the URL:
- `boards.greenhouse.io/<slug>` or `job-boards.greenhouse.io/<slug>` → add `<slug>` under "greenhouse"
- `jobs.lever.co/<slug>` → add under "lever"
- `jobs.ashbyhq.com/<slug>` → add under "ashby"

A wrong slug is skipped with a warning.

## Discord alerts
Paste a Discord webhook URL into "discord_webhook" in config.json. config.json is git-ignored so
the webhook and USAJobs key stay out of the repo; config.example.json is the copy that gets
committed. When you change a setting you want saved in Git, change it in both.

## Run daily (macOS/Linux cron)
    crontab -e
    0 9 * * * cd /path/to/Internship-bot && .venv/bin/python job_bot.py >> bot.log 2>&1

## Why APIs instead of scraping LinkedIn/Indeed
Those sites prohibit scraping in their terms and actively block bots. Greenhouse, Lever, Ashby,
Himalayas, and USAJobs publish these endpoints for exactly this purpose, so the bot uses them
instead. Himalayas' terms ask for a link back, so its results link to the Himalayas page.
