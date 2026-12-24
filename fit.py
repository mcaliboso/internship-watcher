"""Decide whether a student can realistically apply, from the posting's own wording.

Only clear eligibility rules cause a skip: graduation dates, class year, or a graduate-only
degree. Anything unclear or unreadable is kept.
"""
import gzip
import html
import json
import re
import time
import urllib.request
from urllib.parse import quote, urlsplit

MAX_BYTES = 4_000_000


# ---------- reading the description ----------

def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; internship-watcher/1.0)",
        "Accept": "application/json, text/html;q=0.9", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read(MAX_BYTES)
        if r.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        return body.decode("utf-8", "replace"), r.geturl()


def to_text(markup):
    markup = html.unescape(markup or "")
    markup = re.sub(r"(?is)<(script|style|noscript|svg)\b.*?</\1>", " ", markup)
    markup = re.sub(r"(?i)<(br|/p|/li|/h\d|/div|/tr|/ul)\b[^>]*>", "\n", markup)
    text = html.unescape(re.sub(r"<[^>]+>", " ", markup))
    return re.sub(r"[ \t\xa0]+", " ", text)


def _page_text(page):
    found = []
    for block in re.findall(r'(?is)<script[^>]*application/ld\+json[^>]*>(.*?)</script>', page):
        found += [json.loads('"' + d + '"', strict=False)
                  for d in re.findall(r'"description"\s*:\s*"((?:[^"\\]|\\.)*)"', block)]
    for d in re.findall(r'"descriptionHtml"\s*:\s*"((?:[^"\\]|\\.)*)"', page):  # Ashby
        found.append(json.loads('"' + d + '"', strict=False))
    best = to_text(max(found, key=len)) if found else ""
    return best if len(best) > 400 else to_text(page)


def read_posting(job):
    """Return the posting's text, or '' when it cannot be read."""
    if job.get("text"):
        return to_text(job["text"])
    url = job["url"]
    try:
        parts = urlsplit(url)
        board = job.get("board") or ""
        gh = re.search(r"(?:gh_jid=|/jobs/|token=)(\d+)", url)
        if board.startswith("greenhouse:") and gh:
            body, _ = _get(f"https://boards-api.greenhouse.io/v1/boards/{quote(board[11:])}/jobs/{gh[1]}")
            text = to_text(json.loads(body).get("content"))
        elif parts.netloc.endswith("myworkdayjobs.com"):
            m = re.match(r"/(?:[a-z]{2}-[A-Z]{2}/)?([^/]+)(/job/.+)", parts.path)
            tenant = parts.netloc.split(".")[0]
            path = re.sub(r"/apply(/.*)?$", "", m[2])
            body, _ = _get(f"https://{parts.netloc}/wday/cxs/{tenant}/{m[1]}{path}")
            text = to_text(json.loads(body)["jobPostingInfo"]["jobDescription"])
        elif parts.netloc == "jobs.smartrecruiters.com":
            company, posting = parts.path.strip("/").split("/")[:2]
            body, _ = _get(f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{posting.split('-')[0]}")
            sections = json.loads(body)["jobAd"]["sections"]
            text = to_text("\n".join((s or {}).get("text") or "" for s in sections.values()))
        elif parts.netloc.endswith("oraclecloud.com") and "/job/" in parts.path:
            m = re.search(r"/sites/([^/]+)/(?:.*/)?job/([^/?]+)", parts.path)
            finder = quote(f'ById;Id="{m[2]}",siteNumber={m[1]}', safe=";=,")
            body, _ = _get(f"https://{parts.netloc}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
                           f"?expand=all&onlyData=true&finder={finder}")
            item = json.loads(body)["items"][0]
            text = to_text("\n".join(v for k, v in item.items() if isinstance(v, str) and k.startswith("External")))
        else:
            if parts.netloc in ("jobs.lever.co", "jobs.ashbyhq.com"):
                url = re.sub(r"/(apply|application)/?(\?.*)?$", "", url)
            body, final = _get(url)
            if urlsplit(final).netloc != parts.netloc and not job.get("followed"):
                return read_posting(dict(job, url=final, followed=True, board=job.get("board")))
            text = _page_text(body)
        return text if len(text) > 400 else ""
    except Exception:
        return ""


# ---------- rules ----------

YEAR = re.compile(r"\b20[2-3]\d\b")
GRAD = re.compile(r"(?<!under)graduat(?!e (?:student|degree|program|school|level|research))|class of|degree (?:completion|conferral)|"
                  r"(?:complet|obtain|receiv|earn|finish)\w* (?:\w+ ){0,5}degree", re.I)
OPEN_ENDED = re.compile(r"or later|or after|or beyond|and beyond|and later|or thereafter|no (?:earlier|sooner) than|onwards?|"
                        r"\bafter\b|at least one (?:more )?(?:semester|quarter|term|year)", re.I)
SOFT = re.compile(r"prefer|ideal|nice to have|bonus|a plus|desired|typically|encouraged|welcome to apply|(?:are|also) welcome|priority|primarily|exceptional undergrad", re.I)
ANY_YEAR = re.compile(
    r"all (?:class|academic|grade) (?:years|levels)|any (?:class|academic) (?:year|level|standing)|"
    r"\bfreshm[ae]n\b|\bfrosh\b|first[- ]year (?:student|undergrad|college|university)|1st[- ]year|"
    r"rising sophomores?|first[- ] (?:or|and|/) second[- ]year|underclassm[ae]n", re.I)
SOPHOMORE = re.compile(r"\bsophomores?\b|second[- ]year|second- or third|2nd[- ]year", re.I)
UPPER = re.compile(
    r"\b(?:rising |current |college |university )?(?:juniors?|seniors?)\b(?=\s*(?:or|and|/|,|&|\(|\)|\.|;|studying|enrolled|pursuing|who|in an?\b|standing|status|year|level|in college|undergrad|student|at an?\b|$))|"
    r"(?:junior|senior)[- ](?:standing|status|level student|year)|penultimate|final[- ]year|third[- ]year|3rd[- ]year|fourth[- ]year|"
    r"upperclassm[ae]n|complet\w* (?:at least |a minimum of )?(?:your |their )?(?:two|three|2|3|sophomore|junior|second|third) (?:full )?(?:academic )?years?|"
    r"complet\w* (?:your |their |the )?(?:sophomore|junior) year", re.I)
STUDENT = re.compile(r"student|studying|enrolled|pursuing|college|university|undergrad|degree|rising|standing|"
                     r"(?:sophomore|junior|senior|final|third|3rd|fourth|penultimate)[- ]year\b(?!-round)|penultimate|complet", re.I)
# "work with senior engineers" is about colleagues, not class year
COLLEAGUES = re.compile(r"\b(?:junior|senior)\b(?:[- ]level)?(?: (?:and|or|to) \w+)? (?:\w+ ){0,2}(?:engineers?|developers?|scientists?|"
                        r"leaders?|leadership|staff|management|managers?|executives?|stakeholders?|team|members?|analysts?|researchers?)\b", re.I)
UNDERGRAD = re.compile(r"bachelor|undergrad|\bB\.?\s?S\.?c?\b|\bB\.?A\.?\b|\bBS/MS\b|baccalaureate|four[- ]year|4[- ]year|associate'?s? degree", re.I)
GRADUATE = re.compile(r"master'?s|\bM\.?S\.?c?\b|\bMEng\b|ph\.?\s?d|doctora|graduate (?:student|degree|program|level)|\bMBA\b", re.I)
ENROLLED = re.compile(r"pursuing|enrolled|candidate|working towards?|student in|currently (?:in|completing)|must (?:have|be)|required", re.I)
ALREADY = re.compile(r"\bor (?:has |have |recently )?graduated", re.I)
EXPERIENCE = re.compile(r"\b([2-9])\+?(?:\s?[-–]\s?\d+)?\s?(?:years?|yrs?)(?: of)? (?:[\w/-]+ ){0,4}experience", re.I)
TWO_YEARS = re.compile(r"complet\w* (?:at least |a minimum of )?(?:of )?(?:the |your |their )?"
                       r"(?:two|three|2|3|second|third|2nd|3rd|sophomore|junior)(?: full)?(?: academic)? years?", re.I)
EARLY_TITLE = re.compile(r"freshm[ae]n|sophomore|first[- ]year|underclass|explore|\bSTEP\b|early insight|discovery program", re.I)


def sentences(text):
    text = re.sub(r"\b(Ph|B|M|S|A|D|e\.g|i\.e|U)\.(?=\s?\w)", r"\1", text)
    return [s.strip() for s in re.split(r"[\n\r•·;]+|(?<=[.!?])\s+", text) if s.strip()]


def graduation_years(sentence):
    """Years written close to a graduation word, so internship dates are not picked up."""
    found = []
    for m in GRAD.finditer(sentence):
        near = sentence[max(0, m.start() - 45): m.end() + 110]
        found += [int(y) for y in YEAR.findall(near)]
    return found


def assess(title, text, graduation_year, degrees=None):
    """Return (fits, reason, priority): priority 5 is a strong match, 3 is a long shot."""
    if degrees and not any(re.search(r"bachelor|associate|undergrad", d, re.I) for d in degrees):
        return False, "graduate degree only", 0
    if re.search(r"\b(master'?s?|MS|MBA|graduate) (?:\w+ )?(?:intern|student|co-?op)", title, re.I) \
            and not re.search(r"undergrad|bachelor|\bBS\b", title, re.I):
        return False, "graduate degree only", 0
    if re.search(r"\b(juniors?|rising seniors?)\b", title, re.I) and not re.search(r"sophomore|freshm|developer|engineer", title, re.I):
        return False, "for juniors or seniors", 0
    if EARLY_TITLE.search(title):
        return True, "Aimed at early college students", 5
    if not text:
        return True, "Requirements could not be checked", 3

    lines = sentences(text)
    welcomes = [s for s in lines if ANY_YEAR.search(s) and len(s) < 600]
    this_year = time.gmtime().tm_year
    windows = []
    for s in lines:
        if len(s) > 600 or not GRAD.search(s) or SOFT.search(s) or ALREADY.search(s):
            continue
        years = [y for y in graduation_years(s) if y >= this_year]
        if years:
            windows.append(max(years) if not OPEN_ENDED.search(s) else 9999)
    if welcomes:
        return True, "Open to first-years", 5
    if windows and max(windows) < graduation_year:
        return False, f"graduation by {max(windows)}", 0
    if any(len(s) < 600 and TWO_YEARS.search(s) and not SOFT.search(s) for s in lines):
        return False, "needs two or more years completed", 0
    graduate = [s for s in lines if len(s) < 600 and GRADUATE.search(s) and ENROLLED.search(s) and not SOFT.search(s) and not s.endswith("?")]
    if graduate and not any(UNDERGRAD.search(s) for s in lines):
        return False, "graduate degree only", 0
    if windows:
        return True, "Your graduation date fits", 5
    for s in lines:
        if len(s) < 600 and UPPER.search(s) and STUDENT.search(s) and not SOFT.search(s) and not COLLEAGUES.search(s):
            if not any(SOPHOMORE.search(x) for x in lines):
                return False, "for juniors or seniors", 0
    if any(SOPHOMORE.search(s) and STUDENT.search(s) for s in lines):
        return True, "Mentions sophomores, check the class year", 4
    if any(len(s) < 600 and SOFT.search(s) and STUDENT.search(s) and UPPER.search(s) for s in lines):
        return True, "Prefers older students", 3
    years = [int(m[1]) for s in lines if not SOFT.search(s) for m in [EXPERIENCE.search(s)] if m]
    if years:
        return True, f"Asks for {max(years)}+ years of experience", 3
    return True, "No class-year limit found", 4
