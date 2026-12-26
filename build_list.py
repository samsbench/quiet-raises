#!/usr/bin/env python3
"""Quiet Raises: a daily list of US companies that filed an SEC Form D and have no funding news yet,
published 14 days after the filing date.

  build_list.py                       publish the filing day that is exactly DELAY days old (daily run)
  build_list.py --backfill 7          publish the 7 filing days ending DELAY days ago (first run / catch-up)
  build_list.py --today 2026-12-24    pretend today is that date (UTC)
  build_list.py --fresh               ignore earlier output and re-check everything (with --backfill)

Writes, next to this script:
  data/published.csv   every row ever published (append-only archive)
  data/list.csv        rows from the last WINDOW published filing days, newest first
  data/list.md         the same as a Markdown table
  cache/               not committed: edgar.json (parsed filings, so a re-run doesn't refetch), excluded.csv (rows
                       dropped at the news check and the headline that dropped them), removed.txt (removal requests,
                       one CIK or SEC filing URL per line), last_run.json (filter counts of the last run)

Fields are public filing fields only: company name as filed, amount sold, total offering, industry group, state, filing
date, EDGAR link. No people, no phone numbers, no emails, no addresses.

Data source and pace: the EDGAR full-text search index, each filing's primary_doc.xml and data.sec.gov submissions JSON,
with a declared User-Agent (set SEC_USER_AGENT to your own), about 4 requests per second (SEC fair access asks <= 10).
Python 3 standard library only.

"No funding news yet" = a Google News RSS search for the company's filed name (suffix stripped) returns no headline that
contains the name AND a funding word (or a dollar amount), dated from 180 days before the first sale onward. Items
generated from the Form D itself or database pages (Tracxn, Dealroom "files for", FormDs, Fundz and similar) are
ignored. It is a name search: a company that announced under a different brand name passes. A failed news request
leaves the row out of that run (it is retried on the next run).
"""
import argparse, csv, datetime as dt, email.utils, http.client, json, os, pathlib, re, sys, time, urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

HERE = pathlib.Path(__file__).resolve().parent
DATA, CACHE = HERE / "data", HERE / "cache"
# Default = the maintainer's declared UA (public business contact). Anyone else running this sets their own:
# SEC_USER_AGENT="yourname you@example.com" python3 build_list.py   (the SEC answers 403 to a UA without an email)
UA = {"User-Agent": os.environ.get("SEC_USER_AGENT", "samsbench research sam@samsbench.com")}
PACK_URL = "https://samsbench.com/formd-pack/?via=quiet-raises"
DELAY = 14            # the list runs 14 days behind the filing date
WINDOW = 30           # list.csv / list.md show the last 30 filing days that have been published
CACHE_TTL_DAYS = 90   # prune edgar.json cache entries older than 90 days to prevent unbounded growth
EDGAR_GAP = 0.25      # seconds between SEC requests (~4/s)
NEWS_GAP = 2.0        # seconds between Google News requests
MIN_SOLD, MAX_SOLD = 1_000_000, 20_000_000
MAX_INVESTORS = 45
LATE_DAYS = 90        # first sale more than 90 days before filing = late filing, dropped
NEWS_LOOKBACK = 180   # funding headlines from 180 days before the first sale on drop the row (also catches a loud
                      # earlier round, so "no funding news" doesn't read wrong for a company in the news last summer)

US = set("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA "
         "RI SC SD TN TX UT VT VA WA WV WI WY DC".split())
TECH_HEALTH = {"Other Technology", "Computers", "Telecommunications", "Biotechnology", "Pharmaceuticals", "Health Care",
               "Other Health Care", "Hospitals and Physicians", "Health Insurance"}
OPERATING = TECH_HEALTH | {"Other", "Manufacturing", "Business Services", "Other Energy", "Energy Conservation",
                           "Environmental Services", "Retailing", "Agriculture", "Other Banking and Financial Services",
                           "Airlines and Airports", "Tourism and Travel Services", "Other Travel"}
# fund / vehicle words, plus words that in Dec 2026 test pulls were always film, real-estate, lending or club vehicles
BAD_NAME = (" LP", " L.P.", " FUND", " SPV", " PARTNERS", " VENTURES", " HOLDINGS", " TRUST", " CAPITAL", " INVESTORS",
            " ACQUISITION", " SERIES ", " LLC I", " LLC II", " FEEDER", " OFFSHORE", " MINES", " MINING", " OIL ", " GAS ",
            " PROPERTIES", " REALTY", " MANAGEMENT", " CO-INVEST", " COINVEST", " OPPORTUNITY", " PORTFOLIO",
            " FILM", " FILMS", " PRODUCTIONS", " PICTURES", " APARTMENTS", " HOTEL", " DST", " MORTGAGE", " LENDING",
            " CREDIT", " INCOME", " EQUITY", " ASSET", " ASSETS", " RESIDENTIAL", " HOMES", " LAND ", " ESTATE", " INVESTMENT",
            " INVESTMENTS", " CHURCH", " CLUB", " FINANCE", " FINANCIAL", " BANCORP", " BANK", " INSURANCE", " MEDICAL OFFICE")
SUFFIX = re.compile(r"[,\s]+(inc\.?|incorporated|corp\.?|corporation|co\.?|company|llc|l\.l\.c\.?|ltd\.?|limited|pbc|p\.b\.c\.?|"
                    r"holdings)$", re.I)
FUNDING = re.compile(r"(?:\$\s?\d[\d.,]*\s?(?:m|mn|million|k|b|bn|billion)\b)|\b(rais(e|es|ed|ing)|grant|fund(ing|ed)|seed|pre-seed|series [a-e]\b|financing|invest(s|ed|ment|ors?)|backed|"
                     r"backing|secur(es|ed)|clos(es|ed)|round|private placement|capital|\$\s?\d[\d.,]*\s?(m|mn|million|k|b)\b)", re.I)

# Publishers whose items are generated from the Form D or are database pages: not announcements
FORM_D_ECHO = {"tracxn", "crunchbase", "pitchbook", "cb insights", "fundz", "formds", "formds.com", "techannouncer",
               "startuphub.ai", "vcbeast", "alleywatch", "dealroom", "dealroom.co"}
ECHO_TITLE = re.compile(r"\bfiles? for\b|\bform d\b|funding rounds? & list of investors|daily funding report", re.I)

COLS = ["file_date", "company", "amount_sold_usd", "offering_total_usd", "industry", "state", "sec_filing_url",
        "news_checked_utc"]
EX_COLS = ["file_date", "company", "state", "reason", "headline", "headline_date", "news_checked_utc"]

_last = {"sec": 0.0, "news": 0.0}


def _wait(kind, gap):
    d = _last[kind] + gap - time.time()
    if d > 0:
        time.sleep(d)
    _last[kind] = time.time()


def get(url, kind="sec", tries=3):
    for i in range(tries):
        _wait(kind, EDGAR_GAP if kind == "sec" else NEWS_GAP)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if (e.code == 429 or e.code >= 500) and i < tries - 1:
                retry_after = e.headers.get("Retry-After") if e.headers else None
                delay = 5 * (i + 1)
                if retry_after and retry_after.strip().isdigit():
                    delay = min(30.0, max(1.0, float(retry_after.strip())))
                time.sleep(delay)
                continue
            raise
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))


def load_cache(today_iso=None):
    p = CACHE / "edgar.json"
    c = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"candidates": {}, "rejected": {}, "public": {}}
    c.setdefault("candidates", {})
    c.setdefault("rejected", {})
    c.setdefault("public", {})
    rej_day = c.setdefault("_rej_day", {})
    pub_day = c.setdefault("_pub_day", {})
    if today_iso:
        for k in c["rejected"]:
            rej_day.setdefault(k, today_iso)
        for k in c["public"]:
            pub_day.setdefault(k, today_iso)
    return c


def prune_cache(c, today, ttl_days=CACHE_TTL_DAYS):
    """Drop edgar.json cache entries older than ttl_days so cache never grows unbounded."""
    cutoff = (today - dt.timedelta(days=ttl_days)).isoformat()
    cands = c.get("candidates", {})
    for adsh in [k for k, v in cands.items() if (v.get("file_date") or "") < cutoff]:
        cands.pop(adsh, None)
    rej = c.get("rejected", {})
    rej_day = c.setdefault("_rej_day", {})
    for adsh in [k for k in rej if (rej_day.get(k) or "") < cutoff]:
        rej.pop(adsh, None)
        rej_day.pop(adsh, None)
    for adsh in [k for k in rej_day if k not in rej]:
        rej_day.pop(adsh, None)
    pub = c.get("public", {})
    pub_day = c.setdefault("_pub_day", {})
    for cik in [k for k in pub if (pub_day.get(k) or "") < cutoff]:
        pub.pop(cik, None)
        pub_day.pop(cik, None)
    for cik in [k for k in pub_day if k not in pub]:
        pub_day.pop(cik, None)


def _atomic_write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def save_cache(c):
    CACHE.mkdir(exist_ok=True)
    _atomic_write_text(CACHE / "edgar.json", json.dumps(c, separators=(",", ":")))


def index_hits(day):
    """All EDGAR full-text-search hits for forms=D filed on `day` (D and D/A both come back; D/A dropped later)."""
    hits = []
    for off in range(0, 5000, 100):
        d = json.loads(get(f"https://efts.sec.gov/LATEST/search-index?forms=D&dateRange=custom&startdt={day}&enddt={day}"
                           f"&from={off}&size=100"))
        b = d["hits"]["hits"]
        hits.extend(b)
        if not b or len(hits) >= d["hits"]["total"]["value"]:
            break
    return hits


def num(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return None


def parse_filing(cik, adsh):
    """Filing-level fields from primary_doc.xml, or (None, reason)."""
    root = ET.fromstring(get(f"https://www.sec.gov/Archives/edgar/data/{cik}/{adsh.replace('-', '')}/primary_doc.xml"))
    t = lambda p: (root.findtext(p) or "").strip()
    if t(".//isAmendment").lower() == "true":
        return None, "amendment"
    ind = t(".//industryGroupType")
    if ind not in OPERATING:
        return None, f"industry:{ind or 'none'}"
    name = t(".//primaryIssuer/entityName") or t(".//entityName")
    if any(w in " " + name.upper() + " " for w in BAD_NAME):
        return None, "fund/vehicle name"
    etype = t(".//primaryIssuer/entityType")
    if etype not in ("Corporation", "Limited Liability Company"):
        return None, f"entity:{etype or 'none'}"
    if etype == "Limited Liability Company" and ind not in TECH_HEALTH:
        return None, "LLC outside tech/health"
    state = t(".//primaryIssuer/issuerAddress/stateOrCountry") or t(".//issuerAddress/stateOrCountry")
    if state not in US:
        return None, "non-US"
    sold = num(t(".//totalAmountSold")) or 0
    if not (MIN_SOLD <= sold <= MAX_SOLD):
        return None, "amount out of range"
    inv = num(t(".//totalNumberAlreadyInvested")) or 0
    if inv > MAX_INVESTORS:
        return None, "many investors"
    secs = [e.tag for e in root.findall(".//typesOfSecuritiesOffered/*") if (e.text or "").strip().lower() == "true"]
    if secs and set(secs) <= {"isOptionToAcquireType", "isSecurityToBeAcquiredType"}:
        return None, "options/warrants only"
    off_raw = t(".//totalOfferingAmount")
    return {"cik": cik, "adsh": adsh, "company": name, "industry": ind, "state": state, "sold": sold,
            "offering": "indefinite" if off_raw.lower() == "indefinite" else (num(off_raw) or ""),
            "first_sale": t(".//dateOfFirstSale/value"),
            "sec_url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{adsh.replace('-', '')}/xslFormDX01/primary_doc.xml"}, ""


def is_public(cik, cache, seen_day=None):
    """True when data.sec.gov lists a ticker or exchange for the CIK (a listed company, not a startup)."""
    if cik not in cache["public"]:
        sub = json.loads(get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json"))
        cache["public"][cik] = bool(sub.get("tickers") or sub.get("exchanges"))
        if seen_day:
            cache.setdefault("_pub_day", {})[cik] = seen_day
    return cache["public"][cik]


def clean_name(name):
    n = name.strip().rstrip(".")
    for _ in range(3):
        n2 = SUFFIX.sub("", n).strip().rstrip(",")
        if n2 == n or len(n2) < 3:
            break
        n = n2
    return n


def news_check(row):
    """(found_headline, date) for the first funding headline naming the company, ("", "") if none. Raises on a failed read."""
    name = clean_name(row["company"])
    q = f'"{name}" (raises OR raised OR funding OR seed OR "Series A" OR financing OR investment OR backed)'
    u = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"})
    x = ET.fromstring(get(u, kind="news"))
    since = None
    if row.get("first_sale"):
        try:
            since = dt.date.fromisoformat(row["first_sale"]) - dt.timedelta(days=NEWS_LOOKBACK)
        except ValueError:
            pass
    since = since or (dt.date.fromisoformat(row["file_date"]) - dt.timedelta(days=NEWS_LOOKBACK + 30))
    pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(name) + r"(?![A-Za-z0-9])", re.I)
    for it in x.iter("item"):
        title = (it.findtext("title") or "").strip()
        try:
            d = email.utils.parsedate_to_datetime(it.findtext("pubDate") or "").date()
        except (TypeError, ValueError):
            d = None
        if d and d < since:
            continue
        head, _, pub = title.rpartition(" - ")   # "Headline - Publisher"
        head = head or title
        if pub.strip().lower() in FORM_D_ECHO or ECHO_TITLE.search(head):
            continue   # listings generated from the Form D itself or database pages are not announcements
        if pat.search(head) and FUNDING.search(head):
            return title, (d.isoformat() if d else "")
    return "", ""


def candidates_for_day(day, cache, stats):
    out = []
    seen_cik = set()
    for h in index_hits(day):
        s = h["_source"]
        if s.get("form") != "D":
            stats["amendment(index)"] = stats.get("amendment(index)", 0) + 1
            continue
        cik, adsh = str(int(s["ciks"][0])), s["adsh"]
        if cik in seen_cik:
            continue
        seen_cik.add(cik)
        names = " ".join(s.get("display_names", [])).upper()
        if any(w in " " + names + " " for w in BAD_NAME):
            stats["fund/vehicle name(index)"] = stats.get("fund/vehicle name(index)", 0) + 1
            continue
        if adsh in cache["rejected"]:
            r = cache["rejected"][adsh]
        elif adsh in cache["candidates"]:
            r = ""
        else:
            try:
                row, r = parse_filing(cik, adsh)
            except Exception as e:   # a filing we can't read is skipped this run, not cached
                stats["xml error"] = stats.get("xml error", 0) + 1
                print(f"  xml error {adsh}: {e}", file=sys.stderr)
                continue
            if row:
                row["file_date"] = s.get("file_date") or day
                cache["candidates"][adsh] = row
            else:
                cache["rejected"][adsh] = r
                cache.setdefault("_rej_day", {})[adsh] = s.get("file_date") or day
        if r:
            key = r.split(":")[0]
            stats[key] = stats.get(key, 0) + 1
            continue
        row = cache["candidates"][adsh]
        fs = row.get("first_sale")
        if fs:
            try:
                if (dt.date.fromisoformat(row["file_date"]) - dt.date.fromisoformat(fs)).days > LATE_DAYS:
                    stats["late filing"] = stats.get("late filing", 0) + 1
                    continue
            except ValueError:
                pass
        try:
            if is_public(cik, cache, seen_day=row.get("file_date") or day):
                stats["public company"] = stats.get("public company", 0) + 1
                continue
        except Exception as e:
            stats["submissions error"] = stats.get("submissions error", 0) + 1
            print(f"  submissions error {cik}: {e}", file=sys.stderr)
            continue
        out.append(row)
    return out


def read_csv(p, cols):
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(p, cols, rows):
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n", extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        tmp.replace(p)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def money(v):
    if v in ("", None):
        return ""
    if v == "indefinite":
        return "indefinite"
    v = int(v)
    return f"${v / 1e6:.2f}M" if v >= 1_000_000 else f"${v / 1e3:.0f}K"


def write_md(rows, today, days_published):
    lines = [
        "# Quiet Raises: US Form D filings with no funding news yet",
        "",
        f"Updated {today} (UTC). Filings from {days_published[0]} to {days_published[-1]}, {len(rows)} companies. "
        f"Published {DELAY} days after the filing date.",
        "",
        "Source: SEC EDGAR Form D filings (public record). \"No funding news\" means an automated Google News search for the "
        "company's filed name found no funding headline on the check date. It can miss announcements made under a brand name. "
        "Not investment advice. Not affiliated with the SEC.",
        "",
        "| Filed | Company (as filed) | Sold | Offering | Industry | State | SEC filing |",
        "|---|---|---:|---:|---|---|---|",
    ]
    for r in rows:
        company = r["company"].replace("|", "/")
        lines.append(f"| {r['file_date']} | {company} | {money(r['amount_sold_usd'])} | {money(r['offering_total_usd'])} | "
                     f"{r['industry']} | {r['state']} | [EDGAR]({r['sec_filing_url']}) |")
    lines += ["", "Columns, filters and method: see README.md. To have a company removed from this list, open an issue or "
              "email sam@samsbench.com (the filing itself stays public on EDGAR).", "",
              f"Need raises under {DELAY} days old? The $149 one-time Fresh Form D Pack delivers <{DELAY}-day unannounced raises "
              f"with matched websites, verified public contacts (no personal emails), a per-company press check, and an instant "
              f"5-row sample CSV download: {PACK_URL}", ""]
    _atomic_write_text(DATA / "list.md", "\n".join(lines))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--today", default=dt.datetime.now(dt.timezone.utc).date().isoformat())
    ap.add_argument("--backfill", type=int, default=1, help="number of filing days to publish, ending DELAY days ago")
    ap.add_argument("--fresh", action="store_true", help="ignore earlier published/excluded rows and re-check everything")
    a = ap.parse_args()
    today = dt.date.fromisoformat(a.today)
    last = today - dt.timedelta(days=DELAY)
    days = [(last - dt.timedelta(days=i)).isoformat() for i in range(a.backfill - 1, -1, -1)]
    DATA.mkdir(exist_ok=True)
    CACHE.mkdir(exist_ok=True)
    published = [] if a.fresh else read_csv(DATA / "published.csv", COLS)
    excluded = [] if a.fresh else read_csv(CACHE / "excluded.csv", EX_COLS)
    # removal requests (README "Removal"): one CIK or SEC filing URL per line; kept in cache/, never committed
    rp = CACHE / "removed.txt"
    removed = {l.strip() for l in rp.read_text().splitlines() if l.strip() and not l.startswith("#")} if rp.exists() else set()
    gone = lambda url: url in removed or (re.search(r"/data/(\d+)/", url) or [None, None])[1] in removed
    published = [r for r in published if not gone(r["sec_filing_url"])]
    have = {r["sec_filing_url"] for r in published} | {r.get("sec_filing_url", "") for r in excluded}
    cache = load_cache(today.isoformat())
    prune_cache(cache, today)
    report = {"today": today.isoformat(), "days": {}}
    for day in days:
        stats = {}
        cands = candidates_for_day(day, cache, stats)
        prune_cache(cache, today)
        save_cache(cache)
        new, dropped, retry = [], [], []
        for row in cands:
            if row["sec_url"] in have or gone(row["sec_url"]):
                continue
            try:
                head, hdate = news_check(row)
            except Exception as e:
                retry.append(row["company"])
                print(f"  news check failed for {row['company']}: {e} (not published this run)", file=sys.stderr)
                continue
            rec = {"file_date": row["file_date"], "company": row["company"], "amount_sold_usd": row["sold"],
                   "offering_total_usd": row["offering"], "industry": row["industry"], "state": row["state"],
                   "sec_filing_url": row["sec_url"], "news_checked_utc": today.isoformat()}
            if head:
                dropped.append({**rec, "reason": "funding headline names the company", "headline": head,
                                "headline_date": hdate})
            else:
                new.append(rec)
        published += sorted(new, key=lambda r: -int(r["amount_sold_usd"]))
        excluded += dropped
        stats.update({"candidates": len(cands), "published": len(new), "news found (dropped)": len(dropped),
                      "news check failed (retry next run)": len(retry)})
        report["days"][day] = stats
        print(day, json.dumps(stats))
    write_csv(DATA / "published.csv", COLS, published)
    write_csv(CACHE / "excluded.csv", EX_COLS + ["sec_filing_url"], excluded)
    pub_days = sorted({r["file_date"] for r in published})[-WINDOW:]
    rows = sorted([r for r in published if r["file_date"] in pub_days],
                  key=lambda r: (r["file_date"], int(r["amount_sold_usd"])), reverse=True)
    write_csv(DATA / "list.csv", COLS, rows)
    if pub_days:
        write_md(rows, today.isoformat(), pub_days)
    report["list_rows"] = len(rows)
    _atomic_write_text(CACHE / "last_run.json", json.dumps(report, indent=1))
    print(f"list.csv: {len(rows)} rows, filing days {pub_days[0] if pub_days else '-'} .. {pub_days[-1] if pub_days else '-'}")


if __name__ == "__main__":
    main()
