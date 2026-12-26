# Quiet Raises

A free, daily, open list of US companies that filed an SEC Form D (they sold shares or notes in a private round)
where an automated news search found no funding news yet. The script that builds it is in this repo.

**The list: [data/list.md](data/list.md)** (CSV: [data/list.csv](data/list.csv), every row ever published:
[data/published.csv](data/published.csv))

The list runs **14 days behind** the SEC filing date. A filing from Dec 10 shows up here on Dec 24.

> **Need raises under 14 days old?** This free repo lags 14 days and includes public filing fields only. The **$149 one-time Fresh Form D Pack** delivers **<14-day unannounced raises** matched to each company's real brand and website, **verified public contacts** (no personal email addresses), and a per-company press check — plus an **instant 5-row sample CSV download** right on the page so you can inspect all 21 columns before buying: **[samsbench.com/formd-pack](https://samsbench.com/formd-pack/?via=quiet-raises)**

## What is in each row

| Column | What it is | Where it comes from |
|---|---|---|
| `file_date` | date the Form D was filed | EDGAR |
| `company` | company name exactly as filed (legal name, not always the brand) | Form D, issuer name |
| `amount_sold_usd` | amount sold so far, as reported | Form D, total amount sold |
| `offering_total_usd` | total offering size, or `indefinite` | Form D, total offering amount |
| `industry` | industry group the company ticked | Form D, industry group |
| `state` | state of the issuer's address | Form D, issuer address |
| `sec_filing_url` | link to the filing on sec.gov | EDGAR |
| `news_checked_utc` | the day the news search ran | this script |

No people, no phone numbers, no email addresses, no street addresses. Every field is on the public filing; click the
EDGAR link to check any row.

## Which filings make the list

- Original Form D only (amendments are skipped), issuer address in a US state or DC.
- $1M to $20M reported as sold, 45 investors or fewer.
- Operating companies only: pooled funds, real estate, banking, insurance, oil and gas, mining, construction and
  restaurant filings are skipped, and so are names that read like funds or vehicles (LP, Fund, SPV, Capital, Holdings,
  Properties, Film, and so on). LLCs are kept only in tech and health.
- Filings that offer only options or warrants are skipped.
- Companies with a stock ticker on EDGAR are skipped.
- Late filings are skipped: first sale more than 90 days before the filing date.
- **No funding news found:** the company's filed name (with Inc./Corp./LLC removed) is searched on Google News together
  with funding words. If any headline from 180 days before the first sale onward contains the name and a funding word
  or a dollar amount (raises, seed, Series A, financing, grant, "$3M", and so on), the row is dropped. Pages generated
  from the Form D itself or from funding databases (Tracxn, Crunchbase, PitchBook, Dealroom "files for", FormDs, Fundz
  and similar) don't count as news. If the search fails, the row waits for the next run.

## Limits, plainly

- It is a name search. A company that announced under a brand name different from its legal name will slip through.
  So "no funding news found" is not proof that nobody announced it.
- A company can announce after the check date. The `news_checked_utc` column says when the check ran.
- Short or common-word names can match unrelated headlines, which drops real rows. The list leans toward leaving rows
  out.
- The filters drop most real-estate and fund vehicles, not all of them. Some rows will still be holding or project
  companies.
- Amounts are what the company reported. Part of an amount is sometimes converted notes or SAFEs; the filing says so
  in its notes.
- Several sites already turn Form D filings into pages. This repo is just a clean daily CSV with the method in the open.

## Update schedule

The script runs once a day around 15:10 UTC and adds the filing day from 14 days earlier. EDGAR takes no filings on
weekends and federal holidays, so some days add nothing and there is no commit. `list.csv` shows the last 30 filing
days; `published.csv` keeps everything.

## Run it yourself

```bash
SEC_USER_AGENT="your-name you@example.com" python3 build_list.py --backfill 7
```

Python 3 standard library only, no API keys. The SEC asks for a User-Agent with a contact email and at most 10 requests
per second; the script sends about 4. Please set your own User-Agent instead of the default. Output goes to `data/`,
working files to `cache/` (not committed).

## Why 14 days

This free repo stays 14 days behind the SEC filing date and carries public filing fields only. If you need fresh leads
before announcements hit the press, the paid **$149 one-time Fresh Form D Pack** delivers **<14-day unannounced raises**
with no delay, each matched to the company's real brand and website, the people listed on the filing, **verified public
contacts** (no personal emails), and a per-company press check (what was searched and when). You can grab an **instant
5-row sample CSV download** (all 21 columns) right on the page before buying:
**[samsbench.com/formd-pack](https://samsbench.com/formd-pack/?via=quiet-raises)**.

## Removal

The filings are public records on sec.gov and stay there. If you run one of these companies and want it off this list,
open an issue or email sam@samsbench.com and it will be removed from the next update.

## Source and license

Data: SEC EDGAR Form D filings. The SEC says EDGAR public filing content is free to access and reuse. This project is
not affiliated with or endorsed by the SEC. Nothing here is investment advice.

Code and list: [MIT](LICENSE).
