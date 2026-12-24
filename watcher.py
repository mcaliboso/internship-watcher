"""Internship watcher: poll public job feeds, push new matches to your phone via ntfy.

Usage:
  python watcher.py              check once and send alerts
  python watcher.py --dry-run    check once, print matches, send and save nothing
  python watcher.py --test       send one test notification
Standard library only. Settings are in config.json; progress is kept in state.json.
"""
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import fit

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "state.json"
DAY = 86400
WORKERS = 12

FEEDS = {
    "simplify": "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json",
    "vansh": "https://raw.githubusercontent.com/vanshb03/Summer2027-Internships/dev/.github/scripts/listings.json",
}
BOARD_API = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}",
}
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
INTERN = re.compile(r"\b(interns?|internships?|co-?ops?)\b", re.I)
US = re.compile(
    r"\b(united states|usa|u\.s\.a?|us|new york|nyc|san francisco|sf|los angeles|seattle|chicago|boston|austin)\b|"
    r",\s*(A[KLRZ]|C[AOT]|D[CE]|FL|GA|HI|I[ADLN]|K[SY]|LA|M[ADEINOST]|N[CDEHJMVY]|O[HKR]|PA|RI|S[CD]|T[NX]|UT|V[AT]|W[AIVY])\b",
    re.I,
)
FOREIGN = re.compile(
    r"\b(canada|united kingdom|uk|(?<!new )england|scotland|wales|ireland|france|germany|spain|portugal|italy|"
    r"netherlands|belgium|switzerland|austria|poland|czechia|czech republic|romania|hungary|greece|sweden|norway|"
    r"denmark|finland|estonia|lithuania|latvia|ukraine|serbia|bulgaria|croatia|turkey|türkiye|israel|egypt|nigeria|"
    r"kenya|south africa|united arab emirates|uae|qatar|saudi arabia|azerbaijan|india|pakistan|bangladesh|sri lanka|"
    r"china|hong kong|taiwan|japan|korea|singapore|malaysia|indonesia|thailand|vietnam|philippines|australia|"
    r"new zealand|(?<!new )mexico|brazil|argentina|chile|colombia|costa rica|emea|apac|latam|europe)\b",
    re.I,
)
# Checked after US, so "London, KY" and "Vancouver, WA" count as US.
FOREIGN_CITY = re.compile(
    r"\b(london|edinburgh|dublin|paris|berlin|munich|münchen|hamburg|frankfurt|tübingen|zurich|zürich|geneva|lausanne|"
    r"amsterdam|rotterdam|brussels|madrid|barcelona|lisbon|milan|warsaw|warszawa|krakow|kraków|wrocław|prague|vienna|"
    r"linz|budapest|bucharest|stockholm|copenhagen|oslo|helsinki|tel aviv|istanbul|dubai|abu dhabi|doha|baku|tokyo|"
    r"osaka|seoul|beijing|shanghai|shenzhen|hangzhou|taipei|bengaluru|bangalore|hyderabad|mumbai|pune|chennai|gurgaon|"
    r"gurugram|noida|new delhi|delhi|sydney|melbourne|são paulo|sao paulo|mexico city|toronto|ontario|montreal|montréal|"
    r"quebec|québec|vancouver|british columbia|alberta|calgary|edmonton|ottawa|waterloo|kitchener|mississauga|markham|"
    r"winnipeg|halifax|nova scotia|manitoba|saskatchewan)\b",
    re.I,
)
# Country codes that look like states: Berlin, DE / Pune, IN / Toronto, ON, CA
AMBIGUOUS_CODE = re.compile(r",\s*(DE|IN|CA)$", re.I)


def is_foreign(place):
    """True only when a place is recognisably outside the US; unclear places are not foreign."""
    place = place.strip()
    if re.search(r"\b(united states|usa)\b", place, re.I):
        return False
    if FOREIGN.search(place):
        return True
    city = FOREIGN_CITY.search(place)
    if city and AMBIGUOUS_CODE.search(place) and place.lower() != "ontario, ca":
        return True
    return bool(city) and not US.search(place)


# ---------- helpers ----------

def fetch_json(url, timeout=40):
    req = urllib.request.Request(
        url, headers={"User-Agent": "internship-watcher/1.0", "Accept-Encoding": "gzip"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    return json.loads(body)


def word_regex(words):
    if not words:
        return None
    return re.compile(r"(?<!\w)(" + "|".join(re.escape(w) for w in words) + r")(?!\w)", re.I)


def job_key(url):
    """Same job -> same key, whichever source it came from."""
    parts = urlsplit(url)
    m = UUID.search(url)
    if m:
        return m[0].lower()
    m = re.search(r"[?&]gh_jid=(\d+)", url) or (
        re.search(r"/jobs/(\d+)", parts.path) if "greenhouse.io" in parts.netloc else None
    ) or (re.search(r"[?&]token=(\d+)", url) if "greenhouse.io" in parts.netloc else None)
    if m:
        return "gh:" + m[1]
    query = [(k, v) for k, v in parse_qsl(parts.query)
             if not k.lower().startswith("utm_") and k.lower() not in ("ref", "src", "source", "gh_src")]
    return parts.netloc.lower() + parts.path.rstrip("/") + ("?" + urlencode(query) if query else "")


def same_role(job):
    company = re.sub(r"\b(inc|llc|ltd|corp|corporation|co)\b|[^a-z0-9]", "", job["company"].lower())
    return company + "|" + re.sub(r"[^a-z0-9]", "", job["title"].lower())


def board_from_url(url):
    m = re.search(r"greenhouse\.io/embed/\w+\?(?:.*&)?for=([\w-]+)", url)
    if m:
        return "greenhouse:" + m[1].lower()
    m = re.search(r"//(?:boards|job-boards)\.greenhouse\.io/([\w-]+)", url)
    if m and m[1] != "embed":
        return "greenhouse:" + m[1].lower()
    m = re.search(r"//jobs\.lever\.co/([\w.-]+)", url)
    if m:
        return "lever:" + m[1]
    m = re.search(r"//jobs\.ashbyhq\.com/([^/?#]+)", url)
    if m:
        return "ashby:" + m[1]
    return None


# ---------- filters ----------

class Filters:
    def __init__(self, cfg):
        self.include = word_regex(cfg["role_keywords"])
        self.exclude = word_regex(cfg["exclude_keywords"])
        self.categories = set(cfg["feed_categories"])
        self.us_only = cfg["us_only"]
        self.locations = word_regex(cfg["extra_locations"])

    def role_ok(self, job):
        title = job["title"]
        if not (INTERN.search(title) or job["is_intern"]):
            return False
        if self.exclude and self.exclude.search(title):
            return False
        years = [int(y) for y in re.findall(r"\b20\d\d\b", title)]
        if years and max(years) < time.gmtime().tm_year:
            return False
        return job["category"] in self.categories or bool(self.include.search(title))

    def location_ok(self, job):
        if not self.us_only or not job["locations"]:
            return True
        places = [p for loc in job["locations"] for p in loc.split(";") if p.strip()]
        return any(not is_foreign(p) or (self.locations and self.locations.search(p)) for p in places)

    def ok(self, job):
        return self.role_ok(job) and self.location_ok(job)


# ---------- sources ----------

def make_job(source, company, title, url, locations, is_intern=False, category=None, degrees=None, text=None):
    return {"source": source, "company": company.strip(), "title": title.strip(), "url": url,
            "locations": [x.strip() for x in locations if x and x.strip()],
            "is_intern": is_intern, "category": category, "degrees": degrees, "text": text}


def read_feed(name):
    """Return (recent open jobs, {board id: company name}) from a curated list."""
    now, jobs, boards = time.time(), [], {}
    for x in fetch_json(FEEDS[name], timeout=90):
        url, age = x.get("url") or "", now - x.get("date_posted", 0)
        if not url or age > 400 * DAY:
            continue
        job = make_job(name, x["company_name"], x["title"], url, x.get("locations") or [],
                       category=x.get("category"), degrees=x.get("degrees"))
        board = board_from_url(url)
        if board:
            boards.setdefault(board, (job["company"], []))[1].append(job)
        if x.get("active") and x.get("is_visible", True) and age < 7 * DAY:
            jobs.append(job)
    return jobs, boards


def read_board(board, company):
    kind, slug = board.split(":", 1)
    data = fetch_json(BOARD_API[kind].format(quote(slug)))
    if kind == "greenhouse":
        return [make_job(board, company, j["title"], j["absolute_url"],
                         [(j.get("location") or {}).get("name")]) for j in data["jobs"]]
    if kind == "lever":
        out = []
        for j in data:
            c = j.get("categories") or {}
            out.append(make_job(board, company, j["text"], j["hostedUrl"],
                                c.get("allLocations") or [c.get("location")],
                                is_intern=bool(INTERN.search(c.get("commitment") or "")),
                                text="\n".join([j.get("description") or "", j.get("additional") or ""] + [
                                    f"{x.get('text')}\n{x.get('content')}" for x in j.get("lists") or []])))
        return out
    return [make_job(board, company, j["title"], j["jobUrl"],
                     [j.get("location")] + [s.get("location") for s in j.get("secondaryLocations") or []],
                     is_intern=j.get("employmentType") == "Intern", text=j.get("descriptionHtml"))
            for j in data["jobs"] if j.get("isListed", True)]


# ---------- notifications ----------

def notify(title, message, url=None, tags="briefcase", priority=4):
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        sys.exit("NTFY_TOPIC is not set (see README.md).")
    body = {"topic": topic, "title": title, "message": message, "tags": [tags], "priority": priority}
    if url:
        body["click"] = url
        body["actions"] = [{"action": "view", "label": "Apply", "url": url}]
    headers = {"Content-Type": "application/json"}
    if os.environ.get("NTFY_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["NTFY_TOKEN"]
    req = urllib.request.Request("https://ntfy.sh/", json.dumps(body).encode(), headers)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20):
                return True
        except OSError as e:  # includes HTTPError, URLError and timeouts
            print(f"notification failed ({getattr(e, 'code', type(e).__name__)})")
            time.sleep(3 * (attempt + 1))
    return False


def send_alerts(groups, limit):
    """Send alerts; return the groups that got through. Failed ones retry next run."""
    sent = []
    single = groups if len(groups) <= limit else groups[: limit - 1]
    for g in single:
        job, places = g[0], list(dict.fromkeys(p for j in g for p in j["locations"]))
        where = "; ".join(places[:4]) + (f" +{len(places) - 4} more" if len(places) > 4 else "")
        note, priority = job.get("fit") or ("", 4)
        message = (where or "Location not listed") + (f"\n{note}" if note else "")
        if not notify(f"{job['company']}: {job['title']}", message, job["url"],
                      tags="star" if priority == 5 else "briefcase", priority=priority):
            return sent
        sent.append(g)
    rest = groups[len(single):]
    if rest:
        lines = [f"{g[0]['company']}: {g[0]['title']}\n{g[0]['url']}" for g in rest]
        # ntfy turns messages over 4,096 bytes into attachments, so split long digests.
        while rest:
            n, size = 0, 0
            while n < len(rest) and (n == 0 or size + len(lines[n].encode()) + 2 < 3500):
                size += len(lines[n].encode()) + 2
                n += 1
            if not notify(f"{n} more new internships", "\n\n".join(lines[:n])):
                return sent
            sent += rest[:n]
            rest, lines = rest[n:], lines[n:]
    return sent


# ---------- eligibility ----------

def judge(group, graduation_year):
    """Attach a fit note to the group; return a reason when it should be skipped."""
    reason = None
    for job in group[:3]:  # the same role in several places usually shares its requirements
        board = job["source"] if ":" in job["source"] else board_from_url(job["url"])
        text = fit.read_posting(dict(job, board=board))
        fits, note, priority = fit.assess(job["title"], text, graduation_year, job["degrees"])
        if fits:
            job["fit"] = (note, priority)
            group.remove(job)
            group.insert(0, job)
            return None
        reason = note
    return reason


# ---------- main ----------

def check(cfg, state, dry_run=False):
    now = int(time.time())
    filters = Filters(cfg)
    signature = hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:16]
    # After a config change, everything already open is recorded silently.
    baseline = state.get("config") != signature
    seen, roles, boards = (state.setdefault(k, {}) for k in ("seen", "roles", "boards"))
    before = json.dumps(state, sort_keys=True)

    jobs, silent, failed_feeds = [], [], 0
    seeded_feeds = state.setdefault("feeds", [])
    for name in FEEDS:
        try:
            feed_jobs, found = read_feed(name)
        except Exception as e:
            print(f"feed {name} failed: {type(e).__name__}: {e}")
            failed_feeds += 1
            continue
        (jobs if name in seeded_feeds and not baseline else silent).extend(feed_jobs)
        if name not in seeded_feeds:
            seeded_feeds.append(name)
        for board, (company, examples) in found.items():
            if board not in boards and any(filters.role_ok(dict(j, is_intern=True)) for j in examples):
                boards[board] = {"name": company}
    for url in cfg["extra_boards"]:
        board = board_from_url(url)
        if board:
            boards.setdefault(board, {"name": board.split(":", 1)[1]})
        else:
            print(f"extra_boards: not a Greenhouse, Lever or Ashby link: {url}")

    todo = [b for b, info in boards.items() if now - info.get("dead", 0) > 7 * DAY]

    def poll(board):
        try:
            return board, read_board(board, boards[board]["name"]), None
        except Exception as e:
            return board, None, e

    failures = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for board, found, err in pool.map(poll, todo):
            info = boards[board]
            if err is not None:
                if isinstance(err, urllib.error.HTTPError) and err.code == 404:
                    info["dead"] = now  # retried after a week
                else:
                    failures += 1
                    print(f"board {board} failed: {type(err).__name__}: {err}")
                continue
            info.pop("dead", None)
            (jobs if info.get("seeded") and not baseline else silent).extend(found)
            info["seeded"] = True

    def remember(job):
        seen[job_key(job["url"])] = now
        roles[same_role(job)] = [job["source"], now]

    for job in silent:
        if filters.ok(job) and job_key(job["url"]) not in seen:
            remember(job)

    groups, claimed = {}, set()
    for job in jobs:
        key = job_key(job["url"])
        if key in seen or key in claimed or not filters.ok(job):
            continue
        role = same_role(job)
        old = roles.get(role)
        if old and old[0] != job["source"] and now - old[1] < 30 * DAY:
            seen[key] = now  # another source already reported this role
            continue
        claimed.add(key)
        groups.setdefault(role, []).append(job)
    # Prefer the employer's own link over an aggregator's when both turn up together.
    groups = [sorted(g, key=lambda j: j["source"] in FEEDS) for g in groups.values()]

    skipped = []
    grad = os.environ.get("GRADUATION_YEAR", "").strip()
    if grad and groups:
        with ThreadPoolExecutor(WORKERS) as pool:
            reasons = list(pool.map(lambda g: judge(g, int(grad)), groups))
        skipped = [(g, why) for g, why in zip(groups, reasons) if why]
        groups = [g for g, why in zip(groups, reasons) if not why]
        groups.sort(key=lambda g: -g[0]["fit"][1])  # best matches get their own alert first

    print(f"{len(todo)} boards polled ({failures} failed), {len(seen)} known, {len(groups)} new, {len(skipped)} skipped")
    for g in groups:
        print(f"NEW {g[0]['company']} | {g[0]['title']} | {'; '.join(g[0]['locations'])} | {g[0]['url']}")
    for g, why in skipped:
        print(f"SKIP {why} | {g[0]['company']} | {g[0]['title']} | {g[0]['url']}")
    if dry_run:
        return
    for g, _ in skipped:
        for job in g:
            remember(job)
    sent = send_alerts(groups, cfg["max_alerts_per_check"]) if groups else []
    for g in sent:
        for job in g:
            remember(job)
    for role in [r for r, (_, t) in roles.items() if now - t > 60 * DAY]:
        del roles[role]
    if not (baseline and failed_feeds):
        state["config"] = signature
    if json.dumps(state, sort_keys=True) != before:
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=0, sort_keys=True), encoding="utf-8")
        tmp.replace(STATE_FILE)
    if len(sent) < len(groups):
        print(f"{len(groups) - len(sent)} alerts not delivered; they will be retried next run")
    if failed_feeds == len(FEEDS) or (todo and failures > len(todo) / 2):
        sys.exit("Most sources failed.")  # a red run makes GitHub email you


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if "--test" in sys.argv:
        ok = notify("Internship watcher is connected", "New postings will look like this. Tap to open the application.",
                    "https://github.com/SimplifyJobs/Summer2027-Internships", tags="white_check_mark")
        sys.exit(0 if ok else 1)
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    check(cfg, state, "--dry-run" in sys.argv)


if __name__ == "__main__":
    main()
