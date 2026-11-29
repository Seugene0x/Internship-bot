#!/usr/bin/env python3
"""
Cybersecurity internship finder for underclassmen.

Pulls postings from public job-board APIs (Greenhouse, Lever, Ashby), the
SimplifyJobs and vanshb03 internship lists, Himalayas (remote jobs), and USAJobs,
keeps cybersecurity internships, and sorts them by whether a student graduating in
GRAD_YEAR looks eligible.

Usage:
    python job_bot.py              # run once, print + save results
    python job_bot.py --all        # include postings you've already seen
"""

import argparse
import csv
import html
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import partial
from pathlib import Path

import requests

BASE = Path(__file__).parent
CONFIG_PATH = BASE / "config.json"
SEEN_PATH = BASE / "seen.json"
CSV_PATH = BASE / "matches.csv"

HEADERS = {"User-Agent": "internship-finder (personal job search script)"}
TIMEOUT = 20
DELAY = 1.0  # seconds between requests, to be polite
WORKERS = 4  # sources fetched at once

# Community-maintained internship lists, both in Simplify's JSON format.
LISTS = {
    "simplify": ("https://raw.githubusercontent.com/SimplifyJobs/"
                 "Summer2027-Internships/dev/.github/scripts/listings.json"),
    "vanshb03": ("https://raw.githubusercontent.com/vanshb03/"
                 "Summer2027-Internships/dev/.github/scripts/listings.json"),
}
HIMALAYAS_URL = "https://himalayas.app/jobs/api/search"
USAJOBS_URL = "https://data.usajobs.gov/api/search"
# Pathways internships are posted under the student hiring path.
USAJOBS_SEARCHES = [{"HiringPath": "student"}, {"Keyword": "intern"}]
# When sources overlap, the copy kept is from the earliest: the employer's own board
# has the most detail and a direct link, the community lists the least.
SOURCE_ORDER = ["greenhouse", "lever", "ashby", "usajobs", "himalayas", "simplify", "vanshb03"]


# ---------------------------------------------------------------- filters ---

def load_config():
    with open(CONFIG_PATH) as f:
        return json.load(f)


def strip_html(text):
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def matches_any(text, words, case=False):
    """Whole-word match, case-insensitive unless case=True (for codes like 'MA')."""
    flags = 0 if case else re.I
    # Lookarounds instead of \b so entries ending in punctuation, like "D.C.", work.
    return any(re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", text, flags) for w in words)


def is_security_internship(title, cfg):
    return (matches_any(title, cfg["intern_keywords"])
            and matches_any(title, cfg["security_keywords"])
            and not matches_any(title, cfg["exclude_title_keywords"]))


GRAD_CONTEXT = re.compile(
    r"(graduat\w*|completion|class of|degree\s+(?:in|by)|expected)", re.I)
YEAR = re.compile(r"\b(20[2-3]\d)\b")


def grad_years_mentioned(text):
    """Years that appear near graduation language, e.g. 'graduating 2027-2028'."""
    years = set()
    for m in GRAD_CONTEXT.finditer(text):
        window = text[m.start(): m.end() + 120]
        years.update(int(y) for y in YEAR.findall(window))
    return years


def classify(description, cfg):
    """
    Returns ("eligible" | "unclear" | "excluded", reason).
    This is a keyword heuristic. Always read the posting yourself.
    """
    if not description:
        return "unclear", "no description available"
    text = description.lower()
    grad_year = cfg["grad_year"]

    for phrase in cfg["exclude_phrases"]:
        if phrase.lower() in text:
            return "excluded", f'says "{phrase}"'

    years = grad_years_mentioned(description)
    if years:
        if min(years) <= grad_year <= max(years):
            return "eligible", f"graduation years {sorted(years)} include {grad_year}"
        if max(years) < grad_year:
            return "excluded", f"graduation years {sorted(years)} end before {grad_year}"

    for phrase in cfg["underclass_phrases"]:
        if phrase.lower() in text:
            return "eligible", f'mentions "{phrase}"'

    return "unclear", "no class-year requirement found"


# --------------------------------------------------------------- location ---

REMOTE_WORDS = ["remote", "distributed", "work from home", "anywhere"]
WORKPLACE_WORDS = REMOTE_WORDS + ["hybrid", "in-office", "in office", "onsite", "on-site"]

# Marks a place as outside the US, so "Remote - Canada" is dropped and
# "Cambridge, UK" doesn't pass as Cambridge, MA.
NON_US = [
    "canada", "toronto", "vancouver", "montreal", "ottawa", "united kingdom", "uk",
    "england", "scotland", "ireland", "europe", "emea", "germany", "france",
    "netherlands", "spain", "portugal", "poland", "italy", "sweden", "switzerland",
    "denmark", "norway", "finland", "belgium", "austria", "czech republic", "romania",
    "lithuania", "israel", "india", "singapore", "japan", "korea", "china",
    "hong kong", "taiwan", "australia", "new zealand", "apac", "philippines",
    "united arab emirates", "uae", "mexico", "brazil", "argentina", "colombia",
    "costa rica", "latam",
]
# Overrides NON_US: "Remote (US or Canada)", "New England", "New Mexico".
US = ["us", "u.s.", "usa", "united states", "new england", "new mexico"]

SPLIT_PLACES = re.compile(r";|\||•| / | or ")


def unique(items):
    return list(dict.fromkeys(i.strip() for i in items if i and i.strip()))


def split_places(places):
    """['Boston, MA; New York, NY'] -> ['Boston, MA', 'New York, NY']"""
    return [s.strip() for p in places for s in SPLIT_PLACES.split(p) if s.strip()]


def abroad(place):
    return matches_any(place, NON_US) and not matches_any(place, US)


def names_a_place(place):
    """False for 'Remote', 'Hybrid', and the like, which don't say where."""
    rest = re.sub("|".join(map(re.escape, WORKPLACE_WORDS)), "", place, flags=re.I)
    return bool(re.search(r"[a-z]", rest, re.I))


def location_ok(p, cfg):
    """
    True if the posting is in an allowed place (Massachusetts, DC, Connecticut, or
    Rhode Island by default), or is remote and not limited to another country.
    """
    places = split_places(p["places"])
    for s in places:
        if not abroad(s) and (matches_any(s, cfg["place_names"])
                              or matches_any(s, cfg["state_codes"], case=True)):
            return True

    specific = [s for s in places if names_a_place(s)]
    remote = [s for s in places if matches_any(s, REMOTE_WORDS)]
    if not (remote or p["remote"]):
        return not specific and cfg.get("keep_unknown_location", False)

    # "Remote (US)" is fine; "Remote - Canada" isn't.
    specific_remote = [s for s in remote if names_a_place(s)]
    if specific_remote:
        return any(not abroad(s) for s in specific_remote)
    # Bare "Remote", or a job board's remote flag: drop it only if everywhere
    # listed is outside the US, as in "Remote; London, UK".
    if p["country"] not in ("", "US"):
        return False
    return not specific or any(not abroad(s) for s in specific)


# ---------------------------------------------------------------- sources ---

def get_json(url, params=None, headers=None):
    r = requests.get(url, params=params, headers=headers or HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def from_greenhouse(slug, cfg):
    board = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
    for j in get_json(board).get("jobs", []):
        if is_security_internship(j.get("title", ""), cfg):
            # The job list leaves out descriptions and offices, so fetch those only
            # for jobs that might be kept. That's ~95% less to download per board.
            try:
                j = get_json(f"{board}/{j['id']}")
            except requests.RequestException:
                pass  # e.g. closed since the list loaded; keep the list entry
        # "location" is often just "Hybrid" or "Distributed"; offices hold the city.
        places = unique([(j.get("location") or {}).get("name", "")] +
                        [o.get("location") or o.get("name", "") for o in j.get("offices", [])])
        yield {
            "company": j.get("company_name") or slug,
            "title": j.get("title", ""),
            "location": "; ".join(places),
            "places": places,
            "remote": False,
            "country": "",
            "url": j.get("absolute_url", ""),
            "description": strip_html(j.get("content", "")),
            "source": "greenhouse",
        }


def from_lever(slug):
    data = get_json(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    for j in data:
        parts = [j.get("descriptionPlain", ""), j.get("additionalPlain", "")]
        for section in j.get("lists", []):
            parts.append(strip_html(section.get("content", "")))
        cats = j.get("categories") or {}
        places = unique(cats.get("allLocations") or [cats.get("location", "")])
        yield {
            "company": slug,
            "title": j.get("text", ""),
            "location": "; ".join(places),
            "places": places,
            "remote": (j.get("workplaceType") or "").lower() == "remote",
            "country": j.get("country") or "",
            "url": j.get("hostedUrl", ""),
            "description": " ".join(parts),
            "source": "lever",
        }


def from_ashby(slug):
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    for j in data.get("jobs", []):
        places = unique([j.get("location", "")] +
                        [s.get("location", "") for s in j.get("secondaryLocations") or []])
        yield {
            "company": slug,
            "title": j.get("title", ""),
            "location": "; ".join(places),
            "places": places,
            # Not isRemote: Ashby sets that on hybrid jobs too.
            "remote": (j.get("workplaceType") or "").lower() == "remote",
            "country": "",
            "url": j.get("jobUrl", ""),
            "description": j.get("descriptionPlain", "") or strip_html(j.get("descriptionHtml", "")),
            "source": "ashby",
        }


def from_list(name, url, cfg):
    data = get_json(url)
    terms = set(cfg.get("simplify_terms", []))
    for j in data:
        if not (j.get("active") and j.get("is_visible", True)):
            continue
        # Only Simplify tags terms like "Summer 2027"; vanshb03 has just a season.
        if terms and "terms" in j and not terms.intersection(j["terms"]):
            continue
        places = unique(j.get("locations", []))
        yield {
            "company": j.get("company_name", ""),
            "title": j.get("title", ""),
            "location": "; ".join(places),
            "places": places,
            "remote": False,
            "country": "",
            "url": j.get("url", ""),
            "description": "",  # lists don't include descriptions
            "source": name,
        }


def from_himalayas():
    """Remote internships open to US applicants. Every job on Himalayas is remote."""
    for page in range(1, 101):  # about 50 pages as of October 2026
        data = get_json(HIMALAYAS_URL, params={"employment_type": "Intern", "country": "US",
                                               "sort": "recent", "page": page})
        if not data.get("jobs"):
            return
        for j in data["jobs"]:
            where = ", ".join(j.get("locationRestrictions") or [])
            place = f"Remote ({where})" if where else "Remote"
            yield {
                "company": j.get("companyName", ""),
                "title": j.get("title", ""),
                "location": place,
                "places": [place],
                "remote": True,
                "country": "",
                # The Himalayas page rather than the employer's, since their API terms
                # ask for a link back.
                "url": j.get("guid") or j.get("applicationLink", ""),
                "description": strip_html(j.get("description", "")),
                "source": "himalayas",
            }
        time.sleep(DELAY)


def from_usajobs(cfg):
    headers = {"Host": "data.usajobs.gov", "User-Agent": cfg["usajobs_email"],
               "Authorization-Key": cfg["usajobs_api_key"]}
    for search in USAJOBS_SEARCHES:
        page = pages = 1
        while page <= pages:
            data = get_json(USAJOBS_URL, params={**search, "ResultsPerPage": 500, "Page": page},
                            headers=headers)
            result = data.get("SearchResult") or {}
            pages = int((result.get("UserArea") or {}).get("NumberOfPages") or 1)
            for item in result.get("SearchResultItems", []):
                j = item.get("MatchedObjectDescriptor") or {}
                details = (j.get("UserArea") or {}).get("Details") or {}
                places = unique(loc.get("LocationName", "")
                                for loc in j.get("PositionLocation", []))
                text = [j.get("QualificationSummary"), details.get("JobSummary"),
                        details.get("Education"), details.get("Requirements")]
                yield {
                    "company": j.get("OrganizationName", ""),
                    "title": j.get("PositionTitle", ""),
                    "location": "; ".join(places),
                    "places": places,
                    "remote": False,  # remote jobs say "Anywhere in the U.S. (remote job)"
                    "country": "",
                    "url": j.get("PositionURI", ""),
                    "description": " ".join(t for t in text if isinstance(t, str)),
                    "source": "usajobs",
                }
            page += 1
            time.sleep(DELAY)


def fetch(label, fn):
    postings = []
    try:
        for p in fn():  # a loop, so pages fetched before an error are kept
            postings.append(p)
    except Exception as e:  # bad slug, network error, API change
        print(f"  [skip] {label}: {e}", file=sys.stderr)
    time.sleep(DELAY)
    return postings


def collect(cfg):
    # Paginated feeds first so they start right away instead of finishing last.
    tasks = [("himalayas", from_himalayas)] if cfg.get("use_himalayas", True) else []
    if cfg.get("usajobs_api_key") and cfg.get("usajobs_email"):
        tasks.append(("usajobs", partial(from_usajobs, cfg)))
    companies = cfg["companies"]
    tasks += [(f"greenhouse/{s}", partial(from_greenhouse, s, cfg))
              for s in companies.get("greenhouse", [])]
    tasks += [(f"lever/{s}", partial(from_lever, s)) for s in companies.get("lever", [])]
    tasks += [(f"ashby/{s}", partial(from_ashby, s)) for s in companies.get("ashby", [])]
    tasks += [(f"{name} list", partial(from_list, name, url, cfg))
              for name, url in LISTS.items() if cfg.get(f"use_{name}", True)]

    print(f"Checking {len(tasks)} sources...", file=sys.stderr)
    with ThreadPoolExecutor(WORKERS) as pool:
        postings = [p for batch in pool.map(lambda t: fetch(*t), tasks) for p in batch]
    return sorted(postings, key=lambda p: SOURCE_ORDER.index(p["source"]))


# ---------------------------------------------------------------- output ----

def load_seen():
    if SEEN_PATH.exists():
        return set(json.loads(SEEN_PATH.read_text()))
    return set()


def save_seen(seen):
    SEEN_PATH.write_text(json.dumps(sorted(seen), indent=1))


def write_csv(rows):
    new_file = not CSV_PATH.exists()
    with open(CSV_PATH, "a", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["found", "status", "company", "title", "location", "url", "reason", "source"])
        for r in rows:
            w.writerow([r["found"], r["status"], r["company"], r["title"],
                        r["location"], r["url"], r["reason"], r["source"]])


def send_discord(webhook, rows):
    if not webhook or not rows:
        return
    # Location cut short: some federal jobs list dozens of cities.
    lines = [f"**{r['status'].upper()}** {r['company']}: {r['title']} "
             f"({r['location'][:150]})\n{r['url']}" for r in rows]
    chunk = "New cybersecurity internships:\n"
    for line in lines:
        if len(chunk) + len(line) > 1900:  # Discord's 2000-char message limit
            requests.post(webhook, json={"content": chunk}, timeout=TIMEOUT)
            chunk = ""
        chunk += line + "\n"
    if chunk.strip():
        requests.post(webhook, json={"content": chunk}, timeout=TIMEOUT)


COMPANY_SUFFIX = re.compile(
    r"\b(inc|llc|ltd|corp|corporation|co|company|companies|group|holdings)\b", re.I)


def same_job(p):
    """Key for spotting one posting that two sources list under different URLs."""
    company = COMPANY_SUFFIX.sub("", p["company"])
    return tuple(re.sub(r"\W+", " ", s).strip().lower() for s in (company, p["title"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="show postings already seen")
    args = ap.parse_args()

    cfg = load_config()
    seen = load_seen()
    found = datetime.now().strftime("%Y-%m-%d %H:%M")

    postings = collect(cfg)
    results, taken, owner, excluded, wrong_place = [], set(), {}, 0, 0
    for p in postings:
        if not p["url"] or p["url"] in taken or not is_security_internship(p["title"], cfg):
            continue
        taken.add(p["url"])
        # The same company and title from a second source is the same posting under
        # another URL. Same-source repeats are separate postings (e.g. one per city).
        if owner.setdefault(same_job(p), p["source"]) != p["source"]:
            continue
        if not location_ok(p, cfg):
            wrong_place += 1
            continue
        status, reason = classify(p["description"], cfg)
        if status == "excluded":
            excluded += 1
            continue
        if p["url"] in seen and not args.all:
            continue
        results.append({**p, "status": status, "reason": reason, "found": found})

    results.sort(key=lambda r: (r["status"] != "eligible", r["company"].lower()))
    for r in results:
        print(f"[{r['status']:8}] {r['company']}: {r['title']} | {r['location']}\n"
              f"           {r['url']}\n           ({r['reason']})")
    print(f"\n{len(results)} new matches, {excluded} excluded for class-year requirements, "
          f"{wrong_place} dropped for location, {len(postings)} postings scanned.")

    write_csv(results)
    send_discord(cfg.get("discord_webhook", ""), results)
    seen.update(r["url"] for r in results)
    save_seen(seen)


if __name__ == "__main__":
    main()
