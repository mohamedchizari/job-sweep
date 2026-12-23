# Job sweep: open roles, read from employers' own applicant tracking systems

Command-line tools that list an employer's open roles from the list endpoint of its applicant
tracking system (ATS), then keep the roles whose own text passes three checks: the published pay
band, the location and the clearance wording. Read-only. Nothing here applies, submits or contacts
anyone.

It was built for one job search and is published with that search taken out. The pay floor, the
home places, the title lane, the clearance choice and the employers are settings, and the settings
file in this repository holds made-up values.

## Three rules the code keeps

1. **The list endpoint is the truth about what is open.** A detail page can keep rendering after a
   requisition closes. A row exists only because the employer's list returned it in this run.
2. **The published band is the level gate, not the title.** A filter on level words in the title
   hides every role whose title carries none. `--delta` shows the difference on your own run, and
   `docs/DESIGN.md` has a measured case.
3. **A wall is a finding.** A refused list call, a bot check, a list that stops short of its own
   total, detail pages that fail, a site whose robots.txt rules it out: each is written under WALLS
   in the run's output, with a count where there is one. `docs/DESIGN.md` lists what the notes
   cover and what they cannot see.

## Quick start

```
pip install requests
cp config.example.json config.json
python3 job_scanner.py --discover careers.example.com
python3 job_scanner.py --config config.json --lane --out roles.csv
python3 posting_census.py roles.csv --out census.csv --save-dir postings
```

`config.example.json` names no real employer, so copying it is not enough: replace every value in
`config.json`. Run unedited, the copy sends requests to the placeholder names. `--discover` reads a careers page and prints the ATS fingerprints it finds in the HTML; for
Greenhouse, Lever, Ashby, Workday, iCIMS and Avature the fingerprint is the value to enter as
`spec`. `config.json` is git-ignored, and so are `results/`, `postings/` and every `.csv`.

The tests need no settings of your own and no route to any job site:

```
bash tests/run_all.sh
python3 tests/mutate.py      # optional, a quarter of an hour or more: are the tests able to fail?
```

## Settings

One JSON file. A required key that is missing, an unknown key at any level, or a value of the
wrong type in a key the tools read stops the run and names the key. The optional keys have the
defaults given here, and an optional key set to `null` counts as left out. `about` is free text
and is not read.

| key | what it sets |
|---|---|
| `pay_floor` | Dollars per year. A posting whose band tops out under it is dropped. A posting with no band passes. |
| `metro.places` | The places that count as home. Each entry is a regular-expression fragment matched as a whole word, case-insensitive. List the nearest first: when a posting gives one pay range per place, the range read is the one labelled with the first listed place that labels a range (the lower top if that place labels two). |
| `metro.accept_remote` | Optional, default `true`: a remote posting counts as home unless it names a place on the foreign list and no home-country mark. `false`: only a listed place counts. When `true`, a posting filed under a place in the home country whose title or text says the role is remote also counts as remote (`docs/DESIGN.md` section 4). |
| `metro.remote_wording` | Optional, none by default. Wording in a posting's text that says the role is remote, for employers whose own wording the built-in forms miss. Matched as whole words in any case, and taken as it stands. |
| `metro.home_country`, `metro.foreign_places` | Optional. They replace the built-in word lists used to judge a remote posting. Home-country marks are matched with case as written ("US" is a mark, the word "us" is not); the foreign list in any case. |
| `lane_titles` | Title fragments. They decide which detail pages are read (see `--lane` below). |
| `junior_titles` | Optional. Replaces the built-in list of titles dropped whatever the band says. |
| `clearance.when_active_required` | `"drop"` or `"keep"` for a posting that asks for a clearance already held. `"keep"` writes it to the output with its verdict. `"drop"` leaves it out of every output file, and the run prints how many passed every other gate and were left out. |
| `title_gate` | Optional `pass` and `fail` word lists. Used only by `--delta`, never to filter. |
| `employers` | Name to `{"ats": kind, "spec": text}`. The kinds are listed below. |
| `candidates` | Optional. The same shape. Run only with `--candidates`: routes you have not yet seen answer. |
| `weekly` | Optional `canary_url` and `second_pass_only` for `weekly_run.py`. The first pass runs without `--lane`, so a Workday, Oracle or sitemap employer yields rows only if it is named in `second_pass_only`. |

A two-letter state code in `metro.places` also matches ordinary words in a pay line: "or" and "in"
are state codes. Add one only if you accept that.

`--lane`: some lists carry no description, so the band and the clearance wording need one more
request per posting. Workday, Oracle and plain sitemaps are read that far only with `--lane`, and only for
titles in the lane (a sitemap URL with no title in it has its page read for the title first); without it their rows are counted in the enumeration and cannot pass. iCIMS and
Avature read every row's detail without `--lane`, and Eightfold the detail of every row that names
a home place or a remote word or whose title says remote; with it they read lane titles only. The SuccessFactors feed reads lane titles only, with or without the
flag.

## Files

| file | what it does |
|---|---|
| `job_scanner.py` | The sweep: one adapter per ATS, the gates, `roles.csv`, the WALLS list, `--delta`, `--discover`, `--probe`. |
| `sweep_settings.py` | Loads and checks the settings file. |
| `held_clearance.py` | Decides `ACTIVE REQUIRED` on its own, keeping by default: a posting is dropped only on plain held wording (active, current, must hold, "cleared candidates only", "we cannot sponsor a clearance", a level required with no offer to obtain it). See docs/DESIGN.md, section 5. |
| `clearance_rule.py` | The clearance verdict's first reader, one pure function: labelled fields ("Must Currently Possess: None ... Must Be Able to Obtain: Secret" is `OBTAINABLE`), a required interim clearance (`ACTIVE REQUIRED`), "clearable" (`OBTAINABLE`); everything else goes to the regex reading in `job_scanner.py`. |
| `posting_census.py` | Second pass. Fetches each kept posting, saves its text, and quotes the clearance line, the pay line and the years-of-experience lines. |
| `weekly_run.py` | Canary, sweep, and a delta against the previous run: walls, new roles, closed roles. |
| `config.example.json` | Made-up settings to copy. |
| `tests/` | Five offline test files and `run_all.sh`. `mutate.py` breaks rules of the code one at a time and expects the tests to fail. |
| `docs/DESIGN.md` | How each gate decides, what each adapter cannot see, and how this version was checked. |

## ATS kinds

`spec` is what the adapter needs to find the board.

| kind | spec | how it reads |
|---|---|---|
| `greenhouse` | board token | One list call. Pay comes from one more call per job, made for rows that name a home place or a remote word, or whose title or text says remote. |
| `lever` | company slug | Paged list. |
| `ashby` | board name | One list call with compensation. |
| `workday` | `tenant\|wd5\|SiteName` | Paged POST, 20 rows a page. The description is on a detail endpoint. |
| `icims` | subdomain | The public sitemap, then JSON-LD on each job page. |
| `eightfold` | `host\|domain.com` | The search API, then a detail call for rows that name a home place or a remote word, or whose title says remote. |
| `phenom_widget` | careers base URL | The site's own search POST. |
| `avature` | slug or base URL | HTML result pages, then each job page: its JSON-LD, or its text when it has none. A board that links `FolderDetail` pages instead of `JobDetail` pages is read too. |
| `successfactors_rss` | careers host | The site's RSS feed, then the job page for lane titles. |
| `amazon` | `category\|query` | amazon.jobs search JSON, United States, up to 10,000 rows. |
| `jibe` | careers host or base URL | The site's job list JSON, 100 rows a page, with each job's full description. |
| `oracle` | `host\|siteNumber` | Oracle Recruiting Cloud's public list, then a detail call for lane titles. Its paging, lane filter and `--cap` have no offline test yet. |
| `sitemap` | sitemap URL | A jobs sitemap. The title comes from the URL: `/<title-slug>/<id>/`, Workday's `/job/<place>/<Title-Slug>_<req>`, the `/job/<req>/<Title-Slug>` of some Phenom sites and six more shapes (`_sitemap_slug_row`); a `jobdetails?id=<req>` URL, or a `/jobs/<req>` URL whose req is one to four letters, an optional dash and four or more digits, carries none, and with `--lane` its page is read for it. A posting listed under several locale paths is read once. Then the job page for lane titles: its JSON-LD, or a Phenom page's own data when it has none. |
| `unknown`, `unsupported`, `offlimits` | a note | Never fetched. The note is written under WALLS on every run, whatever `--only` and `--candidates` say. |

## Before you add an employer

The scanner does not read robots.txt or a site's terms for you. Read both. If the careers pages
are disallowed, enter the employer as `offlimits` with the reason: the run then records the wall
and never sends a request. When a site answers with a bot check or a client-fingerprint block, the
adapter reports the status as a wall and stops. It does not try to get around it.

Every request carries one User-Agent, a browser-style token followed by the tool's name
(`job_scanner/2.0`), and an Accept header. Four calls send an Accept header with no JSON type:
the HTML pages read by `--discover` and by the Phenom route, the Phenom search call, and the
SuccessFactors feed. Every other list call and job-page read sends one that includes JSON: iCIMS served
the job page to that header and a wrapper page without it, when this was written.

Inside a paged list, and inside a run of detail reads, requests are at least 0.4 seconds apart.
There is no pause between a list call and the first detail read, between one employer and the
next, or before three retries: the Workday site-name probe, the Lever second host, and the Phenom
search-page paths. The
only POSTs are the Workday list call and the Phenom search call, which are the calls those sites'
own pages make.

## Limits

- The gates read text with patterns. They miss phrasings they were not written for. The clearance
  verdict keeps a posting unless its wording plainly asks for a clearance already held, so some postings
  that need one are kept (a bare "TS/SCI clearance" in a list, for one). The sweep's
  clearance verdict reads "Top Secret clearance required" as `ACTIVE REQUIRED`, "Ability to obtain
  a Secret clearance is required" or "Secret clearance required within 90 days of hire" as
  `OBTAINABLE`, and "No active clearance is required" or "A Top Secret clearance is not required" as
  `NONE STATED`, and the labelled fields "Clearance Level Must Currently Possess: None ... Must Be Able to
  Obtain: Secret" as `OBTAINABLE` (`clearance_rule.py`), but other phrasings can still be misclassified (docs/DESIGN.md, section 5 and its
  limits). `posting_census.py` also uses pattern matching and is evidence for a person to check,
  not a definitive eligibility decision.
- A posting with no published band passes the pay gate. On boards that print no bands the sweep is
  a list to read, not a shortlist.
- `posting_census.py` accepts only credential-free HTTP(S) URLs that resolve to public IPs for
  generic posting-page reads, and it does not follow redirects. Use a trusted roles CSV; DNS is
  resolved again by the HTTP client after validation, so a hostile DNS rebinding attack is not
  prevented by this check.
- A range is skipped as "not a salary" when the words just before it say bonus, equity, relocation
  and the like. A real salary introduced as "salary plus bonus: $X - $Y" is skipped too, and the
  posting then counts as having no band.
- The scanner reads a text range in two forms: `$150,000 - $180,000` (a dash or "to" between two
  full figures; the second dollar sign may be missing), and "from $X ... up to $Y". The first
  form may carry "USD" after its first figure, and then after its second too (`$150,000 USD -
  $180,000 USD`); written that way, the second figure needs its dollar sign. "$150K - $180K",
  "$150,000/yr - $180,000/yr" and "between $150,000 and $180,000" are not read, and such a
  posting counts as having no band.
- A range with "USD" after its first figure is read as the same words without "USD" would be.
  So a dollar range that is not pay ("budgets of $50,000 USD - $90,000 USD", or a bonus line
  that the not-a-salary rule above does not catch) is now taken for a band, as the same words
  without "USD" always were. That can cost a posting its right band, or drop it: the range that
  is not pay can be picked over the salary range in the same text, and over the band in the
  page's structured data when its words name a home place or remote; and a posting that was
  listed with no band can fall under the pay floor. `docs/DESIGN.md` section 12 lists the forms.
- Bands are read in US dollars, and the place logic assumes a United States home. The built-in
  word lists are blunt: "mexico" rejects "Remote - New Mexico" and keeps the title "Controller,
  New Mexico (Remote)" from counting as remote, "assistant" drops "Assistant Controller", and the
  foreign list is short, so "Remote - Portugal" passes as a home posting.
- A Workday tenant answers at most 2,000 postings to one query. When a tenant reports 2,000
  or more and every page of that list answered, the scanner asks the same query again once per
  value of one facet (and, for a value that is capped as well, once per value of a second facet,
  no deeper). That employer's note then gives the postings held beside the facet's own count, or
  says the list is longer when no facet can be used. The scanner cannot see a posting that has no
  value for that facet and was not among the first 2,000, so the note never calls the list
  complete. It says the list may still be longer when the two numbers differ, another usable
  facet counts more, a slice is still capped, or the split's bound is reached (no further query
  once its queries have returned 6,000 postings). A slice that is refused or fails ends the
  split: it is named in the note and no further query is sent. A list that reports no total is
  read to 2,000 rows at most; one that reaches that is flagged as stopped and not split.
- Avature stops at 200 pages (twelve jobs to a page on a `JobDetail` board; on a `FolderDetail`
  board a page is the step the scanner works out from the board's first page, see
  `docs/DESIGN.md` section 7), Eightfold at 5,000 rows,
  amazon.jobs at 10,000, and Phenom's main paging at 5,000 (its per-category fallback has no
  bound); a sitemap reads at most 2,000 pages for their titles and stops after three refusals in
  a row. Each of these stops is flagged in that employer's note, and so is a
  Workday, Eightfold or amazon.jobs list that ends short of the total the service reported.
- Routes change. An adapter that answered when this was written can be refused tomorrow, and the
  run will say so.

## Credits

Several routes were written against the source of
[ats-scrapers](https://github.com/kalil0321/ats-scrapers) 0.3.0 (MIT), and the Phenom request body
follows it closely. `THIRD_PARTY_NOTICES.md` lists the parts and carries its license.

## License

MIT. See `LICENSE`. Written by Mohamed Chizari, Seven Sky Consulting.
