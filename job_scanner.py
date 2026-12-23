#!/usr/bin/env python3
"""
job_scanner.py - enumerate employers' open roles by applicant tracking system (ATS), not by search.

Each employer is read from the list endpoint of its own ATS, and each row is then gated on what
the posting itself publishes: the pay band, the location and the clearance wording.

  Greenhouse  the list call has no salary; /jobs/{id}?pay_transparency=true returns it per job.
  Lever       `skip` + `limit` page the list. An unpaged call truncates it.
  Ashby       ?includeCompensation=true; the band is read from the structured components.
  Workday     POST only, at most 20 rows a page (a larger limit is refused with HTTP 400); the
              description is on the detail endpoint.
  iCIMS       {sub}.icims.com/sitemap.xml is public, and detail pages carry schema.org
              JobPosting JSON-LD.
  Eightfold   /api/pcsx/search, with the employer's registered domain; the description is on a
              detail endpoint.
  Phenom      the site's own search call, POST /widgets.
  Jibe        iCIMS Attract career sites: GET /api/jobs?page=N&limit=100, with totalCount.
  Oracle      Recruiting Cloud's public list; the description is on a detail endpoint.
  Avature     HTML only, but enumerable: /careers/SearchJobs/?jobOffset=N (or ?folderOffset=N)
  JSON-LD     one extractor for any site that emits schema.org JobPosting.
  Liveness    the LIST endpoint is truth. A detail page that still renders is NOT evidence a
              requisition is open.

Settings (pay floor, home places, title lane, clearance choice, employers) are read from a JSON
file: see sweep_settings.py and config.example.json. Read-only: public endpoints, GET and the two
search POSTs the sites' own pages make. It never applies, submits or contacts anyone.

  pip install requests
  python3 job_scanner.py --config config.json --only name1,name2
  python3 job_scanner.py --config config.json --candidates --lane --cap 0
  python3 job_scanner.py --discover careers.example.com
"""

import argparse, csv, html, json, re, sys, time
from urllib.parse import unquote
from datetime import datetime, timezone, date

try:
    import requests
except ImportError:
    sys.exit("pip install requests")

import sweep_settings
import clearance_rule
import held_clearance

UA = dict(sweep_settings.HEADERS)
TIMEOUT = 25
PAUSE = 0.4

# ---------------------------------------------------------------- SETTINGS
# The pay floor, the home places, the title lane, the clearance choice and the employers come from
# the settings file (sweep_settings.py). What stays in this file is how each ATS is read.

S = None   # the loaded sweep_settings.Settings; set by configure()

def configure(settings):
    """Install the settings every gate and adapter reads. main() calls it; the tests call it directly."""
    global S
    S = settings
    return settings

# ---------------------------------------------------------------- GATES


# Two readings of a posting's clearance wording. ACTIVE: it asks for a clearance already held.
# OBTAIN: it speaks of obtaining one, or of public trust, suitability or citizenship.
CLR_ACTIVE = re.compile(r"\b(active|current(ly)?\s+(hold|possess)|must\s+(currently\s+)?"
                        r"(hold|possess)|existing)\b[^.]{0,90}?\b(clearance|ts/sci|"
                        r"top secret|secret|polygraph)\b"
                        r"|\b(ts/sci|top secret)\b[^.]{0,50}?\bpolygraph\b"
                        r"|\bcurrent\s+(?:ts/sci|top secret|secret|(?:security\s+)?clearance)\b", re.I)
CLR_OBTAIN = re.compile(r"\b(ability to obtain|able to obtain|eligib\w+ to obtain|have or obtain(?=[^.;<>\n]{0,100}?\b(?:clearances?\s*(?:\(s\))?\s*:|security\s+clearances?\b|top\s+secret\s+(?:clearance|/\s*sci)|secret\s+clearance|ts\s*/\s*sci\b))|"
                        r"obtain and maintain|public trust|suitability|clearance[^.]{0,20}"
                        r"preferred|u\.?s\.?\s+citizen|(?:clearance|ts/sci|secret)\s+eligib\w*|(?:clearance|ts/sci|secret|poly(?:graph)?)\s+(?:is\s+)?(?:required|needed)(?:\s+(?:for|in)\s+(?:this|the)\s+(?:position|role|job))?\s*[:?]\s*(?:no|none|not)\s*-?\s*"
                        r"(?-i:at\s+(?:hire|start)|initially|until)\b)", re.I)
# Wording that says a clearance is NOT asked for. It is cut from the text before the ACTIVE tests run, so
# "A Top Secret clearance is not required", "No Secret clearance is required", "No TS/SCI required" or the
# labelled field "Secret Clearance Required: No" is not read as a requirement; nor is a current clearance that
# is only preferred, a plus, encouraged or given preference ("Current TS/SCI a plus."). TS/SCI and Top Secret count
# without the word "clearance" (a bare "Secret" is never read as a level). The gap never crosses a comma,
# a semicolon, a question or exclamation mark, "but", or another "required"/"needed"/"necessary", so a later
# clause keeps its own requirement: "Active Secret clearance required, relocation not required" and "TS/SCI
# required and polygraph not required" stay ACTIVE. A field answered N/A, "Not at this time", "Not
# currently", "Not applicable", "Not required" or "Not needed" is not a requirement, whatever follows. A
# bare "No" or "None" is an answer of No unless what follows plainly keeps the requirement. A wrong ACTIVE
# drops a posting, so the rule leans toward No. "Exceptions" and "waivers" keep it in any case, before
# anything ("No Exceptions Location: Denver, CO"). "Interim", "substitutions" and their like keep it in
# lower case unless "or" follows, or in any case at punctuation or the end ("No Substitutions or
# Deviations"). A few lowercase phrases keep it ("no less than Secret", "No polygraph needed", "No
# sponsorship available", "No foreign nationals", "no other certifications needed"), and so does "No CI
# polygraph". Apart from exceptions and waivers, none of these counts when it starts the next label, a
# colon or question mark after up to five words ("No sponsorship available: N/A"), or after a spaced dash
# ("No - interim clearance is acceptable"). HTML loses line breaks, so anything else is the next label,
# heading or sentence and the answer is No ("No Telework: Yes", "No We are an equal opportunity
# employer."). A clearance field answered "None at hire", "No initially" or "None until" reads OBTAINABLE
# through CLR_OBTAIN. An answer that goes on "... clearance required" is taken with it ("Clearance
# Required: No current clearance required") unless a colon or question mark follows. The label may name a
# polygraph ("TS/SCI w/ Poly Required: No") or the position ("Is a Top Secret clearance required for this
# position? No").
_CLR_KEEP_NOUN = (r"(?:exceptions?|exemptions?|waivers?|substitut\w+|equivalen\w+|alternatives|compromises?"
                  r"|deviations?|interims?)")
_CLR_KEEP = (r"(?:(?i:(?:exceptions?|waivers?)\b)"
             r"|(?i:" + _CLR_KEEP_NOUN + r"(?:\s*(?:,|or|and|/)\s*(?:no\s+)?" + _CLR_KEEP_NOUN + r")*)(?=\s*(?:[.;,!)\-]|$))"
             r"|(?-i:" + _CLR_KEEP_NOUN + r"\b(?!\s+or\b)|sponsorship\s+(?:is\s+|are\s+)?(?:not\s+)?(?:available|offered|provided)\b"
             r"|(?:less|lower|later|sooner|earlier)\s+than\b|(?:lower|less)(?:\s+\w+)?\s+(?:accepted|allowed|considered)\b"
             r"|(?:lapses?|gaps?|breaks?)\s+in\b|poly(?:graph)?\s+(?:is\s+)?(?:needed|required|necessary)\b"
             r"|other\s+(?:\w+\s+){0,2}?(?:needed|required|necessary|accepted)\b"
             r"|(?:foreign\s+nationals?|dual\s+citizens?|green\s+card\s+holders?|non-?(?i:u\.?s\.?)\s+(?:citizens?|persons?))\b"
             r"|(?:CI|FSP|FS|[Ff]ull[\s-]+[Ss]cope)\s+[Pp]oly(?:graph)?\b))")
_CLR_LABEL_AHEAD = (r"(?!(?!(?i:exceptions?|waivers?)\b)[^\s:?.,;!]+(?:\s+(?-i:[a-z(])[^\s:?]*){0,4}\s*[:?])"
                    r"(?!(?!(?i:exceptions?|waivers?)\b)(?-i:[A-Z])[^\s:?.,;!]*(?:\s+(?-i:[A-Z(])[^\s:?]*){0,4}\s*[:?])")
_CLR_NO_KEEPS = r"(?!(?:-|\s*)" + _CLR_LABEL_AHEAD + _CLR_KEEP + r")"
_CLR_NOUN = (r"(?:(?:active|current|existing)\s+)?(?:(?:ts/sci|top secret)(?:\s+(?:security\s+)?clearance)?"
             r"|(?:secret\s+)?(?:security\s+)?clearance)")
_CLR_GAP = r"(?:(?!\b(?:but|required|needed|necessary)\b)[^.;,?!])"
_CLR_GAP_NOT = r"(?:(?!\s[-\u2013]\s|\()" + _CLR_GAP + r")"   # "not required" also stops at a bracket or a spaced dash
CLR_NOT_REQUIRED = re.compile(
    r"\bno\s+" + _CLR_NOUN + r"\b" + _CLR_GAP + r"{0,40}\b(?:required|needed|necessary)\b(?!\s*[:?]\s*(?:yes|no|none|y|n|n/?a|tbd|true|false)\b)"
    r"|\b" + _CLR_NOUN + r"\b" + _CLR_GAP_NOT + r"{0,25}\bnot\s+(?:required|needed|necessary)\b"
    r"|\b" + _CLR_NOUN + r"(?:\s+(?:w/|with)\s*(?:full[\s-]scope\s+|ci\s+)?poly(?:graph)?)?\s+(?:is\s+)?(?:required|needed)"
    r"(?:\s+(?:for|in)\s+(?:this|the)\s+(?:position|role|job))?\s*[:?]\s*"
    r"(?:(?:n/?a|not\s+(?:at\s+this\s+time|currently|applicable|required|needed))\b|(?:no|none)\b" + _CLR_NO_KEEPS
    + r"(?:\s+" + _CLR_NOUN + r"\b" + _CLR_GAP + r"{0,40}\b(?:required|needed|necessary)\b(?!\s*[:?]\s*(?:yes|no|none|y|n|n/?a|tbd|true|false)\b))?)"
    r"|\bdoes not require\s+(?:an?\s+)?" + _CLR_NOUN + r"\b"
    r"|\bcurrent\s+(?:ts/sci|top secret|secret|(?:security\s+)?clearance)\b(?:(?!\b(?:required|must|needed)\b)[^.;]){0,60}?\b(?:preferred|desired|plus|encouraged|priorit\w*|preferen\w*|advantage|asset)\b"
    r"|\b(?:preferen\w*|priorit\w*|desired|nice\s+to\s+have)\b(?:(?!\b(?:required|must|needed)\b)[^.;]){0,60}?\bcurrent\s+(?:ts/sci|top secret|secret|(?:security\s+)?clearance)\b", re.I)
# A named level followed by "required" or "needed": "Top Secret clearance required", "TS/SCI required". The
# gap ends at the first "required" or "needed" and stops at a comma (", or higher/above/better/equivalent,"
# excepted), a semicolon, "but", or a word that makes it a wish or a maybe ("Secret clearance preferred, degree
# required" and "A Secret clearance may be required" are not requirements; "TS/SCI eligibility required" is
# OBTAINABLE through CLR_OBTAIN). Whether it counts as ACTIVE is level_verdict()'s call.
CLR_LEVEL_REQUIRED = re.compile(
    r"\b(?:ts/sci(?:\s+(?:security\s+)?clearance)?|(?:top secret|secret)\s+(?:security\s+)?clearance)\b"
    r"(?:,\s*or\s+(?:higher|above|better|equivalent)\b,?|(?!\b(?:but|preferred|desired|plus|may|might|could|eligib\w*)\b)[^.;,]){0,35}?"
    r"\b(?:is\s+)?(?:required|needed)\b",
    re.I)
# Wording, in the same clause as such a requirement, that says the clearance may be obtained: before it
# ("Ability to obtain a Secret clearance is required") or after it ("... required within 90 days of hire",
# "... required (can be obtained after hire)", "... required or ability to obtain one", "... we sponsor it").
# Sponsorship counts only when it is offered and is not visa sponsorship: "does not sponsor visas", "no
# sponsorship", "visa sponsorship is available", "we do not offer sponsorship" and "candidates requiring
# sponsorship" do not excuse a requirement.
CLR_OBTAIN_NEAR = re.compile(
    r"\bobtain\w*|\b(?:abilit\w*|able|eligib\w*)\s+(?:to\s+(?:obtain|get|acquire|receive|be\s+granted)|for)\b"
    r"|\bwithin\s+\d+\s+(?:days?|weeks?|months?)\b"
    r"|\b(?:after|following)\s+(?:hire|hiring|start\w*|onboarding|employment|an?\s+offer|offer)\b"
    r"|\bcan\s+be\s+(?:obtained|sponsored|granted|processed)\b"
    r"|(?<!\bnot )(?<!\bno )(?<!n't )(?<!\bnever )(?<!\bcannot )(?<!\bunable to )(?<!\bnot offer )(?<!\bnot provide )(?<!n't offer )(?<!n't provide )(?<!\brequiring )(?<!\brequire )(?<!\brequires )(?<!\bneed )(?<!\bneeding )(?<!\bvisa )(?<!\bh-1b )(?<!\bh1b )"
    r"\bsponsor\w*(?!\s+(?:visas?|h-?1b|immigration|work\s+(?:visas?|authori[sz]ation)|employment\s+visas?)\b)"
    r"(?!\w*\s+(?:is\s+|are\s+)?(?:not|un)\s*available)", re.I)
# The same, in the clause just before or just after: it must name what is obtained ("Must be able to obtain
# a security clearance. Secret clearance required."), or say "it" or "one" directly after "obtain", "obtain and
# maintain/hold/keep" or "obtain/maintain" ("must be able to obtain it after an offer"); "one of" a list is not it. A clause that names another level does not count ("Ability to obtain
# a Secret clearance. Top Secret clearance is required." stays ACTIVE), nor does obtaining something else
# ("Must be able to obtain a CPA license within one year." does not excuse a required Secret clearance).
CLR_OBTAIN_REF = re.compile(
    r"\b(?:obtain\w*|acquir\w*)\b(?:(?:\s+and\s+|\s*/\s*)(?:maintain|hold|keep)\w*\b)?"
    r"(?:\s+(?:it|one)\b(?!\s+(?:years?|months?|weeks?|days?|of)\b)"
    r"|(?:\s+[\w/-]+){0,4}?\s+(?:(?:security\s+)?clearance|ts/sci|top secret|secret)\b)",
    re.I)
CLR_LEVEL_WORD = re.compile(r"ts/sci|top secret|secret", re.I)
# "active U.S. Secret clearance": the period inside "U.S." ends CLR_ACTIVE's gap, so this one form is read on its own.
# The level and the word "clearance" must follow "U.S." directly, so a sentence that ends in "U.S." is never
# joined to the next one ("... across the U.S. Secret clearance eligibility is a plus" is not this form).
CLR_ACTIVE_US = re.compile(r"\bactive\s+U\.\s?S\.\s+(?:government\s+)?(?:ts/sci|top\s+secret|secret)\s+"
                           r"(?:security\s+)?clearance\b", re.I)
# After a level-and-"required" match: a field whose answer is not yes ("Secret Clearance Required: N", "TS/SCI
# Required: TBD", "... (Y/N): N", "... at Start: No", "... Not initially") is not a requirement, and
# level_verdict() skips such a match. After a spaced dash or a capitalised "Required" with no colon, the
# answer counts only when it is bare ("... - No", "Secret Clearance Required No Location: Remote"), so
# "TS/SCI required - No C2C" keeps its requirement.
_CLR_BARE = r"(?=\s*(?:[.;,!)]|$)|\s+(?-i:[A-Z])[^\s:?.,;!]*(?:\s+(?-i:[A-Z(])[^\s:?]*){0,4}\s*[:?])"
_CLR_ANSWER_NOT_YES = (r"(?:(?:no|none)\b" + _CLR_NO_KEEPS + r"|(?:n|n/?a|tbd|optional|preferred|desired|false|unknown|negative"
                       r"|not\s+(?:specified|stated|listed|necessary|mandatory|initially|at\s+(?:hire|start)))\b)")
_CLR_FIELD_NOT_YES = re.compile(
    r"(?:\s+(?:for|in|to|at|on)\b[^.:?;,]{0,30}?)?\s*(?:\([^)]{0,12}\)\s*)?"
    r"(?:[:?]\s*" + _CLR_ANSWER_NOT_YES + r"|\s+[-\u2013]\s*" + _CLR_ANSWER_NOT_YES + _CLR_BARE + r")"
    r"|(?<=(?-i:Required|REQUIRED))(?-i:\s+(?:No|NO|N|None|NONE|N/A|TBD))\b" + _CLR_NO_KEEPS + _CLR_BARE, re.I)

# Two forms. "$150,000 - $180,000", and the same with "USD" between the first figure and the dash, where "USD" may
# follow the second figure too: "$150,000 USD - $180,000 USD". No other currency code is read after the first
# figure, so "$150,000 CAD - $180,000 CAD" is not a range, and in that form the second figure needs its dollar sign.
# A comma right after that last "USD" is taken in when the second figure has no cents, because a comma right after
# a plain figure without cents is taken in by the figure itself: "... $180,000 USD, in Denver" keeps its place as
# "... $180,000, in Denver" does, and "... $180,000.00 USD, in Denver" has none, as "... $180,000.00, in Denver" has
# none. A text with no "$figure USD" followed by a dash or "to" in it is read exactly as it was before the second
# form was added.
MONEY = re.compile(r"([^.$\n]{0,60}?)\$\s?([\d,]{5,12})(?:\.\d\d)?(?:\s*(?:-|–|—|to)\s*"
                   r"\$?\s?([\d,]{5,12})(?:\.\d\d)?"
                   r"|\s*USD\s*(?:-|–|—|to)\s*\$\s?([\d,]{5,12})(?:\.\d\d(?:\s*USD)?|\s*USD,?)?)", re.I)

def strip_html(s):
    if not s: return ""
    # Greenhouse content=true arrives entity-escaped (&lt;p&gt;, &mdash;): unescape BEFORE stripping, or the
    # tags survive as text and "$210,000&mdash;$260,000" never reads as a band. Only when the whole string
    # is escaped (no raw "<"): in raw HTML a literal &lt; would otherwise open a fake tag that swallows
    # text up to the next ">".
    if "<" not in s and re.search(r"&(lt|gt|amp);", s):
        s = html.unescape(s)
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s).replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()

# amazon.jobs prints "base pay ... ranges from $105,000/year in our lowest geographic market up to $195,000/year
# in our highest geographic market". That is not "$X - $Y", so it has its own pattern. The top is the HIGHEST
# market's, never one metro's, and the label says so.
FROMTO = re.compile(r"from\s+\$\s?([\d,]{5,12})(?:\.\d\d)?(?:\s*/\s*(?:year|yr))?[^$]{0,80}?up to\s+\$\s?([\d,]{5,12})", re.I)
FROMTO_LABEL = "lowest-to-highest market range, not a metro band"

# A dollar range is not a salary when the text before it says one of these ("Sign-on bonus $30,000 -
# $50,000"), or when the text after it begins "in equity" or the like.
NOT_SALARY = re.compile(r"\b(bonus|sign[- ]?on|equity|stock|rsus?|relocation|commission|incentive|stipend|allowance)\b", re.I)
NOT_SALARY_AFTER = re.compile(r"(?:in|for|at)\s+(?:an?\s+)?(bonus|equity|stock|rsus?|relocation|commission|incentives?)\b", re.I)
# The text after a range belongs to that range when it reads "in <place>" or "for <zone>":
# "$195,000 - $245,000 in New York, $170,000 - $210,000 in Denver".
TRAILING = re.compile(r"\s*(?:in|for|at)\b[^,;.$\n]{0,40}", re.I)

# A pay table printed one row per city reads, once the page's line breaks are gone, "Denver, CO: $1 - $2 for
# Analyst Pueblo, CO: $3 - $4". The "for ..." after a range then runs on into the next row's city.
# Not when the words after "for" open with a home place or a remote word: "for Denver" is a place label, not a grade.
TABLE_FOR = re.compile(r"\s*for\s+", re.I)
# The grade of the row above can open with a not-salary word ("for Equity Analyst"). That opening is taken off
# before the next row's label is searched for such words.
FOR_GRADE = re.compile(r"\s*for\s+(?:an?\s+|the\s+)?" + NOT_SALARY.pattern, re.I)
STATE_TAIL = re.compile(r",\s*[A-Za-z.]+$")
IN_PLACE = re.compile(r"\b(?:in|at)\s+(?:the\s+)?", re.I)

def _place_phrase(gap):
    """True when the words between two ranges name a home place (or a remote word, when remote counts as home)
    directly after "in" or "at", or go on after the last one they name: "for staff in Denver, CO:" and "for our
    Denver office Range:" are about the range before them. A last home place with no "in" right before it, alone
    or with a comma and one word after it, is the next row's label: "for Analyst Denver, CO:"."""
    for w in IN_PLACE.finditer(gap):
        if S.metro.match(gap, w.end()): return True
    last = None
    for last in S.metro.finditer(gap): pass
    if not last: return False
    tail = gap[last.end():].strip().rstrip(":").strip()
    return bool(tail) and not STATE_TAIL.match(tail)

def bands(text):
    """Every salary range in the text as (label, low, high), highest top first. The label is the
    text just before the range, plus the "in <place>" that follows it when there is one."""
    text = text or ""
    out = []
    for lo, hi in FROMTO.findall(text):
        try:
            a, b = int(lo.replace(",", "")), int(hi.replace(",", ""))
        except ValueError:
            continue
        if 30_000 <= a <= b <= 2_000_000:
            out.append((FROMTO_LABEL, a, b))
    prev_end, prev_trail, row_label = None, 0, None
    found = list(MONEY.finditer(text))
    for i, m in enumerate(found):
        ctx, lo, hi = m.group(1), m.group(2), m.group(3) or m.group(4)
        if prev_end == m.start(1):
            ctx = ctx[prev_trail:]            # the start of this gap was the previous range's "in <place>"
        before = ctx.strip()[-45:]
        # After a table row the words before this range begin with the grade of the row above; `row_label` is
        # those words with a not-salary word that opens the grade taken off: it is not counted against this row.
        # The row above answers for its own phrase (`phrase`, below).
        checked, row_label = row_label or before, None
        t = TRAILING.match(text, m.end())
        phrase = t.group(0).strip() if t else ""
        nxt = found[i + 1] if i + 1 < len(found) else None
        if t and nxt and nxt.start(1) == m.end() and before.endswith(":"):
            gap, grade = nxt.group(1), TABLE_FOR.match(t.group(0))
            if (grade and not S.metro.match(gap, grade.end()) and not _place_phrase(gap)
                    and gap.rstrip().endswith(":") and ";" not in gap):
                # A row of a table: all of the gap is the next row's label and none of it is this row's.
                opening = FOR_GRADE.match(gap)
                row_label, t = (gap[opening.end():] if opening else gap).strip()[-45:] or None, None
        trail = t.group(0).strip() if t else ""
        prev_end, prev_trail = m.end(), (len(t.group(0)) if t else 0)
        try:
            a, b = int(lo.replace(",", "")), int(hi.replace(",", ""))
        except ValueError:
            continue
        if NOT_SALARY.search(checked) or NOT_SALARY_AFTER.match(phrase):
            continue
        if 30_000 <= a <= b <= 2_000_000:
            out.append((" ".join(x for x in (before, trail) if x), a, b))
    return sorted(set(out), key=lambda t: -t[2])

def metro_band(bl):
    """The band labelled with a home place if there is one, else the one labelled remote (when
    remote counts as home), else any. The home places are tried one at a time in the order the
    settings list them: when a pay table has a row for a listed city and a row for another city
    in a listed state, the place listed first is the one read. Within the first place that
    labels a range, within the remote ranges and within "any", the LOWEST top -- never the max.
    The maximum is usually the figure for the most expensive market, not for home."""
    low_first = sorted(bl, key=lambda t: t[2])
    for label in S.place_order + [S.metro]:
        for ctx, lo, hi in low_first:
            if label.search(ctx): return ctx, lo, hi
    return low_first[0] if low_first else (None, None, None)

def pick_range(ranges):
    """ranges = [(label, lo, hi)], from a structured source. Same rule as metro_band."""
    return metro_band([r for r in ranges if r[1] and r[2]])

KMONEY = re.compile(r"\$\s?([\d.,]+)\s*([KkMm]?)\s*(?:-|–|—|to)\s*\$?\s?([\d.,]+)\s*([KkMm]?)")

def _kmoney(num, suf):
    v = float(num.replace(",", ""))
    return int(v * {"k": 1_000, "m": 1_000_000}.get(suf.lower(), 1))

def ashby_band(comp):
    """Ashby includeCompensation=true. Structured summaryComponents first (Salary, yearly);
    else parse compensationTierSummary ("$200K – $300K • Offers Equity"). The old path
    json.dumps'ed the whole object: the K suffix and the escaped dash meant no band was
    ever read, so the floor never applied to an Ashby board."""
    if not isinstance(comp, dict): return None
    ranges = []
    structured = [("summaryComponents", c) for c in comp.get("summaryComponents") or []]
    for tier in comp.get("compensationTiers") or []:
        structured += [(tier.get("title") or "tier", c) for c in tier.get("components") or []]
    for label, c in structured:
        if (c.get("compensationType") or "").lower() != "salary": continue
        if (c.get("currencyCode") or "USD") != "USD": continue
        mult = {"1 YEAR": 1, "6 MONTHS": 2, "1 MONTH": 12, "2 WEEKS": 26, "1 WEEK": 52, "1 DAY": 260,
                "1 HOUR": 2080}.get((c.get("interval") or "1 YEAR").upper(), 1)
        if c.get("minValue") and c.get("maxValue"):
            ranges.append((label, int(c["minValue"] * mult), int(c["maxValue"] * mult)))
    # The text summaries are parsed only when no structured component exists: a tier summary quoted per
    # hour would otherwise become the "lowest high" and drop the row.
    if not ranges:
        for tier in comp.get("compensationTiers") or []:
            m = KMONEY.search(tier.get("tierSummary") or "")
            if m:
                ranges.append((tier.get("title") or "tier", _kmoney(m[1], m[2]), _kmoney(m[3], m[4])))
    if not ranges:
        for key in ("compensationTierSummary", "scrapeableCompensationSalarySummary"):
            m = KMONEY.search(comp.get(key) or "")
            if m:
                ranges.append((key, _kmoney(m[1], m[2]), _kmoney(m[3], m[4]))); break
    ranges = [r for r in ranges if 30_000 <= r[1] <= r[2] <= 2_000_000]   # same sanity bound as bands()
    ctx, lo, hi = pick_range(ranges)
    return (ctx, lo, hi) if hi else None

def greenhouse_band(pay_input_ranges):
    """Greenhouse /jobs/{id}?pay_transparency=true. One range per zone; the title names the zone."""
    ranges = []
    for pr in pay_input_ranges or []:
        if (pr.get("currency_type") or "USD") != "USD": continue
        lo, hi = pr.get("min_cents"), pr.get("max_cents")
        if lo and hi:
            ranges.append((strip_html(pr.get("title") or "") or "pay_input_ranges", int(lo) // 100, int(hi) // 100))
    ranges = [r for r in ranges if 30_000 <= r[1] <= r[2] <= 2_000_000]   # an hourly zone is not a yearly band
    ctx, lo, hi = pick_range(ranges)
    return (ctx, lo, hi) if hi else None

def _clause_bounds(text, i, j):
    """The clause holding text[i:j]: from after the last "." or ";" before i to the next one after j."""
    start = max(text.rfind(".", 0, i), text.rfind(";", 0, i)) + 1
    ends = [k for k in (text.find(".", j), text.find(";", j)) if k != -1]
    return start, (min(ends) if ends else len(text))


def _neighbour_says_obtain(clause, level):
    """A neighbouring clause that speaks of obtaining this clearance, and names no other level."""
    others = {w.lower() for w in CLR_LEVEL_WORD.findall(clause)} - {level}
    return bool(CLR_OBTAIN_REF.search(clause)) and not others


def level_verdict(text):
    """"ACTIVE" when a named level is said to be required with no obtaining wording around it; "OBTAIN"
    when every such statement has obtaining wording in its clause (80 characters before it, 60 after) or
    in the clause just before or after; None when no level is said to be required."""
    seen = False
    for m in CLR_LEVEL_REQUIRED.finditer(text):
        if _CLR_FIELD_NOT_YES.match(text, m.end()): continue
        seen = True
        level = CLR_LEVEL_WORD.search(m.group(0)).group(0).lower()
        start, end = _clause_bounds(text, m.start(), m.end())
        near = text[max(start, m.start() - 80):m.start()] + " " + text[m.end():min(end, m.end() + 60)]
        if CLR_OBTAIN_NEAR.search(near): continue
        p_start, _ = _clause_bounds(text, max(start - 1, 0), max(start - 1, 0))
        before = text[p_start:max(start - 1, 0)] if start else ""
        _, n_end = _clause_bounds(text, min(end + 1, len(text)), min(end + 1, len(text)))
        after = text[end + 1:n_end] if end < len(text) else ""
        if _neighbour_says_obtain(before, level) or _neighbour_says_obtain(after, level): continue
        return "ACTIVE"
    return "OBTAIN" if seen else None

def _clearance_verdict_regex(t):
    """The regex reading on its own: ACTIVE wording, then a required level, then obtaining wording."""
    text = CLR_NOT_REQUIRED.sub("", t or "")
    if CLR_ACTIVE.search(text) or CLR_ACTIVE_US.search(text): return "ACTIVE REQUIRED"
    level = level_verdict(text)
    if level == "ACTIVE": return "ACTIVE REQUIRED"
    if level == "OBTAIN" or CLR_OBTAIN.search(t or ""): return "OBTAINABLE"
    return "NONE STATED"

def clearance_verdict(t):
    """The posting's clearance verdict. clearance_rule.py reads first (labelled "Must Currently Possess: None"
    fields, a required interim clearance, "clearable"; see its docstring) and hands the rest to the regex
    reading above."""
    if held_clearance.held_required(t):
        return "ACTIVE REQUIRED"
    v = clearance_rule.clearance_rule(t, _clearance_verdict_regex)
    return "OBTAINABLE" if v == "ACTIVE REQUIRED" else v   # held_clearance.py alone decides what must already be held

# ---------------------------------------------------------------- JSON-LD
# schema.org JobPosting, embedded in the detail page as application/ld+json. One parser for every
# site that emits it. baseSalary is read when it is there; Greenhouse boards are read through
# pay_transparency instead. Some sites write the plus sign of that type as an HTML entity (ld&#x2B;json): read too.

LD = re.compile(r'<script[^>]+type=["\']application/ld(?:\+|&#x2b;|&#43;|&plus;)json["\'][^>]*>(.*?)</script>', re.S | re.I)

def _flatten(obj):
    if isinstance(obj, list):
        for o in obj: yield from _flatten(o)
    elif isinstance(obj, dict):
        if "@graph" in obj:
            yield from _flatten(obj["@graph"])
        else:
            yield obj

def jsonld_jobposting(html):
    """Return the first JobPosting dict, or None. Handles bare object,
    top-level array, and @graph. @type may itself be a list."""
    for blob in LD.findall(html or ""):
        try:
            data = json.loads(blob.strip())
        except Exception:
            continue
        for node in _flatten(data):
            t = node.get("@type")
            types = t if isinstance(t, list) else [t]
            if "JobPosting" in types:
                return node
    return None

LD_UNIT = {"HOUR": 2080, "HOURLY": 2080, "DAY": 260, "DAILY": 260, "WEEK": 52, "WEEKLY": 52,
           "MONTH": 12, "MONTHLY": 12, "YEAR": 1, "YEARLY": 1, "ANNUAL": 1, "ANNUALLY": 1}

def ld_salary(jp):
    """(low, high, currency), annualised. baseSalary.value is polymorphic: either `value` (a point)
    or minValue+maxValue (a range). The currency sits on baseSalary, not on value."""
    bs = (jp or {}).get("baseSalary") or {}
    if not isinstance(bs, dict): return (None, None, "")
    cur = str(bs.get("currency") or "").upper()
    v = bs.get("value") or {}
    if not isinstance(v, dict): return (None, None, cur)
    lo = v.get("minValue") or v.get("value")
    hi = v.get("maxValue") or v.get("value")
    unit = str(v.get("unitText") or "").upper()
    try:
        lo, hi = float(lo), float(hi)
    except (TypeError, ValueError):
        return (None, None, cur)
    mult = LD_UNIT.get(unit, 1)
    return (int(lo * mult), int(hi * mult), cur)

def ld_band(jp):
    """(low, high) when baseSalary is a US-dollar range inside the same bounds as bands(), else None.
    A posting in another currency is not read as dollars."""
    lo, hi, cur = ld_salary(jp)
    if lo and cur in ("", "USD") and 30_000 <= lo <= hi <= 2_000_000:
        return lo, hi
    return None

def ld_location(jp):
    """jobLocation is object or array; address is object or string. TELECOMMUTE adds Remote.
    Without it, rows read from a sitemap carry no location and fail the place gate, every one."""
    locs = (jp or {}).get("jobLocation") or []
    if isinstance(locs, str): locs = [{"address": locs}]
    if isinstance(locs, dict): locs = [locs]
    if not isinstance(locs, list): locs = []           # a number or true is no place
    out = []
    for l in locs:
        a = (l or {}).get("address") if isinstance(l, dict) else None
        if isinstance(a, list): a = ", ".join(str(x) for x in a if x)
        if isinstance(a, str): out.append(a); continue
        if not isinstance(a, dict): continue
        c = a.get("addressCountry"); c = c.get("name") if isinstance(c, dict) else c
        out.append(", ".join(x for x in (a.get("addressLocality"), a.get("addressRegion"), c) if x))
    if str((jp or {}).get("jobLocationType", "")).upper() == "TELECOMMUTE": out.append("Remote")
    return "; ".join(x for x in out if x)

PAGE_DATA = re.compile(r"phApp\.ddo\s*=\s*(?=\{)")

def page_jobposting(page):
    """The posting a Phenom job page keeps in its own data (phApp.ddo, jobDetail), in the shape of a JSON-LD
    JobPosting, or {}. Read only when the page has no JobPosting JSON-LD: on 22 Dec 2026 that was 15 of 237 lane
    pages on nine Phenom sitemaps, every one live and posted since 15 Dec, so the place gate dropped the newest
    postings for want of a place. A posting that is gone leaves no job in that data. A job whose data holds no
    description takes the page itself as one, so the page's text is read. "far" is true when the data's
    location type is exactly Remote: with_remote then marks the places, as it does for a title that says so."""
    m = PAGE_DATA.search(page or "")
    if not m: return {}
    try: job = json.JSONDecoder().raw_decode(page[m.end():])[0]
    except ValueError: return {}
    for key in ("jobDetail", "data", "job"): job = job.get(key) if isinstance(job, dict) else None
    if not isinstance(job, dict) or not isinstance(job.get("title"), str) or not job["title"].strip(): return {}
    listed = job.get("multi_location") if isinstance(job.get("multi_location"), list) else []
    places = [(p.get("location") or p.get("cityStateCountry")) if isinstance(p, dict) else p for p in listed]
    one = job.get("cityStateCountry") or job.get("location")
    far = str(job.get("locationType") or "").strip().lower() == "remote"      # the field also says "Not Remote"
    places = [p for p in places if isinstance(p, str) and p.strip()] or ([one] if isinstance(one, str) and one.strip() else ["Remote"] if far else [])
    told = job.get("description") if isinstance(job.get("description"), str) else ""
    return {"title": job["title"], "description": told if strip_html(told) else page, "far": far,
            "datePosted": job.get("postedDate"), "jobLocation": [{"address": p} for p in places],
            "identifier": {"value": job.get("reqId") or job.get("jobId")}}

PLACE_REMOTE = re.compile(r"\b(?:remote|telework)\b", re.I)   # not the settings' remote words: "anywhere" and "nationwide" also turn up in street and company names

def _remote_names(names, ld):
    """Of the names a page itself gives a posting's locations, those that say remote or telework and can be in the
    home country. `ld` is the list of places in the page's structured data. A name that carries a home-country
    mark counts. One with no mark counts when every place in `ld` carries one (or `ld` is empty) and the name is not on the foreign list:
    a bare "Remote" beside an office in "Pune, MH, IN" is left out, because that list holds names, not country codes.
    When none of them can, those on the foreign list are returned: the location then names them, and does not pass on them."""
    home = all(S.home.search(x) for x in ld)
    says = [x for x in names if PLACE_REMOTE.search(NOT_REMOTE.sub(" ", x))]           # "Austin (not remote)" does not
    return [x for x in says if S.home.search(x) or (home and not S.foreign.search(x))] or [x for x in says if S.foreign.search(x)]

_UL_PLAIN = re.compile(r"<ul[^>]*>((?:\s*<li[^>]*>[^<]{1,120}</li>){2,12})\s*</ul>", re.I)
_LI_PLAIN = re.compile(r"<li[^>]*>([^<]{1,120})</li>", re.I)

def ld_listed_remote(jp, page):
    """Some pages give every location of a posting one postal address in their JSON-LD (the head
    office), so a second location such as "United States - Remote" reads as the first one again.
    When jobLocation lists a place more than once, look on the page for a plain <ul> with as many
    <li> items as jobLocation has entries (2 to 12, each of at most 120 characters), one of them naming the repeated town: those items are
    the page's own names for the locations. Returns the ones that do not name that town and that
    _remote_names takes, else []. A page can repeat the town in several such lists: the first one with a
    remote place that can be at home is the one read, and without one the first with a remote place abroad."""
    locs = (jp or {}).get("jobLocation") or []
    if not isinstance(locs, list) or len(locs) < 2: return []
    names = [ld_location({"jobLocation": l}) for l in locs]
    rep = [n for n in names if n and names.count(n) > 1]
    if not rep: return []
    key = rep[0].split(",")[0].strip().lower()
    if len(key) < 3: return []
    abroad = []
    for m in _UL_PLAIN.finditer(page or ""):
        items = [html.unescape(x).strip() for x in _LI_PLAIN.findall(m.group(1))]
        if len(items) != len(locs) or not any(key in x.lower() for x in items): continue
        more = _remote_names([x for x in items if key not in x.lower()], [n for n in names if n])
        if any(S.home.search(x) or not S.foreign.search(x) for x in more): return more
        abroad = abroad or more
    return abroad

def ld_expired(jp):
    vt = (jp or {}).get("validThrough")
    if not vt: return False
    try:
        return datetime.fromisoformat(str(vt)[:19].replace("Z", "")).date() < date.today()
    except Exception:
        return False

def enrich_from_page(row, sess, fields=None):
    """Fetch the detail page and read its JSON-LD; without one, a Phenom page's own data; without either, its text. For lists that
    carry no salary, place or text (iCIMS, Avature, sitemaps, feeds). row["_detail"] says how the
    read went, so the adapter's note can count the reads that failed. `fields`, when given, is
    called with the row and the page of a read that answered, before the JSON-LD is read: a
    location it sets is kept. A row with no title takes the JSON-LD title (a string only, markup stripped,
    300 characters at most, no lone surrogate); a row with a title keeps it."""
    try:
        r = sess.get(row["url"], headers=UA, timeout=TIMEOUT)
        if r.status_code != 200:
            row["_detail"] = f"HTTP {r.status_code}"
            return row
        row["_detail"] = "ok"
        if fields: fields(row, r.text)
        jp = jsonld_jobposting(r.text) or page_jobposting(r.text)
        if jp:
            if not row.get("title") and isinstance(jp.get("title"), str) and jp["title"].strip():
                row["title"] = re.sub(r"[\ud800-\udfff]", "", strip_html(jp["title"])).strip()[:300]   # any adapter's untitled row
            row["text"] = (row.get("text", "") + " " + strip_html(jp.get("description", "")))[:60000]
            row["posted"] = row.get("posted") or str(jp.get("datePosted") or "")[:10]
            if not row.get("location"):
                row["location"] = ld_location(jp)
                if jp.get("far") is True: row["location"] = with_remote(row["location"], str(jp.get("title") or ""), "", said=True)
                more = ld_listed_remote(jp, r.text)   # one address for every location: the page's own list names them
                if more: row["location"] = "; ".join(list(dict.fromkeys(row["location"].split("; "))) + more)
            row["valid_through"] = str(jp.get("validThrough") or "")[:10]
            row["expired"] = "YES" if ld_expired(jp) else ""
            row["openings"] = jp.get("totalJobOpenings", "")
            band = ld_band(jp)
            if band: row["ld_low"], row["ld_high"] = band
            ident = jp.get("identifier") or {}
            if isinstance(ident, dict) and ident.get("value"):
                row["req"] = str(ident["value"])
        else:
            row["text"] = (row.get("text", "") + " " + strip_html(r.text))[:60000]
    except Exception as e:
        row["_detail"] = type(e).__name__
    return row

def failed_reads(rows):
    """A clause for an adapter's note: how many detail reads failed. Empty when none did."""
    n = sum(1 for r in rows if r.get("_detail") not in (None, "ok"))
    return f"; {n} detail reads FAILED" if n else ""

# ---------------------------------------------------------------- ADAPTERS

def greenhouse(token, sess, deep=False, **_):
    r = sess.get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true",
                 headers=UA, timeout=TIMEOUT)
    if r.status_code != 200: return [], f"greenhouse {token}: HTTP {r.status_code}"
    jobs = r.json().get("jobs", [])
    rows = []
    for j in jobs:
        rows.append(dict(req=str(j.get("requisition_id") or j.get("id")),
                         title=j.get("title", ""),
                         # the job's own location, then its offices: an office can be named for a region
                         location="; ".join(dict.fromkeys(x for x in [(j.get("location") or {}).get("name")]
                                            + [(o or {}).get("name") for o in j.get("offices") or []] if x)),
                         text=strip_html(j.get("content", "")),
                         url=j.get("absolute_url", ""),
                         posted=(j.get("first_published") or "")[:10],
                         updated=(j.get("updated_at") or "")[:10],
                         deadline=(j.get("application_deadline") or "")[:10] if j.get("application_deadline") else ""))
        # Salary is NOT on the list call. It needs one request per job. The band is the level
        # gate, so fetch it for every row that names a home place or a remote word, or that with_remote marks; --deep fetches it for all rows.
        if deep or S.metro.search(with_remote(rows[-1]["location"], str(rows[-1]["title"] or ""), rows[-1]["text"])):
            try:
                d = sess.get(f"https://boards-api.greenhouse.io/v1/boards/{token}"
                             f"/jobs/{j['id']}?pay_transparency=true", headers=UA, timeout=TIMEOUT)
                rows[-1]["_detail"] = "ok" if d.status_code == 200 else f"HTTP {d.status_code}"
                b = greenhouse_band(d.json().get("pay_input_ranges")) if d.status_code == 200 else None
                if b:
                    rows[-1].update(pay_ctx=b[0], pay_low=b[1], pay_high=b[2], pay_src="pay_input_ranges")
            except Exception as e:
                rows[-1]["_detail"] = type(e).__name__
            time.sleep(PAUSE)
    return rows, f"greenhouse {token}: {len(jobs)} jobs (one call; the list is not paged){failed_reads(rows)}"

def lever(name, sess, **_):
    """skip + limit page the list. An unpaged call truncates it."""
    rows, skip = [], 0
    host = "api.lever.co"
    while True:
        r = sess.get(f"https://{host}/v0/postings/{name}?mode=json&limit=100&skip={skip}",
                     headers=UA, timeout=TIMEOUT)
        if r.status_code == 404 and host == "api.lever.co":
            host = "api.eu.lever.co"; continue          # EU tenants live elsewhere
        if r.status_code != 200:
            return rows, f"lever {name}: HTTP {r.status_code} after {len(rows)}"
        batch = r.json()
        if not batch: break
        for j in batch:
            sal = j.get("salaryRange") or {}
            # The structured range is added to the text only when it is US dollars per year; an hourly
            # or foreign-currency range would otherwise be read as a dollar salary.
            yearly = (str(sal.get("currency") or "USD").upper() == "USD"
                      and "year" in str(sal.get("interval") or "year").lower())
            whole = lambda v: int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v
            rows.append(dict(req=j.get("id", "")[:8], title=j.get("text", ""),
                location=(j.get("categories") or {}).get("location") or "",
                text=strip_html(j.get("descriptionPlain") or j.get("description", ""))
                     + " " + strip_html(j.get("additionalPlain", ""))
                     + (f" ${whole(sal.get('min',''))} - ${whole(sal.get('max',''))}" if sal and yearly else "")
                     + " " + str(j.get("salaryDescription") or ""),
                url=j.get("hostedUrl", ""),
                posted=datetime.fromtimestamp(j.get("createdAt", 0)/1000, timezone.utc)
                       .strftime("%Y-%m-%d") if j.get("createdAt") else ""))
        skip += len(batch)
        if len(batch) < 100: break
        time.sleep(PAUSE)
    return rows, (f"lever {name}: {len(rows)} jobs, paged. NOTE: createdAt only -- "
                  f"no update timestamp exists, recency cannot be established here.")

def ashby(name, sess, **_):
    r = sess.get(f"https://api.ashbyhq.com/posting-api/job-board/{name}"
                 f"?includeCompensation=true", headers=UA, timeout=TIMEOUT)
    if r.status_code != 200: return [], f"ashby {name}: HTTP {r.status_code}"
    jobs = r.json().get("jobs", [])
    rows = []
    for j in jobs:
        # isListed=false means direct-link only. NOT the same as open.
        locs = [j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        rows.append(dict(req=str(j.get("id", ""))[:8], title=j.get("title", ""),
            location="; ".join(filter(None, locs)),
            text=strip_html(j.get("descriptionPlain") or j.get("descriptionHtml", "")),
            url=j.get("jobUrl", ""), posted=(j.get("publishedAt") or "")[:10],
            listed="" if j.get("isListed", True) else "UNLISTED"))
        b = ashby_band(j.get("compensation"))
        if b:
            rows[-1].update(pay_ctx=b[0], pay_low=b[1], pay_high=b[2], pay_src="ashby compensation")
    return rows, (f"ashby {name}: {len(jobs)} jobs. No pagination and no total field "
                  f"exists, so truncation cannot be detected from the response.")

def icims(sub, sess, cap=400, lane=None, **_):
    """No browser needed: sitemap.xml is public, and detail pages carry JobPosting JSON-LD.
    A large tenant lists far more URLs than the cap: with --lane the title slug is filtered BEFORE
    the detail fetch, so the cap is spent on lane titles only. --cap 0 means no cap."""
    r = sess.get(f"https://{sub}.icims.com/sitemap.xml", headers=UA, timeout=TIMEOUT)
    if r.status_code != 200:
        return [], f"icims {sub}: sitemap HTTP {r.status_code}"
    urls = [u for u in re.findall(r"<loc>([^<]+)</loc>", r.text) if "/jobs/" in u]
    n_all = len(urls)
    if lane:
        urls = [u for u in urls if lane.search(unquote(u.rstrip("/").split("/")[-2]).replace("-", " "))]
    rows = []
    for u in (urls[:cap] if cap else urls):
        m = re.search(r"/jobs/(\d+)/", u)
        rows.append(enrich_from_page(dict(
            req=m.group(1) if m else "", title=unquote(u.rstrip("/").split("/")[-2]).replace("-", " ").title(),  # unquote: slugs carry %2C
            location="", text="", url=u, posted=""), sess))
        time.sleep(PAUSE)
    note = (f"icims {sub}: {n_all} job URLs in sitemap, {len(urls)} after the lane slug filter, "
            f"{len(rows)} fetched" if lane else f"icims {sub}: {n_all} job URLs in sitemap, {len(rows)} fetched")
    if cap and len(urls) > cap: note += f"  <-- CAPPED at {cap}. Use --lane, or --cap 0."
    return rows, note + failed_reads(rows)

def eightfold(spec, sess, lane=None, **_):
    """Eightfold's search, /api/pcsx/search. The older /api/apply/v2/jobs returned 403 on the tenant
    tried and is not used. spec = 'host|domain.com': host is a bare sub (-> sub.eightfold.ai) or a
    full host (careers.example.com); domain is the employer's registered domain."""
    sub, domain = spec.split("|")
    host = sub if "." in sub else f"{sub}.eightfold.ai"
    H = {**UA, "Accept": "application/json, text/plain, */*"}
    rows, start, cnt, bound = [], 0, None, ""
    while True:
        r = sess.get(f"https://{host}/api/pcsx/search", params={"domain": domain, "query": "", "location": "",
                     "start": start, "sort_by": "timestamp"}, headers=H, timeout=TIMEOUT)
        if r.status_code != 200:
            waf = " (403 here is usually a client check: a wall)" if r.status_code == 403 else ""
            if not rows: return rows, f"eightfold {host}: HTTP {r.status_code} at start=0{waf}"
            bound = f"  <-- STOPPED: HTTP {r.status_code} at start={start}{waf}; the list is longer"; break
        d = (r.json() or {}).get("data") or {}
        pos = d.get("positions") or []
        if not pos: break
        for p in pos:   # field names per ats-scrapers 0.3.0, eightfold.py; the server fixes the page size at 10
            locs = p.get("standardizedLocations") or p.get("locations") or [p.get("location") or ""]
            pu = p.get("canonicalPositionUrl") or p.get("positionUrl") or f"/careers/job/{p.get('id')}"
            ts = p.get("postedTs") or p.get("t_create")
            if isinstance(ts, (int, float)):   # epoch, ms when > 1e10
                ts = datetime.fromtimestamp(ts / 1000 if ts > 1e10 else ts, timezone.utc).date().isoformat()
            rows.append(dict(req=str(p.get("displayJobId") or p.get("id", "")), title=str(p.get("name") or ""),
                location="; ".join(l for l in locs if l), text="",
                url=pu if pu.startswith("http") else f"https://{host}{pu}",
                posted=str(ts or "")[:10], _pid=str(p.get("id") or "")))
        start += len(pos)
        cnt = d.get("count")   # absent -> page until empty, never "complete at page 1"
        if cnt is not None and start >= cnt: break
        if start >= 5000:
            bound = "  <-- STOPPED at the 5,000-row bound; the list is longer"; break
        time.sleep(PAUSE)
    # The list carries no description. /api/pcsx/position_details -> data.jobDescription, fetched for
    # rows that name a home place or a remote word or whose title says remote, and with --lane for lane
    # titles only: a large tenant needs more than a thousand detail reads otherwise.
    n = 0
    for row in rows:
        if not S.metro.search(with_remote(row["location"], row["title"], "")): continue   # not read, and fails the place gate
        row["unread"] = "YES"                                 # until its description has been read
        if not row.get("_pid") or (lane and not lane.search(row["title"])): continue
        try:
            dr = sess.get(f"https://{host}/api/pcsx/position_details",
                          params={"position_id": row["_pid"], "domain": domain, "hl": "en"}, headers=H, timeout=TIMEOUT)
            row["_detail"] = "ok" if dr.status_code == 200 else f"HTTP {dr.status_code}"
            if dr.status_code == 200:
                row["text"] = strip_html(((dr.json() or {}).get("data") or {}).get("jobDescription") or "")[:60000]
                row["unread"] = ""; n += 1
        except Exception as e:
            row["_detail"] = type(e).__name__
        time.sleep(PAUSE)
    if cnt is not None and len(rows) < cnt and not bound:
        bound = f"  <-- SHORT: the list ended at {len(rows)} of a reported {cnt}"
    of = "count missing, paged until empty" if cnt is None else f"of count {cnt}"
    return rows, (f"eightfold {host}: {len(rows)} jobs ({of}), {n} home or remote rows read from position_details"
                  + failed_reads(rows) + bound)

WD_PLACE_FACET = re.compile(r"location|distance|country|region|state|city", re.I)
WD_SPLIT_ROWS = 6000      # once the split's queries have returned this many postings, it asks no further query
WD_RETRIES = 2            # a page of the first list that fails in passing (WD_PASSING below, or HTTP 502-504) is asked again this many times
# What counts as a page of the first list failing in passing: not JSON (requests' JSONDecodeError is a ValueError),
# a dropped connection or a timeout (the built-in forms and requests' own), or a body cut off in transfer.
WD_PASSING = (
    ValueError,
    ConnectionError,
    TimeoutError,
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.ChunkedEncodingError,
)
# Faults that would otherwise match WD_PASSING: requests' URL, schema and header errors subclass ValueError, and its
# TLS error subclasses its ConnectionError. They are caught first and never asked again.
WD_FAULTS = (
    requests.exceptions.InvalidURL,
    requests.exceptions.MissingSchema,
    requests.exceptions.InvalidSchema,
    requests.exceptions.InvalidHeader,
    requests.exceptions.SSLError,
)


def _wd_capped(total):
    """A query no page of which can go past 2,000 postings: a tenant that reports exactly 2,000 (it caps the
    count) or more than 2,000 (it counts them all, but the pages still end at 2,000)."""
    return isinstance(total, int) and total >= 2000


def _wd_row(p, tenant, shard, site):
    return dict(req=p.get("bulletFields", [""])[0] if p.get("bulletFields") else "",
                title=str(p.get("title") or ""), location=p.get("locationsText", ""),
                text="", url=f"https://{tenant}.{shard}.myworkdayjobs.com"
                            f"/{site}{p.get('externalPath','')}",
                posted=p.get("postedOn", ""), _path=p.get("externalPath", ""))


def _wd_flat(facet):
    """[(value id, count)] for a facet whose values are one flat list; [] for a nested or odd one."""
    vals = facet.get("values") if isinstance(facet, dict) else None
    if not isinstance(vals, list): return []
    out = []
    for v in vals:
        if not isinstance(v, dict) or "values" in v or not v.get("id"): return []
        try: out.append((v["id"], int(v.get("count") or 0)))
        except (TypeError, ValueError): return []
    return out


def _wd_pick(facets, applied):
    """The facet to split a capped query by, and the largest sum any usable facet's counts reach.
    Usable: flat, not a place facet, not applied already. A response does not say whether a facet
    covers the whole list (a posting may have no value for it). Of the facets with two values or
    more (a value counted zero is a value) whose counts add up to 2,000 or more, the one that adds
    up to the most is taken; of two with the same sum, the one whose largest value is smaller, so
    that fewer slices come back capped.
    Returns (name, values, largest sum seen)."""
    best, most = None, 0
    for f in facets if isinstance(facets, list) else []:
        name = f.get("facetParameter") if isinstance(f, dict) else None
        if not isinstance(name, str) or not name or name in applied or WD_PLACE_FACET.search(name): continue
        vals = _wd_flat(f)
        if not vals: continue
        total = sum(c for _, c in vals)
        most = max(most, total)
        if len(vals) < 2 or total < 2000: continue
        key = (-total, max(c for _, c in vals))
        if best is None or key < best[0]: best = (key, name, vals)
    return (best[1], best[2], most) if best else ("", [], most)


def _wd_pages(url, sess, applied):
    """Every page of one filtered query, to 2,000 postings at most: (postings, the first page's
    total, its facets, a stop). A refused page, a body that is not JSON and a dropped connection
    each end the query with what it has and a stop that says so."""
    posts, offset, total, facets = [], 0, None, []
    while True:
        try:
            r = sess.post(url, json={"appliedFacets": applied, "limit": 20, "offset": offset, "searchText": ""},
                          headers={**UA, "Content-Type": "application/json"}, timeout=TIMEOUT)
            if r.status_code != 200: return posts, total, facets, f"HTTP {r.status_code} at offset={offset}"
            d = r.json()
        except Exception as e:
            return posts, total, facets, f"{type(e).__name__} at offset={offset}"
        if not isinstance(d, dict): return posts, total, facets, f"not a JSON object at offset={offset}"
        if not offset: total, facets = d.get("total"), d.get("facets") or []
        page = d.get("jobPostings")
        if not isinstance(page, list):
            return posts, total, facets, f"malformed jobPostings at offset={offset}"
        if not page: break
        if any(not isinstance(post, dict) for post in page):
            return posts, total, facets, f"malformed posting at offset={offset}"
        posts += page; offset += 20
        if offset >= 2000 or (isinstance(total, int) and offset >= total): break
        time.sleep(PAUSE)
    return posts, total, facets, ""


def _workday_split(url, sess, facets, seen, applied=None, depth=0, state=None):
    """Postings that a capped query did not list. The query is asked again once per value of one
    facet; a value that comes back capped is split once more, by a second facet, and no deeper.
    A slice that is refused or fails ends the split: what it returned is kept, and no further
    query is sent at either level.
    `seen` holds the externalPath of every posting listed so far and is added to. Returns
    (new postings, {"facet", "expected", "queries", "problems"})."""
    applied = applied or {}
    state = state if state is not None else {"queries": 0, "listed": 0}
    name, vals, most = _wd_pick(facets, applied)
    info = {"facet": name, "expected": sum(c for _, c in vals), "queries": 0, "problems": []}
    if not name:
        info["problems"].append("no facet to split by" + (" inside a capped slice" if applied else ""))
        return [], info
    if most > info["expected"]:
        info["problems"].append(f"another facet counts {most}")
    new = []
    for vid, count in sorted(vals, key=lambda v: -v[1]):
        if not count: continue
        if state["listed"] >= WD_SPLIT_ROWS:
            info["problems"].append(f"the split asked no further query after {state['listed']} postings returned"); break
        time.sleep(PAUSE)
        sub = dict(applied, **{name: [vid]})
        posts, total, sub_facets, stop = _wd_pages(url, sess, sub)
        state["queries"] += 1; state["listed"] += len(posts)
        if stop: info["problems"].append(f"a slice stopped: {stop}")
        if stop: state["halted"] = True       # a refused or failed slice ends the split
        for p in posts:
            path = p.get("externalPath") if isinstance(p, dict) else None
            if path and path not in seen:
                seen.add(path); new.append(p)
        if _wd_capped(total) and not stop:
            if depth == 0:
                more, deeper = _workday_split(url, sess, sub_facets, seen, sub, 1, state)
                new += more; info["problems"] += deeper["problems"]
            else:
                info["problems"].append("a slice of two facets is capped as well")
        if state.get("halted"): break
    info["queries"] = state["queries"]
    return new, info


def _wd_cap_note(split, n, total=2000):
    """The flag for a tenant that reported 2,000 or more: what the split read, or that the list is
    longer (with the reason, when the split looked for a facet and found none). `n` is the number
    of distinct postings held. A posting that has no value for the facet is in no slice, so the
    flag gives both numbers and never calls the list complete."""
    base = ("  <-- CAPPED: a total of exactly 2,000 means the tenant caps a query" if total == 2000 else
            f"  <-- CAPPED: a total of {total:,} is more than one query pages (2,000)")
    if not split or not split["facet"]:
        why = f" ({split['problems'][0]})" if split and split["problems"] else ""
        return base + "; the list is longer." + why
    said = (f"; asked again once per {split['facet']} value ({split['queries']} queries): "
            f"{n} postings, {split['expected']} counted by that facet")
    why = list(dict.fromkeys(split["problems"]))
    if n < split["expected"]: why.append("fewer postings than the facet counts")
    if n > split["expected"]: why.append("more postings than the facet counts, so it does not cover the list")
    if total > 2000 and n < total: why.append(f"fewer postings than the reported total of {total:,}")
    if why: return base + said + "; the list may still be longer (" + "; ".join(why) + ")."
    return base + said + "."


def workday(spec, sess, lane=None, cap=400, **_):
    """POST only: GET returns 400, and so does a limit above 20.
    spec = 'tenant|wd5|SiteName'. The list carries no description, so no band and no clearance: with --lane,
    lane-titled rows get GET {cxs}/{site}{externalPath} -> jobPostingInfo (description, location,
    additionalLocations). A row whose detail was not read is marked `unread` and never passes
    keep(): without that mark every unread row passed as "no band". A tenant answers at most 2,000
    postings to one query: when the first page reports a total of 2,000 or more and no page of the
    list failed, the query is asked again once per value of one facet (_workday_split), and the note
    gives the postings then held beside that facet's count."""
    # An optional fourth part is a JSON object of applied facets, e.g. a country filter for a worldwide
    # tenant whose unfiltered list hits the 2,000 cap and whose split would take too long.
    parts = spec.split("|", 3)
    tenant, shard, site = parts[:3]
    base = json.loads(parts[3]) if len(parts) > 3 and parts[3].strip() else {}
    url = f"https://{tenant}.{shard}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"
    # A company map may list a site name in lower case while the tenant's real site is cased
    # (Careers_Site), and the lower-case name then answers non-JSON. One probe of the title-cased
    # form, reported in the wall either way.
    alt = "_".join(w[:1].upper() + w[1:] for w in site.split("_"))
    probe_note = ""
    def is_json(resp):
        try: resp.json(); return True
        except ValueError: return False
    first = sess.post(url, json={"appliedFacets": base, "limit": 20, "offset": 0, "searchText": ""},
                      headers={**UA, "Content-Type": "application/json"}, timeout=TIMEOUT)
    if (first.status_code != 200 or not is_json(first)) and alt != site:
        url2 = url.replace(f"/{site}/jobs", f"/{alt}/jobs")
        second = sess.post(url2, json={"appliedFacets": base, "limit": 20, "offset": 0, "searchText": ""},
                           headers={**UA, "Content-Type": "application/json"}, timeout=TIMEOUT)
        if second.status_code == 200 and is_json(second):
            url, site, probe_note = url2, alt, f" (site {spec.split('|')[2]!r} failed; {alt!r} answered)"
        else:
            return [], (f"workday {tenant}: site {site!r} HTTP {first.status_code} "
                        f"{'non-JSON' if first.status_code == 200 else ''} and {alt!r} HTTP {second.status_code}: "
                        f"read the real site name off the careers URL")
    elif first.status_code != 200 or not is_json(first):
        return [], f"workday {tenant}: site {site!r} HTTP {first.status_code}{' non-JSON' if first.status_code == 200 else ''}"
    rows, offset, total, stopped = [], 0, None, ""
    facets, split = [], None
    time.sleep(PAUSE)
    while True:
        d, err = None, ""
        for attempt in range(1 + WD_RETRIES):  # a page that fails in passing is asked again
            if attempt: time.sleep(PAUSE)
            try:
                r = sess.post(url, json={"appliedFacets": base, "limit": 20, "offset": offset,
                                         "searchText": ""},
                              headers={**UA, "Content-Type": "application/json"}, timeout=TIMEOUT)
                if r.status_code != 200:
                    err = f"HTTP {r.status_code}"
                    if r.status_code in (502, 503, 504): continue
                    break
                d, err = r.json(), ""; break
            except WD_FAULTS as e:              # a bad URL, schema or header, or a TLS failure: a fault, not asked again
                d, err = None, type(e).__name__; break
            except WD_PASSING as e:             # not JSON, a dropped connection, a timeout, a cut-off body: asked again
                d, err = None, type(e).__name__
            except Exception as e:               # any other error is a fault, not a page failing in passing
                d, err = None, type(e).__name__; break
        if err.startswith("HTTP "):   # keep what was listed, say so, and still read the details below
            stopped = f"  <-- STOPPED: {err} at offset={offset}; the list is longer"; break
        if err:
            stopped = f"  <-- STOPPED: {err} at offset={offset}; the list may be longer"; break
        if not isinstance(d, dict):
            stopped = f"  <-- STOPPED: non-object JSON at offset={offset}; the list may be longer"; break
        # `total` is reported only at offset 0; from offset 40 on it reads 0 with rows still present.
        # Trusting it on every page is why an earlier version stopped at 40 rows. A first page with
        # no total at all means: page until a page comes back empty.
        if offset == 0: total = d.get("total")
        if offset == 0: facets = d.get("facets") or []
        posts = d.get("jobPostings")
        if not isinstance(posts, list):
            stopped = f"  <-- STOPPED: malformed jobPostings at offset={offset}; the list may be longer"; break
        if not posts: break
        malformed = False
        for p in posts:
            if not isinstance(p, dict):
                malformed = True
                continue
            rows.append(_wd_row(p, tenant, shard, site))
        if malformed:
            stopped = f"  <-- STOPPED: malformed posting at offset={offset}; the list may be longer"; break
        offset += 20
        if (total is not None and offset >= total) or offset >= 2000: break
        time.sleep(PAUSE)
    held = len(rows)
    if _wd_capped(total) and not stopped:
        seen = {r_["_path"] for r_ in rows}
        extra, split = _workday_split(url, sess, facets, seen, dict(base) or None)  # slices keep the spec's facets
        rows += [_wd_row(p, tenant, shard, site) for p in extra]
        held = len(seen)
    n = 0
    cxs = url[:-len("/jobs")]
    for row in rows:
        row["unread"] = "YES"                       # until its detail has been read
        if not lane or not lane.search(row["title"]) or (cap and n >= cap): continue
        try:
            dr = sess.get(cxs + row["_path"], headers={**UA, "Accept": "application/json"}, timeout=TIMEOUT)
            row["_detail"] = "ok" if dr.status_code == 200 else f"HTTP {dr.status_code}"
            if dr.status_code == 200:
                info = (dr.json() or {}).get("jobPostingInfo") or {}
                row["text"] = strip_html(info.get("jobDescription") or "")[:60000]
                locs = [info.get("location") or ""] + list(info.get("additionalLocations") or [])
                row["location"] = "; ".join(x for x in locs if x) or row["location"]
                row["req"] = info.get("jobReqId") or row["req"]
                row["unread"] = ""; n += 1
        except Exception as e:
            row["_detail"] = type(e).__name__
        time.sleep(PAUSE)
    note = (f"workday {tenant}: {len(rows)} of total {'not reported' if total is None else total}{probe_note}; "
            + (f"{n} lane rows read from the detail endpoint" + (f" (capped at {cap})" if cap and n >= cap else "")
               if lane else "no --lane, so no detail was read and no row can pass")
            + failed_reads(rows) + stopped)
    if _wd_capped(total):      # a capped tenant: exactly 2,000 is its cap (ats-scrapers 0.3.0, workday.py); more is a count the pages cannot reach
        note += _wd_cap_note(split, held, total)
    elif len(rows) >= 2000 and not stopped:
        note += "  <-- STOPPED at 2,000 rows: this tool pages no further; the list is longer."
    elif total is not None and len(rows) < total and not stopped:
        note += f"  <-- SHORT: the list ended at {len(rows)} of a reported {total}"
    return rows, note

AV_FIELD = re.compile(r'field__label">\s*(City|State|Country)\s*</div>\s*<div class="[^"]*field__value">(.*?)</div>', re.S)

def _avature_place(row, page):
    """A FolderDetail page's JSON-LD can hold a country and a postcode and no city. The page prints City, State
    and Country as labelled fields (the first of each that is not empty is read). Together they are the row's
    location when the page prints a city or a state and the JSON-LD names neither: no addressLocality, no
    addressRegion, and no address given as one string with a comma in it. A JSON-LD remote mark is kept."""
    jp = jsonld_jobposting(page) or {}
    locs = jp.get("jobLocation") or []
    for l in (locs if isinstance(locs, list) else [locs]):
        a = l.get("address") if isinstance(l, dict) else l
        if isinstance(a, list): a = ", ".join(str(x) for x in a if x)
        if isinstance(a, str) and "," in a: return
        if isinstance(a, dict) and (a.get("addressLocality") or a.get("addressRegion")): return
    got = {}
    for k, v in AV_FIELD.findall(page):
        if strip_html(v): got.setdefault(k, strip_html(v))
    if got.get("City") or got.get("State"):
        row["location"] = ", ".join(got[k] for k in ("City", "State", "Country") if got.get(k))
        if str(jp.get("jobLocationType", "")).upper() == "TELECOMMUTE": row["location"] += "; Remote"

AV_HEADER_OPEN = re.compile(r'<div\b[^<>]{0,300}?class="[^"<>]{0,200}?\barticle__header--locations\b[^"<>]{0,200}"[^<>]{0,300}>')

AV_COUNTRY_ONLY = re.compile(r"[A-Z]{2,3}|United States(?: of America)?|USA", re.I)    # a country alone is not a place

def _div_block(page, start, limit=400):
    """The inside of the <div> whose opening tag ends at start: up to the </div> that closes it (nested divs counted)."""
    depth = 1
    for n, t in enumerate(re.finditer(r"<(/?)div\b", page[start:start + 200_000])):
        depth += -1 if t.group(1) else 1
        if depth == 0: return page[start:start + t.start()]
        if n >= limit: break
    return ""
AV_PARAGRAPH = re.compile(r'<p class="paragraph">(.{0,2000}?)</p>', re.S)
AV_LOC_FIELD = re.compile(r'field__label">\s*Locations?\s*</div>\s*<div class="[^"]*field__value">(.*?)</div>', re.S)

def _avature_detail_place(row, page):
    """A JobDetail page whose JSON-LD names no place: its JSON-LD address can be all empty strings (with or
    without TELECOMMUTE, which adds "Remote" after the places), or the page has no JSON-LD. Such a page prints its places in the header, one <p class="paragraph"> each inside
    the "article__header--locations" block (every place of a job that is open in several), or as a
    "Location" or "Locations" field. These, joined with "; ", are the row's location."""
    ld = ld_location(jsonld_jobposting(page) or {})
    if [x for x in ld.split("; ") if x and x != "Remote" and not AV_COUNTRY_ONLY.fullmatch(x)]: return     # JSON-LD names a place
    m = AV_HEADER_OPEN.search(page)
    places = [strip_html(p) for p in AV_PARAGRAPH.findall(_div_block(page, m.end()))] if m else []
    if not any(places): places = [strip_html(v) for v in AV_LOC_FIELD.findall(page)]
    places = [p for p in places if p]
    if places: row["location"] = "; ".join(places + (["Remote"] if "Remote" in ld.split("; ") else []))

AV_FOLDER_HREF = re.compile(r'href="([^"]{0,1500}?/careers/FolderDetail/[^"]{1,1500})"')
AV_NUMBER = re.compile(r"/(\d+)/?(?:[?#].*)?$")
AV_FOLDER_PAGING = re.compile(r"folder(?:Offset|RecordsPerPage)=")
AV_OFFSET = re.compile(r"folderOffset=(\d+)")
AV_PER_PAGE = re.compile(r"folderRecordsPerPage=(\d+)")
AV_COUNT = re.compile(r"\b(\d[\d,]{0,11})\s+results\b(?!\s+per\b)", re.I)

def _avature_folder_jobs(page):
    """The FolderDetail jobs a result page links, as {job: [address, title]} in page order. A job is the number
    its address ends in (before a closing "/" and any ? or #), or the whole address when it ends in none. The
    address kept is the first one linked; the title is the text of the job's first link that has words, or
    None. A link is an <a ...> tag holding the address, read up to its "</a>"; a tag longer than 1,000
    characters on either side of the address, or a text longer than 4,000, is not read for words."""
    jobs = {}
    for m in AV_FOLDER_HREF.finditer(page):
        href = m.group(1)
        n = AV_NUMBER.search(href)
        job = jobs.setdefault(n.group(1) if n else href, [href, None])
        if job[1] is not None: continue
        a = page.rfind("<a", max(0, m.start() - 1000), m.start())
        gt = page.find(">", m.end(), m.end() + 1000)
        if a < 0 or gt < 0 or not page[a + 2:a + 3].isspace() or ">" in page[a:m.start()]: continue
        end = page.find("</a>", gt, gt + 4000)
        if end >= 0: job[1] = strip_html(page[gt + 1:end]) or None
    return jobs

def _avature_address_title(href):
    """A FolderDetail title taken from the address: the part before the job number, or the last part when the
    address ends in no number. A closing "/" and anything from ? or # on are left out first."""
    parts = re.split(r"[?#]", href)[0].rstrip("/").split("/")
    if len(parts) > 1 and parts[-1].isdigit(): parts.pop()
    return parts[-1].replace("-", " ").title()

def avature(co, sess, cap=400, lane=None, **_):
    """No JSON API exists. HTML pagination works.
    co is a slug ({co}.avature.net) or a full base URL for a site on its own domain, such as
    https://careers.example.com/portal. Many tenants answer 406 to plain HTTP clients
    (a client-fingerprint block): that is a wall, not an empty board, and it is not worked around.
    A board links its jobs as JobDetail pages, 12 to a result page, or as FolderDetail pages. A
    board is read as a FolderDetail board when its first page links no JobDetail page, links a
    FolderDetail page, and holds "folderOffset=" or "folderRecordsPerPage=" anywhere in it: a
    FolderDetail link on a page without those is taken for page furniture, and the board for
    empty. See _avature_folder_jobs for what a job is on such a board. It is paged with
    folderOffset. The step is the first of these that is above zero and no more than the jobs
    the first page links: the smallest folderOffset on that page, the smallest
    folderRecordsPerPage on it; otherwise the number of those jobs. A text that two or more
    jobs of one result page share ("View job") is a button, not a title, there and on every
    later page: the title then comes from the address (_avature_address_title). The location
    can come from the job page's fields (_avature_place). When the first page prints "N
    results" and the rows listed come to another number, the note says so; a list that reaches
    the cap with exactly the printed number of rows is not called stopped."""
    base = co.rstrip("/") if co.startswith("http") else f"https://{co}.avature.net"
    origin = re.match(r"https?://[^/]+", base).group(0)
    rows, off, seen, more, pages, step, folder, counted, buttons = [], 0, set(), False, 0, 12, False, None, set()
    while (not cap or off < cap) and pages < 200:   # cap 0 = no cap, as in icims; 200 pages is the hard bound
        query = f"folderOffset={off}" if folder else f"jobRecordsPerPage=12&jobOffset={off}"
        r = sess.get(f"{base}/careers/SearchJobs/?{query}", headers=UA, timeout=TIMEOUT)
        if r.status_code != 200:
            why = " (406 = Avature's client-fingerprint block; needs a browser-like client)" if r.status_code == 406 else ""
            listed = f" (FolderDetail links; {len(rows)} jobs listed before it)" if folder else ""
            return rows, f"avature {co}: HTTP {r.status_code} at offset={off}{why}{listed}"
        links = list(dict.fromkeys(re.findall(r'href="([^"]*?/careers/JobDetail/[^"]+)"', r.text)))
        jobs = {}
        if pages == 0 and not links:
            jobs = _avature_folder_jobs(r.text)
            if jobs and AV_FOLDER_PAGING.search(r.text):
                folder = True
                step = len(jobs)
                for found in (AV_OFFSET.findall(r.text), AV_PER_PAGE.findall(r.text)):
                    sizes = [int(n) for n in found if len(n) <= 7 and int(n) > 0]
                    if sizes and min(sizes) <= len(jobs):
                        step = min(sizes); break
                printed = AV_COUNT.search(strip_html(r.text))
                counted = int(printed.group(1).replace(",", "")) if printed else None
        elif folder:
            jobs = _avature_folder_jobs(r.text)
        if folder:
            texts = [t for _, t in jobs.values() if t]
            buttons.update(t for t in texts if texts.count(t) > 1)   # a text two jobs of a page share: a button
            jobs = {j: [h, None if t in buttons else t] for j, (h, t) in jobs.items()}
            links = [j for j in jobs if j not in seen]
        else:
            links = [h for h in links if h not in seen]
        more = bool(links)
        if not links: break   # an empty page, or a page that only repeats earlier links
        seen.update(links)
        time.sleep(PAUSE)
        for link in links:
            if cap and len(rows) >= cap: break   # the last page is cut at the cap
            href, words = jobs[link] if folder else (link, None)
            u = href if href.startswith("http") else f"{origin}{href}"
            m = re.search(r"/(\d+)$", href)
            row = dict(req=m.group(1) if m else "", title=href.split("/")[-2].replace("-", " ").title(),
                       location="", text="", url=u, posted="")
            if folder:
                if link != href: row["req"] = link
                row["title"] = words or _avature_address_title(href)
            if lane and not lane.search(row["title"]):
                row["unread"] = "YES"   # no detail fetch outside the lane: a large tenant has more than a thousand
            else:
                enrich_from_page(row, sess, _avature_place if folder else _avature_detail_place); time.sleep(PAUSE)
            rows.append(row)
        off += step; pages += 1
    n = sum(1 for r in rows if r.get("_detail") == "ok")
    stop = ""
    if more and not (folder and counted is not None and counted == len(rows)):   # ended on a bound, not on an empty page
        stop = f"  <-- STOPPED at {'--cap ' + str(cap) if cap and off >= cap else 'the 200-page bound'}; the list may be longer"
    elif counted is not None and counted != len(rows):
        stop = f"  <-- the first page says {counted} results: jobs were missed, or links that are not jobs were read"
    elif not rows:   # a 200 page that links no job is not proof of an empty board
        stop = "  <-- the first page links no job: a client check, a moved board or an empty one; open it in a browser before calling it empty"
    return rows, (f"avature {co}: {len(rows)} jobs listed" + (" (FolderDetail links)" if folder else "") + f", {n} job pages read"
                  + (" (lane rows only)" if lane else "") + failed_reads(rows) + stop)

# The request body and headers follow ats-scrapers 0.3.0, phenom.py (MIT; see THIRD_PARTY_NOTICES.md). The POST
# needs the csrf cookie the search-page GET seeds, echoed as x-csrf-token, plus Origin and Referer, or it 403s.
PHENOM_FIELDS = ["category", "jobFamilies", "country", "state", "city", "experienceLevel"]
_CSRF_RX = re.compile(r'"csrfToken"\s*:\s*"([^"]+)"')

def _phenom_post(sess, base, ref, frm, size, selected=None, csrf=None, referer=None, country="us"):
    body = {"lang": f"en_{country}", "deviceType": "desktop", "country": country, "pageName": "search-results",
            "ddoKey": "refineSearch", "sortBy": "", "subsearch": "", "from": frm, "jobs": True,
            "counts": True, "all_fields": PHENOM_FIELDS, "size": size, "clearAll": False,
            "jdsource": "facets", "isSliderEnable": False, "pageId": "page20", "siteType": "external",
            "keywords": "", "global": True, "selected_fields": selected or {}, "locationData": {}}
    if ref: body["refNum"] = ref
    h = {**UA, "Content-Type": "application/json", "Accept": "*/*", "Origin": base, "Referer": referer or base}
    if csrf: h["x-csrf-token"] = csrf
    r = sess.post(f"{base}/widgets", json=body, headers=h, timeout=TIMEOUT)
    if r.status_code != 200: return r.status_code, None
    try:
        return 200, (r.json() or {})
    except ValueError:   # a 200 HTML page: the site is not a Phenom tenant
        return f"200 non-JSON ({r.headers.get('Content-Type', '?')})", None

def _phenom_jobs(payload):
    rs = (payload or {}).get("refineSearch") or {}
    if isinstance(rs, dict):
        for cand in ((rs.get("data") or {}).get("jobs"), rs.get("jobs"), rs.get("hits")):
            if isinstance(cand, list): return cand
    return payload.get("jobs") if isinstance((payload or {}).get("jobs"), list) else []

def _phenom_total(payload):
    rs = (payload or {}).get("refineSearch") or {}
    if not isinstance(rs, dict): return 0
    for v in (rs.get("totalHits"), (rs.get("data") or {}).get("totalHits"), rs.get("hitsCount")):
        if isinstance(v, int): return v
    return 0

def phenom_widget(spec, sess, **_):
    """The site's own search call: POST {base}/widgets, ddoKey refineSearch. refNum is read off the
    search page (phApp), never guessed.
    Facet slicing: when paging returns fewer rows than totalHits, re-query per `category` facet
    value and union, so completeness is measured against totalHits. (An older GET {base}/api/jobs
    route returned no rows on any site tried and is not shipped.)
    spec = 'https://careers.example.com' or 'https://careers.example.com|REFNUM'."""
    base, _, ref = spec.partition("|")
    base = base.rstrip("/")
    tried, csrf, referer, seeded, country = [], None, None, False, "us"
    host = re.sub(r"^https?://", "", base).split("/")[0]
    for path in ("/us/en/search-results", "/global/en/search-results", "/search-results"):
        try:
            pg = sess.get(base + path, headers={**UA, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"},
                          timeout=TIMEOUT)
        except Exception as e:
            tried.append(f"{path}: {type(e).__name__}"); continue
        tried.append(f"{path}: HTTP {pg.status_code}")
        if pg.status_code != 200: continue
        seeded, referer = True, base + path
        if path.startswith("/global/"): country = "global"
        for c in getattr(sess, "cookies", []) or []:   # this tenant's cookie only: one Session serves every employer
            dom = (getattr(c, "domain", "") or "").lstrip(".")
            if "csrf" in c.name.lower() and (not dom or host.endswith(dom)): csrf = c.value
        m = _CSRF_RX.search(pg.text or "")
        if m and not csrf: csrf = m.group(1)
        m = re.search(r'"refNum"\s*:\s*"([A-Za-z0-9]+)"', pg.text or "")
        if m and not ref: ref = m.group(1)
        break
    if not seeded:
        # A fetch error is a wall, not evidence the site is not Phenom: say which it was.
        return [], f"phenom-widget {base}: search page not read ({'; '.join(tried)})"
    rows, seen = [], set()
    def take(jobs):
        n = 0
        for j in jobs or []:
            rid = str(j.get("jobSeqNo") or j.get("jobId") or j.get("reqId") or "")
            if not rid or rid in seen: continue
            seen.add(rid); n += 1
            u = j.get("jobUrl") or j.get("url") or j.get("applyUrl") or f"/job/{j.get('jobId', '')}"
            rows.append(dict(req=str(j.get("reqId") or rid), title=j.get("title") or j.get("jobTitle", ""),
                location=j.get("cityStateCountry") or j.get("location") or
                         "; ".join(filter(None, [j.get("city"), j.get("state")])),
                text=strip_html(j.get("description") or j.get("descriptionTeaser") or ""),   # the teaser is a fraction of the body
                url=u if u.startswith("http") else base + (u if u.startswith("/") else "/" + u),
                posted=str(j.get("postedDate", ""))[:10]))
        return n
    calls = [0]
    def post(frm, sel=None):
        if calls[0]: time.sleep(PAUSE)
        calls[0] += 1
        return _phenom_post(sess, base, ref, frm, 100, sel, csrf=csrf, referer=referer, country=country)
    status, first = post(0)
    if first is None:
        return [], f"phenom-widget {base}: POST /widgets HTTP {status} (csrf {'sent' if csrf else 'not found'}; refNum {ref or 'none'})"
    if not isinstance(first.get("refineSearch"), dict):
        return [], (f"phenom-widget {base}: POST /widgets answered 200 without refineSearch: "
                    f"{json.dumps(first)[:160]} (a wall, not an empty board)")
    total = _phenom_total(first)
    got = _phenom_jobs(first); take(got)
    frm = len(got)
    known = total > 0          # no total in the response: page until a page comes back empty
    while got and (frm < total or not known) and frm < 5000:   # advance by rows returned, not a fixed 100
        _, page = post(frm)
        got = _phenom_jobs(page) if page else []
        if not got or not take(got): break
        frm += len(got)
    sliced = 0
    if total and len(rows) < total:   # fallback only; ats-scrapers pages by `from` alone
        rs = first.get("refineSearch") or {}
        aggs = (rs.get("data") or {}).get("aggregations") or rs.get("aggregations") or []
        for agg in aggs:
            if agg.get("field") != "category": continue
            for val in (agg.get("value") or {}):
                frm = 0
                while True:
                    _, page = post(frm, {"category": [val]})
                    if not page: break
                    got = _phenom_jobs(page)
                    take(got); frm += len(got); sliced += 1
                    if not got or frm >= _phenom_total(page): break
    note = (f"phenom-widget {base}: {len(rows)} of totalHits {total if known else 'not reported'} (csrf {'sent' if csrf else 'none'}; "
            f"refNum {ref or 'none'}; {sliced} facet slices)")
    if total and len(rows) < total * 0.9:
        note += "  <-- INCOMPLETE"
    if (total > 5000 and len(rows) < total) or (not known and frm >= 5000):
        note += "  <-- STOPPED: paging stops at 5,000 rows; the list is longer"
    return rows, note

def amazon(spec, sess, **_):
    """amazon.jobs GET /en/search.json (public). Per ats-scrapers 0.3.0, amazon.py: business_category[]
    is honoured, 400 means past the 10,000-row cap, and `locations` is a list of JSON-encoded strings.
    The qualification fields may be lists. spec = 'category|query': business_category[]=category,
    base_query=query (whether base_query narrows is not established; the gates handle an unnarrowed
    category). The search is fixed to country=USA."""
    cat, _, query = spec.partition("|")
    base_params = {"country": "USA", "result_limit": 100, "sort": "recent"}
    if cat: base_params["business_category[]"] = cat
    if query: base_params["base_query"] = query
    rows, off, total, stop = [], 0, None, ""
    while True:
        r = sess.get("https://www.amazon.jobs/en/search.json", params={**base_params, "offset": off},
                     headers={**UA, "Accept": "application/json"}, timeout=TIMEOUT)
        if r.status_code == 400:                  # past the pagination cap; on the first page, a refusal
            if off == 0: return rows, f"amazon {spec!r}: HTTP 400 on the first page"
            stop = f"  <-- STOPPED: HTTP 400 at offset={off} (the search refuses an offset past its cap); the list may be longer"
            break
        if r.status_code != 200:
            return rows, f"amazon {spec!r}: HTTP {r.status_code} at offset={off}"
        d = r.json() or {}
        if total is None: total = d.get("hits")   # may be absent; then page until empty
        jobs = d.get("jobs") or []
        if not jobs: break
        for j in jobs:
            locs = []
            for e in j.get("locations") or []:
                try: e = json.loads(e) if isinstance(e, str) else e
                except ValueError: continue
                if isinstance(e, dict) and e.get("normalizedLocation"): locs.append(e["normalizedLocation"])
            loc = [j.get("normalized_location") or j.get("location") or ""] + locs
            sj = lambda v: " ".join(v) if isinstance(v, list) else (v or "")   # the qualification fields may be lists
            rows.append(dict(req=str(j.get("id_icims") or j.get("id", "")), title=j.get("title", ""),
                location="; ".join(dict.fromkeys(x for x in loc if x)),
                text=strip_html(sj(j.get("description"))) + " BASIC: " +
                     strip_html(sj(j.get("basic_qualifications"))) + " PREFERRED: " +
                     strip_html(sj(j.get("preferred_qualifications"))),
                url="https://www.amazon.jobs" + (j.get("job_path") or ""),
                posted=str(j.get("posted_date", ""))))
        off += len(jobs)
        if total and off >= total: break
        if off >= 10000:
            stop = "  <-- STOPPED at 10,000 rows, the most the search returns; the list may be longer"; break
        time.sleep(PAUSE)
    if not stop and total and len(rows) < total:
        stop = "  <-- STOPPED short of the reported hits"
    return rows, f"amazon {spec!r}: {len(rows)} rows (hits {total if total is not None else 'not reported'}){stop}"

def successfactors_rss(host, sess, **_):
    """SuccessFactors Recruiting Marketing sites publish RSS 2.0 at /sitemal.xml (the typo is the real
    path; ats-scrapers 0.3.0, successfactors.py). Credential-free and stateless, unlike the
    career{N}.successfactors.com search. host = 'careers.example.com'.
    Titles often end in '(City, State, Country)'; the detail page fills the rest for lane rows,
    with or without --lane: a feed holds thousands of items. The one site tried had no JSON-LD on
    its job pages, so the page text was what got read."""
    base = host.rstrip("/") if host.startswith("http") else f"https://{host}"
    r = sess.get(f"{base}/sitemal.xml", headers={**UA, "Accept": "application/rss+xml, application/xml, text/xml, */*"},
                 timeout=TIMEOUT)
    if r.status_code != 200: return [], f"successfactors-rss {host}: HTTP {r.status_code} on /sitemal.xml"
    rows = []
    def tag(item, t):
        m = re.search(rf"<{t}>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</{t}>", item, re.S)
        return html.unescape(m.group(1).strip()) if m else ""
    for item in re.findall(r"<item>(.*?)</item>", r.text, re.S):
        title, link = tag(item, "title"), tag(item, "link")
        m = re.match(r"^(?P<t>.+?)\s*\((?P<loc>[^()]+)\)\s*$", title)
        if m and not ("," in m["loc"] or re.search(r"\b[A-Z]{2}\b", m["loc"])): m = None   # "(Excel)" is not a place
        rows.append(dict(req=(re.findall(r"/(\d{4,})(?=/|$)", link) or [""])[-1], title=m["t"] if m else title,
                         location=m["loc"] if m else "", text=strip_html(tag(item, "description")),
                         url=link, posted=tag(item, "pubDate")[:16]))
    n = 0
    for row in rows:   # the feed item is a teaser: JSON-LD on the page for lane rows
        if S.lane.search(row["title"]) and row["url"]:
            enrich_from_page(row, sess); time.sleep(PAUSE)
            if row.get("_detail") == "ok": n += 1; continue
        row["unread"] = "YES"
    return rows, f"successfactors-rss {host}: {len(rows)} items in /sitemal.xml, {n} lane rows read" + failed_reads(rows)

_XML_ENT = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'"}

def _xml_text(s):
    """XML's five entities and its numeric character references, decoded in one pass (never twice); any other
    "&", such as a raw "&region=" in a careless sitemap, is left as it is."""
    def one(m):
        e = m.group(1)
        if e[0] != "#": return _XML_ENT[e]
        try: return chr(int(e[2:], 16) if e[1] in "xX" else int(e[1:]))
        except (ValueError, OverflowError): return m.group(0)
    return re.sub(r"&(#[0-9]+|#[xX][0-9a-fA-F]+|amp|lt|gt|quot|apos);", one, s)

def _slug_title(s):
    """A title from a URL slug: percent-decoded, dashes to spaces, runs of spaces closed up."""
    return re.sub(r"\s+", " ", unquote(s).replace("-", " ")).strip()

# A Workday job URL: a tenant's own host (<tenant>.wdN.myworkdayjobs.com/<site>/job/...) or the shared one
# (wdN.myworkdaysite.com/recruiting/<tenant>/<site>/job/...), either with a locale such as en-US first.
WORKDAY_JOB = re.compile(r"https?://[^/]+\.(?:myworkdayjobs\.com/(?:[a-z]{2}-[a-z]{2}/)?[^/]+"
                         r"|myworkdaysite\.com/(?:[a-z]{2}-[a-z]{2}/)?recruiting/[^/]+/[^/]+)/job/[^/]+/(.+?)_([a-z]{0,5}-?\d[\w-]*)$", re.I)
WORKDAY_HOST = re.compile(r"\.myworkday(?:jobs|site)\.com/", re.I)

# Reqs as some career sites write them in a job URL, and a locale path segment such as en, us or nl-nl.
_REQ_LETTERED = re.compile(r"^(?=.*\d{3})[A-Za-z][A-Za-z_]{0,11}(?:-[A-Za-z]{1,4})?-?\d+(?:-\d+)*$")   # r123456, ab-012, r-abc-0123, ab_cd-1-234567
_REQ_SHORT = re.compile(r"^[A-Za-z]{1,4}-?\d{4,}$")                  # one to four letters, an optional dash, four or more digits
_LOCALE_SEG = re.compile(r"^[a-z]{2}(?:[-_][A-Za-z]{2})?$")

def _long_req(s):
    """A req written as one run of eight or more capitals and digits, four of the digits together."""
    return bool(re.match(r"^[A-Z0-9]{8,}$", s) and re.search(r"\d{4}", s))

def _sitemap_slug_row(u):
    """Row from a sitemap URL. Eleven shapes, tried in this order:
    1. Workday's .../job/<place>/<Title-Slug>_<req> (WORKDAY_JOB, the query string aside; the title from the slug
       before the req; the place is left to the page; any other Workday URL gets no title, so the sitemap adapter
       reads the page for it);
    2. an untitled detail URL, .../jobdetails?id=<req>, any id, with or without a locale suffix such as _en or
       _en-us (no title: the sitemap adapter reads the page for it);
    3. the .../job/<req>/<Title-Slug> shape of some Phenom career sites (a req of up to four letters, an
       optional dash and four or more digits, then only digits, dashes or underscores, or a req written as one
       run of eight or more capitals and digits; never on a Workday host);
    4. .../jobs/<req>/<title-slug> (a req that starts with letters and ends in digits, three digits together
       somewhere in it, such as r123456, ab-012 or r-abc-0123);
    5. .../jobs/<req> with nothing after it (a req of one to four letters, an optional dash and four or more
       digits; no title: the sitemap adapter reads the page for it);
    6. .../job/<digits>-<title-slug> (five or more digits, a dash, then the slug, which may end in the place);
    7. .../<title-slug>/job/<id> (a slug with a dash in it before /job/, never a locale such as en-us; an id
       with a digit in it);
    8. .../job/<slug>/<slug>/<req> (two slugs, then a req of one to four letters, an optional dash and four or
       more digits: both slugs make the title, in the URL's order, because the URL does not say which one is the
       place);
    9. .../jobs/<title-and-place>---<state>---<year>-<id>-jobs (seen on some boards: title and city run together
       before the first '---'; the id comes after the year);
    10. .../<title-slug>/<company-id>/<job-id> (a URL that ends in two or more all-digit segments: the title is
        the last segment that is not all digits);
    11. .../<title-slug>/<id>/ (the title from the segment before the id).
    Shapes 4 to 8 are read from the path alone, a query string or fragment aside. Slug titles are percent-decoded.
    The page's JSON-LD fills title, place and text for lane rows."""
    u = u.strip()
    parts = u.rstrip("/").split("/")
    wd = WORKDAY_JOB.match(u.split("?")[0].rstrip("/"))
    if wd:
        return dict(req=wd.group(2), title=_slug_title(wd.group(1)), location="", text="", url=u, posted="", unread="YES")
    if WORKDAY_HOST.search(u):    # a Workday URL the pattern does not read: the page gives the title
        return dict(req="", title="", location="", text="", url=u, posted="", unread="YES")
    jd = re.search(r"/jobdetails\?(?:.*&)?id=([^&#]+?)(?:_[a-z]{2}(?:-[a-z]{2})?)?(?:[&#]|$)", u, re.I)
    if jd:
        return dict(req=jd.group(1), title="", location="", text="", url=u, posted="", unread="YES")
    if (len(parts) >= 3 and not WORKDAY_HOST.search(u) and parts[-3] == "job"
            and (re.match(r"^[A-Za-z]{0,4}-?\d{4,}[\d_-]*$", parts[-2]) or _long_req(parts[-2])) and not parts[-1].isdigit()):
        return dict(req=parts[-2], title=_slug_title(parts[-1]), location="", text="", url=u, posted="", unread="YES")
    p = u.split("?")[0].split("#")[0].rstrip("/").split("/")   # the path alone: some sites put a query string on every job URL
    if len(p) >= 6 and p[-3] == "jobs" and _REQ_LETTERED.match(p[-2]) and re.search(r"[A-Za-z]", p[-1]):
        return dict(req=p[-2], title=_slug_title(p[-1]).title(), location="", text="", url=u, posted="", unread="YES")
    if len(p) >= 5 and p[-2] == "jobs" and _REQ_SHORT.match(p[-1]):
        return dict(req=p[-1], title="", location="", text="", url=u, posted="", unread="YES")    # no title in the URL: the page gives it
    idslug = re.match(r"^(\d{5,})-([A-Za-z].*)$", p[-1]) if len(p) >= 5 and p[-2] == "job" else None
    if idslug:
        return dict(req=idslug.group(1), title=_slug_title(idslug.group(2)).title(), location="", text="", url=u, posted="", unread="YES")
    if (len(p) >= 6 and p[-2] == "job" and "-" in p[-3] and re.search(r"[A-Za-z]", p[-3]) and not _LOCALE_SEG.match(p[-3])
            and re.match(r"^[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*$", p[-1]) and re.search(r"\d", p[-1])):
        return dict(req=p[-1], title=_slug_title(p[-3]).title(), location="", text="", url=u, posted="", unread="YES")
    if len(p) >= 7 and p[-4] == "job" and _REQ_SHORT.match(p[-1]) and re.search(r"[A-Za-z]", p[-3]) and re.search(r"[A-Za-z]", p[-2]):
        return dict(req=p[-1], title=_slug_title(p[-3] + "-" + p[-2]).title(), location="", text="", url=u, posted="", unread="YES")
    m = re.match(r"(.+?)---[a-z-]+---\d{4}-(\d+)-jobs$", parts[-1]) if parts else None
    if m:
        return dict(req=m.group(2), title=_slug_title(m.group(1)).title(),
                    location="", text="", url=u, posted="", unread="YES")
    # .../<city>/<title-slug>/<company-id>/<job-id> (Radancy career sites): step back
    # over every all-digit segment; when the last segment is not all digits, the old rule (the one before it) stands.
    i = len(parts) - 1
    while i > 3 and parts[i].isdigit(): i -= 1
    if i == len(parts) - 1: i = len(parts) - 2
    return dict(req=(re.findall(r"/(\d{5,})/?$", u) or [""])[0],
                title=_slug_title(parts[i]).title() if len(u.split("/")) > 4 else u,
                location="", text="", url=u, posted="", unread="YES")


SITEMAP_UNTITLED_MAX = 2000   # untitled pages read per sitemap at most, --cap 0 included: each is a whole page
SITEMAP_WALL_RUN = 3          # refusals in a row (HTTP 403, 429 or 503) that end a sitemap's page reads: a wall

LABELLED_PLACES = re.compile(r'<span class="item--name">\s*Locations?(?:\(s\))?\s*</span>\s*<span class="item--value">(.{0,3000}?)</span>', re.S | re.I)

def _sitemap_places(row, page):
    """The remote places of a job page read from a sitemap, where the JSON-LD gives the head office's address
    for them, without TELECOMMUTE. One career-site layout prints them in a labelled "Location(s)" field: one place,
    or a list with one place per <li>. The places that _remote_names takes are added after the JSON-LD's own, as
    the page writes them. A page without the field, or with no such place in it, sets nothing."""
    ld = [x for x in ld_location(jsonld_jobposting(page) or page_jobposting(page)).split("; ") if x]
    listed = []
    for value in LABELLED_PLACES.findall(page):
        listed += [strip_html(x).strip() for x in (re.findall(r"<li[^>]*>(.*?)</li>", value, re.S) or [value])]
    more = _remote_names(listed, ld)
    if more: row["location"] = "; ".join(dict.fromkeys(ld + more))

def sitemap(url, sess, cap=400, lane=None, **_):
    """A jobs sitemap: one row per distinct, non-empty <loc> (stripped; XML's own entities and numeric references decoded), the title
    read from the URL (_sitemap_slug_row). Sitemap indexes and .gz files are not followed. A sitemap row has
    no location and no text, so it cannot pass the place gate until its page is read. With --lane, rows are
    taken in sitemap order: a row whose URL carries no title has its page read for the JSON-LD title (that
    read is the row's only one; a second URL for a req whose page already answered, such as another
    locale's, is not read), and a lane-titled row gets its JSON-LD, once for a posting listed under several locale paths (an English page when there is one); every other row stays unread. Every page
    read counts against the cap, titled or not, and untitled pages stop at SITEMAP_UNTITLED_MAX whatever the
    cap; SITEMAP_WALL_RUN refusals in a row (403, 429, 503) end the reads as a wall. The note counts what any of
    these left unread, the pages that answered without a title, and the lane rows read with no place."""
    r = sess.get(url, headers=UA, timeout=TIMEOUT)
    if r.status_code != 200: return [], f"sitemap {url}: HTTP {r.status_code}"
    found = [x for x in (_xml_text(u.strip()) for u in re.findall(r"<loc>([^<]+)</loc>", r.text)) if x]
    locs = list(dict.fromkeys(found))
    rows = [_sitemap_slug_row(u) for u in locs]
    # A posting listed under several locale paths (/en/jobs/x and /nl-nl/jobs/x): its page is read once, an English one when there is one.
    best, twin = {}, [None] * len(rows)
    for k, row in enumerate(rows):
        if not (row["title"] and row["req"]): continue
        segs = row["url"].split("?")[0].rstrip("/").split("/")[3:]
        loc = [s.lower() for s in segs if _LOCALE_SEG.match(s)]
        if not loc: continue
        key = tuple(s for s in segs if not _LOCALE_SEG.match(s))
        en = any(s == "en" or s.startswith(("en-", "en_")) for s in loc)
        if key not in best or (en and not best[key][1]): best[key] = (k, en)
        twin[k] = key
    n = in_lane = reads = untitled = untitled_reads = titled = no_title = same_req = 0
    lane_skipped = untitled_capped = untitled_over = 0
    answered = set()                      # reqs whose untitled page answered
    wall, refused_run, stopped_at = ("HTTP 403", "HTTP 429", "HTTP 503"), 0, None
    if lane:
        for k, row in enumerate(rows):
            if refused_run >= SITEMAP_WALL_RUN: stopped_at = k; break
            if not row["title"]:          # no title in the URL: the page gives it
                untitled += 1
                if row["req"] and row["req"] in answered: same_req += 1; continue
                if cap and reads >= cap: untitled_capped += 1; continue
                if untitled_reads >= SITEMAP_UNTITLED_MAX: untitled_over += 1; continue
                key = row["req"]          # the URL's req: the page's JSON-LD identifier may replace it
                enrich_from_page(row, sess, _sitemap_places); time.sleep(PAUSE); reads += 1; untitled_reads += 1
                refused_run = refused_run + 1 if row.get("_detail") in wall else 0   # untitled read
                if row.get("_detail") != "ok": continue
                if key: answered.add(key)
                if not row["title"]: no_title += 1; row["text"] = ""; continue
                titled += 1
                if not lane.search(row["title"]): row["text"] = ""; continue   # read for its title only: never a pass
                in_lane += 1; row["unread"] = ""; n += 1
                continue
            if not lane.search(row["title"]): continue
            if twin[k] and best[twin[k]][0] != k: same_req += 1; continue   # another locale of a posting that is read once
            in_lane += 1
            if cap and reads >= cap: lane_skipped += 1; continue
            enrich_from_page(row, sess, _sitemap_places); time.sleep(PAUSE); reads += 1
            refused_run = refused_run + 1 if row.get("_detail") in wall else 0       # lane read
            if row.get("_detail") == "ok": row["unread"] = ""; n += 1
    workday_urls = sum(1 for u in locs if WORKDAY_HOST.search(u))
    no_place = sum(1 for row in rows if row.get("unread") == "" and not row["location"])
    return rows, (f"sitemap {url}: {len(locs)} URLs" + (f" ({len(found) - len(locs)} repeated URLs dropped)" if len(found) > len(locs) else "")
                  + f", {n} lane rows read" + (f" ({no_place} with no place: the place gate drops them unless the pay line names a home place)" if no_place else "")
                  + (f", {titled} of {untitled} untitled pages gave a title" if untitled else "")
                  + (f", {same_req} more URLs for a req already read not read" if same_req else "")
                  + ("" if lane else " (none: pass --lane, or no row can pass the place gate)") + failed_reads(rows)
                  + (f"  <-- {no_title} pages answered with no JSON-LD title" if no_title else "")
                  + (f"  <-- CAPPED at {cap} page reads: {lane_skipped} of {in_lane} lane rows"
                     + (f" and {untitled_capped} of {untitled} untitled pages" if untitled else "") + " not read. Use --cap 0."
                     if lane_skipped or untitled_capped else "")
                  + (f"  <-- {untitled_over} untitled pages not read: at most {SITEMAP_UNTITLED_MAX} are read per sitemap, --cap 0 included"
                     if untitled_over else "")
                  + (f"  <-- STOPPED: refused {SITEMAP_WALL_RUN} times in a row (HTTP 403, 429 or 503: a wall); {len(rows) - stopped_at}"
                     " rows after it not read" if stopped_at is not None else "")
                  + (f"  <-- {workday_urls} Workday URLs: the Workday siteMap.xml files tried listed 100 postings at most,"
                     " so this list may be cut; the workday adapter reads the whole list" if workday_urls >= 100 else ""))

def oracle(spec, sess, lane=None, cap=400, **_):
    """Oracle Recruiting Cloud, Candidate Experience (public, no sign-in). spec = 'host|siteNumber',
    e.g. 'careers.example.com|CX_1' (host from the careers page, siteNumber from its
    /hcmUI/CandidateExperience/en/sites/<site> link). List: GET {host}/hcmRestApi/resources/latest/
    recruitingCEJobRequisitions?expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber=..,
    limit=..,offset=..; the rows sit under items[0].requisitionList only when that expand is given, and
    items[0].TotalJobsCount is the total. Lane rows get recruitingCEJobRequisitionDetails (finder ById),
    whose description, qualifications and responsibilities carry the clearance text; the pay line is a
    flex field (a prompt such as a target salary range; some postings give only "Negotiable")."""
    host, _, site = spec.partition("|")
    base = f"https://{host}/hcmRestApi/resources/latest"
    hdr = {**UA, "Accept": "application/json"}
    rows, off, total, stop, lim, seen_ids = [], 0, None, "", 100, set()
    while True:
        url = (f"{base}/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList.secondaryLocations"
               f"&finder=findReqs;siteNumber={site},limit={lim},offset={off},sortBy=POSTING_DATES_DESC")
        try:
            r = sess.get(url, headers=hdr, timeout=TIMEOUT)
            if r.status_code == 200: items = (r.json() or {}).get("items") or [{}]
        except Exception as e:
            if off == 0: return rows, f"oracle {spec!r}: {type(e).__name__} on the first page"
            stop = f"  <-- STOPPED: {type(e).__name__} at offset={off}; the list may be longer"; break
        if r.status_code != 200:
            if off == 0: return rows, f"oracle {spec!r}: HTTP {r.status_code} on the first page"
            stop = f"  <-- STOPPED: HTTP {r.status_code} at offset={off}; the list may be longer"; break
        it = items[0] or {}
        if total is None: total = it.get("TotalJobsCount")
        reqs = it.get("requisitionList")
        if reqs is None:
            stop = f"  <-- STOPPED: no requisitionList at offset={off} (the expand was refused?)"; break
        if not reqs: break
        new = 0
        for j in reqs:
            jid = str(j.get("Id", ""))
            if jid and jid in seen_ids: continue   # a posting added mid-run shifts the pages by one
            seen_ids.add(jid); new += 1
            locs = [j.get("PrimaryLocation") or ""] + [x.get("Name") or "" for x in j.get("secondaryLocations") or []]
            rows.append(dict(req=str(j.get("Id", "")), title=str(j.get("Title") or ""),
                             location="; ".join(dict.fromkeys(x for x in locs if x)),
                             text=strip_html(" ".join(str(j.get(k) or "") for k in
                                  ("ShortDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr")))[:60000],
                             url=f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{j.get('Id', '')}",
                             posted=str(j.get("PostedDate") or ""), unread="YES"))
        off += len(reqs)
        if not new: stop = f"  <-- STOPPED: page at offset={off - len(reqs)} repeated earlier rows"; break
        if total is not None and off >= total: break
        if off >= 20000: stop = "  <-- STOPPED at 20,000 rows"; break
        time.sleep(PAUSE)
    n = 0
    for row in rows:
        if not lane or not lane.search(row["title"]) or (cap and n >= cap): continue
        try:
            dr = sess.get(f'{base}/recruitingCEJobRequisitionDetails?expand=all&onlyData=true'
                          f'&finder=ById;Id=%22{row["req"]}%22,siteNumber={site}', headers=hdr, timeout=TIMEOUT)
            row["_detail"] = "ok" if dr.status_code == 200 else f"HTTP {dr.status_code}"
            if dr.status_code == 200:
                d = ((dr.json() or {}).get("items") or [{}])[0] or {}
                row["text"] = strip_html(" ".join(str(d.get(k) or "") for k in
                    ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr",
                     "CorporateDescriptionStr")))[:60000]
                flex = "; ".join((f'{x.get("Prompt")}: ' if x.get("Prompt") else "") + f'{x.get("Value")}' for x in d.get("requisitionFlexFields") or []
                                 if x.get("Value"))
                if flex: row["text"] = (flex + ". " + row["text"])[:60000]   # the pay line often sits here
                locs = [d.get("PrimaryLocation") or ""] + [x.get("Name") or "" for x in d.get("secondaryLocations") or []]
                row["location"] = "; ".join(dict.fromkeys(x for x in locs if x)) or row["location"]
                row["posted"] = str(d.get("ExternalPostedStartDate") or row["posted"])
                row["unread"] = ""; n += 1
        except Exception as e:
            row["_detail"] = type(e).__name__
        time.sleep(PAUSE)
    if not stop and total is not None and len(rows) < total:
        stop = "  <-- STOPPED short of TotalJobsCount"
    note = (f"oracle {spec!r}: {len(rows)} of total {'not reported' if total is None else total}; "
            + (f"{n} lane rows read from the detail endpoint" + (f" (capped at {cap})" if cap and n >= cap else "")
               if lane else "no --lane, so no detail was read and no row can pass")
            + failed_reads(rows) + stop)
    return rows, note


def jibe(base, sess, **_):
    """iCIMS Attract (Jibe) career sites: GET {base}/api/jobs?page=N&limit=100
    returns totalCount and each job's full description. The salary_* fields can be 0, so the band is
    read from the description text like any other text band."""
    base = base.rstrip("/")
    if not base.startswith("http"): base = "https://" + base
    rows, seen, page, total = [], set(), 1, None
    while True:
        r = sess.get(f"{base}/api/jobs?page={page}&limit=100",
                     headers={**UA, "Accept": "application/json"}, timeout=TIMEOUT)
        if r.status_code != 200:
            return rows, f"jibe {base}: HTTP {r.status_code} on page {page} after {len(rows)} rows"
        try:
            d = r.json()
        except ValueError:
            return rows, f"jibe {base}: page {page} answered 200 without JSON (a wall, not an empty board)"
        if total is None:
            total = d.get("totalCount")
            total = str(total).replace(",", "").strip()
            total = int(total) if total.isdigit() else None    # a count sent as text ("3,000"), or none
        jobs = d.get("jobs") or []
        new = 0
        for j in jobs:
            j = (j.get("data") or j) if isinstance(j, dict) else {}
            if not isinstance(j, dict): continue
            rid = str(j.get("req_id") or j.get("slug") or "")
            if not rid or rid in seen: continue
            seen.add(rid); new += 1
            text = " ".join(strip_html(j.get(k) or "") for k in ("description", "qualifications", "responsibilities"))
            text = re.sub(r"\bUSD\s*\$", "$", text)    # "USD $X - USD $Y /Yr." is unread by bands()
            lo, hi = j.get("salary_min_value") or 0, j.get("salary_max_value") or 0
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and 30_000 <= lo <= hi:
                text += f" ${int(lo)} - ${int(hi)}"      # a structured yearly range, when a site fills it
            rows.append(dict(req=rid, title=j.get("title", ""),
                location=j.get("full_location") or j.get("location_name") or "",
                text=text,
                url=(j.get("meta_data") or {}).get("canonical_url") or f"{base}/jobs/{j.get('slug', rid)}",
                posted=str(j.get("posted_date") or "")[:10]))
        if not jobs or not new or (total is not None and len(rows) >= total) or page >= 50: break
        page += 1; time.sleep(PAUSE)
    short = total is not None and len(rows) < total
    return rows, (f"jibe {base}: {len(rows)} of totalCount {total if total is not None else 'not reported'}"
                  + ("  <-- STOPPED short of totalCount" if short else ""))


# kind -> the parts of its spec when the spec is written a|b|c, else None.
KINDS = {"greenhouse": None, "lever": None, "ashby": None, "icims": None, "sitemap": None, "avature": None,
         "phenom_widget": None, "successfactors_rss": None, "jibe": None,
         "amazon": None, "workday": ("tenant", "shard", "site"), "oracle": ("host", "siteNumber"), "eightfold": ("host", "domain.com")}
ADAPTERS = {"greenhouse": greenhouse, "lever": lever, "ashby": ashby, "icims": icims, "sitemap": sitemap,
            "avature": avature, "phenom_widget": phenom_widget, "successfactors_rss": successfactors_rss,
            "workday": workday, "eightfold": eightfold, "amazon": amazon, "oracle": oracle,
            "jibe": jibe}


ATS_FINGERPRINTS = [
    ("workday",    r"https?://([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?(?!wday\b)([A-Za-z0-9_-]+)"),
    ("phenom",     r'"refNum"\s*:\s*"([A-Za-z0-9]+)"'),
    ("eightfold",  r"([a-z0-9-]+)\.eightfold\.ai"),
    ("icims",      r"([a-z0-9-]+)\.icims\.com"),
    ("avature",    r"([a-z0-9-]+)\.avature\.net"),
    ("greenhouse", r"(?:boards(?:-api)?|job-boards)\.greenhouse\.io/(?:v1/boards/|embed/job_(?:board|app)(?:/js)?\?(?:[^\"'\s&]+&)*for=)?(?!embed\b)([A-Za-z0-9_]+)"),
    ("lever",      r"jobs\.lever\.co/([a-z0-9-]+)"),
    ("ashby",      r"jobs\.ashbyhq\.com/([A-Za-z0-9-]+)"),
    ("successfactors", r"(career\d*\.successfactors\.(?:com|eu)[^\"' ]*company=[A-Za-z0-9]+)"),
    ("oracle",     r"([a-z0-9-]+\.fa\.[a-z0-9-]+\.oraclecloud\.com)"),
    ("taleo",      r"([a-z0-9-]+)\.taleo\.net"),
    ("radancy",    r"(tbcdn\.talentbrew\.com|radancy)"),
]

def discover(domain, sess):
    """Read the careers page HTML and report every ATS fingerprint in it -- a route read off the
    real page instead of a guessed tenant. Workday matches print as tenant|shard|site."""
    u = domain if domain.startswith("http") else f"https://{domain}"
    try:
        r = sess.get(u, headers={**UA, "Accept": "text/html"}, timeout=TIMEOUT, allow_redirects=True)
    except Exception as e:
        print(f"discover {u}: {type(e).__name__} {e}"); return
    print(f"discover {u} -> HTTP {r.status_code} at {r.url}  ({len(r.text)} bytes)")
    found = False
    for kind, rx in ATS_FINGERPRINTS:
        hits = sorted(set("|".join(m) if isinstance(m, tuple) else m for m in re.findall(rx, r.text)))
        if hits:
            found = True; print(f"  {kind:<15} {', '.join(hits[:6])}")
    if not found:
        print("  no ATS fingerprint in the HTML (JS-rendered, or behind a bot check). A wall, not a zero.")

PROBE = [("icims", "https://{slug}.icims.com/sitemap.xml"),
         ("sitemap", "{base}/jobs_sitemap.xml"),
         ("greenhouse", "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"),
         ("ashby", "https://api.ashbyhq.com/posting-api/job-board/{slug}"),
         ("lever", "https://api.lever.co/v0/postings/{slug}?mode=json"),
         ("avature", "https://{slug}.avature.net/careers/SearchJobs/"),
         ("eightfold", "https://{slug}.eightfold.ai/api/pcsx/search?domain={dom}&query=&location=&start=0")]

def probe(domain, sess):
    host = re.sub(r"^https?://", "", domain).split("/")[0]      # a URL is accepted as well as a domain
    slug = re.sub(r"^(www\.|careers\.|jobs\.)", "", host).split(".")[0]
    dom = re.sub(r"^(www\.|careers\.|jobs\.)", "", host)
    base = domain if domain.startswith("http") else f"https://careers.{dom}"
    print(f"\nprobing {dom}   slug={slug}")
    print("  (a company-to-ATS map exists in ats-scrapers, MIT: github.com/kalil0321/ats-scrapers --")
    print("   use it instead of probing where you can, and verify what it says: such a map goes stale)")
    for kind, tmpl in PROBE:
        u = tmpl.format(base=base.rstrip("/"), slug=slug, dom=dom)
        try:
            r = sess.get(u, headers=UA, timeout=15)
            hit = "HIT " if r.status_code == 200 and len(r.content) > 400 else "    "
            print(f"  {hit}{r.status_code:>3}  {kind:<10} {u}")
        except Exception as e:
            print(f"       ERR  {kind:<10} {u}  {type(e).__name__}")
    print("  note: Workday is POST-only and Phenom needs its search page first; neither is probed here. Use --discover.")

# ---------------------------------------------------------------- GATE 2

def band_high(r):
    return int(r["band_high"]) if str(r.get("band_high", "")).isdigit() else None

NOT_REMOTE = re.compile(r"\b(?:not|non|no)[- ]?(?:remote|telework)\b", re.I)

def in_metro(where):
    """True when the location names a home place, or is remote and not tied to another country.
    "Remote" alone used to pass, so "Remote - United Kingdom" and "Bangalore - Remote" passed.
    A remote-only match now also needs no foreign place, or a home-country mark."""
    where = NOT_REMOTE.sub(" ", where)                             # "not remote", "non-remote", "no remote"
    if not S.metro.search(where): return False
    if S.metro.search(S.remote.sub("", where)): return True       # a home place matched on its own
    for part in re.split(r"[;|]", where):                          # remote-only: judge each listed location
        if S.remote.search(part) and (S.home.search(part) or not S.foreign.search(part)):
            return True
    return False

def clearance_blocks(r):
    """True when the settings say to drop postings that ask for an active clearance, and this one does."""
    return S.drop_active_clearance and r["clearance"] == "ACTIVE REQUIRED"

TITLE_REMOTE = re.compile(r"\bremote(?:\s*(?:[-\u2013,:/(\[]\s*)?(?:US|U\.S\.|USA|United States))?\s*(?:[)\]]\s*)?$", re.I)
TEXT_REMOTE = re.compile(r"\bthis (?:role|position|job) is (?:an? )?(?:(?:fully|completely|100%) )?remote\b"
                         r"|\blocation: ?(?:(?:US|U\.S\.|USA|United States) ?[-\u2013,]? ?)?(?:(?:fully|100%) )?remote\b", re.I)
TEXT_IF = re.compile(r"\b(?:if|whether(?: or not)?|when|where|unless) $", re.I)      # "If this position is remote, you need a private workspace."
TEXT_NO = re.compile(r"(?:[ -](?:work(?:ing)?|options?|eligible))?"      # "Location: Remote work is not available", "This job is remote: No"
                     r"(?: (?:(?:is|are|will|can) ?not|(?:is|are|wo|ca)n['\u2019]t)\b| not (?:available|offered|possible|permitted|allowed)\b| ?[?:] ?(?:no|none|n/a)\b)"
                     r"|[ -]sensing\b", re.I)

def _text_says_remote(text):
    """True when a sentence such as "This role is remote", a field such as "Job Location: Remote", or the settings'
    own metro.remote_wording says so. A sentence or field does not count after "if", "whether", "when", "where" or
    "unless", when it goes on to say no, or when a place on the foreign list follows within 40 characters of the same sentence
    with no home-country mark there."""
    if S.remote_wording and S.remote_wording.search(text): return True
    for m in TEXT_REMOTE.finditer(text):
        if TEXT_IF.search(text[max(0, m.start() - 20):m.start()]) or TEXT_NO.match(text, m.end()): continue
        near = re.split(r"(?<![A-Z])\.|[;|]", text[m.end():m.end() + 40])[0]      # to the end of the sentence; "U.S." does not end one
        if S.home.search(near) or not S.foreign.search(near): return True
    return False

def with_remote(where, title, text, said=False):
    """The location, with "<place> - Remote" added for each listed place in the home country (not for one it calls
    "not remote") when the posting itself says the role is remote: a title that ends in "remote", its text (_text_says_remote), or, `said`, the location type in a
    page's own data. Some employers list the state or the office a remote hire is filed under
    and say remote nowhere in the location. A place with no home-country mark is left alone: the foreign list is
    short, so "Ottawa, ON, CA - Remote" would pass. Nothing is added when the location passes as it stands, when
    it would still not pass (metro.accept_remote false), or when the remote place is abroad: the location names a
    remote place already and fails on it, or the title names a place on the foreign list and no home-country mark,
    whose capitals do not matter there (a title taken from an address says "Us Or Canada")."""
    if in_metro(where) or not (said or TITLE_REMOTE.search(NOT_REMOTE.sub(" ", title)) or _text_says_remote(text)): return where
    if S.remote.search(NOT_REMOTE.sub(" ", where)): return where                       # "Remote - Canada; United States"
    if S.foreign.search(title) and not (S.home.search(title) or S.home.search(title.upper())): return where   # "Controller, Canada (Remote)"
    more = "; ".join([where] + [f"{p.strip()} - Remote" for p in re.split(r"[;|]", where) if S.home.search(p) and not NOT_REMOTE.search(p)])
    return more if in_metro(more) else where

def place_ok(r):
    """The location passes in_metro, or the band read for this posting is labelled with a home place.
    A band label is tested against the places only: "the range for remote employees" must not put
    a posting in another city through the gate."""
    return in_metro(r.get("location") or "") or bool(r.get("band_ctx") and S.places.search(r["band_ctx"]))

def keep_but_for_band(r, clearance=True):
    """Every gate except the pay floor. clearance=False leaves the clearance choice out too."""
    if clearance and clearance_blocks(r): return False
    if r.get("expired") == "YES": return False
    if r.get("listed") == "UNLISTED": return False
    if r.get("unread") == "YES": return False   # listed but never read: no band, no clearance wording
    if S.junior.search(r.get("title") or ""): return False
    return place_ok(r)

def keep(r, floor, clearance=True):
    # The level gate is the published band, not words in the title: a title-word gate hides the
    # roles whose titles carry no level word. A board with no band passes every title through.
    if not keep_but_for_band(r, clearance): return False
    bh = band_high(r)
    return not (bh is not None and bh < floor)

def title_gate(r):
    """The title-word gate from the settings, used ONLY by --delta to show what such a gate hides.
    Never used to filter."""
    ok, no = S.title_gate
    t = r.get("title") or ""
    return bool(ok.search(t)) and not no.search(t)


def markdown_cell(value):
    """Keep untrusted values inside a single Markdown table cell."""
    text = html.escape(str(value or ""), quote=False).replace("\\", "\\\\")
    text = re.sub(r"([`*_{}\[\]#+!>])", r"\\\1", text)
    return text.replace("|", r"\|").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")


def url_cell(value):
    """A URL in a Markdown cell, left as written so it can be copied and followed. Only what would end
    the cell or the line, open an HTML tag, or form a Markdown link ([, ], ( and )) is percent-encoded;
    nothing is escaped with a backslash."""
    text = str(value or "").replace("\r", "").replace("\n", "").replace("\t", "")
    for ch, enc in (("|", "%7C"), ("<", "%3C"), (">", "%3E"), (" ", "%20"), ("`", "%60"),
                    ("[", "%5B"), ("]", "%5D"), ("(", "%28"), (")", "%29")):
        text = text.replace(ch, enc)
    return text


def write_delta(path, uniq, floor, walls, employers):
    """The band gate against the title-word gate, on the same enumeration."""
    new = [r for r in uniq if keep(r, floor)]
    base = [r for r in uniq if keep_but_for_band(r)]
    surfaced = [r for r in new if not title_gate(r)]
    dropped = [r for r in base if title_gate(r) and not keep(r, floor)]
    kept_both = [r for r in new if title_gate(r)]
    def line(r):
        bh = band_high(r)
        band = (f"${int(r['band_low'] or 0):,} - ${bh:,} ({r['band_src']}: {r['band_ctx']})"
                if bh else "no band published")
        return "| " + " | ".join([markdown_cell(v) for v in
                                  (r["employer"], r["title"], r["location"], band, r["clearance"])]
                                 + [url_cell(r["url"])]) + " |"
    hdr = "| employer | title | location | band read | clearance verdict | url |\n|---|---|---|---|---|---|"
    out = [f"# Gate delta, band floor ${floor:,}, {date.today().isoformat()}", "",
           f"Employers: {', '.join(markdown_cell(e) for e in employers)}. Enumerated {len(uniq)}; pass the band gate {len(new)}; "
           f"pass the title gate {len(kept_both) + len(dropped)}.", "",
           f"## Surfaced by the band gate, hidden by the title gate ({len(surfaced)})", hdr]
    out += [line(r) for r in sorted(surfaced, key=lambda r: (r["employer"], r["title"]))]
    out += ["", f"## Dropped by the band floor, passed by the title gate ({len(dropped)})", hdr]
    out += [line(r) for r in sorted(dropped, key=lambda r: (r["employer"], r["title"]))]
    out += ["", f"## Pass both gates ({len(kept_both)})", hdr]
    out += [line(r) for r in sorted(kept_both, key=lambda r: (r["employer"], r["title"]))]
    out += ["", "## Walls", ""] + [f"- {markdown_cell(w)}" for w in walls]
    out += ["", "Liveness: the list endpoint is truth. This file does not quote the qualifications or the "
            "clearance line of a role; posting_census.py reads those from the posting."]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")

# ---------------------------------------------------------------- MAIN

def main():
    ap = argparse.ArgumentParser(description="Enumerate employers' open roles by ATS and gate them on the published band, place and clearance wording.")
    ap.add_argument("--config", default="config.json", help="the settings file (see config.example.json)")
    ap.add_argument("--only", help="comma-separated names from the settings file")
    ap.add_argument("--probe", help="domain: try each ATS list endpoint with a guessed slug")
    ap.add_argument("--discover", help="careers URL/domain: print the ATS fingerprints in its HTML")
    ap.add_argument("--candidates", action="store_true", help="also run the `candidates` section of the settings")
    ap.add_argument("--lane", action="store_true",
                    help="read details for titles in the lane only (iCIMS, Avature, Eightfold); "
                         "Workday, Oracle and sitemap details are read only with this flag")
    ap.add_argument("--floor", type=int, help="pay floor for this run; default: pay_floor in the settings")
    ap.add_argument("--out", default="roles.csv", help="the CSV of kept roles (default: roles.csv)")
    ap.add_argument("--deep", action="store_true",
                    help="per-job detail fetch (Greenhouse salary) for every row. Slow.")
    ap.add_argument("--cap", type=int, default=400,
                    help="most rows or detail pages read per employer by the adapters that take a cap "
                         "(iCIMS, Workday and Oracle details, Avature, sitemap); 0 = no cap, though Avature still "
                         "stops at 200 pages and a sitemap reads at most 2,000 pages for their titles (default: 400)")
    ap.add_argument("--delta", help="write a markdown delta: the band gate against the title gate in the settings")
    a = ap.parse_args()

    sess = requests.Session()
    if a.probe: probe(a.probe, sess); return          # these two need no settings: they are how a
    if a.discover: discover(a.discover, sess); return  # route is found before it is written down

    try:
        configure(sweep_settings.load(a.config, known_ats=KINDS))
    except sweep_settings.SettingsError as e:
        sys.exit(f"settings: {e}")
    if a.delta and not S.title_gate:
        sys.exit("settings: --delta needs a `title_gate` section (pass, fail) to compare the band gate with")
    floor = S.pay_floor if a.floor is None else a.floor

    targets = dict(S.employers)
    if a.candidates: targets.update(S.candidates)
    if a.only:
        wanted = [x for x in a.only.split(",") if x]
        missing = [x for x in wanted if x not in targets]
        if missing:   # say so: a name skipped without a word reads as an employer with no roles
            print(f"  --only names not defined (a candidate needs --candidates): {', '.join(missing)}")
        targets = {k: v for k, v in targets.items() if k in wanted}
    # An entry that is never fetched is a standing wall: it is listed on every run, whatever
    # --only and --candidates say, so that its absence from the results is never read as a result.
    for k, v in {**S.employers, **S.candidates}.items():
        if v[0] in sweep_settings.NOT_FETCHED: targets.setdefault(k, v)

    all_rows, walls = [], []
    for name, (kind, arg) in targets.items():
        if kind in sweep_settings.NOT_FETCHED:
            walls.append(f"{name}: {kind}: {arg}" + ("; run --discover" if kind == "unknown" else ""))
            print("  " + walls[-1]); continue
        try:
            rows, note = ADAPTERS[kind](arg, sess, deep=a.deep, cap=a.cap, lane=S.lane if a.lane else None)
        except Exception as e:
            rows, note = [], f"{name}: {type(e).__name__} {e}"
        walls.append(note); print("  " + note)
        for r in rows:
            for k in ("title", "location", "text", "req", "url"):   # an API's explicit null is not a string, nor is a number
                r[k] = str(r.get(k) or "")
            r["location"] = with_remote(r["location"], r["title"], r["text"])
            hay = f"{r['title']} {r['text']}"
            b = bands(hay)
            ctx, lo, hi = metro_band(b)
            src = "text" if hi else ""
            # JSON-LD baseSalary is the posting-wide range; a metro-labelled text band is the metro figure and wins.
            if r.get("ld_low") and not (ctx and S.metro.search(ctx)):
                lo, hi, ctx, src = r["ld_low"], r["ld_high"], "JSON-LD", "JSON-LD"
            if r.get("pay_high"): lo, hi, ctx, src = r["pay_low"], r["pay_high"], r["pay_ctx"], r["pay_src"]
            r.update(employer=name, clearance=clearance_verdict(hay),
                     band_ctx=ctx or "", band_low=lo or "", band_high=hi or "", band_src=src,
                     band_top_all=max([t[2] for t in b] + [int(hi or 0)]) or "")
            all_rows.append(r)

    best = {}
    for r in all_rows:                       # cross-posts collapse on employer+req; the URL when there is no req.
        k = (r["employer"], r["req"] or r["url"])
        # Of two rows with one req, the one that passes the gates is kept: a requisition posted
        # for another city first must not hide the same requisition posted for home.
        if k not in best or (not keep(best[k], floor) and keep(r, floor)): best[k] = r
    uniq = list(best.values())

    hits = sorted([r for r in uniq if keep(r, floor)],
                  key=lambda r: -(int(r["band_high"]) if str(r["band_high"]).isdigit() else 0))

    cols = ["employer", "req", "title", "location", "clearance", "band_low", "band_high",
            "band_ctx", "band_src", "band_top_all", "posted", "updated", "deadline", "valid_through",
            "openings", "listed", "url"]
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader(); w.writerows(hits)

    if a.delta:
        write_delta(a.delta, uniq, floor, walls, sorted(targets))
        print(f"delta written: {a.delta}")

    over = [r for r in hits if str(r["band_high"]).isdigit() and int(r["band_high"]) >= floor]
    print(f"\n{len(uniq)} enumerated -> {len(hits)} pass the gates -> "
          f"{len(over)} clear ${floor:,}")
    if S.drop_active_clearance:
        n = sum(1 for r in uniq if keep(r, floor, clearance=False) and not keep(r, floor))
        print(f"left out by the clearance choice (\"drop\"): {n} that pass every other gate and ask for an active clearance")
    print(f"written: {a.out}\n\nWALLS (a wall is a finding, not an empty board):")
    for w_ in walls: print("  " + w_)
    print("\nLiveness: the LIST endpoint is truth. A detail page that still renders "
          "is NOT evidence a req is open.")

if __name__ == "__main__":
    main()
