#!/usr/bin/env python3
"""Offline check of job_scanner.py: the band readers, the gates, each adapter and a whole run.
No network: fake sessions serve fixtures in the response shapes the adapters expect. Everything
in the fixtures is made up (employers, titles, places, figures), except the from/up-to sentence
form, which is the one amazon.jobs prints, the class names of the field markup on Avature job
pages and of one site's labelled "Location(s)" field, and the names inside a Phenom page's data. The settings are
config.example.json. A pass proves the code path, not that any role is open or that any route
answers today.

  python3 tests/test_gates.py
"""
import contextlib, csv, datetime, io, json, os, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
import job_scanner as js
import sweep_settings

EXAMPLE = os.path.join(ROOT, "config.example.json")
OK = True


def check(cond, msg):
    global OK
    print(("ok   " if cond else "FAIL ") + msg)
    OK = OK and bool(cond)
    return cond


def example():
    with open(EXAMPLE, encoding="utf-8") as fh:
        return json.load(fh)


def settings(**change):
    """The example settings, with whole top-level sections replaced for one test."""
    d = example(); d.update(change)
    return sweep_settings.Settings(d, known_ats=js.KINDS)


class Resp:
    def __init__(self, data=None, status=200, text=""):
        self.data, self.status_code, self.text = data if data is not None else {}, status, text
        self.headers, self.url = {}, ""
    def json(self):
        return self.data


class NotJSON(Resp):
    def json(self): raise ValueError("no json")


class Cookie:
    def __init__(self, name, value, domain=""): self.name, self.value, self.domain = name, value, domain


def ld_page(place="Boulder", extra="", description="Secret clearance preferred. $150,000 - $180,000"):
    return ('<html><script type="application/ld+json">{"@type":"JobPosting","title":"x","datePosted":"2026-09-01",'
            '"jobLocation":[{"@type":"Place","address":{"addressLocality":"%s","addressRegion":"CO","addressCountry":"US"}}],'
            '%s"description":"%s"}</script></html>' % (place, extra, description))


LD_PAGE = ld_page()


# ------------------------------------------------------------------ the band readers
def test_bands():
    check(js.bands(js.strip_html("&lt;p&gt;$210,000&amp;mdash;$260,000&lt;/p&gt;")) != [], "escaped Greenhouse content yields a band")
    check(js.strip_html("Pay: $210,000&amp;mdash;$260,000 USD") == "Pay: $210,000—$260,000 USD",
          "escaped content with no tag still unescapes")
    check(js.strip_html("<p>if a &lt; b then</p> keep") == "if a < b then keep", "raw HTML with a literal &lt; keeps the text after it")
    check(js.strip_html("<p>Pay</p><script>var a = '$150,000 - $190,000';</script><style>p{}</style> here") == "Pay here",
          "the bodies of script and style tags are not posting text")
    check([x[1:] for x in js.bands("Pay $150,000 to $190,000")] == [(150000, 190000)], "'to' joins a range as a dash does")
    words = ("bonus", "sign-on", "equity", "stock", "RSU", "relocation", "commission", "incentive", "stipend", "allowance")
    check(all([x[1:] for x in js.bands(f"Base $150,000 - $190,000. {w.capitalize()} $40,000 - $60,000.")] == [(150000, 190000)] for w in words),
          "a range introduced by any of ten words is not a salary: " + ", ".join(words))
    check([x[1:] for x in js.bands(js.strip_html("Pay Range: $120,000.00&nbsp;-&nbsp;$150,000.00"))] == [(120000, 150000)],
          "a band with cents and non-breaking spaces around the dash is read after strip_html")
    check(js.bands("Pay $20,000 - $28,000 a year") == [] and [x[1:] for x in js.bands("Pay $30,000 - $45,000 a year")] == [(30000, 45000)],
          "a range that starts under $30,000 is not a band; one that starts at $30,000 is")
    check(js.bands("Pay $1,500,000 - $2,500,000") == [], "a range that tops out over $2,000,000 is not a band")
    check([x[1:] for x in js.bands("Base $180,000 - $215,000. Sign-on bonus $30,000 - $50,000.")] == [(180000, 215000)],
          "a range labelled bonus is not a band, whatever its size")
    check([x[1:] for x in js.bands("Range $150,000 - $190,000 plus $40,000 - $60,000 in equity")] == [(150000, 190000)],
          "a range followed by 'in equity' is not a band")
    check([x[1:] for x in js.bands("The salary range is $150,000 - $190,000 in addition to a bonus.")] == [(150000, 190000)],
          "'in addition to a bonus' after a salary range does not remove it")
    b = js.bands("$195,000 - $245,000 in New York, $170,000 - $210,000 in Denver, and $150,000 - $190,000 elsewhere")
    check(js.metro_band(b)[1:] == (170000, 210000), f"'in <place>' after a range labels that range, not the next one ({js.metro_band(b)})")
    b = js.bands("$150,000 - $190,000 in Denver, $195,000 - $245,000 in New York")
    check(js.metro_band(b)[1:] == (150000, 190000), "trailing labels: the Denver range is the first one here")
    b = js.bands("New York: $195,000 - $245,000; Denver: $170,000 - $210,000; Other: $120,000 - $150,000")
    check(js.metro_band(b)[1:] == (170000, 210000), "'<place>:' before a range still labels it, and beats the lowest top")
    b = js.bands("Zone A $195,000 - $245,000 Zone B $120,000 - $150,000")
    check(js.metro_band(b)[1:] == (120000, 150000), "no home label: the lowest top, never the max")
    b = js.bands("Remote: $180,000 - $215,000; Denver: $100,000 - $130,000")
    check(js.metro_band(b)[1:] == (100000, 130000), "a place label beats a remote label, though the remote range is higher")
    b = js.bands("Remote: $100,000 - $130,000; Denver: $180,000 - $215,000")
    check(js.metro_band(b)[1:] == (180000, 215000), "a place label beats a remote label, though the remote range is lower")
    b = js.bands("Denver senior: $190,000 - $240,000; Denver: $150,000 - $190,000; Zone B: $100,000 - $120,000")
    check(js.metro_band(b)[1:] == (150000, 190000), "two ranges labelled with a home place: the lower top of the two")
    table = ("Denver, Colorado: $170,000 - $210,000 for Controller Pueblo, Colorado: $150,000 - $190,000 for Controller "
             "Austin, Texas: $140,000 - $165,000 for Controller")
    b = js.bands(table); lab = {hi: ctx for ctx, lo, hi in b}
    check("Denver" in lab[210000] and "Pueblo" not in lab[210000] and "Pueblo" in lab[190000] and "Austin" not in lab[190000]
          and "Austin" in lab[165000], f"a table of 'City, State: range for grade' rows: each range keeps its own city ({lab})")
    check(js.metro_band(b)[1:] == (170000, 210000),
          "two home places in one table: the place listed first in the settings is read, though the other top is lower")
    b = js.bands("Pueblo, Colorado: $150,000 - $190,000 for Controller Denver, Colorado: $170,000 - $210,000 for Controller")
    check(js.metro_band(b)[1:] == (170000, 210000), "the same table with the first-listed place in the second row")
    js.configure(settings(metro={"places": ["colorado", "denver"]}))
    check(js.metro_band(js.bands(table))[1:] == (150000, 190000), "with the state listed first, the lower top among its rows is read")
    js.configure(settings())
    b = js.bands("Boulder: $170,000 - $210,000; Pueblo, Colorado: $150,000 - $190,000")
    check(js.metro_band(b)[1:] == (170000, 210000), "the order holds past the first listed place: the second beats the last")
    b = js.bands("Denver: $150,000 - $190,000 for Controller. Boulder: $170,000 - $210,000 for Lead")
    check([c for c, lo, hi in b if hi == 190000] == ["Denver: for Controller"],
          "a 'for <grade>' that ends its sentence still belongs to the range before it")
    b = js.bands("Denver: $150,000 - $190,000 for Controller (note: hybrid) or $110,000 - $130,000 for Lead")
    check([c for c, lo, hi in b if hi == 190000] == ["Denver: for Controller (note: hybrid) or"],
          "a colon inside the words between two ranges does not make a table row; only one at their end does")
    b = js.bands("Tier 1: $150,000 - $190,000 in Denver; Tier 2: $110,000 - $130,000 in Austin")
    check(js.metro_band(b)[1:] == (150000, 190000), "'in <place>' after a labelled range stays with that range (semicolon list)")
    b = js.bands("Zone A: $170,000 - $210,000 in Denver, Zone B: $100,000 - $120,000")
    check(js.metro_band(b)[1:] == (170000, 210000), "'in <place>' after a labelled range stays with that range (comma list)")
    b = js.bands("$170,000 - $210,000 for level 2 Denver: $100,000 - $120,000")
    check(js.metro_band(b)[1:] == (170000, 210000), "a range with no label of its own is not a table row")
    b = js.bands("Pay: up to $170,000 - $210,000 for level 2 Denver: $150,000 - $190,000")
    check(js.metro_band(b)[1:] == (170000, 210000), "nor is a range whose own label does not end in the colon")
    b = js.bands("Tier 1: $150,000 - $190,000 for senior staff; Tier 2: $110,000 - $130,000")
    check([c for c, lo, hi in b if hi == 190000] == ["Tier 1: for senior staff"], "a semicolon before the next label: not a table row")
    b = js.bands("Denver: $150,000 - $190,000 for Controller, grade 2 or $110,000 - $130,000 for Lead")
    check([c for c, lo, hi in b if hi == 190000] == ["Denver: for Controller"], "words that hold a comma but do not end in a colon: not a table row")
    b = js.bands("Zone A: $170,000 - $210,000 at level 2 Denver: $150,000 - $190,000")
    check(js.metro_band(b)[1:] == (170000, 210000), "only 'for' opens a table row; 'at' is read as before")
    b = js.bands("Zone: $170,000 - $210,000 for Denver, Zone: $150,000 - $190,000 for Austin")
    check(js.metro_band(b)[1:] == (170000, 210000), "'for <home place>' after a labelled range is a place label, not a grade")
    b = js.bands("Colorado pay range: $150,000 - $190,000 for the Denver office National pay range: $120,000 - $220,000")
    check(js.metro_band(b)[1:] == (150000, 190000), "so is 'for the <home place>'")
    b = js.bands("Range: $150,000 - $190,000 for remote staff Range: $170,000 - $210,000 for New York staff")
    check(js.metro_band(b)[1:] == (150000, 190000), "and 'for remote ...', when remote counts as home")
    b = js.bands("Range: $150,000 - $190,000 for staff in Denver Range: $120,000 - $140,000 for staff in Austin")
    check(js.metro_band(b)[1:] == (150000, 190000), "a home place with more words after it is a phrase about the range before it")
    b = js.bands("Pueblo, CO: $150,000 - $190,000 for Controller Denver, CO: $170,000 - $210,000 for Controller")
    check(js.metro_band(b)[1:] == (170000, 210000), "a home city with only a state code after it is the next row's label")
    b = js.bands("New York: $195,000 - $245,000 For Analyst Denver: $170,000 - $210,000")
    check(js.metro_band(b)[1:] == (170000, 210000), "'For' with a capital opens a table row too")
    b = js.bands("Zone A - $170,000 - $210,000 for level 2 Denver: $150,000 - $190,000")
    check(js.metro_band(b)[1:] == (170000, 210000), "a label that ends in a dash is not a table row's label")
    b = js.bands("Colorado: $170,000 - $210,000; Remote: $150,000 - $170,000")
    check(js.metro_band(b)[1:] == (170000, 210000), "the last listed place still beats a remote label")
    b = js.bands("Austin, Texas: $110,000 - $130,000 for Equity Analyst Denver, Colorado: $170,000 - $210,000 for Controller")
    check(js.metro_band(b)[1:] == (170000, 210000), "the grade of the row above is not read as a not-salary word for this row")
    b = js.bands("Austin: $110,000 - $130,000 for Equity Analyst Denver: $170,000 - $210,000 for Controller")
    check(js.metro_band(b)[1:] == (170000, 210000), "the same when the next row's label holds no comma")
    check([x[2] for x in b] == [210000], "the row whose own grade opens with that word is left out, as it is outside a table")
    b = js.bands("Austin: $110,000 - $130,000 for Equity Analyst Denver: $170,000 - $210,000 for Equity Analyst")
    check(b == [], "a table whose every grade opens with a not-salary word gives no band, as before")
    b = js.bands("Additional: $40,000 - $60,000 for RSUs Base: $150,000 - $190,000")
    check([x[1:] for x in b] == [(150000, 190000)], "'for RSUs' before a colon label removes its range, capital or not")
    b = js.bands("Base: $150,000 - $190,000 for Analyst Grant: $40,000 - $60,000 in Equity")
    check([x[1:] for x in b] == [(150000, 190000)], "'in Equity' on the range after a table row removes that range")
    b = js.bands("Pay: $150,000 - $190,000 for our Denver, CO office: $190,000 - $240,000")
    check(js.metro_band(b)[1:] == (150000, 190000), "a home place, a state code and one more word: still a phrase about the range before it")
    b = js.bands("Range: $150,000 - $190,000 for our Denver office Range: $120,000 - $140,000")
    check(js.metro_band(b)[1:] == (150000, 190000), "a home place with more words after it and no 'in' before it: the same")
    b = js.bands("Range: $150,000 - $190,000 for work in Denver, CO: $190,000 - $240,000 for work elsewhere")
    check(js.metro_band(b)[1:] == (150000, 190000), "'in <home place>, <state>:' is a phrase about the range before it, not a label")
    b = js.bands("Austin: $110,000 - $130,000 for an Equity Analyst Denver: $170,000 - $210,000")
    check(js.metro_band(b)[1:] == (170000, 210000), "'for an Equity Analyst': the article is part of the grade's opening")
    b = js.bands("Additional compensation: $40,000 - $60,000 for equity Base pay: $150,000 - $190,000")
    check([x[1:] for x in b] == [(150000, 190000)], "'for equity' before a colon label still removes its range")
    b = js.bands("New York, NY: $195,000 - $245,000 for Senior Financial Analyst Level Two Sign-on bonus: $30,000 - $50,000")
    check([x[2] for x in b] == [245000], "a bonus label at the end of a long gap is still read")
    b = js.bands("Austin: $110,000 - $130,000 for Senior Analyst for Equity Denver: $170,000 - $210,000")
    check([x[2] for x in b] == [130000], "a not-salary word later in the grade above removes the row (a known limit)")
    b = js.bands("Denver: $150,000 - $190,000 for Analyst Equity: $40,000 - $60,000 for Analyst")
    check([x[1:] for x in b] == [(150000, 190000)], "a row whose own label says equity is left out")
    b = js.bands("Denver, Colorado: $150,000 - $190,000 for Analyst Pueblo, Colorado: $130,000 - $150,000. Sign-on bonus: $30,000 - $50,000")
    check(sorted(x[2] for x in b) == [150000, 190000], "a bonus in the sentence after a table is still left out")
    b = js.bands("Base: $150,000 - $190,000 for Controller, Bonus: $40,000 - $60,000")
    check([x[1:] for x in b] == [(150000, 190000)], "a row whose own label says bonus is still left out")
    b = js.bands("Remote: $150,000 - $170,000; Zone B: $100,000 - $120,000")
    check(js.metro_band(b)[1:] == (150000, 170000), "no place label: a range labelled remote beats a lower range with no home label")
    # ---- "USD" between the first figure and the dash
    check([x[1:] for x in js.bands("Pay: $150,000 USD - $180,000 USD")] == [(150000, 180000)], "'USD' after each figure: the range is read")
    check([x[1:] for x in js.bands("Pay: $150,000.00usd to $180,000.00")] == [(150000, 180000)],
          "the same with cents, no space, small letters, 'to', and nothing after the second figure")
    check(js.bands("Pay: $150,000 CAD - $180,000 CAD") == [] and js.bands("Pay: $150,000 EUR to $180,000") == [],
          "another currency code after the first figure: not a range")
    check(js.bands("A grant of $60,000 USD - 75,000 options") == [], "in that form the second figure needs its dollar sign")
    for text in ("Pay: $150,000 USD - $180,000 USD in Denver, $190,000 USD - $240,000 USD in Reno",
                 "Reno, NV: $150,000 USD - $190,000 USD for Analyst Denver, CO: $170,000 USD - $210,000 USD for Analyst",
                 "Salary: $150,000 USD - $190,000 USD plus $30,000 USD - $50,000 USD in equity.",
                 "Sign-on bonus $30,000 USD - $50,000 USD. Base $150,000 USD - $190,000 USD for Analyst",
                 "$195,000 USD - $245,000 USD in New York $170,000 USD - $210,000 USD in Denver $110,000 USD - $130,000 USD in Austin"):
        plain = text.replace(" USD", "")
        check(js.bands(text) == js.bands(plain) and js.bands(plain) != [], f"a range written with 'USD' is read as the same words without it ({text[:44]!r})")
    b = js.bands("Pay: $150,000 USD - $180,000 USD in Denver, $190,000 USD - $240,000 USD in Reno"); pick = js.metro_band(b)
    check(pick == ("Pay: in Denver", 150000, 180000), f"so it takes the 'in <place>' behind its last 'USD' ({pick})")
    check([x[1:] for x in js.bands("Salary: $150,000 - $190,000 plus $30,000 USD - $50,000 USD in equity.")] == [(150000, 190000)],
          "and 'in equity' behind it still marks it as not a salary")
    b = js.bands("Pay: $150,000 - $180,000 USD in Denver")
    check([x[0] for x in b] == ["Pay:"], "a known limit, unchanged: with no 'USD' after the first figure, 'USD' after the second keeps 'in <place>' out of the label")
    check([x[1:] for x in js.bands("We manage budgets of $50,000 USD - $90,000 USD.")] == [(50000, 90000)] == [x[1:] for x in js.bands("We manage budgets of $50,000 - $90,000.")],
          "a known limit: a dollar range that is not pay is read as a band, with 'USD' as without")
    check([x[1:] for x in js.bands("Pay: $150,000 - $180,000 CAD")] == [(150000, 180000)], "a known limit, unchanged: another currency code after the second figure is not seen")
    for text in ("Pay: $150,000 USD - $180,000 USD, in Denver; $190,000 USD - $240,000 USD, in Reno",
                 "Salary: $150,000 - $190,000 plus $30,000 USD - $50,000 USD, in equity.",
                 "$150,000 USD - $190,000 USD, for Analyst. $170,000 USD - $210,000 USD, at our Reno office",
                 "Pay: $150,000.00 USD - $180,000.00 USD, in Denver; $190,000.00 USD - $240,000.00 USD, in equity"):
        plain = text.replace(" USD", "")
        check(js.bands(text) == js.bands(plain) and js.bands(plain) != [], f"and a comma right after its last 'USD' changes nothing ({text[:44]!r})")
    b = js.bands("Pay: $150,000 USD - $180,000 USD, in Denver; $190,000 USD - $240,000 USD, in Reno"); pick = js.metro_band(b)
    check(pick == ("Pay: in Denver", 150000, 180000), f"so each range keeps the place behind that comma ({pick})")
    check([x[1:] for x in js.bands("Pay: $150,000 USD – $180,000 USD")] == [(150000, 180000)] == [x[1:] for x in js.bands("Pay: $150,000 USD — $180,000 USD")],
          "'USD' form: an en dash and an em dash join the figures as a hyphen does")
    b = js.bands("Pay: $150,000.00 USD - $180,000.50 USD in Denver")
    check([x[1:] for x in b] == [(150000, 180000)] and b[0][0] == "Pay: in Denver", f"'USD' form: cents on either figure are taken in, and the place behind them is kept ({b})")
    check([x[1:] for x in js.bands("Pay: $150,000 USD - $ 180,000 USD")] == [(150000, 180000)], "'USD' form: a space after the second dollar sign")
    b = js.bands("Pay: $150,000 USD - $180,000USD in Denver")
    check(b and b[0][0] == "Pay: in Denver", f"'USD' form: 'USD' written against the second figure is still part of the range ({b})")
    check(js.bands("Pay: $150,000 US - $180,000 US") == [], "'USD' form: 'US' alone is not read")
    check(js.bands("Pay: $150,000 USD - 180,000 USD") == [], "'USD' form: no second dollar sign, no range, with 'USD' behind the second figure or not")
    b = js.bands("Starts at $95,000 USD - $150,000 - $190,000 for senior staff")
    check([x[1:] for x in b] == [(95000, 150000)], "a known limit: three figures chained with 'USD' after the first are read as the first two")

    b = js.bands("The base pay for this position ranges from $105,000/year in our lowest geographic market up to $195,000/year in our highest geographic market.")
    check(b and b[0][1:] == (105000, 195000) and "not a metro band" in b[0][0], f"the from/up-to form is read and labelled ({b})")
    check(js.bands("Pay ranges from $10,000 in our lowest market up to $20,000 in our highest market.") == [], "the from/up-to form keeps the $30,000 bound")

    check(js.ashby_band({"compensationTierSummary": "$195K – $300K • Offers Equity"})[1:] == (195000, 300000),
          "Ashby tier summary with K suffix and en dash")
    check(js.ashby_band({"summaryComponents": [{"compensationType": "Salary", "interval": "1 HOUR", "currencyCode": "USD",
                         "minValue": 90, "maxValue": 110}], "compensationTiers": [{"tierSummary": "$90 – $110 / hour"}]})[1:]
          == (187200, 228800), "Ashby hourly component annualised; the hourly tier text does not override it")
    check(js.ashby_band({"compensationTierSummary": "$45 – $60 per hour"}) is None, "Ashby sub-$30k text range ignored, not a $60 band")
    comp = lambda **c: {"summaryComponents": [dict({"compensationType": "Salary", "interval": "1 YEAR", "currencyCode": "USD",
                                                   "minValue": 100000, "maxValue": 150000}, **c)]}
    check(js.ashby_band(comp())[1:] == (100000, 150000) and js.ashby_band(comp(currencyCode="EUR")) is None
          and js.ashby_band(comp(compensationType="Equity")) is None, "Ashby: a component in another currency, or one that is not salary, is not read")
    check(js.ashby_band(comp(interval="1 WEEK", minValue=2000, maxValue=3000))[1:] == (104000, 156000)
          and js.ashby_band(comp(interval="2 WEEKS", minValue=4000, maxValue=6000))[1:] == (104000, 156000)
          and js.ashby_band(comp(interval="1 DAY", minValue=400, maxValue=600))[1:] == (104000, 156000),
          "Ashby: weekly, fortnightly and daily components annualised")
    check(js.ashby_band(comp(interval="6 MONTHS", minValue=70000, maxValue=90000))[1:] == (140000, 180000) and
          js.ashby_band({"compensationTierSummary": "$0.4M – $0.5M"})[1:] == (400000, 500000),
          "Ashby: a six-month component annualised; a summary in millions read")
    check(js.ashby_band({"compensationTiers": [{"title": "Tier 1", "components": [{"compensationType": "Salary", "interval": "1 MONTH",
                         "currencyCode": "USD", "minValue": 20000, "maxValue": 25000}], "tierSummary": "$20K – $25K"}]})[1:] == (240000, 300000),
          "Ashby tier components read structurally and annualised")
    check(js.ashby_band({"summaryComponents": [{"compensationType": "Salary", "interval": "1 YEAR", "currencyCode": "USD", "minValue": 150000, "maxValue": 190000}],
                         "compensationTiers": [{"title": "Tier 2", "tierSummary": "$100K – $120K"}]})[1:] == (150000, 190000),
          "Ashby: a tier's text summary is not read when a structured component exists")
    zones = [{"min_cents": 11000000, "max_cents": 13500000, "currency_type": "USD", "title": "Zone 1 (Coastal)"},
             {"min_cents": 15000000, "max_cents": 18000000, "currency_type": "USD", "title": "Zone 2 (Denver)"}]
    check(js.greenhouse_band(zones)[1:] == (150000, 180000), "Greenhouse picks the zone labelled with a home place, though another zone has the lowest top")
    check(js.greenhouse_band(zones[:1])[1:] == (110000, 135000) and js.greenhouse_band([dict(zones[0], currency_type="EUR")]) is None,
          "Greenhouse: one zone is that zone; a zone in another currency is not read")
    fl = js.greenhouse_band([{"min_cents": 15000000.0, "max_cents": 18000000.0, "title": "Zone 1"}])
    check(fl[1:] == (150000, 180000) and isinstance(fl[2], int), "Greenhouse: cents given as floats still give whole dollars")
    check(js.greenhouse_band([{"min_cents": 9000, "max_cents": 11000, "title": "Hourly"}]) is None,
          "Greenhouse: a zone outside $30,000 to $2,000,000 a year (an hourly rate) is no band, not a band under the floor")

    usd = lambda **v: {"baseSalary": {"currency": "USD", "value": v}}
    check(js.ld_band(usd(minValue=100000, maxValue=150000, unitText="YEAR")) == (100000, 150000), "JSON-LD yearly range")
    check(js.ld_band(usd(minValue=45, maxValue=60, unitText="HOUR")) == (93600, 124800)
          and js.ld_band(usd(minValue=45, maxValue=60, unitText="Hourly")) == (93600, 124800), "JSON-LD hourly range annualised, 'HOUR' or 'Hourly'")
    check(js.ld_band(usd(minValue=400, maxValue=600, unitText="DAY")) == (104000, 156000)
          and js.ld_band(usd(minValue=2000, maxValue=3000, unitText="WEEK")) == (104000, 156000)
          and js.ld_band(usd(minValue=10000, maxValue=12000, unitText="MONTH")) == (120000, 144000), "JSON-LD daily, weekly and monthly ranges annualised")
    check(js.ld_band(usd(minValue=400, maxValue=600, unitText="DAILY")) == (104000, 156000)
          and js.ld_band(usd(minValue=2000, maxValue=3000, unitText="WEEKLY")) == (104000, 156000)
          and js.ld_band(usd(minValue=10000, maxValue=12000, unitText="MONTHLY")) == (120000, 144000), "JSON-LD 'DAILY', 'WEEKLY' and 'MONTHLY' read the same way")
    today = datetime.date.today()
    check(not js.ld_expired({"validThrough": today.isoformat()}) and js.ld_expired({"validThrough": (today - datetime.timedelta(days=1)).isoformat()})
          and not js.ld_expired({}), "validThrough: yesterday is expired, today is not, none is not")
    class OnePage:
        def __init__(self, text): self.text = text
        def get(self, url, **_): return Resp(text=self.text)
    r = js.enrich_from_page(dict(url="u", req="1", text="", location=""), OnePage(ld_page(extra='"identifier":{"@type":"PropertyValue","value":"REQ-77"},')))
    check(r["req"] == "REQ-77" and r["_detail"] == "ok", "a job page's JSON-LD identifier replaces the req read from the list")
    r = js.enrich_from_page(dict(url="u", req="1", text="", location=""), OnePage('<script type="application/ld+json">{"@type":"JobPosting","datePosted":null,"validThrough":null,"description":"x"}</script>'))
    check(r["posted"] == "" and r["valid_through"] == "", "JSON-LD dates given as null are empty cells, not the word None")
    r = js.enrich_from_page(dict(url="u", req="1", text="", location=""), OnePage("<html><body><p>Pay $150,000 - $190,000 in Denver</p><script>x()</script></body></html>"))
    check(r["text"].strip() == "Pay $150,000 - $190,000 in Denver" and r["_detail"] == "ok", "a job page with no JSON-LD is read as its text")
    check(js.ld_band({"baseSalary": {"currency": "GBP", "value": {"minValue": 90000, "maxValue": 120000, "unitText": "YEAR"}}}) is None,
          "JSON-LD in another currency is not read as dollars")
    check(js.ld_band(usd(minValue=45, maxValue=60)) is None, "JSON-LD with no unit and a two-digit figure is out of bounds, not a $60 band")
    check(js.ld_band({"baseSalary": {"value": {"value": 150000, "unitText": "YEAR"}}}) == (150000, 150000), "JSON-LD single value, no currency stated")
    check(js.ld_location({"jobLocation": "Boulder, CO"}) == "Boulder, CO", "JSON-LD jobLocation as a plain string")
    check(js.ld_location({"jobLocation": {"address": {"addressLocality": "Boulder", "addressRegion": "CO"}},
                          "jobLocationType": "TELECOMMUTE"}) == "Boulder, CO; Remote", "JSON-LD jobLocation object + TELECOMMUTE")


# ------------------------------------------------------------------ the gates
# Keep-by-default (held_clearance.py): these postings do ask for a held clearance, but in wording the
# reader does not drop on (a bare level, or a field answered "No <something>" whose meaning flips with the word after
# it). Keeping one shows a job that can be skipped; dropping a postable one hides it, the costly error. They are
# checked as KEPT so a later change that starts dropping them is a deliberate choice, not an accident.
def kept_by_design(text):
    return js.clearance_verdict(text) != "ACTIVE REQUIRED"


def test_gates():
    for loc, want in (("Remote - United Kingdom", False), ("Bangalore - Remote", False), ("Ontario - Remote", False),
                      ("Remote - Spain", False), ("US - Remote", True), ("Remote - California", True), ("Remote - Denver", True),
                      ("Denver, CO; Seattle", True), ("Australia - Remote; Sydney, Australia", False),
                      ("London, UK; Remote - US", True), ("San Francisco, CA", False),
                      ("Remote, U.S. or Canada", True), ("Remote - Canada", False), ("", False),
                      ("Remote - Canada; Remote - US", True), ("Remote - Canada | Remote - Spain", False), ("Remote; Toronto, Canada", True),
                      ("San Francisco, CA (not remote)", False), ("Non-Remote; Austin, TX", False),
                      ("On-site only, no remote - Chicago", False), ("Denver, CO (not remote)", True),
                      ("Remote, London (join us)", False)):
        check(js.in_metro(loc) is want, f"place gate: {loc!r} -> {want}")
    row = lambda **kw: dict({"clearance": "NONE STATED", "title": "Controller", "location": "Denver, CO", "band_high": "", "band_ctx": ""}, **kw)
    check(js.keep(row(), 140000), "a home posting with no band passes")
    check(js.keep(row(band_high=140000), 140000) and not js.keep(row(band_high=139999), 140000), "the floor drops a band that tops out under it, and only that")
    check(not js.keep(row(title="Accounting Intern"), 140000) and not js.keep(row(title="Jr. Accountant"), 140000), "junior titles are dropped whatever the band")
    check(not js.keep(row(expired="YES"), 140000), "an expired posting is dropped")
    check(not js.keep(row(listed="UNLISTED"), 140000), "an unlisted posting is dropped")
    check(not js.keep(row(unread="YES"), 140000), "a row that was listed but never read is dropped")
    check(not js.keep(row(location="New York, NY", band_ctx="The range for remote employees is"), 140000),
          "a pay line about remote employees does not put a posting in another city through the place gate")
    check(js.keep(row(location="12 Locations", band_ctx="Zone 2 (Denver)"), 140000), "a band labelled with a home place does")
    check(not js.keep(row(location=None, title=None), 140000), "a row with no location and no title is dropped, not a crash")
    check(js.title_gate({"title": "Senior Controller"}) and not js.title_gate({"title": "Controller"}) and not js.title_gate({"title": "Senior Intern"}),
          "the title gate --delta compares with: a pass word passes, no pass word fails, a fail word fails whatever else the title says")

    hard = row(clearance="ACTIVE REQUIRED")
    check(js.clearance_verdict("Currently possesses an active U.S. Secret clearance.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Must maintain an active U.S. Government Top Secret security clearance.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Candidate currently holds an active U.S. Top Secret clearance.") == "ACTIVE REQUIRED",
          "ACTIVE REQUIRED: 'active U.S. <level> clearance', the period in U.S. no longer ending the gap")
    check(js.clearance_verdict("We support existing systems across the U.S. Ability to obtain a Secret clearance.") == "OBTAINABLE"
          and js.clearance_verdict("Support active programs across the U.S. Secret clearance eligibility is a plus.") == "OBTAINABLE"
          and js.clearance_verdict("Serve existing clients across the U.S. Government agencies require the ability to obtain a Secret clearance.") == "OBTAINABLE"
          and js.clearance_verdict("Travel to active sites in the U.S. Citizenship and ability to obtain a Top Secret clearance required.") == "OBTAINABLE"
          and js.clearance_verdict("Candidates currently holding or able to obtain a Secret clearance.") == "OBTAINABLE"
          and js.clearance_verdict("The ideal candidate currently holds or is able to obtain a Secret clearance.") == "OBTAINABLE"
          and js.clearance_verdict("The company currently holds a Top Secret facility clearance.") != "ACTIVE REQUIRED"
          and js.clearance_verdict("Must be a U.S. citizen able to obtain a U.S. Secret clearance.") == "OBTAINABLE",
          "not ACTIVE: a sentence ending in 'U.S.' is not joined to the next (even one starting Secret, Government, Citizenship), 'currently holding or able to obtain', a citizen who can obtain")
    check(js.clearance_verdict("Must hold an active TS/SCI clearance.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Ability to obtain a Secret clearance.") == "OBTAINABLE"
          and js.clearance_verdict("Close the books.") == "NONE STATED", "clearance wording read three ways")
    check(js.clearance_verdict("Candidates with an existing Secret clearance.") == "ACTIVE REQUIRED"
          and kept_by_design("TS/SCI with full-scope polygraph."), "ACTIVE REQUIRED: 'existing', and a level followed by 'polygraph'")
    check(js.clearance_verdict("A public trust position.") == "OBTAINABLE" and js.clearance_verdict("Must be a U.S. citizen.") == "OBTAINABLE"
          and js.clearance_verdict("A suitability review applies.") == "OBTAINABLE", "OBTAINABLE: public trust, suitability, citizenship")
    check(kept_by_design("Ability to obtain a clearance. An active Secret clearance is a plus."),
          "the sweep's one verdict: wording about an active clearance wins over wording about obtaining one")
    check(js.clearance_verdict("Top Secret clearance required.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("No active clearance is required.") == "NONE STATED",
          "clearance: recognize an explicit level requirement and ignore a negated active-clearance requirement")
    check(js.clearance_verdict("Ability to obtain a Secret clearance is required.") == "OBTAINABLE"
          and js.clearance_verdict("Must be able to obtain a Top Secret clearance; clearance required within 6 months.") == "OBTAINABLE",
          "clearance: a level that must be obtained stays OBTAINABLE, also when the sentence ends in 'required'")
    check(js.clearance_verdict("A Top Secret clearance is not required.") == "NONE STATED"
          and js.clearance_verdict("Secret clearance not required.") == "NONE STATED"
          and js.clearance_verdict("No Secret clearance is required.") == "NONE STATED"
          and js.clearance_verdict("This role does not require a Top Secret clearance.") == "NONE STATED"
          and js.clearance_verdict("An active Secret clearance is not required.") == "NONE STATED",
          "clearance: a named level said not to be required is NONE STATED")
    check(js.clearance_verdict("Ability to obtain a Secret clearance. Top Secret clearance is required.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Clearance not required. Top Secret clearance required for the second phase.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("A Secret security clearance is required.") == "ACTIVE REQUIRED",
          "clearance: a level required in its own sentence is still ACTIVE REQUIRED next to obtaining or 'not required' wording")
    check(js.clearance_verdict("Secret clearance required within 90 days of hire.") == "OBTAINABLE"
          and js.clearance_verdict("Secret clearance required (can be obtained after hire).") == "OBTAINABLE"
          and js.clearance_verdict("Secret clearance required or ability to obtain one.") == "OBTAINABLE"
          and js.clearance_verdict("Top Secret clearance required following an offer.") == "OBTAINABLE"
          and js.clearance_verdict("Secret clearance required and we sponsor it.") == "OBTAINABLE",
          "clearance: obtaining wording after the requirement in the same clause keeps it OBTAINABLE")
    check(js.clearance_verdict("Candidates must be able to obtain a security clearance. Secret clearance required.") == "OBTAINABLE"
          and js.clearance_verdict("Top Secret clearance is required; must be able to obtain it after an offer.") == "OBTAINABLE",
          "clearance: obtaining wording in the clause before or after, naming the clearance, keeps it OBTAINABLE")
    check(js.clearance_verdict("Must be able to obtain a driver's license. Secret clearance required.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Proven ability to lead teams and a Secret clearance required.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Active Secret clearance required.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Must hold an existing clearance.") == "ACTIVE REQUIRED",
          "clearance: obtaining something else, or an ability that is not about the clearance, leaves the requirement ACTIVE")
    check(js.clearance_verdict("Current TS/SCI required.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("TS/SCI required.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Requirements: current Secret clearance.") == "ACTIVE REQUIRED",
          "clearance: 'current' before a level, and TS/SCI said to be required without the word clearance, are ACTIVE")
    check(js.clearance_verdict("Active Secret clearance required, relocation not required.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("No clearance needed for the first phase, but TS/SCI clearance required.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("No clearance needed but TS/SCI required.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("A secret clearance is not required but TS/SCI is required.") == "ACTIVE REQUIRED",
          "clearance: 'not required' and 'no clearance needed' stop at a comma or 'but'; a later clause keeps its requirement")
    check(js.clearance_verdict("Secret clearance preferred, Bachelor's degree required.") == "OBTAINABLE"
          and js.clearance_verdict("Secret clearance preferred and a degree required.") == "OBTAINABLE"
          and js.clearance_verdict("Secret clearance, or higher, is required.") == "ACTIVE REQUIRED",
          "clearance: a level that is only preferred is not required by a later 'required'; ', or higher,' is read through")
    check(js.clearance_verdict("This role does not require an active Secret clearance.") == "NONE STATED"
          and js.clearance_verdict("No Secret clearance needed.") == "NONE STATED"
          and js.clearance_verdict("Candidates eligible for a Secret clearance are required.") == "OBTAINABLE",
          "clearance: 'does not require', 'needed' and 'eligible for' are each read")
    check(js.clearance_verdict("No TS/SCI required.") == "NONE STATED"
          and js.clearance_verdict("TS/SCI not required.") == "NONE STATED"
          and js.clearance_verdict("TS/SCI is not required.") == "NONE STATED"
          and js.clearance_verdict("No Top Secret required.") == "NONE STATED",
          "clearance: TS/SCI and Top Secret said not to be required, without the word clearance, are NONE STATED")
    check(js.clearance_verdict("Secret Clearance Required: No") == "NONE STATED"
          and js.clearance_verdict("Top Secret Clearance Required: None.") == "NONE STATED"
          and js.clearance_verdict("TS/SCI Required: N/A") == "NONE STATED",
          "clearance: a labelled field answered No, None or N/A is NONE STATED")
    check(js.clearance_verdict("Secret Clearance Required: Yes") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret Clearance Required: No exceptions.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret clearance required - no exceptions.") == "ACTIVE REQUIRED",
          "clearance: a field answered Yes, or 'no exceptions', keeps its requirement")
    check(js.clearance_verdict("Secret clearance required. Must be able to obtain a CPA license within one year.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Must be able to obtain one year of experience. Secret clearance required.") == "ACTIVE REQUIRED",
          "clearance: obtaining something else in the next or previous clause does not excuse a requirement ('one' of a year)")
    check(js.clearance_verdict("Secret clearance required. Must be able to obtain and maintain it.") == "OBTAINABLE"
          and js.clearance_verdict("Secret clearance required. Must be able to obtain and maintain one.") == "OBTAINABLE"
          and js.clearance_verdict("Top Secret clearance required. Candidates must be able to obtain and hold it.") == "OBTAINABLE"
          and js.clearance_verdict("Top Secret clearance required. Candidates must be able to obtain/maintain it.") == "OBTAINABLE",
          "clearance: 'obtain and maintain it', 'obtain and hold it' and 'obtain/maintain it' in the next clause keep it OBTAINABLE")
    check(js.clearance_verdict("Secret clearance required. Must obtain and maintain a CPA license within one year.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret clearance required. Must obtain one of the following certifications: CISSP.") == "ACTIVE REQUIRED",
          "clearance: obtaining and maintaining something else, or 'one of' a list, does not excuse a requirement")
    check(js.clearance_verdict("TS/SCI Required: Not at this time.") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: Not applicable") == "NONE STATED",
          "clearance: a labelled field answered 'Not at this time' or 'Not applicable' is NONE STATED")
    check(kept_by_design("Secret Clearance Required: no less than Secret")
          and js.clearance_verdict("TS/SCI Required: No later than the first day of work.") == "ACTIVE REQUIRED",
          "clearance: a field whose answer only starts with 'No' ('no less than', 'No later than') keeps its requirement")
    check(js.clearance_verdict("Secret Clearance Required: No Telework: Yes") == "NONE STATED"
          and js.clearance_verdict("Top Secret Clearance Required: None Location Remote") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: N/A Location: Remote") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No \u2013 unclassified work") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: None at this time") == "NONE STATED",
          "clearance: a field answered No, None or N/A stays NONE STATED when the next label follows on the same line")
    check(js.clearance_verdict("Top Secret Clearance Required: Not Required") == "NONE STATED"
          and js.clearance_verdict("Is a Secret clearance required? Not required for this role.") == "NONE STATED",
          "clearance: a field or question answered 'Not required' is NONE STATED")
    check(js.clearance_verdict("Secret Clearance Required: No waivers.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("TS/SCI Required: No substitutions accepted.") == "ACTIVE REQUIRED",
          "clearance: 'No waivers' and 'No substitutions' keep the requirement")
    check(kept_by_design("Secret Clearance Required: No interim clearances accepted.")
          and kept_by_design("Secret Clearance Required: No lower than Secret.")
          and js.clearance_verdict("TS/SCI Required: No exemptions.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret Clearance Required: No-exceptions policy applies.") == "ACTIVE REQUIRED"
          and kept_by_design("Secret Clearance Required: No polygraph needed"),
          "clearance: a word that changes a bare No keeps the requirement (interim, lower, exemptions, No-exceptions, polygraph)")
    check(js.clearance_verdict("Secret Clearance Required: No Benefits: Full package") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No - unclassified work") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No/Unclassified") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No currently") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No | Telework: Yes") == "NONE STATED",
          "clearance: a bare No ends at a capitalised next label, a spaced dash, a slash, 'currently' or a bar")
    check(js.clearance_verdict("Secret Clearance Required: No We are an equal opportunity employer.") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No Position Type Full-time") == "NONE STATED"
          and js.clearance_verdict("TS/SCI Required: No The successful candidate will support month-end close.") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No location: Remote") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No More Info: see below") == "NONE STATED",
          "clearance: a bare No ends at the next sentence or heading, a lowercase label word, or a label and colon")
    check(js.clearance_verdict("Secret Clearance Required: No Exceptions") == "ACTIVE REQUIRED"
          and js.clearance_verdict("TS/SCI Required: No exceptions or waivers") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret Clearance Required: No exceptions Telework: Yes") == "ACTIVE REQUIRED"
          and kept_by_design("Active TS/SCI Required: No CI polygraph"),
          "clearance: 'No Exceptions' at the end, lowercase 'exceptions' before the next label, and 'No CI polygraph' keep the requirement")
    check(js.clearance_verdict("Secret Clearance Required: No Interim clearances accepted") == "NONE STATED"
          and js.clearance_verdict("TS/SCI Required: No Less Than Secret") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No Sponsorship is not available for this position.") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No Foreign nationals may apply.") == "NONE STATED"
          and js.clearance_verdict("Top Secret Clearance Required: No Interim or final clearance is needed for this role.") == "NONE STATED",
          "clearance: a capitalised word after a bare No starts the next heading or sentence unless it ends the text")
    check(js.clearance_verdict("Secret clearance required: No polygraph required: No") == "NONE STATED"
          and js.clearance_verdict("Secret clearance required: No sponsorship available: N/A") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No Polygraph Required For This Position: No") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No polygraph or clearance of any kind") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No CI Polygraph: Yes") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No interim or final clearance is needed for this role.") == "NONE STATED"
          and kept_by_design("Secret Clearance Required: No sponsorship available"),
          "clearance: a keeping word that starts the next label, lowercase or capitalised, does not keep the requirement")
    check(js.clearance_verdict("Secret Clearance Required: No Exceptions or Waivers") == "ACTIVE REQUIRED"
          and kept_by_design("Active Secret Clearance Required: None lower accepted"),
          "clearance: 'No Exceptions or Waivers' and 'None lower accepted' keep the requirement")
    check(js.clearance_verdict("Secret Clearance Required: No Exceptions Location: Denver, CO") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Top Secret Clearance Required: No Exceptions. Location: Denver, CO") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret Clearance Required: NO EXCEPTIONS Shift: Day") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret Clearance Required: No Exceptions/No Waivers") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Top Secret Clearance Required: No exceptions: this is a contract requirement.") == "ACTIVE REQUIRED",
          "clearance: 'exceptions' and 'waivers' keep the requirement in any case, before anything")
    check(js.clearance_verdict("Secret Clearance Required: No - interim clearance is acceptable") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: None - waivers available") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No equivalent or higher clearance is needed") == "NONE STATED"
          and js.clearance_verdict("TS/SCI Required: No non-US persons") == "ACTIVE REQUIRED"
          and js.clearance_verdict("TS/SCI Required: No non-U.S. citizens") == "ACTIVE REQUIRED",
          "clearance: after a spaced dash or before 'or' a keeping word explains the No; 'non-US' in any case keeps")
    check(js.clearance_verdict("Travel Required: No initially, up to 25% after the first year") == "NONE STATED"
          and js.clearance_verdict("Is a Top Secret clearance required for this position? None at hire") == "OBTAINABLE",
          "clearance: 'No initially' counts only after a clearance label, including the position form")
    check(kept_by_design("Secret Clearance Required: No Interim. Location: Remote")
          and js.clearance_verdict("TS/SCI Required: No Substitutions") == "ACTIVE REQUIRED"
          and js.clearance_verdict("TS/SCI Required: No Substitutions or Deviations") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret Clearance Required: No Exceptions: all hires must hold it") == "ACTIVE REQUIRED",
          "clearance: a capitalised keeping word or list of them that meets punctuation or the end keeps the requirement")
    check(js.clearance_verdict("Secret Clearance Required: N Location: Remote") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required (Y/N): N") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required - No") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required No Location: Remote") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required at Start: No") == "NONE STATED"
          and js.clearance_verdict("TS/SCI Required: TBD") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: Not necessary") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: Preferred") == "OBTAINABLE",
          "clearance: a level field answered N, TBD, Optional, Preferred or 'Not necessary', or a label the field rule does not parse, is not a requirement")
    check(js.clearance_verdict("Secret Clearance Required: Yes") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret Clearance Required No exceptions") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret clearance required - must be active on day one") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Travel Required: No Top Secret Clearance Required: Yes") == "ACTIVE REQUIRED",
          "clearance: a level field answered Yes or 'No exceptions' stays ACTIVE, and 'No' from another field does not swallow the next label")
    check(js.clearance_verdict("Active TS/SCI w/ Poly Required: No") == "NONE STATED"
          and js.clearance_verdict("Is an active Top Secret clearance required for this position? No") == "NONE STATED",
          "clearance: an 'Active' label with a polygraph or 'for this position' answered No is not a requirement")
    check(js.clearance_verdict("Secret Clearance Required: Yes Travel Required: No") == "ACTIVE REQUIRED"
          and js.clearance_verdict("TS/SCI required - No C2C") == "ACTIVE REQUIRED"
          and js.clearance_verdict("SECRET CLEARANCE REQUIRED NO C2C") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret Clearance Required - No.") == "NONE STATED",
          "clearance: a Yes field followed by another field's No, and 'required - No C2C', stay ACTIVE; a bare '- No' is not")
    check(js.clearance_verdict("No Secret clearance required: this role is fully unclassified.") == "NONE STATED"
          and js.clearance_verdict("No TS/SCI required? You can still apply.") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No alternative work schedules") == "NONE STATED"
          and js.clearance_verdict("TS/SCI Required: No alternatives") == "ACTIVE REQUIRED",
          "clearance: 'No Secret clearance required:' before a sentence is set aside; 'alternative' (singular) does not keep")
    check(js.clearance_verdict("Secret Clearance Required: Not initially; must obtain within 6 months of hire") == "OBTAINABLE"
          and js.clearance_verdict("Secret Clearance Required: Not at hire") == "OBTAINABLE",
          "clearance: a level field answered 'Not initially' or 'Not at hire' is OBTAINABLE")
    check(js.clearance_verdict("Candidates with a current clearance are encouraged to apply.") == "NONE STATED"
          and js.clearance_verdict("Current TS/SCI a plus.") == "NONE STATED"
          and js.clearance_verdict("Current TS/SCI preferred, not required.") == "NONE STATED"
          and js.clearance_verdict("Preference will be given to candidates with a current Secret clearance.") == "NONE STATED"
          and js.clearance_verdict("Nice to have: current Secret clearance.") == "NONE STATED"
          and js.clearance_verdict("Must have a current TS/SCI clearance.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Current TS/SCI clearance required; candidates with a CI poly are preferred.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Current TS/SCI clearance required, CI poly preferred.") == "ACTIVE REQUIRED",
          "clearance: a current clearance that is only preferred, a plus or encouraged is not a requirement")
    check(js.clearance_verdict("A Secret clearance may be required.") == "NONE STATED"
          and js.clearance_verdict("Top Secret clearance may be needed for some assignments.") == "NONE STATED"
          and js.clearance_verdict("TS/SCI eligibility required.") == "OBTAINABLE"
          and js.clearance_verdict("U.S. citizenship and Secret clearance eligibility required.") == "OBTAINABLE",
          "clearance: 'may be required' is not a requirement; 'eligibility required' is OBTAINABLE")
    check(js.clearance_verdict("Active Secret clearance (polygraph not required)") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Active TS/SCI - poly not required") == "ACTIVE REQUIRED"
          and kept_by_design("Active TS/SCI Required: No interims")
          and js.clearance_verdict("Secret Clearance Required: Not mandatory") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: Negative") == "NONE STATED",
          "clearance: 'not required' stops at a bracket or a spaced dash; 'No interims' keeps; 'Not mandatory' and 'Negative' are answers of No")
    check(js.clearance_verdict("Active Secret Clearance Required: None at hire") == "OBTAINABLE"
          and js.clearance_verdict("Secret Clearance Required: No Until Filled: Yes") == "NONE STATED",
          "clearance: 'None at hire' under an 'Active' label is OBTAINABLE; 'No Until Filled:' is the next label")
    check(js.clearance_verdict("Secret Clearance Required: No clearance required for this role.") == "NONE STATED"
          and js.clearance_verdict("TS/SCI w/ Poly Required: No") == "NONE STATED"
          and js.clearance_verdict("Is a Top Secret clearance required for this position? No") == "NONE STATED",
          "clearance: 'No clearance required', a polygraph in the label and 'for this position' are read")
    check(js.clearance_verdict("Secret Clearance Required: None whatsoever") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No this role is unclassified") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No \u2022 Location: Remote") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No: see below") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No longer required for this role") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No More Details: see posting") == "NONE STATED",
          "clearance: a bare No followed by anything else, or by a label that starts with a keeping word, is an answer of No")
    check(js.clearance_verdict("TS/SCI Required: No foreign nationals") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Active Secret Clearance Required: No equivalents accepted") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret Clearance Required: No lapses in clearance") == "ACTIVE REQUIRED"
          and kept_by_design("Secret Clearance Required: No Full Scope Poly")
          and js.clearance_verdict("TS/SCI Required: None at hire, candidate must obtain within six months") == "OBTAINABLE",
          "clearance: 'No foreign nationals', 'No equivalents', 'No lapses', 'No Full Scope Poly', 'None at hire' keep the requirement")
    check(js.clearance_verdict("Clearance Required: No current clearance required") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No current clearance needed for this role") == "NONE STATED"
          and js.clearance_verdict("Clearance Required: No current clearance required, ability to obtain Secret") == "OBTAINABLE"
          and kept_by_design("Secret Clearance Required: No Top Secret Clearance Required: Yes"),
          "clearance: a field answered 'No current clearance required' is not a requirement; a next label 'No ... Required:' is")
    check(js.clearance_verdict("Secret Clearance Required: None at hire") == "OBTAINABLE"
          and js.clearance_verdict("TS/SCI Required: No initially") == "OBTAINABLE"
          and js.clearance_verdict("Secret clearance required at hire") == "ACTIVE REQUIRED",
          "clearance: a field answered 'None at hire' or 'No initially' is OBTAINABLE")
    check(js.clearance_verdict("Secret Clearance Required: No Other Requirements") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No Foreign Travel") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No unless assigned to the classified program") == "NONE STATED"
          and js.clearance_verdict("Secret Clearance Required: No - one of our unclassified teams") == "NONE STATED"
          and js.clearance_verdict("Secret clearance required: no other certifications needed") == "ACTIVE REQUIRED"
          and js.clearance_verdict("TS/SCI Required: No dual citizens") == "ACTIVE REQUIRED",
          "clearance: 'Other' as a heading, 'Foreign Travel', 'unless' and 'one' do not keep a requirement; 'no other', 'dual citizens' do")
    check(js.clearance_verdict("TS/SCI required and polygraph not required.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("No TS/SCI? A Secret clearance is required.") == "ACTIVE REQUIRED",
          "clearance: 'not required' does not run back past another 'required', and 'No ...?' ends at the question mark")
    check(js.clearance_verdict("Active TS/SCI clearance, relocation not required.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Active TS/SCI clearance but relocation not required.") == "ACTIVE REQUIRED",
          "clearance: 'not required' stops at a comma or 'but' with no other 'required' in between")
    check(js.clearance_verdict("Secret clearance required and we do not offer sponsorship.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret clearance required and candidates requiring sponsorship will not be considered.") == "ACTIVE REQUIRED",
          "clearance: sponsorship that is not offered, or asked of the candidate, does not excuse a requirement")
    check(js.clearance_verdict("Secret clearance required, and the company does not sponsor visas.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret clearance required with no sponsorship available.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret clearance required and visa sponsorship is available.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret clearance required and sponsorship is not available.") == "ACTIVE REQUIRED"
          and js.clearance_verdict("Secret clearance required and we sponsor visas for this role.") == "ACTIVE REQUIRED",
          "clearance: refused sponsorship and visa sponsorship do not excuse a requirement")
    check(js.clearance_verdict("Secret clearance required and the company will sponsor your clearance.") == "OBTAINABLE",
          "clearance: sponsorship of the clearance itself still excuses it")
    check(js.keep(hard, 140000), 'clearance "keep": a posting that asks for an active clearance stays, with its verdict')
    js.configure(settings(clearance={"when_active_required": "drop"}))
    check(not js.keep(hard, 140000), 'clearance "drop": the same posting is dropped')
    js.configure(settings(metro={"places": ["denver"], "accept_remote": False}))
    check(not js.in_metro("Remote - US") and js.in_metro("Denver, CO; Remote"), "accept_remote false: remote alone is not home, a home place still is")
    js.configure(settings())

    d0 = tempfile.mkdtemp(); p0 = os.path.join(d0, "d.md")
    rows = [row(employer="e", req="1", band_low="", band_high=185000, band_ctx="pay", band_src="text", url="u1"),
            row(employer="e", req="2", title="Senior Controller", unread="YES", band_low="", band_src="", url="u2"),
            row(employer="e", req="3", title="Senior Controller", location="Remote - United Kingdom", band_low="", band_src="", url="u3"),
            row(employer="e", req="4", title="Senior Controller", band_low=90000, band_high=120000, band_src="text", url="u4")]
    js.write_delta(p0, rows, 140000, [], ["e"])
    md = open(p0).read()
    check("$0 - $185,000" in md, "write_delta survives an empty band_low")
    safe = js.markdown_cell("Lead|x\n<script>alert(1)</script>")
    check(safe == "Lead\\|x<br>&lt;script&gt;alert(1)&lt;/script&gt;",
          "markdown_cell escapes cell delimiters, line breaks, and raw HTML")
    check(js.markdown_cell("C:\\x_y*z") == "C:\\\\x\\_y\\*z",
          "markdown_cell doubles a backslash and escapes Markdown marks with one, so the cell shows the text as written")
    d1 = tempfile.mkdtemp(); p1 = os.path.join(d1, "d.md")
    wd_url = "https://acme.wd5.myworkdayjobs.com/en-US/Ext_Careers/job/Denver/Senior-Controller_R7?a=1&b=2"
    js.write_delta(p1, [row(employer="Lead|x\n<script>alert(1)</script>", req="7", title="Senior Controller",
                            band_low=150000, band_high=185000, band_ctx="pay", band_src="text", url=wd_url)],
                   140000, ["wall|<b>x</b>"], ["Lead|x"])
    md1 = open(p1).read()
    check("| Lead\\|x<br>&lt;script&gt;alert(1)&lt;/script&gt; | Senior Controller |" in md1 and "<script>" not in md1
          and "- wall\\|&lt;b&gt;x&lt;/b&gt;" in md1 and "Employers: Lead\\|x." in md1,
          "write_delta escapes cell delimiters, line breaks, and raw HTML from ATS fields, walls and employer names")
    check("| " + wd_url + " |" in md1 and js.url_cell("https://x.example/a b|c<d>") == "https://x.example/a%20b%7Cc%3Cd%3E",
          "write_delta leaves a URL as written (underscore and ampersand kept) and encodes only what would break the cell")
    check(js.url_cell("[click](javascript:alert(1))") == "%5Bclick%5D%28javascript:alert%281%29%29"
          and js.url_cell("https://x.example/a[b](c)") == "https://x.example/a%5Bb%5D%28c%29",
          "url_cell encodes [, ], ( and ), so a hostile URL cannot form a Markdown link")
    check("## Dropped by the band floor, passed by the title gate (1)" in md and "| u4 |" in md and "| u2 |" not in md and "| u3 |" not in md,
          "the delta's dropped list holds only rows the floor dropped: not an unread row, not a row outside the place gate")


# ------------------------------------------------------------------ one adapter at a time
class RouteSession:
    """Phenom widget (csrf cookie + HTML token, 250 hits where paging stops at 100 so facet slicing runs),
    an iCIMS sitemap with JSON-LD locations, the Eightfold search with position_details, amazon.jobs with
    no `hits` key and a 400 past the cap, a Workday tenant that reports total only on page 0, a
    Avature site given by its base URL, and a SuccessFactors RSS feed."""
    def __init__(self):
        self.cookies = [Cookie("PHPPPE_CSRF", "COOKIETOK")]
        self.posts, self.gets, self.params = [], [], []
    def get(self, url, params=None, **kw):
        params = params or {}
        self.gets.append((url, kw.get("headers") or {})); self.params.append((url, params))
        if url.endswith("/us/en/search-results"):
            return Resp(text='<script>phApp = {"csrfToken":"HTMLTOK","refNum":"EXAMPLUS"}</script>')
        if "icims.com/sitemap.xml" in url:
            return Resp(text="".join(f"<loc>https://c.icims.com/jobs/{i}/{t}/job</loc>" for i, t in
                                     enumerate(["audit-team-manager", "janitor", "cpa-lead"])))
        if "icims.com/jobs/" in url:
            return Resp(text=LD_PAGE)
        if "/api/pcsx/search" in url:
            pos = [{"id": 7, "name": "Audit Manager", "standardizedLocations": ["Boulder, CO"], "displayJobId": "R-7",
                    "canonicalPositionUrl": "https://tenant.eightfold.ai/careers/job/7"},
                   {"id": 8, "name": "Cook", "standardizedLocations": ["Boulder, CO"], "displayJobId": "R-8"},
                   {"id": 9, "name": "Audit Lead", "standardizedLocations": ["Paris, France"], "displayJobId": "R-9"}]
            return Resp({"data": {"positions": pos if params["start"] == 0 else [], "count": 3}})
        if "/api/pcsx/position_details" in url:
            assert params["position_id"] == "7" and params["domain"] == "tenant.example", params
            return Resp({"data": {"jobDescription": "<p>Active TS/SCI required. $165,000 - $195,000</p>"}})
        if "amazon.jobs" in url:
            assert params.get("business_category[]") == "cat" and params.get("base_query") == "query words"
            off = params["offset"]
            if off >= 150: return Resp({}, 400)
            n = 100 if off == 0 else 50
            jobs = [{"id_icims": str(off + i), "title": "Controller", "normalized_location": "Seattle, WA",
                     "locations": ['{"normalizedLocation":"Denver, CO"}'], "basic_qualifications": "- 7+ years",
                     "job_path": f"/en/jobs/{off + i}"} for i in range(n)]
            return Resp({"jobs": jobs})          # no `hits` key on purpose
        if "careers.example.com/portal/careers/SearchJobs/" in url:
            off = int(url.split("jobOffset=")[1])
            return Resp(text='<a href="/portal/careers/JobDetail/Audit-Lead/123">x</a>' if off == 0 else "")
        if "careers.example.com/portal/careers/JobDetail/" in url:
            return Resp(text=LD_PAGE)
        if url.endswith("/sitemal.xml"):
            return Resp(text="<rss><channel><item><title>Audit Lead (Boulder, CO, US)</title><link>https://jobs.example.com/job/Boulder/Audit-Lead/11111/12345</link>"
                             "<description><![CDATA[<p>Teaser</p>]]></description><pubDate>Mon, 21 Sep 2026 00:00:00 GMT</pubDate></item>"
                             "<item><title>Tax Senior</title><link>https://jobs.example.com/job/x/Tax/1/9</link></item></channel></rss>")
        if "jobs.example.com/job/" in url:
            return Resp(text=LD_PAGE)
        return Resp({}, 404)
    def post(self, url, json=None, headers=None, **_):
        self.posts.append((url, json, headers or {}))
        if "myworkdayjobs.com" in url:
            off = json["offset"]
            rows = [{"title": f"Controller {off + i}", "externalPath": f"/job/Boulder-CO/x_{off + i}", "locationsText": "Boulder, CO",
                     "bulletFields": [f"R{off + i}"], "postedOn": "Posted Today"} for i in range(20)] if off < 60 else []
            return Resp({"total": 60 if off == 0 else 0, "jobPostings": rows})   # total only on page 0
        sel = (json.get("selected_fields") or {}).get("category")
        def jobs(prefix, n): return [{"jobSeqNo": f"{prefix}{i}", "title": f"Job {prefix}{i}", "jobUrl": f"/us/en/job/{prefix}{i}",
                                      "description": "Active TS/SCI required", "descriptionTeaser": "Join us"} for i in range(n)]
        if sel:
            n = {"Tax": 120, "Audit": 130}[sel[0]]
            chunk = jobs(sel[0], n)[json["from"]:json["from"] + 100]
            return Resp({"refineSearch": {"totalHits": n, "data": {"jobs": chunk}}})
        if json["from"] == 0:
            return Resp({"refineSearch": {"totalHits": 250, "data": {"jobs": jobs("Tax", 100),
                         "aggregations": [{"field": "category", "value": {"Tax": 120, "Audit": 130}}]}}})
        return Resp({"refineSearch": {"totalHits": 250, "data": {"jobs": []}}})


def test_adapters():
    lane = js.S.lane
    passes = lambda r: js.keep(dict({"clearance": "NONE STATED", "band_high": "", "band_ctx": ""}, **r), 140000)

    # ---- lever
    class LeverSession:
        def __init__(self): self.urls = []
        def get(self, url, **_):
            self.urls.append(url)
            if "api.lever.co" in url: return Resp({}, 404)          # an EU tenant: the first host does not know it
            skip = int(url.split("skip=")[1])
            if skip == 0:
                first = [{"id": "aaaaaaaa-1", "text": "Controller", "categories": {"location": "Denver, CO"}, "descriptionPlain": "x",
                          "salaryRange": {"min": 150000.0, "max": 190000.0, "currency": "USD", "interval": "per-year-salary"}, "createdAt": 1726000000 * 1000},
                         {"id": "bbbbbbbb-2", "text": "Clerk", "categories": {"location": None}, "descriptionPlain": "x",
                          "salaryRange": {"min": 45000, "max": 60000, "currency": "USD", "interval": "per-month-salary"}},
                         {"id": "cccccccc-3", "text": "Auditor", "categories": None, "descriptionPlain": "x",
                          "salaryRange": {"min": 90000, "max": 120000, "currency": "GBP", "interval": "per-year-salary"}}]
                return Resp(first + [{"id": f"{i:08d}", "text": "x"} for i in range(97)])
            return Resp([{"id": f"p{i:07d}", "text": "y"} for i in range(30)] if skip == 100 else [])
    ls = LeverSession(); rows, note = js.lever("slug", ls)
    check(len(rows) == 130 and "api.eu.lever.co" in ls.urls[-1] and ls.urls[-1].endswith("skip=100"), f"lever: pages by 100 until a short page; falls back to the EU host ({note})")
    check([x[1:] for x in js.bands(rows[0]["text"])] == [(150000, 190000)] and rows[0]["posted"] == "2024-09-10",
          "lever: a yearly dollar salaryRange is read as the band, also when its figures are floats; createdAt as the date")
    check(js.bands(rows[1]["text"]) == [] and js.bands(rows[2]["text"]) == [], "lever: a range that is not per year, and a range in another currency, are not read as yearly dollar salaries")
    check(rows[1]["location"] == "" and rows[2]["location"] == "", "lever: a null location or null categories is an empty string")

    # ---- greenhouse fingerprint
    check(js.re.findall(js.ATS_FINGERPRINTS[5][1], 'src="https://boards.greenhouse.io/embed/job_board/js?for=boardone" https://job-boards.greenhouse.io/boardtwo '
                        'https://boards.greenhouse.io/embed/job_app?token=123&for=Board_3')
          == ["boardone", "boardtwo", "Board_3"], "greenhouse fingerprint reads the embed forms, and a token with capitals or an underscore")
    check(js.re.findall(js.ATS_FINGERPRINTS[0][1], "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/External/jobs https://acme.wd5.myworkdayjobs.com/en-US/External") == [("acme", "wd5", "External")],
          "workday fingerprint: the API path is not read as a site name")
    check(js.re.findall(js.ATS_FINGERPRINTS[5][1], "https://boards.greenhouse.io/embed/job_board?x=1 https://boards.greenhouse.io/acme") == ["acme"],
          "greenhouse fingerprint: an embed URL that names no board gives no token, never the word 'embed'")

    # ---- eightfold
    class PX:
        def get(self, url, params=None, **_):
            if "/api/pcsx/search" in url:
                st = params["start"]; return Resp({"data": {"positions": [{"id": st + i, "name": "x"} for i in range(10)] if st < 30 else []}})
            return Resp({}, 404)
    rows, note = js.eightfold("t|t.example", PX())
    check(len(rows) == 30 and "count missing" in note, f"eightfold without count pages until empty ({note})")
    class PX2:
        def get(self, url, params=None, **_):
            if "/api/pcsx/search" in url and params["start"] == 0:
                return Resp({"data": {"count": 1, "positions": [{"id": 5, "name": "x", "positionUrl": "https://t.eightfold.ai/careers/job/5", "postedTs": 1726000000 * 1000}]}})   # epoch milliseconds
            return Resp({"data": {"positions": []}})
    rows, _ = js.eightfold("t|t.example", PX2())
    check(rows[0]["url"] == "https://t.eightfold.ai/careers/job/5" and rows[0]["posted"] == "2024-09-10", "eightfold: absolute positionUrl kept, epoch-ms posted as a date")
    class PXcount:
        def __init__(self): self.urls = []
        def get(self, url, params=None, **_):
            self.urls.append(url)
            return Resp({"data": {"count": 10, "positions": [{"id": 100 + params["start"] + i, "name": "x"} for i in range(10)]}})
    px = PXcount(); rows, note = js.eightfold("careers.example.com|example.com", px)
    check(len(rows) == 10 and "of count 10" in note and "SHORT" not in note, "eightfold: paging ends at the reported count, though the service would return more")
    check(px.urls[0] == "https://careers.example.com/api/pcsx/search", "eightfold: a host with a dot in it is used as given")
    class PXshort:
        def get(self, url, params=None, **_):
            return Resp({"data": {"count": 300, "positions": [{"id": 100 + i, "name": "x"} for i in range(10)] if params["start"] == 0 else []}})
    rows, note = js.eightfold("t|t.example", PXshort())
    check(len(rows) == 10 and "SHORT: the list ended at 10 of a reported 300" in note, f"eightfold: a list that ends short of its reported count is flagged ({note})")
    rs = RouteSession()
    rows, note = js.eightfold("tenant|tenant.example", rs, lane=lane)
    check(len(rows) == 3 and "TS/SCI" in rows[0]["text"] and rows[0]["req"] == "R-7" and not rows[0].get("unread") and "1 home or remote rows read" in note,
          f"eightfold: the lane row at home is read from position_details ({note})")
    check(rows[1].get("unread") == "YES" and not passes(rows[1]), "eightfold: a home row outside the lane is marked unread and cannot pass")
    check(not rows[2].get("unread") and not passes(rows[2]), "eightfold: a row elsewhere is not read and fails the place gate")
    class PXfail(RouteSession):
        def get(self, url, params=None, **kw):
            if "/api/pcsx/position_details" in url: return Resp({}, 500)
            return RouteSession.get(self, url, params=params, **kw)
    rows, note = js.eightfold("tenant|tenant.example", PXfail(), lane=lane)
    check("1 detail reads FAILED" in note and rows[0].get("unread") == "YES", f"eightfold: a failed detail read is counted and the row stays unread ({note})")
    class PXfar:
        def __init__(self): self.read = []
        def get(self, url, params=None, **_):
            if "/api/pcsx/position_details" in url:
                self.read.append(params["position_id"])
                return Resp({"data": {"jobDescription": "Active TS/SCI clearance required. Pay: $60,000 - $70,000."}})
            return Resp({"data": {"count": 3, "positions": [{"id": i, "name": t, "locations": ["New York, NY, United States"]} for i, t in
                                                           ((1, "Senior Accountant (Remote)"), (2, "Senior Accountant"), (3, 77))]}})
    class PXnumber:
        def get(self, url, params=None, **_):
            return Resp({"data": {"count": 1, "positions": [{"id": 1, "name": 77, "locations": ["Denver, CO"]}]}})
    class WDnumber:
        def post(self, url, json=None, **_): return Resp({"total": 1, "jobPostings": [{"title": 77, "externalPath": "/job/x_1"}] if json["offset"] == 0 else []})
    class ORnumber:
        def get(self, url, **_): return Resp({"items": [{"TotalJobsCount": 1, "requisitionList": [{"Id": 1, "Title": 77, "PrimaryLocation": "Denver, CO, United States"}]}]})
    rows = [r for f, spec, s in ((js.eightfold, "t|t.example", PXnumber()), (js.workday, "t|wd1|S", WDnumber()), (js.oracle, "t.example|CX_1", ORnumber())) for r in f(spec, s, lane=lane)[0]]
    check([r["title"] for r in rows] == ["77", "77", "77"], f"eightfold, workday, oracle: a title that is a number does not lose the list, with --lane too ({rows})")
    for lane_ in (None, lane):
        px = PXfar(); rows, note = js.eightfold("t|t.example", px, lane=lane_)
        check(px.read == ["1"] and "TS/SCI" in rows[0]["text"] and rows[0]["unread"] == "",
              f"eightfold: a posting elsewhere whose title says remote is read before a run can keep it ({px.read}, {note})")

    # ---- phenom widget
    class PH(RouteSession):
        def post(self, url, json=None, headers=None, **_):
            if json["from"] == 0: return Resp({"refineSearch": {"totalHits": 120, "data": {"jobs": [{"jobId": str(i)} for i in range(50)]}}})
            if json["from"] == 50: return Resp({"refineSearch": {"totalHits": 120, "data": {"jobs": [{"jobId": str(50 + i)} for i in range(50)]}}})
            if json["from"] == 100: return Resp({"refineSearch": {"totalHits": 120, "data": {"jobs": [{"jobId": str(100 + i)} for i in range(20)]}}})
            return Resp({"refineSearch": {"totalHits": 120, "data": {"jobs": []}}})
    rows, note = js.phenom_widget("https://careers.example.org", PH())
    check(len(rows) == 120, f"phenom widget advances by rows returned when pages are short ({note})")
    class PE(RouteSession):
        def post(self, url, json=None, headers=None, **_): return Resp({"status": 400, "message": "invalid refNum"})
    rows, note = js.phenom_widget("https://careers.example.org", PE())
    check(rows == [] and "without refineSearch" in note, f"phenom widget: 200 without refineSearch is a wall ({note})")
    check(js._phenom_total({"refineSearch": "error"}) == 0, "phenom widget: the total survives a non-dict refineSearch")
    class PHhtml(RouteSession):
        def post(self, url, json=None, headers=None, **_):
            r = NotJSON(text="<html/>"); r.headers = {"Content-Type": "text/html"}; return r
    rows, note = js.phenom_widget("https://careers.example.org", PHhtml())
    check(rows == [] and "non-JSON" in note, f"phenom widget: a 200 HTML page is a wall, not a crash ({note})")
    rs = RouteSession()
    rows, note = js.phenom_widget("https://careers.example.org", rs)
    hdr = rs.posts[0][2]
    rs.cookies.append(Cookie("PHPPPE_CSRF", "OTHER")); rs.cookies[-1].domain = "careers.other.example"
    js.phenom_widget("https://careers.example.org", rs)
    check(rs.posts[-1][2].get("x-csrf-token") == "COOKIETOK", "phenom widget: another tenant's csrf cookie is not sent")
    check(len(rows) == 250 and "EXAMPLUS" in note, f"phenom widget: facet slicing closes 100 -> 250 ({note})")
    check(hdr.get("x-csrf-token") == "COOKIETOK" and hdr.get("Origin") == "https://careers.example.org"
          and hdr["Referer"].endswith("/us/en/search-results"), "phenom widget: csrf cookie echoed, Origin and Referer set")
    check(rows[0]["url"] == "https://careers.example.org/us/en/job/Tax0", "phenom widget: relative jobUrl prefixed")
    check("TS/SCI" in rows[0]["text"], "phenom widget: full description read, not the teaser")

    # ---- workday
    class WD2k:
        def post(self, url, json=None, **_): return Resp({"total": 2000 if json["offset"] == 0 else 0, "jobPostings": [{"title": "x", "externalPath": f"/job/{json['offset']+i}"} for i in range(20)]})
    rows, note = js.workday("t|wd1|S", WD2k())
    check(len(rows) == 2000 and "CAPPED" in note, "workday: exactly 2,000 reported is flagged as capped")
    check("the list is longer" in note and "no facet to split by" in note, f"workday: a capped tenant with no facets says the list is longer ({note})")

    class WDsplit:
        """A capped tenant with `n` postings. Its facets: a place facet and a nested facet (never used); two
        whose counts add up to less than jobFamilyGroup's (workerSubType 1,300, payType 2,050); jobLevel, with
        the same sum and a larger largest value; and jobFamilyGroup, which is used, with one value counted zero.
        Options: `deep` gives the larger family 3,100 postings, so that slice is capped as well and is split by
        timeType, which covers it unless `stuck`; `single` adds a one-value facet that counts 100 more; `short`
        returns 100 postings fewer than the smaller family counts; `fail` refuses the query for the value it names;
        `boom` drops the connection on the smaller family's query;
        `halt` fails the third page of the first list; `thin` leaves only facets that cannot be used."""
        def __init__(self, n=2300, **kw):
            self.n, self.kw, self.applied, self.posts = n, kw, [], 0
            self.big = 3100 if kw.get("deep") else 1500
        def ids(self, ap):
            ids, k = list(range(self.n)), self.kw
            one = lambda name: (ap.get(name) or [None])[0]
            if one("jobFamilyGroup") == "fam_a": ids = ids[:self.big]
            if one("jobFamilyGroup") == "fam_b": ids = ids[self.big:self.n - 100] if k.get("short") else ids[self.big:]
            if one("jobFamilyGroup") == "fam_none": ids = []
            cut = 2600 if k.get("stuck") else 1600
            if one("timeType") == "full": ids = ids[:cut]
            if one("timeType") == "part": ids = ids[cut:]
            if one("workerSubType") == "w_a": ids = ids[:700]
            if one("workerSubType") == "w_b": ids = ids[700:1300]
            if one("payType") == "p_a": ids = ids[:1050]
            if one("payType") == "p_b": ids = ids[1050:2050]
            if one("jobLevel") == "lv_a": ids = ids[:self.n - 100]
            if one("jobLevel") == "lv_b": ids = ids[self.n - 100:]
            if ap.get("jobFamily") or ap.get("locationMainGroup"): ids = []
            return ids
        def post(self, url, json=None, **_):
            off, ap, k = json["offset"], json["appliedFacets"], self.kw
            self.posts += 1
            if off == 0 and ap: self.applied.append(ap)
            if k.get("halt") and not ap and off == 40: return Resp({}, 502)
            if k.get("fail") and k["fail"] in (ap.get("jobFamilyGroup") or []) + (ap.get("timeType") or []): return Resp({}, 500)
            if k.get("boom") and ap.get("jobFamilyGroup") == ["fam_b"]: raise ConnectionError("dropped")
            ids = self.ids(ap); shown = ids[:2000]
            page = [{"title": f"Controller {i}", "externalPath": f"/job/Denver-CO/x_{i}", "locationsText": "Denver, CO"}
                    for i in shown[off:off + 20]]
            two = lambda name, a, x, b, y: {"facetParameter": name, "values": [{"id": a, "count": x}, {"id": b, "count": y}]}
            place = two("locationMainGroup", "loc_1", 1200, "loc_2", 1100)
            sub = two("workerSubType", "w_a", 700, "w_b", 600)
            fam = {"facetParameter": "jobFamilyGroup", "values": [{"id": "fam_a", "count": self.big},
                   {"id": "fam_b", "count": self.n - self.big}, {"id": "fam_none", "count": 0}]}
            if ap.get("jobFamilyGroup"):
                cut = 2600 if k.get("stuck") else 1600
                facets = [two("timeType", "full", cut, "part", len(ids) - cut), fam]
            elif k.get("thin"):
                facets = [place, sub]
            else:
                nested = {"facetParameter": "jobFamily", "values": [{"id": "g_1", "count": 1150, "values": [{"id": "x", "count": 1150}]},
                                                                    {"id": "g_2", "count": 1150, "values": [{"id": "y", "count": 1150}]}]}
                facets = [place, nested, sub, two("payType", "p_a", 1050, "p_b", 1000),
                          two("jobLevel", "lv_a", self.n - 100, "lv_b", 100), fam]
                if k.get("single"): facets.append({"facetParameter": "timeType", "values": [{"id": "full", "count": self.n + 100}]})
            return Resp({"total": len(shown) if off == 0 else 0, "jobPostings": page, "facets": facets if off == 0 else []})
    FAM = [{"jobFamilyGroup": ["fam_a"]}, {"jobFamilyGroup": ["fam_b"]}]
    s = WDsplit(); rows, note = js.workday("t|wd1|S", s)
    check(len(rows) == 2300 and len({r["_path"] for r in rows}) == 2300, f"workday: a capped list is read past 2,000 by a split on one facet ({note})")
    check(s.applied == FAM, "workday split: the facet whose counts add up to the most is used, the smaller largest value deciding a tie; "
          f"not a place facet, a nested one, one that counts fewer, or a value counted zero ({s.applied})")
    check("CAPPED" in note and "once per jobFamilyGroup value (2 queries): 2300 postings, 2300 counted by that facet." in note and "longer" not in note,
          f"workday split: the note gives the postings held beside the facet's count ({note})")
    check(all(r.get("unread") == "YES" for r in rows) and rows[2299]["url"] == "https://t.wd1.myworkdayjobs.com/S/job/Denver-CO/x_2299",
          "workday split: the added rows are built like the listed ones and are unread without --lane")
    s = WDsplit(n=5000, deep=True); rows, note = js.workday("t|wd1|S", s)
    check(len(rows) == 5000 and {"jobFamilyGroup": ["fam_a"], "timeType": ["part"]} in s.applied and "longer" not in note,
          f"workday split: a slice that is capped as well is split by a second facet, not by the first again ({note})")
    s = WDsplit(n=5000, deep=True, stuck=True); rows, note = js.workday("t|wd1|S", s)
    check(len(rows) < 5000 and "the list may still be longer" in note and "a slice of two facets is capped as well" in note
          and all(len(a) <= 2 for a in s.applied), f"workday split: two levels and no deeper; a slice still capped is said ({note})")
    s = WDsplit(fail="fam_b"); rows, note = js.workday("t|wd1|S", s)
    check(len(rows) == 2000 and "a slice stopped: HTTP 500 at offset=0" in note and "may still be longer" in note,
          f"workday split: a slice that is refused is reported ({note})")
    s = WDsplit(boom=True); rows, note = js.workday("t|wd1|S", s)
    check(len(rows) == 2000 and "a slice stopped: ConnectionError at offset=0" in note,
          f"workday split: a dropped connection in a slice keeps the rows already listed and is reported ({note})")
    s = WDsplit(fail="fam_a"); rows, note = js.workday("t|wd1|S", s)
    check(s.applied == FAM[:1] and "a slice stopped: HTTP 500 at offset=0" in note,
          f"workday split: a refused slice ends the split; no further query is sent ({s.applied})")
    s = WDsplit(n=5000, deep=True, fail="full"); rows, note = js.workday("t|wd1|S", s)
    check(s.applied == [FAM[0], {"jobFamilyGroup": ["fam_a"], "timeType": ["full"]}] and "a slice stopped" in note,
          f"workday split: a refused slice at the second level ends the split at both levels ({s.applied})")
    s = WDsplit(short=True); rows, note = js.workday("t|wd1|S", s)
    check(len(rows) == 2200 and "2200 postings, 2300 counted" in note and "may still be longer (fewer postings than the facet counts)" in note,
          f"workday split: fewer postings than the facet counts is said ({note})")
    s = WDsplit(single=True); rows, note = js.workday("t|wd1|S", s)
    check(s.applied == FAM and "may still be longer (another facet counts 2400)" in note,
          f"workday split: a one-value facet is not split by, and its larger count is said ({note})")
    s = WDsplit(thin=True); rows, note = js.workday("t|wd1|S", s)
    check(len(rows) == 2000 and s.applied == [] and "the list is longer. (no facet to split by)" in note,
          f"workday split: counts that add up to under 2,000 are not split by ({note})")
    s = WDsplit(halt=True); rows, note = js.workday("t|wd1|S", s)
    check(len(rows) == 40 and s.applied == [] and "STOPPED: HTTP 502" in note and "CAPPED" in note,
          f"workday split: no split after a page of the first list failed ({note})")
    old = js.WD_SPLIT_ROWS; js.WD_SPLIT_ROWS = 1000
    s = WDsplit(); rows, note = js.workday("t|wd1|S", s)
    js.WD_SPLIT_ROWS = old
    check(s.applied == FAM[:1] and "the split asked no further query after 1500 postings returned" in note and "may still be longer" in note,
          f"workday split: past its bound it asks no further query, and says so ({note})")
    class WDloose:
        """2,600 postings. The facet counts 2,100 of them; the 500 it leaves out are among the first 2,000."""
        def post(self, url, json=None, **_):
            off, fam = json["offset"], (json["appliedFacets"].get("jobFamilyGroup") or [None])[0]
            ids = list(range(2600))
            if fam == "fam_a": ids = ids[500:1600]
            if fam == "fam_b": ids = ids[1600:]
            shown = ids[:2000]
            facets = [{"facetParameter": "jobFamilyGroup", "values": [{"id": "fam_a", "count": 1100}, {"id": "fam_b", "count": 1000}]}]
            return Resp({"total": len(shown) if off == 0 else 0, "facets": facets if off == 0 else [],
                         "jobPostings": [{"title": "Controller", "externalPath": f"/job/x_{i}"} for i in shown[off:off + 20]]})
    rows, note = js.workday("t|wd1|S", WDloose())
    check(len(rows) == 2600 and "2600 postings, 2100 counted" in note and "more postings than the facet counts" in note and "may still be longer" in note,
          f"workday split: more postings than the facet counts shows it does not cover the list, and that is said ({note})")
    class WDover:
        """A tenant that counts every posting (2,043) but pages only 2,000 of them.
        jobFamilyGroup splits it: fam_a 1,200 and fam_b 843. With `deep`, fam_a holds 2,100 and is itself over
        2,000; timeType splits that slice (full 1,100, part 1,000)."""
        def __init__(self, deep=False):
            self.deep, self.applied = deep, []
            self.n, self.big = (3300, 2100) if deep else (2043, 1200)
        def post(self, url, json=None, **_):
            off, ap = json["offset"], json["appliedFacets"]
            if off == 0 and ap: self.applied.append(ap)
            ids = list(range(self.n))
            fam = (ap.get("jobFamilyGroup") or [None])[0]; tt = (ap.get("timeType") or [None])[0]
            if fam == "fam_a": ids = ids[:self.big]
            if fam == "fam_b": ids = ids[self.big:]
            if tt == "full": ids = ids[:1100]
            if tt == "part": ids = ids[1100:]
            if fam == "fam_a" and self.deep and not tt:
                facets = [{"facetParameter": "timeType", "values": [{"id": "full", "count": 1100}, {"id": "part", "count": 1000}]}]
            elif fam:
                facets = []
            else:
                facets = [{"facetParameter": "jobFamilyGroup", "values": [{"id": "fam_a", "count": self.big}, {"id": "fam_b", "count": self.n - self.big}]}]
            return Resp({"total": len(ids) if off == 0 else 0, "facets": facets if off == 0 else [],
                         "jobPostings": [{"title": "Controller", "externalPath": f"/job/x_{i}"} for i in ids[:2000][off:off + 20]]})
    s = WDover(); rows, note = js.workday("t|wd1|S", s)
    check(len(rows) == 2043 and len({r["_path"] for r in rows}) == 2043 and "STOPPED at 2,000 rows" not in note
          and "CAPPED: a total of 2,043 is more than one query pages (2,000); asked again once per jobFamilyGroup value (2 queries): 2043 postings, 2043 counted by that facet." in note
          and "fewer postings than the reported total" not in note,
          f"workday: a total over 2,000 is split like a capped one, and every posting is held ({note})")
    s = WDover(deep=True); rows, note = js.workday("t|wd1|S", s)
    check(len(rows) == 3300 and {"jobFamilyGroup": ["fam_a"], "timeType": ["part"]} in s.applied and "longer" not in note,
          f"workday split: a slice whose total is over 2,000 is split by a second facet ({note})")
    class WDshort:
        """2,500 postings counted, 2,000 paged. jobFamilyGroup counts 2,100 of them (fam_a 1,100, fam_b 1,000);
        the 400 it leaves out are past the first 2,000, so no query ever lists them."""
        def post(self, url, json=None, **_):
            off, fam = json["offset"], (json["appliedFacets"].get("jobFamilyGroup") or [None])[0]
            ids = list(range(2500))
            if fam == "fam_a": ids = ids[:1100]
            if fam == "fam_b": ids = ids[1100:2100]
            facets = [] if fam else [{"facetParameter": "jobFamilyGroup", "values": [{"id": "fam_a", "count": 1100}, {"id": "fam_b", "count": 1000}]}]
            return Resp({"total": len(ids) if off == 0 else 0, "facets": facets if off == 0 else [],
                         "jobPostings": [{"title": "Controller", "externalPath": f"/job/x_{i}"} for i in ids[:2000][off:off + 20]]})
    rows, note = js.workday("t|wd1|S", WDshort())
    check(len(rows) == 2100 and "2100 postings, 2100 counted by that facet" in note
          and "the list may still be longer (fewer postings than the reported total of 2,500)." in note,
          f"workday split: a split that holds fewer postings than a total over 2,000 says the list may be longer ({note})")
    class WDone:
        """2,043 postings counted, 2,000 paged. jobFamilyGroup counts 2,042 of them (fam_a 1,200, fam_b 842): the
        last posting is in no slice, so the split ends exactly one short of the total."""
        def post(self, url, json=None, **_):
            off, fam = json["offset"], (json["appliedFacets"].get("jobFamilyGroup") or [None])[0]
            ids = list(range(2043))
            if fam == "fam_a": ids = ids[:1200]
            if fam == "fam_b": ids = ids[1200:2042]
            facets = [] if fam else [{"facetParameter": "jobFamilyGroup", "values": [{"id": "fam_a", "count": 1200}, {"id": "fam_b", "count": 842}]}]
            return Resp({"total": len(ids) if off == 0 else 0, "facets": facets if off == 0 else [],
                         "jobPostings": [{"title": "Controller", "externalPath": f"/job/x_{i}"} for i in ids[:2000][off:off + 20]]})
    rows, note = js.workday("t|wd1|S", WDone())
    check(len(rows) == 2042 and "2042 postings, 2042 counted by that facet" in note
          and "the list may still be longer (fewer postings than the reported total of 2,043)." in note,
          f"workday split: a split one posting short of a total over 2,000 says the list may be longer ({note})")
    class WD1999:
        """1,999 postings: under one query's 2,000, so no flag and no split."""
        def __init__(self): self.applied = []
        def post(self, url, json=None, **_):
            off, ap = json["offset"], json["appliedFacets"]
            if ap: self.applied.append(ap)
            facets = [{"facetParameter": "jobFamilyGroup", "values": [{"id": "fam_a", "count": 1000}, {"id": "fam_b", "count": 999}]}]
            return Resp({"total": 1999 if off == 0 else 0, "facets": facets if off == 0 else [],
                         "jobPostings": [{"title": "Controller", "externalPath": f"/job/x_{i}"} for i in range(off, min(off + 20, 1999))]})
    s = WD1999(); rows, note = js.workday("t|wd1|S", s)
    check(len(rows) == 1999 and not s.applied and "CAPPED" not in note and "STOPPED" not in note and "SHORT" not in note,
          f"workday: a total of 1,999 is read whole, with no flag and no split ({note})")
    class WDflaky:
        """813 postings, no cap. The page at offset 660 fails `fails` times, then answers. `how`: "json" (not JSON),
        "drop" and "btimeout" (the built-in ConnectionError and TimeoutError), "rdrop", "timeout" and "chunked"
        (requests' ConnectionError, Timeout and ChunkedEncodingError), an HTTP code such as "503", or a fault:
        "typeerror", "badurl", "schema", "header", "ssl", "redirects" (TypeError and requests' InvalidURL,
        MissingSchema, InvalidHeader, SSLError, TooManyRedirects)."""
        def __init__(self, how="json", fails=1): self.how, self.fails, self.at660, self.posts = how, fails, 0, 0
        def post(self, url, json=None, **_):
            self.posts += 1
            off = json["offset"]
            if off == 660:
                self.at660 += 1
                if self.at660 <= self.fails:
                    if self.how == "json": return NotJSON({})
                    if self.how == "drop": raise ConnectionError("dropped")
                    if self.how == "timeout": raise js.requests.exceptions.Timeout("slow")
                    if self.how == "btimeout": raise TimeoutError("slow")
                    if self.how == "rdrop": raise js.requests.exceptions.ConnectionError("dropped")
                    if self.how == "chunked": raise js.requests.exceptions.ChunkedEncodingError("cut off")
                    if self.how == "typeerror": raise TypeError("a fault in the code, not the page")
                    if self.how == "badurl": raise js.requests.exceptions.InvalidURL("bad url")
                    if self.how == "schema": raise js.requests.exceptions.MissingSchema("no schema")
                    if self.how == "header": raise js.requests.exceptions.InvalidHeader("bad header")
                    if self.how == "ssl": raise js.requests.exceptions.SSLError("tls")
                    if self.how == "redirects": raise js.requests.exceptions.TooManyRedirects("loop")
                    return Resp({}, int(self.how))
            return Resp({"total": 813 if off == 0 else 0,
                         "jobPostings": [{"title": "x", "externalPath": f"/job/{i}"} for i in range(off, min(off + 20, 813))]})
    check(js.WD_RETRIES == 2, f"workday: a page that fails in passing is asked again twice (WD_RETRIES = {js.WD_RETRIES})")
    for how in ("json", "drop", "btimeout", "rdrop", "timeout", "chunked", "502", "503", "504"):
        s = WDflaky(how); rows, note = js.workday("t|wd1|S", s)
        check(len(rows) == 813 and "STOPPED" not in note and "SHORT" not in note and s.at660 == 2,
              f"workday: a page of the first list that fails once ({how}) is asked again and the list is read to its end ({note})")
    s = WDflaky("json", fails=99); rows, note = js.workday("t|wd1|S", s)
    check(len(rows) == 660 and "STOPPED: ValueError at offset=660; the list may be longer" in note and s.at660 == 3,
          f"workday: a page that keeps failing is asked 3 times, then the list stops and says so ({s.at660} POSTs; {note})")
    s = WDflaky("502", fails=99); rows, note = js.workday("t|wd1|S", s)
    check(len(rows) == 660 and "STOPPED: HTTP 502 at offset=660; the list is longer" in note and s.at660 == 3,
          f"workday: a page that keeps answering HTTP 502 is asked 3 times, then the list stops: it is longer ({s.at660} POSTs; {note})")
    for code in ("404", "429", "500"):
        s = WDflaky(code, fails=99); rows, note = js.workday("t|wd1|S", s)
        check(len(rows) == 660 and f"STOPPED: HTTP {code} at offset=660; the list is longer" in note and s.at660 == 1,
              f"workday: a page refused with HTTP {code} is not asked again ({s.at660} POSTs at offset 660; {note})")
    for how, name in (("typeerror", "TypeError"), ("badurl", "InvalidURL"), ("schema", "MissingSchema"),
                      ("header", "InvalidHeader"), ("ssl", "SSLError"), ("redirects", "TooManyRedirects")):
        s = WDflaky(how, fails=99); rows, note = js.workday("t|wd1|S", s)
        check(len(rows) == 660 and f"STOPPED: {name} at offset=660; the list may be longer" in note and s.at660 == 1,
              f"workday: an error that is not a page failing in passing ({name}) is not asked again ({s.at660} POSTs at offset 660; {note})")
    sleeps, clock = [], js.time
    js.time = type("Clock", (), {"sleep": staticmethod(sleeps.append)})
    try:
        s = WDflaky("503"); js.workday("t|wd1|S", s)
    finally:
        js.time = clock
    check(s.at660 == 2 and len(sleeps) == s.posts - 1,
          f"workday: a pause before every POST after the first, the one asked again included ({s.posts} POSTs, {len(sleeps)} pauses)")
    class WDodd(WD2k):
        def post(self, url, json=None, **_):
            r = WD2k.post(self, url, json=json); r.data["facets"] = 5; return r
    rows, note = js.workday("t|wd1|S", WDodd())
    check(len(rows) == 2000 and "no facet to split by" in note, f"workday split: facets that are not a list are no facets, not a crash ({note})")
    class WDendless:
        def post(self, url, json=None, **_):
            return Resp({"jobPostings": [{"title": "x", "externalPath": f"/job/{json['offset'] + i}"} for i in range(20)] if json["offset"] < 2500 else []})
    posts, total, facets, stop = js._wd_pages("u", WDendless(), {"jobFamilyGroup": ["v"]})
    check(len(posts) == 2000 and total is None and stop == "", "workday split: one query is paged to 2,000 postings and no further")
    sleeps, clock = [], js.time
    js.time = type("Clock", (), {"sleep": staticmethod(sleeps.append)})
    try:
        s = WDsplit(); js.workday("t|wd1|S", s)
    finally:
        js.time = clock
    check(s.posts > 200 and len(sleeps) == s.posts - 1, f"workday split: a pause before every POST after the first, slices included ({s.posts} POSTs, {len(sleeps)} pauses)")
    rows, note = js.workday("x|wd1|Ext", RouteSession())
    check(len(rows) == 60, f"workday: total kept from page 0, not a stop at 40 rows ({note})")
    check(all(r.get("unread") == "YES" for r in rows) and not any(passes(r) for r in rows) and "no row can pass" in note,
          "workday without --lane: no detail is read, every row is unread, none passes")
    class WDdetail:
        def __init__(self, status=200): self.status = status
        def post(self, url, json=None, **_):
            if json["offset"] > 0: return Resp({"total": 0, "jobPostings": []})
            return Resp({"total": 2, "jobPostings": [
                {"title": "Audit Team Manager", "externalPath": "/job/Boulder-CO/Audit-Team-Manager_R1", "locationsText": "2 Locations"},
                {"title": "Janitor", "externalPath": "/job/Boulder-CO/Janitor_R2", "locationsText": "Boulder, CO"}]})
        def get(self, url, **_):
            assert url.endswith("/wday/cxs/t/Site/job/Boulder-CO/Audit-Team-Manager_R1"), url
            return Resp({"jobPostingInfo": {"jobDescription": "<p>Pay: $170,000 - $210,000. Active TS/SCI required.</p>",
                         "location": "Boulder, CO", "additionalLocations": ["Remote - US"], "jobReqId": "R1"}}, self.status)
    rows, note = js.workday("t|wd1|Site", WDdetail(), lane=lane)
    check(rows[0]["text"].startswith("Pay: $170,000") and rows[0]["location"] == "Boulder, CO; Remote - US" and not rows[0].get("unread")
          and rows[1].get("unread") == "YES" and "1 lane rows read" in note and "FAILED" not in note and rows[0]["req"] == "R1",
          f"workday: the lane row is read from the detail endpoint; the other is not fetched and is marked unread ({note})")
    rows, note = js.workday("t|wd1|Site", WDdetail(500), lane=lane)
    check(rows[0].get("unread") == "YES" and "1 detail reads FAILED" in note, f"workday: a failed detail read is counted and the row stays unread ({note})")
    class WDcase:
        def __init__(self): self.urls = []
        def post(self, url, json=None, **_):
            self.urls.append(url)
            if "/external/jobs" in url: return NotJSON(text="<html/>")
            return Resp({"total": 1 if json["offset"] == 0 else 0, "jobPostings": [{"title": "x", "externalPath": "/job/1"}] if json["offset"] == 0 else []})
    rows, note = js.workday("tenant|wd1|external", WDcase())
    check(len(rows) == 1 and "'External' answered" in note, f"workday: lowercase site fails, title-case probe answers and is named ({note})")
    class WDdead:
        def post(self, url, **_): return NotJSON(text="<html/>")
    rows, note = js.workday("t|wd1|external", WDdead())
    check(rows == [] and "read the real site name" in note, f"workday: both site forms fail -> a wall, no crash ({note})")

    # ---- avature
    class AVloop:
        def get(self, url, **_): return Resp(text='<a href="/careers/JobDetail/x/1">x</a>') if "SearchJobs" in url else Resp(text="")
    rows, note = js.avature("t", AVloop(), cap=0)
    check(len(rows) == 1 and "STOPPED" not in note, "avature: a repeating page ends the loop under --cap 0, and that is not a bound stop")
    class AVlane:
        def __init__(self): self.fetched = 0
        def get(self, url, **_):
            if "SearchJobs" in url:
                return Resp(text='<a href="/careers/JobDetail/Audit-Lead/1">x</a><a href="/careers/JobDetail/Tax-Senior/2">y</a>' if "jobOffset=0" in url else "")
            self.fetched += 1; return Resp(text=LD_PAGE)
    av = AVlane(); rows, note = js.avature("t", av, cap=0, lane=lane)
    check(av.fetched == 1 and rows[1].get("unread") == "YES", f"avature: only lane rows fetched ({note})")
    class AVmany:
        def get(self, url, **_):
            if "SearchJobs" in url:
                off = int(url.split("jobOffset=")[1])
                return Resp(text="".join(f'<a href="/careers/JobDetail/Clerk/{off + i}">x</a>' for i in range(12)))
            return Resp({}, 403)
    rows, note = js.avature("t", AVmany(), cap=24)
    check(len(rows) == 24 and "STOPPED at --cap 24" in note and "24 detail reads FAILED" in note and "0 job pages read" in note,
          f"avature: a stop at the cap and failed detail reads are both in the note; a failed read is not counted as read ({note})")
    rows, note = js.avature("t", AVmany(), cap=30)
    check(len(rows) == 30 and "STOPPED at --cap 30" in note, "avature: a cap that is not a multiple of the page size cuts the last page")
    rows, note = js.avature("t", AVmany(), cap=0)
    check(len(rows) == 2400 and "STOPPED at the 200-page bound" in note, "avature: without a cap the list stops at 200 pages, and the note says so")
    rows, note = js.avature("https://careers.example.com/portal", RouteSession(), cap=0)
    check(len(rows) == 1 and rows[0]["url"] == "https://careers.example.com/portal/careers/JobDetail/Audit-Lead/123"
          and rows[0]["location"] == "Boulder, CO, US", f"avature: a full base URL, JSON-LD location ({note})")

    # ---- avature, a board that links FolderDetail pages
    def folder_page(place='"addressCountry":"United States","postalCode":"80000"', fields=(("City", "Boulder"), ("State", "CO"), ("Country", "United States")), extra="", address=None):
        addr = '"address":%s' % json.dumps(address) if address is not None else '"address":{%s}' % place
        return ('<html><script type="application/ld+json">{"@type":"JobPosting","title":"x","datePosted":"2026-09-01",%s'
                '"jobLocation":{"@type":"Place",%s},"description":"Pay $150,000 - $180,000"}</script>' % (extra, addr)
                + "".join('<div class="article__content__view__field "><div class="article__content__view__field__label"> %s </div>'
                          '<div class="article__content__view__field__value"> %s </div></div>' % f for f in fields) + "</html>")
    class AVfolder:
        """Three jobs to a result page, whatever jobRecordsPerPage says; each job linked twice, first around a picture."""
        def __init__(self, last=5, titles=None, page=None, both=False, paging=(0,), furniture=False, twice=False, count="", prefix="/careers", slug="Posting-%d", suffix=""):
            self.lists, self.fetched, self.last, self.titles, self.detail, self.both = [], 0, last, titles or {}, page or folder_page(), both
            self.paging, self.furniture, self.twice, self.count, self.prefix, self.slug, self.suffix = paging, furniture, twice, count, prefix, slug, suffix
        def get(self, url, **_):
            if "SearchJobs" not in url:
                self.fetched += 1; return Resp(text=self.detail)
            q = url.split("?")[1]; self.lists.append(q)
            off = int(q.split("Offset=")[1])
            if self.both and "jobOffset" in q:
                return Resp(text='<a href="/careers/JobDetail/Audit-Lead/900">x</a><a href="/careers/FolderDetail/Posting-1/1">Audit Lead</a><a href="/careers/SearchJobs/?folderOffset=3">page</a>' if off == 0
                            else '<a href="/careers/FolderDetail/Posting-2/2">Audit Lead</a><a href="/careers/FolderDetail/Posting-3/3">Audit Lead</a>')
            at = lambda i: f"{self.prefix}/FolderDetail/{self.slug % i}/{i}{self.suffix}"
            page = "".join(f'<a href="{at(i)}"><img src="p.png"></a><h3><a class="link" href="{at(i)}"> {self.titles.get(i, "Audit Lead (%d)" % i)} </a></h3>'
                           + (f'<a href="https://t.avature.net{at(i)}?from=list">Open</a>' if self.twice else "")
                           for i in range(off + 1, off + 4) if i <= self.last)
            page += "".join(f'<a href="/careers/SearchJobs/?folderOffset={n}">page</a>' for n in self.paging)
            if self.furniture: page += '<a href="/careers/FolderDetail/Tell-us-about-you/9000">Tell us about you</a>'
            return Resp(text=self.count + page)
    av = AVfolder(); rows, note = js.avature("t", av, cap=0)
    check(len(rows) == 5 and av.lists == ["jobRecordsPerPage=12&jobOffset=0", "folderOffset=3", "folderOffset=6"]
          and "5 jobs listed (FolderDetail links), 5 job pages read" in note and "<--" not in note,
          f"avature: a board of FolderDetail links is paged with folderOffset; with no paging links, by the jobs on its first page ({av.lists}; {note})")
    check(rows[0]["title"] == "Audit Lead (1)" and rows[0]["req"] == "1" and rows[0]["url"] == "https://t.avature.net/careers/FolderDetail/Posting-1/1",
          f"avature: a FolderDetail row's title is the text of its first link that has words ({rows[0]['title']!r})")
    check(rows[0]["location"] == "Boulder, CO, United States" and js.in_metro(rows[0]["location"]),
          f"avature: a FolderDetail page's City, State and Country fields are the location when its JSON-LD has no city ({rows[0]['location']!r})")
    av = AVfolder(paging=(6, 3, 0), furniture=True, count="<p>5 results</p>"); rows, note = js.avature("t", av, cap=0)
    check([r["req"] for r in rows] == ["1", "2", "3", "9000", "4", "5"] and av.lists[1:] == ["folderOffset=3", "folderOffset=6"],
          f"avature: the step is the smallest folderOffset above zero on the first page, not the count of jobs it links ({av.lists})")
    check("the first page says 5 results" in note and "6 jobs listed" in note, f"avature: a count that differs from the board's own is flagged ({note})")
    av = AVfolder(paging=(0, 40), last=8); rows, note = js.avature("t", av, cap=0)
    check(len(rows) == 8 and av.lists[1] == "folderOffset=3", f"avature: a folderOffset larger than the jobs on the page (a link to the last page) is not the step ({av.lists})")
    for count in ("<p>5 results</p>", "<p><b>5</b> Results</p>", "<p>Showing 3 results per page</p><p>5 results</p>"):
        rows, note = js.avature("t", AVfolder(paging=(3,), count=count), cap=0)
        check(len(rows) == 5 and "<--" not in note, f"avature: a count that agrees is not flagged ({count})")
    rows, note = js.avature("t", AVfolder(count="<p>1,204 results</p>"), cap=0)
    check("says 1204 results" in note, "avature: a printed count with a comma in it is read")
    rows, note = js.avature("t", AVfolder(count="<p>7 Results</p>"), cap=0)
    check("says 7 results" in note, f"avature: a count that differs is flagged when the board writes 'Results' with a capital ({note})")
    rows, note = js.avature("t", AVfolder(count="<p><b>7</b> results</p>"), cap=0)
    check("says 7 results" in note, f"avature: a count that differs is flagged when its figure sits in a tag of its own ({note})")
    rows, note = js.avature("t", AVfolder(count="<p>5000 results</p>", last=10 ** 6), cap=7)
    check("STOPPED at --cap 7" in note and "says" not in note, "avature: a list stopped at a bound is flagged as stopped, not as miscounted")
    av = AVfolder(twice=True, count="<p>5 results</p>"); rows, note = js.avature("t", av, cap=0)
    check([r["req"] for r in rows] == ["1", "2", "3", "4", "5"] and rows[0]["url"].endswith("/Posting-1/1") and "<--" not in note and av.lists[1] == "folderOffset=3",
          f"avature: a job linked under two addresses is one row, known by the number its address ends in ({[r['url'][-14:] for r in rows]})")
    av = AVfolder(suffix="?lang=en"); rows, note = js.avature("t", av, cap=0)
    check([r["req"] for r in rows] == ["1", "2", "3", "4", "5"] and rows[0]["title"] == "Audit Lead (1)" and rows[0]["url"].endswith("/Posting-1/1?lang=en"),
          f"avature: a row's req is the job number when the address goes on after it ({[r['req'] for r in rows]})")
    av = AVfolder(prefix="/portal/7/careers", slug="2026-Posting-%d"); rows, note = js.avature("https://careers.example.com/portal/7", av, cap=0)
    check([r["req"] for r in rows] == ["1", "2", "3", "4", "5"], f"avature: the job number is the last part of the address, whatever numbers come before it ({[r['req'] for r in rows]})")
    av = AVfolder(paging=()); rows, note = js.avature("t", av, cap=0)
    check(rows == [] and len(av.lists) == 1 and note.startswith("avature t: 0 jobs listed, 0 job pages read  <-- the first page links no job"),
          f"avature: FolderDetail links on a first page with no folderOffset in it are page furniture: no job is listed, and the note says to open the board before calling it empty ({note})")
    class AVrecords(AVfolder):
        def get(self, url, **kw):
            r = AVfolder.get(self, url, **kw)
            if "SearchJobs" in url: r.text = r.text.replace("folderOffset=0", "folderRecordsPerPage=3")
            return r
    rows, note = js.avature("t", AVrecords(), cap=0)
    check(len(rows) == 5, "avature: 'folderRecordsPerPage=' on the first page marks a FolderDetail board as 'folderOffset=' does")
    rows, note = js.avature("t", AVfolder(last=1), cap=0)
    check(len(rows) == 1 and "1 jobs listed (FolderDetail links)" in note, "avature: a FolderDetail board with one job is read")
    rows, note = js.avature("t", AVfolder(titles={i: "View job" for i in range(1, 6)}), cap=0)
    check([r["title"] for r in rows][:2] == ["Posting 1", "Posting 2"], f"avature: a text every job of a page shares is a button, and the title comes from the address ({rows[0]['title']!r})")
    rows, note = js.avature("t", AVfolder(page=folder_page(fields=(("City", "Remote"), ("Country", "United States")))), cap=0)
    check(rows[0]["location"] == "Remote, United States", "avature: a city and no state")
    rows, note = js.avature("t", AVfolder(page=folder_page(fields=(("State", "CO"), ("Country", "United States")))), cap=0)
    check(rows[0]["location"] == "CO, United States", "avature: a state and no city")
    rows, note = js.avature("t", AVfolder(page=folder_page(fields=(("City", ""), ("City", "<b>Boulder</b>"), ("State", "CO"), ("City", "Reno"), ("State", "NV")))), cap=0)
    check(rows[0]["location"] == "Boulder, CO", "avature: the first City and the first State that are not empty are the ones read, without their tags")
    rows, note = js.avature("t", AVfolder(page=folder_page('"addressCountry":"US"', (("Country", "United States"),))), cap=0)
    check(rows[0]["location"] == "US", "avature: a Country field alone does not replace the JSON-LD location")
    rows, note = js.avature("t", AVfolder(page=folder_page('"addressLocality":"Boulder","addressCountry":"US"', (("City", "Reno"), ("State", "NV")))), cap=0)
    check(rows[0]["location"] == "Boulder, US", "avature: nor do City and State fields when the JSON-LD names a city of its own")
    rows, note = js.avature("t", AVfolder(page=folder_page('"addressRegion":"CO"', (("City", "Reno"), ("State", "NV")))), cap=0)
    check(rows[0]["location"] == "CO", "avature: or a state of its own")
    rows, note = js.avature("t", AVfolder(page=folder_page(address="Boulder, CO", fields=(("City", "Reno"), ("State", "NV")))), cap=0)
    check(rows[0]["location"] == "Boulder, CO", "avature: or an address written as one string with a comma in it")
    rows, note = js.avature("t", AVfolder(page=folder_page(address="United States", fields=(("City", "Reno"), ("State", "NV")))), cap=0)
    check(rows[0]["location"] == "Reno, NV", "avature: an address string with no comma is a country, and the fields are read")
    rows, note = js.avature("t", AVfolder(page=folder_page(extra='"jobLocationType":"TELECOMMUTE",', fields=(("City", "Reno"), ("State", "NV")))), cap=0)
    check(rows[0]["location"] == "Reno, NV; Remote" and js.in_metro(rows[0]["location"]), "avature: the JSON-LD's remote mark is kept beside the fields")
    av = AVfolder(titles={2: "Cook", 4: "", 5: "Audit Lead</a><a href=\"/careers/FolderDetail/Posting-5/5\">Apply"}); rows, note = js.avature("t", av, cap=0, lane=lane)
    check(av.fetched == 3 and rows[1].get("unread") == "YES" and rows[1]["title"] == "Cook" and rows[3]["title"] == "Posting 4" and rows[3].get("unread") == "YES"
          and rows[4]["title"] == "Audit Lead",
          f"avature: the lane is asked of the link's text; a job with no words in any link falls back to the address; a later link's words are not taken ({[r['title'] for r in rows]})")
    rows, note = js.avature("t", AVfolder(last=10 ** 6), cap=7)
    check(len(rows) == 7 and "STOPPED at --cap 7" in note, "avature: the cap cuts a FolderDetail page as it cuts any other")
    rows, note = js.avature("t", AVfolder(last=10 ** 6), cap=0)
    check(len(rows) == 600 and "STOPPED at the 200-page bound" in note, "avature: the 200-page bound holds for a FolderDetail board")
    av = AVfolder(both=True); rows, note = js.avature("t", av, cap=0)
    check([r["req"] for r in rows] == ["900"] and "FolderDetail" not in note and av.lists == ["jobRecordsPerPage=12&jobOffset=0", "jobRecordsPerPage=12&jobOffset=12"],
          f"avature: a board with a JobDetail link on its first page is read as before, on every page, whatever else that page links ({[r['req'] for r in rows]}; {av.lists})")
    # ---- avature, FolderDetail: text over several lines, odd addresses, buttons, steps, counts, refusals
    rows, note = js.avature("t", AVfolder(titles={1: "\n   <b>Audit</b>\n   Lead (1)\n", 2: "Cook"},
                                          page=folder_page(fields=(("City", "\n  Boulder\n  "), ("State", "\n  CO\n  ")))), cap=0)
    check(rows[0]["title"] == "Audit Lead (1)" and rows[0]["location"] == "Boulder, CO",
          f"avature: link text and field values that run over several lines, with tags in them, are read ({rows[0]['title']!r}, {rows[0]['location']!r})")
    for suffix in ("/", "#apply", "/?lang=en#top"):
        rows, note = js.avature("t", AVfolder(suffix=suffix, titles={i: "" for i in range(1, 6)}), cap=0)
        check([r["req"] for r in rows] == ["1", "2", "3", "4", "5"] and [r["title"] for r in rows][:2] == ["Posting 1", "Posting 2"],
              f"avature: the job number is read before {suffix!r}, and a title from the address is the part before that number ({rows[0]['req']!r}, {rows[0]['title']!r})")
    check(js._avature_address_title("/careers/FolderDetail/Audit-Lead") == "Audit Lead" and js._avature_address_title("/careers/FolderDetail/Audit-Lead/?x=1") == "Audit Lead"
          and list(js._avature_folder_jobs('<a href="/careers/FolderDetail/Audit-Lead">Audit Lead</a>')) == ["/careers/FolderDetail/Audit-Lead"],
          "avature: an address that ends in no number is its own job, and its last part is the title")
    jobs = js._avature_folder_jobs('<a href="/menu">Menu</a><div data-href="/careers/FolderDetail/Posting-1/1">Card</div> text </a>'
                                   '<article href="/careers/FolderDetail/Posting-2/2">Card</article><a href="/careers/FolderDetail/Posting-2/2">Clerk</a>')
    check(jobs == {"1": ["/careers/FolderDetail/Posting-1/1", None], "2": ["/careers/FolderDetail/Posting-2/2", "Clerk"]},
          f"avature: an address is a job wherever it stands, but only the text of an <a> tag that holds it is its title ({jobs})")
    rows, note = js.avature("t", AVfolder(last=4, titles={i: "View job" for i in range(1, 5)}), cap=0)
    check([r["title"] for r in rows] == ["Posting 1", "Posting 2", "Posting 3", "Posting 4"],
          f"avature: a button text is known on a later page that holds one job ({[r['title'] for r in rows]})")
    av = AVfolder(paging=(3,), furniture=True, titles={i: "View job" for i in range(1, 6)}); rows, note = js.avature("t", av, cap=0, lane=lane)
    check([r["title"] for r in rows] == ["Posting 1", "Posting 2", "Posting 3", "Tell us about you", "Posting 4", "Posting 5"],
          f"avature: a text two jobs share is a button even when another link on the page says something else ({[r['title'] for r in rows]})")
    rows, note = js.avature("t", AVfolder(titles={1: "Clerk", 2: "Clerk", 3: "Cook", 4: "Clerk"}), cap=0)
    check([r["title"] for r in rows] == ["Posting 1", "Posting 2", "Cook", "Posting 4", "Audit Lead (5)"],
          f"avature: only the shared text is dropped, on its page and on later ones ({[r['title'] for r in rows]})")
    av = AVrecords(furniture=True); rows, note = js.avature("t", av, cap=0)
    check([r["req"] for r in rows] == ["1", "2", "3", "9000", "4", "5"] and av.lists[1:] == ["folderOffset=3", "folderOffset=6"],
          f"avature: with no folderOffset above zero, folderRecordsPerPage is the step, so a link that is not a job does not push a job off the list ({av.lists})")
    class AVrecords50(AVfolder):
        def get(self, url, **kw):
            r = AVfolder.get(self, url, **kw)
            if "SearchJobs" in url: r.text = r.text.replace("folderOffset=0", "folderRecordsPerPage=50&amp;folderRecordsPerPage=0")
            return r
    av = AVrecords50(); rows, note = js.avature("t", av, cap=0)
    check(len(rows) == 5 and av.lists[1] == "folderOffset=3", f"avature: a folderRecordsPerPage of zero, or larger than the jobs on the page, is not the step ({av.lists})")
    av = AVfolder(paging=(0, 3), count='<a href="/careers/SearchJobs/?folderRecordsPerPage=1">1 a page</a>'); rows, note = js.avature("t", av, cap=0)
    check(len(rows) == 5 and av.lists[1] == "folderOffset=3", f"avature: a folderOffset on the page is the step before any folderRecordsPerPage is looked at ({av.lists})")
    rows, note = js.avature("t", AVfolder(count="<p>5 results</p><p>9 results in other places</p>"), cap=0)
    check("<--" not in note, f"avature: the first 'N results' on the page is the one read ({note})")
    rows, note = js.avature("t", AVfolder(count="<p>5 results</p>", titles={2: "Cook", 3: "Cook's mate"}), cap=0, lane=lane)
    check("<--" not in note and "(lane rows only)" in note, f"avature: the count is held against the rows listed, not the job pages read ({note})")
    rows, note = js.avature("t", AVfolder(last=6, count="<p>6 results</p>"), cap=6)
    check(len(rows) == 6 and "<--" not in note, f"avature: a list that reaches the cap with exactly the printed count is not called stopped ({note})")
    rows, note = js.avature("t", AVfolder(last=7, count="<p>7 results</p>"), cap=6)
    check(len(rows) == 6 and "STOPPED at --cap 6" in note, "avature: one short of the printed count at the cap is still a stop")
    huge = "9" * 5000
    av = AVfolder(count=f'<p>{huge} results</p><a href="/careers/SearchJobs/?folderOffset={huge}">last</a><a href="/careers/SearchJobs/?folderRecordsPerPage={huge}">all</a>')
    rows, note = js.avature("t", av, cap=0)
    check(len(rows) == 5 and av.lists[1] == "folderOffset=3" and "<--" not in note, f"avature: a figure too long to be a count or an offset is not read as one ({note[:80]})")
    t0 = time.time()
    n = len(js._avature_folder_jobs("<a " * 40000 + "".join(f'<a href="/careers/FolderDetail/Posting-{i}/{i}">Clerk' for i in range(20000))))
    check(n == 20000 and time.time() - t0 < 10, f"avature: a page of tags that never close is read in linear time ({time.time() - t0:.1f} s)")
    ld = lambda loc: ('<html><script type="application/ld+json">{"@type":"JobPosting","title":"x","jobLocation":%s}</script>' % loc
                      + folder_page(fields=(("City", "Reno"), ("State", "NV"))).split("</script>")[1])
    rows, note = js.avature("t", AVfolder(page=ld('[{"@type":"Place","address":{"addressCountry":"US"}},{"@type":"Place","address":{"addressLocality":"Boulder","addressRegion":"CO"}}]')), cap=0)
    check(rows[0]["location"] == "US; Boulder, CO", f"avature: a JSON-LD city in any place of a list of places keeps the fields out ({rows[0]['location']!r})")
    rows, note = js.avature("t", AVfolder(page=ld('"Boulder, CO"')), cap=0)
    check(rows[0]["location"] == "Boulder, CO", f"avature: so does a jobLocation written as one string with a comma ({rows[0]['location']!r})")
    hdr = ('<div class="article__header__text__subtitle"><div class="article__header--locations article__header--locations-none" >'
           ' <div class="fluid-cols fluid-cols--cols2"> <p class="paragraph">Springfield, Example State, United States</p>'
           ' <p class="paragraph">Shelbyville, Example State, United States</p> </div> </div> </div>')
    empty_ld = '<script type="application/ld+json">{"@type":"JobPosting","title":"x","jobLocation":{"@type":"Place","address":{"addressLocality":"","addressRegion":null}}}</script>'
    row = {}; js._avature_detail_place(row, empty_ld + hdr)
    check(row.get("location") == "Springfield, Example State, United States; Shelbyville, Example State, United States",
          f"avature: a JobDetail page with an empty JSON-LD address takes every place printed in its header ({row.get('location')!r})")
    row = {}; js._avature_detail_place(row, '<div class="article__content__view__field__label"> Locations </div> <div class="article__content__view__field__value"> USA-CO-Denver </div>')
    check(row.get("location") == "USA-CO-Denver", f"avature: with no JSON-LD and no header places, a Locations field is the place ({row.get('location')!r})")
    row = {}; js._avature_detail_place(row, '<script type="application/ld+json">{"@type":"JobPosting","jobLocation":{"address":{"addressLocality":"Reno"}}}</script>' + hdr)
    check("location" not in row, "avature: a JobDetail page whose JSON-LD names a place is left to the JSON-LD")
    row = {}; js._avature_detail_place(row, '<div class="article__header--locations"><p class="paragraph">Denver, CO</p></div>'
                                            '<div class="article__content"><p class="paragraph">Job text here</p></div></div>')
    check(row.get("location") == "Denver, CO", f"avature: the header places end where their div closes ({row.get('location')!r})")
    tele = '<script type="application/ld+json">{"@type":"JobPosting","jobLocationType":"TELECOMMUTE","jobLocation":{"address":{"addressLocality":""}}}</script>'
    row = {}; js._avature_detail_place(row, tele + hdr)
    check(row.get("location") == "Springfield, Example State, United States; Shelbyville, Example State, United States; Remote",
          f"avature: a TELECOMMUTE JSON-LD with no place keeps the header places and adds Remote ({row.get('location')!r})")
    row = {}; js._avature_detail_place(row, '<div class="article__header__text article__header--locations"><p class="paragraph">Denver, CO</p></div>')
    check(row.get("location") == "Denver, CO", f"avature: the locations class need not come first in the class list ({row.get('location')!r})")
    row = {}; js._avature_detail_place(row, '<script type="application/ld+json">{"@type":"JobPosting","jobLocation":{"address":{"addressCountry":"US"}}}</script>' + hdr)
    check(row.get("location", "").startswith("Springfield, Example State"), f"avature: a JSON-LD with a country alone does not hide the header places ({row.get('location')!r})")
    t0 = time.time(); js._avature_detail_place({}, "<div " * 40000); js._avature_detail_place({}, '<div class="article__header--locations">' + '<p class="paragraph">x' * 20000)
    check(time.time() - t0 < 3, f"avature: malformed header markup is read in bounded time ({time.time() - t0:.1f} s)")
    row = {}; js._avature_detail_place(row, '<script type="application/ld+json">{"@type":"JobPosting","jobLocationType":"TELECOMMUTE","jobLocation":{"address":{"addressCountry":"US"}}}</script>' + hdr)
    check(row.get("location", "").endswith("; Remote"), f"avature: a TELECOMMUTE JSON-LD with a country alone keeps Remote after the header places ({row.get('location')!r})")
    row = {}; js._avature_detail_place(row, "<p>no places here</p>")
    check("location" not in row, "avature: a page that prints no place sets none")
    class AVdetail:
        def get(self, url, **_):
            if "SearchJobs" in url: return Resp(text='<a href="/careers/JobDetail/Audit-Lead/1">x</a>' if "jobOffset=0" in url else "")
            return Resp(text=empty_ld + hdr)
    rows, note = js.avature("t", AVdetail(), cap=0)
    check(len(rows) == 1 and rows[0].get("location", "").startswith("Springfield, Example State"),
          f"avature: on a JobDetail board the adapter reads a page's header places when its JSON-LD names none ({rows[0].get('location') if rows else None!r}; {note})")
    # ---- sitemap rows: the title slug
    r = js._sitemap_slug_row("https://careers.example.com/job/springfield/senior-controller/12345/67890123")
    check(r["title"] == "Senior Controller" and r["req"] == "67890123", f"sitemap: a URL ending in two all-digit segments takes the title before both ({r['title']!r})")
    r = js._sitemap_slug_row("https://careers.example.com/job/springfield/senior-controller/67890123/")
    check(r["title"] == "Senior Controller" and r["req"] == "67890123", f"sitemap: one id segment, the title before it ({r['title']!r})")
    # Workday: .../job/<place>/<Title-Slug>_<req>
    r = js._sitemap_slug_row("https://acme.wd1.myworkdayjobs.com/Acme_Jobs/job/Springfield-IL/Senior-Controller-and-Cost-Analyst_R0001234")
    check(r["title"] == "Senior Controller and Cost Analyst" and r["req"] == "R0001234" and r["location"] == "", f"sitemap: a Workday URL takes the title after the place, not the place ({r['title']!r}, {r['req']!r})")
    r = js._sitemap_slug_row("https://acme.wd5.myworkdayjobs.com/External/job/Springfield-IL/Payroll-Administrator_R-0001234")
    check(r["title"] == "Payroll Administrator" and r["req"] == "R-0001234", f"sitemap: Workday req with a dash ({r['title']!r}, {r['req']!r})")
    r = js._sitemap_slug_row("https://acme.wd5.myworkdayjobs.com/Acme_Careers/job/USA-IL-Springfield/Lead-Payroll-Analyst_RQ1234-1")
    check(r["title"] == "Lead Payroll Analyst" and r["req"] == "RQ1234-1", f"sitemap: Workday req with a suffix ({r['title']!r}, {r['req']!r})")
    r = js._sitemap_slug_row("https://acme.wd1.myworkdayjobs.com/External/job/1A2-SPRINGFIELD-IL/Senior-Controller---Tier-3_1234")
    check(r["title"] == "Senior Controller Tier 3" and r["req"] == "1234", f"sitemap: Workday all-digit req, a place that starts with a digit ({r['title']!r}, {r['req']!r})")
    r = js._sitemap_slug_row("https://acme.wd1.myworkdayjobs.com/External/job/1A2-SPRINGFIELD-IL/Senior-Controller_JOBR1234")
    check(r["title"] == "Senior Controller" and r["req"] == "JOBR1234", f"sitemap: Workday req of four letters, not read as a Phenom req ({r['title']!r}, {r['req']!r})")
    r = js._sitemap_slug_row("https://acme.wd1.myworkdayjobs.com/en-US/External/job/Springfield-IL/Senior-Controller%2C-Tax_R0001234")
    check(r["title"] == "Senior Controller, Tax" and r["req"] == "R0001234", f"sitemap: a percent-encoded Workday slug is decoded ({r['title']!r})")
    # some Phenom career sites: .../job/<req>/<Title-Slug>
    r = js._sitemap_slug_row("https://careers.example.com/us/en/job/R1234567/Senior-Controller")
    check(r["title"] == "Senior Controller" and r["req"] == "R1234567", f"sitemap: a Phenom URL takes the title after the req ({r['title']!r}, {r['req']!r})")
    r = js._sitemap_slug_row("https://careers.example.com/us/en/job/R-123456/Payroll-Manager")
    check(r["title"] == "Payroll Manager" and r["req"] == "R-123456", f"sitemap: Phenom req with a dash ({r['title']!r}, {r['req']!r})")
    r = js._sitemap_slug_row("https://careers.example.com/us/en/job/JR12345/Cost-Analyst")
    check(r["title"] == "Cost Analyst" and r["req"] == "JR12345", f"sitemap: Phenom JR req ({r['title']!r})")
    r = js._sitemap_slug_row("https://careers.example.com/job/c4isr-systems-engineer/JR12345")
    check(r["title"] == "C4Isr Systems Engineer", f"sitemap: a title slug that starts with a letter and a digit is not read as a Phenom req ({r['title']!r}, {r['req']!r})")
    for u in ("https://wd1.myworkdaysite.com/en-US/recruiting/acme/Acme_Jobs/job/Springfield-IL/Senior-Controller_R0001234",
              "https://ACME.WD1.MYWORKDAYJOBS.COM/Acme_Jobs/job/Springfield-IL/Senior-Controller_R0001234"):
        r = js._sitemap_slug_row(u)
        check(r["title"] == "Senior Controller" and r["req"] == "R0001234", f"sitemap: a Workday URL on the shared host or in capitals ({u} -> {r['title']!r}, {r['req']!r})")
    r = js._sitemap_slug_row("https://acme.wd1.myworkdayjobs.com/External/job/Springfield-IL/Payroll-Analyst-II_R0001234_1")
    check(r["title"] == "Payroll Analyst II" and r["req"] == "R0001234_1", f"sitemap: a Workday req with an underscore suffix stays whole ({r['title']!r}, {r['req']!r})")
    r = js._sitemap_slug_row("https://acme.wd1.myworkdayjobs.com/External/job/Springfield-IL/Cost-Analyst_R0001234?source=x")
    check(r["title"] == "Cost Analyst" and r["req"] == "R0001234" and r["url"].endswith("?source=x"), f"sitemap: a query string on a Workday URL is set aside ({r['title']!r}, {r['req']!r})")
    r = js._sitemap_slug_row("https://acme.wd1.myworkdayjobs.com/External/job/Springfield-IL/Cost-Analyst_REQUIS12345")
    check(r["title"] == "" and r["req"] == "", f"sitemap: a Workday job URL the pattern does not read gets no title, not the place ({r['title']!r})")
    for u, title, req in (("https://careers.example.com/job/2026-summer-intern/JR12345", "2026 Summer Intern", ""),
                          ("https://careers.example.com/jobdetails?id=JREQ12345", "", "JREQ12345"),
                          ("https://careers.example.com/jobdetails?id=abc-def_en", "", "abc-def"),
                          ("https://acme.wd1.myworkdayjobs.com/en-US/Acme_Jobs/details/Senior-Controller_R0001234", "", ""),
                          ("https://careers.example.com/us/en/job/ABCD12345/Cost-Analyst", "Cost Analyst", "ABCD12345"),
                          ("https://careers.example.com/us/en/job/R1234567/12345", "R1234567", "12345")):
        r = js._sitemap_slug_row(u)
        check(r["title"] == title and r["req"] == req, f"sitemap: {u} -> title {title!r}, req {req!r} ({r['title']!r}, {r['req']!r})")
    r = js._sitemap_slug_row("https://careers.example.com/jobs/senior-controller%2C-tax/12345/")
    check(r["title"] == "Senior Controller, Tax" and r["req"] == "12345", f"sitemap: an older-shape slug is percent-decoded too ({r['title']!r})")
    # untitled detail URLs: .../jobdetails?id=<req>[_<locale>]
    for u in ("https://careers.example.com/jobdetails?id=R00012345_en", "https://careers.example.com/jobdetails?src=x&id=R00012345_EN",
              "https://careers.example.com/jobdetails?id=R00012345_en-us", "https://careers.example.com/jobdetails?id=R00012345"):
        r = js._sitemap_slug_row(u)
        check(r["title"] == "" and r["req"] == "R00012345", f"sitemap: an untitled jobdetails URL keeps the req and leaves the title to the page ({u} -> {r['req']!r})")
    # enrich_from_page: the JSON-LD title fills an untitled row only
    def _ld(title):
        return ('<script type="application/ld+json">{"@type":"JobPosting","title":%s,"description":"x",'
                '"jobLocation":{"address":{"addressLocality":"Springfield","addressRegion":"IL"}}}</script>' % json.dumps(title))
    class _One:
        def __init__(self, page): self.page = page
        def get(self, url, **_): return Resp(text=self.page)
    row = js.enrich_from_page(dict(req="R1", title="", location="", text="", url="https://careers.example.com/jobdetails?id=R1_en"), _One(_ld("Senior Controller")))
    check(row["title"] == "Senior Controller" and "Springfield" in row["location"], f"enrich: an untitled row takes the JSON-LD title ({row.get('title')!r})")
    row = js.enrich_from_page(dict(req="R1", title="Kept", location="", text="", url="https://careers.example.com/x"), _One(_ld("Senior Controller")))
    check(row["title"] == "Kept", f"enrich: a row with a title keeps it ({row.get('title')!r})")
    for plus in ("&#x2B;", "&#43;", "&plus;"):
        row = js.enrich_from_page(dict(req="R1", title="", location="", text="", url="https://careers.example.com/x"),
                                  _One(_ld("Senior Controller").replace("application/ld+json", "application/ld" + plus + "json")))
        check(row["title"] == "Senior Controller" and "Springfield" in row["location"],
              f"enrich: a JSON-LD script whose type writes the plus sign as {plus} is read ({row.get('title')!r}, {row.get('location')!r})")
    row = js.enrich_from_page(dict(req="R1", title="", location="", text="", url="https://careers.example.com/x"), _One(_ld(["Senior Controller", "Cost Analyst"])))
    check(row["title"] == "", f"enrich: a JSON-LD title that is not a string is not taken ({row.get('title')!r})")
    row = js.enrich_from_page(dict(req="R1", title="", location="", text="", url="https://careers.example.com/x"), _One(_ld("<b>Senior &amp; Controller</b>")))
    check(row["title"] == "Senior & Controller", f"enrich: markup is stripped from a JSON-LD title ({row.get('title')!r})")
    row = js.enrich_from_page(dict(req="R1", title="", location="", text="", url="https://careers.example.com/x"), _One(_ld("Controller " * 100)))
    check(0 < len(row["title"]) <= 300, f"enrich: a JSON-LD title is cut at 300 characters ({len(row.get('title', ''))})")
    row = js.enrich_from_page(dict(req="R1", title="", location="", text="", url="https://careers.example.com/x"), _One(_ld("Senior \ud800Controller")))
    check(row["title"] == "Senior Controller", f"enrich: a lone surrogate in a JSON-LD title is dropped ({row.get('title')!r})")
    # one postal address given for every location: the page's own list names the second one
    _sp = {"@type": "Place", "address": {"addressLocality": "Springfield", "addressRegion": "IL", "addressCountry": "US"}}
    _dv = {"@type": "Place", "address": {"addressLocality": "Denver", "addressRegion": "CO", "addressCountry": "US"}}
    def _places(after, locs=None):
        jp = {"@type": "JobPosting", "title": "Senior Controller", "description": "x", "jobLocation": locs or [_sp, _sp]}
        return '<script type="application/ld+json">%s</script>%s' % (json.dumps(jp), after)
    def _loc(page):
        return js.enrich_from_page(dict(req="R1", title="T", location="", text="", url="https://careers.example.com/x"), _One(page))["location"]
    twice, both = "Springfield, IL, US; Springfield, IL, US", "<ul><li>Illinois - Springfield, 1 Main Street</li><li>United States - Remote</li></ul>"
    got = _loc(_places(both))
    check(got == "Springfield, IL, US; United States - Remote", f"enrich: one address given twice, the page's list names the second location ({got!r})")
    check(js.in_metro(got) and not js.in_metro(twice), "enrich: the place gate passes the row for its Remote location and not for the town given twice")
    got = _loc(_places("<ul><li>Springfield, IL</li><li>Springfield, IL</li></ul>" + both))
    check(got == "Springfield, IL, US; United States - Remote", f"enrich: a list that only repeats the town comes first: the later list with the Remote item is read ({got!r})")
    got = _loc(_places('<ul class="a">\n  <li class="b">Illinois - Springfield, 1 Main Street</li>\n  <li>Remote &amp; United States</li>\n</ul>'))
    check(got == "Springfield, IL, US; Remote & United States", f"enrich: the list may carry attributes, line breaks and entities ({got!r})")
    check(_loc(_places("")) == twice, "enrich: one address given twice and no list on the page: the place stays as the JSON-LD gives it")
    got = _loc(_places(both, [_sp, _dv]))
    check(got == "Springfield, IL, US; Denver, CO, US", f"enrich: two different addresses: the page's list is not read ({got!r})")
    check(_loc(_places(both.replace("</ul>", "<li>Careers home</li></ul>"))) == twice, "enrich: a list with more items than the JSON-LD has places is not taken")
    check(_loc(_places("<ul><li>Remote work stipend</li><li>Dental cover</li></ul>")) == twice, "enrich: a list that does not name the repeated town is not taken")
    check(_loc(_places("<ul><li>Illinois - Springfield, 1 Main Street</li><li>Illinois - Springfield, remote days allowed</li></ul>")) == twice,
          "enrich: an item that says Remote and names the same town adds nothing")
    check(_loc(_places("<ul><li>Illinois - Springfield, 1 Main Street</li><li>Illinois - Peoria, 2 Oak Street</li></ul>")) == twice, "enrich: a list that fits and has no Remote item adds nothing")
    check(_loc(_places("<ul><li>Illinois - Springfield, 1 Main Street</li><li><b>United States - Remote</b></li></ul>")) == twice, "enrich: a list with markup inside an item is not read")
    got = _loc(_places("<ul><li>Springfield, IL</li><li>Telework</li></ul>"))
    check(got == "Springfield, IL, US; Telework", f"enrich: an item with no country counts beside an office in the home country ({got!r})")
    _pn = {"@type": "Place", "address": {"addressLocality": "Pune", "addressRegion": "MH", "addressCountry": "IN"}}
    got = _loc(_places("<ul><li>Pune - 5 Station Road</li><li>Remote</li></ul>", [_pn, _pn]))
    check(got == "Pune, MH, IN; Pune, MH, IN" and not js.in_metro(got), f"enrich: a bare Remote beside an office with no home-country mark adds nothing ({got!r})")
    got = _loc(_places("<ul><li>Pune - 5 Station Road</li><li>US - Remote</li></ul>", [_pn, _pn]))
    check(got == "Pune, MH, IN; US - Remote", f"enrich: an item that carries a home-country mark counts whatever the office ({got!r})")
    got = _loc(_places("<ul><li>Springfield, IL</li><li>Canada - Remote</li></ul><ul><li>Springfield, IL</li><li>US - Remote</li></ul>"))
    check(got == "Springfield, IL, US; US - Remote", f"enrich: a list with a remote place abroad does not hide a later one with a remote place at home ({got!r})")
    got = _loc(_places("<ul><li>Springfield, IL</li><li>Canada - Remote</li></ul><ul><li>Springfield, IL</li><li>India - Remote</li></ul>"))
    check(got == "Springfield, IL, US; Canada - Remote", f"enrich: of two lists with remote places abroad the first is read ({got!r})")
    got = _loc(_places("<ul><li>Springfield, IL</li><li>Canada - Remote</li></ul>"))
    check(got == "Springfield, IL, US; Canada - Remote" and js.with_remote(got, "Controller (Remote)", "") == got and not js.in_metro(got),
          f"enrich: an item that is remote abroad is shown, and the posting fails on it ({got!r})")
    for n in (12, 13):
        got = _loc(_places("<ul>" + "<li>Springfield, IL</li>" * (n - 1) + "<li>US - Remote</li></ul>", [_sp] * n))
        check(("US - Remote" in got) is (n == 12), f"enrich: a list of {n} items is {'read' if n == 12 else 'not read: 12 at most'}")
    check(js.ld_location({"jobLocation": 5}) == "" and js.ld_location({"jobLocation": True}) == "" and _loc(_places("", [5, True, _dv])) == "Denver, CO, US",
          "JSON-LD: a jobLocation that is a number or true is no place, alone or in a list")
    row = js.enrich_from_page(dict(req="R1", title="T", location="Chicago, IL", text="", url="https://careers.example.com/x"), _One(_places(both)))
    check(row["location"] == "Chicago, IL", f"enrich: a row that came with a location keeps it ({row['location']!r})")
    check(js.ld_listed_remote({"jobLocation": _sp}, both) == [] and js.ld_listed_remote(None, both) == [] and js.ld_listed_remote({"jobLocation": [_sp, _sp]}, None) == [],
          "listed remote: one place, no JSON-LD or no page gives nothing")
    r = js._sitemap_slug_row("https://careers.example.com/jobs/senior-controller-springfield---co---2026-4455-jobs")
    check(r["req"] == "4455" and r["title"].startswith("Senior Controller"), f"sitemap: the title---state---year-id-jobs shape ({r['title']!r}, {r['req']!r})")
    # more shapes seen on career sites, and the URLs next to them that must stay as they were
    r = js._sitemap_slug_row("https://careers.example.com/global/en/job/ACMEGLOBAL00000012345EXTERNALENGLOBAL/Senior-Controller-Springfield")
    check(r["title"] == "Senior Controller Springfield" and r["req"] == "ACMEGLOBAL00000012345EXTERNALENGLOBAL",
          f"sitemap: a req of one long run of capitals and digits is a Phenom req ({r['title']!r}, {r['req']!r})")
    for u, title, req in (("https://careers.example.com/en/jobs/r-000123/senior-controller/", "Senior Controller", "r-000123"),
                          ("https://careers.example.com/nl-nl/jobs/job_posting-3-123456/cost-analyst%2C-tax/", "Cost Analyst, Tax", "job_posting-3-123456"),
                          ("https://careers.example.com/jobs/abc-012/payroll-manager", "Payroll Manager", "abc-012"),
                          ("https://careers.example.com/en/jobs/r123456/operating-controller/", "Operating Controller", "r123456"),
                          ("https://careers.example.com/en/jobs/r-abc-0123/cost-manager/", "Cost Manager", "r-abc-0123"),
                          ("https://careers.example.com/en/jobs/r-xyz0012/payroll-engineer/", "Payroll Engineer", "r-xyz0012"),
                          ("https://careers.example.com/jobs/senior-analyst-2024/apply-now", "Senior Analyst 2024", ""),
                          ("https://careers.example.com/jobs/analyst-2/senior-track", "Analyst 2", ""),
                          ("https://careers.example.com/us/en/jobs/R-1234567", "", "R-1234567"),
                          ("https://careers.example.com/careers/job/12345678-senior-controller-remote-illinois?domain=example.com", "Senior Controller Remote Illinois", "12345678"),
                          ("https://careers.example.com/job/2026-summer-intern", "Job", ""),
                          ("https://careers.example.com/senior-controller-tax/job/P1-1234567-0", "Senior Controller Tax", "P1-1234567-0"),
                          ("https://careers.example.com/cost-analyst-springfield/job/0123456789ABCDEF0123456789ABCDEF", "Cost Analyst Springfield", "0123456789ABCDEF0123456789ABCDEF"),
                          ("https://careers.example.com/en-us/job/R1234567", "Job", ""),
                          ("https://careers.example.com/careers/job/12345", "Job", "12345"),
                          ("http://careers.example.com/job/senior-controller/springfield-illinois/R-123456/", "Senior Controller Springfield Illinois", "R-123456")):
        r = js._sitemap_slug_row(u)
        check(r["title"] == title and r["req"] == req, f"sitemap: {u} -> title {title!r}, req {req!r} ({r['title']!r}, {r['req']!r})")
    # ---- jibe
    class JB:
        def __init__(self, total=3, per=2, salary=(0, 0), count=None):
            self.total, self.per, self.salary, self.pages = total, per, salary, []
            self.count = total if count is None else count
        def get(self, url, **kw):
            pg = int(url.split("page=")[1].split("&")[0]); self.pages.append(pg)
            ids = range((pg - 1) * self.per, min(pg * self.per, self.total))
            jobs = [{"data": {"req_id": f"R{i}", "title": f"Analyst {i}", "full_location": "Boulder, CO",
                              "description": "<p>Pay: USD $150,000.00 - USD $180,000.00 /Yr.</p>",
                              "salary_min_value": self.salary[0], "salary_max_value": self.salary[1], "slug": f"r{i}"}} for i in ids]
            return type("R", (), {"status_code": 200, "json": lambda s: {"totalCount": self.count, "jobs": jobs}})()
    jb = JB(); rows, note = js.jibe("careers.example.com", jb)
    check(len(rows) == 3 and jb.pages == [1, 2] and "STOPPED" not in note and rows[0]["url"] == "https://careers.example.com/jobs/r0",
          f"jibe: pages until totalCount, a URL from the slug ({note})")
    check(js.bands(rows[0]["text"]), f"jibe: a 'USD $X - USD $Y' band in the description is read ({rows[0]['text'][-40:]!r})")
    class JBshort(JB):
        def get(self, url, **kw):
            r = JB.get(self, url, **kw)
            if self.pages[-1] > 1: r.json = lambda: {"totalCount": self.total, "jobs": []}
            return r
    rows, note = js.jibe("careers.example.com", JB(count="3"))
    check(len(rows) == 3 and "of totalCount 3" in note, f"jibe: a totalCount sent as text is read as a number ({note})")
    rows, note = js.jibe("careers.example.com", JB(count="3,000", total=3))
    check(len(rows) == 3 and "of totalCount 3000" in note, f"jibe: a totalCount with a thousands comma is read ({note})")
    class JBnull:
        def get(self, url, **kw):
            return type("R", (), {"status_code": 200, "json": lambda s: {"totalCount": 2, "jobs": [{"data": None}, {"data": {"req_id": "R1", "title": "x", "posted_date": 20260101}}]}})()
    rows, note = js.jibe("careers.example.com", JBnull())
    check(len(rows) == 1 and rows[0]["posted"] == "20260101", f"jibe: a job with no data is skipped and a numeric date is kept as text ({note})")
    rows, note = js.jibe("careers.example.com", JBshort(total=5))
    check(len(rows) == 2 and "STOPPED short of totalCount" in note, f"jibe: a list that ends short of totalCount says so ({note})")
    class AVnothing:
        def get(self, url, **kw):
            return type("R", (), {"status_code": 200, "text": "<html><p>Search jobs</p></html>"})()
    rows, note = js.avature("t", AVnothing(), cap=0)
    check(rows == [] and "links no job" in note, f"avature: a first page that links no job says so in the note, not only 0 ({note!r})")
    class AVrefused(AVfolder):
        def get(self, url, **kw):
            r = AVfolder.get(self, url, **kw)
            if "SearchJobs" not in url or "folderOffset=3" in url: r.status_code = 500
            return r
    rows, note = js.avature("t", AVrefused(), cap=0)
    check(len(rows) == 3 and rows[0]["location"] == "" and note == "avature t: HTTP 500 at offset=3 (FolderDetail links; 3 jobs listed before it)",
          f"avature: a refused job page gives no location from its fields, and a result page refused part-way says what was listed before it ({note})")
    class AVjobfields:
        def get(self, url, **_):
            if "SearchJobs" in url: return Resp(text='<p>40 results</p><a href="/careers/JobDetail/Audit-Lead/1">x</a><a href="/careers/JobDetail/Audit-Lead/1?from=list">y</a>' if "jobOffset=0" in url else "")
            return Resp(text=folder_page(fields=(("City", "Reno"), ("State", "NV"))))
    rows, note = js.avature("t", AVjobfields(), cap=0)
    check(len(rows) == 2 and rows[0]["location"] == "United States" and rows[0]["title"] == "Audit Lead" and "<--" not in note,
          f"avature: on a JobDetail board the fields, the job numbers and the printed count are not used ({note})")

    # ---- amazon
    class AMZ:
        def get(self, url, params=None, **_):
            return Resp({"jobs": [{"id_icims": "1", "title": "x", "basic_qualifications": ["7+ years"], "description": None}]} if params["offset"] == 0 else {"jobs": []})
    rows, _ = js.amazon("cat|x", AMZ())
    check("BASIC: 7+ years" in rows[0]["text"], "amazon: list-valued qualifications joined")
    rows, note = js.amazon("cat|query words", RouteSession())
    check(len(rows) == 150 and rows[0]["location"] == "Seattle, WA; Denver, CO" and "BASIC: - 7+ years" in rows[0]["text"]
          and "150 rows (hits not reported)" in note and "STOPPED: HTTP 400 at offset=150" in note,
          f"amazon: pages without `hits`; a 400 after the first page keeps the rows and is flagged as a stop; multi-location decoded ({note})")
    class AMZbig:
        def get(self, url, params=None, **_):
            return Resp({"hits": 25000, "jobs": [{"id_icims": str(params["offset"] + i), "title": "x"} for i in range(100)]})
    rows, note = js.amazon("cat|x", AMZbig())
    check(len(rows) == 10000 and "hits 25000" in note and "STOPPED at 10,000 rows" in note, "amazon: the stop at 10,000 rows is flagged, with the reported hits beside it")
    class AMZnohits:
        def get(self, url, params=None, **_):
            return Resp({"jobs": [{"id_icims": str(params["offset"] + i), "title": "x"} for i in range(100)]})
    rows, note = js.amazon("cat|x", AMZnohits())
    check(len(rows) == 10000 and "STOPPED at 10,000 rows" in note, "amazon: the stop at 10,000 rows is flagged when no hits are reported too")
    class AMZshort:
        def get(self, url, params=None, **_):
            return Resp({"hits": 500, "jobs": [{"id_icims": str(i), "title": "x"} for i in range(100)] if params["offset"] == 0 else []})
    rows, note = js.amazon("cat|x", AMZshort())
    check(len(rows) == 100 and "STOPPED short of the reported hits" in note, "amazon: a list that ends short of the reported hits is flagged")
    class AMZwall:
        def get(self, url, params=None, **_): return Resp({}, 400)
    rows, note = js.amazon("cat|x", AMZwall())
    check(rows == [] and "HTTP 400 on the first page" in note, f"amazon: a 400 on the first page is a wall, not an empty board ({note})")

    # ---- successfactors feed
    one = type("S", (), {"get": lambda self, url, **_: Resp(text="<item><title>Controller &amp; Treasurer (Excel)</title><link>https://h/job/1/1234</link></item>")
                         if url.endswith("sitemal.xml") else Resp(text=LD_PAGE)})()
    check(js.successfactors_rss("h", one)[0][0]["title"] == "Controller & Treasurer (Excel)", "successfactors: '(Excel)' is not split off as a location")
    rows, note = js.successfactors_rss("jobs.example.com", RouteSession())
    check(len(rows) == 2 and rows[0]["title"] == "Audit Lead" and rows[0]["location"] == "Boulder, CO, US"
          and "$150,000" in rows[0]["text"] and rows[0]["req"] == "12345" and rows[1].get("unread") == "YES" and "2 items in /sitemal.xml, 1 lane rows read" in note,
          f"successfactors: title location split off, lane row read, the other marked unread ({note})")

    class SFrefused(RouteSession):
        def get(self, url, params=None, **kw):
            if "jobs.example.com/job/" in url: return Resp({}, 403)
            return RouteSession.get(self, url, params=params, **kw)
    rows, note = js.successfactors_rss("jobs.example.com", SFrefused())
    check(rows[0].get("unread") == "YES" and not passes(rows[0]) and "0 lane rows read; 1 detail reads FAILED" in note,
          f"successfactors: a lane row whose page is refused is unread, cannot pass on the feed teaser, and is not counted as read ({note})")

    # ---- sitemap and icims
    class SM:
        def get(self, url, **_):
            if url.endswith("sitemap.xml"): return Resp(text="<loc>https://x.example/jobs/audit-team-manager/12345/</loc><loc>https://x.example/jobs/cook/12346/</loc>")
            return Resp(text=LD_PAGE)
    rows, note = js.sitemap("https://x.example/jobs_sitemap.xml", SM(), lane=lane)
    check(len(rows) == 2 and rows[0]["location"] == "Boulder, CO, US" and not rows[0].get("unread") and rows[1].get("unread") == "YES"
          and "1 lane rows read" in note, f"sitemap: lane row read, the other marked unread ({note})")
    rows, note = js.sitemap("https://x.example/jobs_sitemap.xml", SM())
    check(all(r.get("unread") == "YES" for r in rows) and "no row can pass" in note, "sitemap without --lane: every row unread, and the note says so")
    rows, note = js.icims("c", RouteSession(), cap=0, lane=lane)
    check(len(rows) == 2 and rows[0]["location"] == "Boulder, CO, US" and rows[1]["title"] == "Cpa Lead", f"icims: lane filter before fetch, JSON-LD location read ({note})")
    rows, note = js.icims("c", RouteSession(), cap=2)
    check(len(rows) == 2 and "CAPPED at 2" in note, f"icims: the cap is named in the note ({note})")
    class ICmix:
        def get(self, url, **_):
            if url.endswith("sitemap.xml"): return Resp(text="<loc>https://c.icims.com/about-us</loc><loc>https://c.icims.com/jobs/7/controller/job</loc>")
            return Resp(text=LD_PAGE)
    rows, note = js.icims("c", ICmix(), cap=0)
    check(len(rows) == 1 and "1 job URLs in sitemap" in note, "icims: a sitemap URL that is not a job page is not fetched")
    class SM3:
        def get(self, url, **_):
            if url.endswith("sitemap.xml"):
                return Resp(text="".join(f"<loc>https://x.example/jobs/audit-lead/{n}/</loc>" for n in (10001, 10002, 10003, 10004)))
            return Resp(text=LD_PAGE) if url.endswith("/10001/") else Resp({}, 403)
    rows, note = js.sitemap("https://x.example/jobs_sitemap.xml", SM3(), lane=lane, cap=3)
    check([r.get("unread") for r in rows] == ["", "YES", "YES", "YES"] and "1 lane rows read" in note and "2 detail reads FAILED" in note
          and "CAPPED at 3 page reads: 1 of 4 lane rows not read" in note, f"sitemap: the cap is flagged; a row whose page was refused stays unread and is not counted as read ({note})")
    # sitemap(): untitled rows are read for their titles before the lane gate, each page once, every read counted against the cap
    import re as _re
    u1 = "https://careers.example.com/jobdetails?lang=en&id=R0000001_en"     # untitled, a lane title on its page
    u2 = "https://careers.example.com/jobdetails?lang=en&id=R0000002_en"     # untitled, out of the lane
    u3 = "https://careers.example.com/jobdetails?lang=en&id=R0000003_en"     # untitled, the page refused
    u4 = "https://careers.example.com/us/en/job/R1234567/Senior-Controller"          # titled, in the lane
    class _Site:
        def __init__(self, xml):
            self.xml, self.got = xml, []
            self.pages = {u1: _ld("Senior Controller"), u2: _ld("Warehouse Associate"), u4: _ld("Senior Controller")}
        def get(self, url, **_):
            self.got.append(url)
            if url.lower().endswith("sitemap.xml"): return Resp(text=self.xml)
            return Resp(text=self.pages[url]) if url in self.pages else Resp({}, 404)
    xml = ("<urlset>" + "".join(f"<loc>{u.replace('&', '&amp;')}</loc>" for u in (u1, u2, u3)) + f"<loc>\n  {u4}\n</loc><loc>{u4}</loc></urlset>")
    ctl = _re.compile(r"controller", _re.I)
    site = _Site(xml)
    rows, note = js.sitemap("https://careers.example.com/sitemap.xml", site, cap=0, lane=ctl)
    pages = site.got[1:]
    check(len(rows) == 4 and sorted(pages) == sorted([u1, u2, u3, u4]) and len(pages) == len(set(pages)),
          f"sitemap: each page is read once; a repeated URL is dropped; &amp; and spaces in <loc> are undone ({len(rows)} rows, {pages})")
    check([r.get("unread") for r in rows] == ["", "YES", "YES", ""] and rows[0]["title"] == "Senior Controller" and rows[0]["req"] == "R0000001"
          and rows[1]["title"] == "Warehouse Associate" and rows[1]["text"] == "" and rows[2]["title"] == "",
          f"sitemap: an untitled lane row read for its title is no longer unread; out-of-lane and refused rows stay unread ({[(r['title'], r.get('unread')) for r in rows]})")
    check("4 URLs (1 repeated URLs dropped), 2 lane rows read, 2 of 3 untitled pages gave a title; 1 detail reads FAILED" in note and "CAPPED" not in note,
          f"sitemap: the note counts lane rows, untitled reads and the failed read ({note})")
    site = _Site(xml)
    rows, note = js.sitemap("https://careers.example.com/sitemap.xml", site, cap=1, lane=ctl)
    check(site.got[1:] == [u1] and [r.get("unread") for r in rows] == ["", "YES", "YES", "YES"]
          and "CAPPED at 1 page reads: 1 of 2 lane rows and 2 of 3 untitled pages not read" in note,
          f"sitemap: an untitled page read counts against the cap; past it nothing is read and the note says what was left ({site.got[1:]}, {note})")
    wd_xml = "".join(f"<loc>https://acme.wd1.myworkdayjobs.com/Acme_Jobs/job/Springfield-IL/Cost-Analyst_R{k:07d}</loc>" for k in range(100))
    rows, note = js.sitemap("https://acme.wd1.myworkdayjobs.com/Acme_Jobs/siteMap.xml", _Site(wd_xml))
    check(len(rows) == 100 and "100 Workday URLs" in note and "may be cut" in note, f"sitemap: a list of 100 Workday URLs is flagged as possibly cut ({note[-160:]})")
    rows, note = js.sitemap("https://acme.wd1.myworkdayjobs.com/Acme_Jobs/siteMap.xml", _Site(wd_xml[:wd_xml.index("</loc>") + 6]))
    check(len(rows) == 1 and "may be cut" not in note, f"sitemap: a short Workday list is not flagged ({note})")
    # a page with no title, a second locale of a req already read, a raw & (no HTML entity read into it), an empty <loc>
    u5 = "https://careers.example.com/jobdetails?id=R0000005_en"
    u6 = "https://careers.example.com/jobdetails?id=R0000005_en-us"
    u7 = "https://careers.example.com/jobdetails?id=R0000007_en&region=us"
    class _Site2:
        def __init__(self): self.got = []
        def get(self, url, **_):
            self.got.append(url)
            if url.endswith("sitemap.xml"): return Resp(text=f"<loc>{u5}</loc><loc>  </loc><loc>{u6}</loc><loc>{u7}</loc>")
            return Resp(text="<html>no structured data</html>") if url == u5 else Resp(text=_ld("Senior Controller"))
    site = _Site2()
    rows, note = js.sitemap("https://careers.example.com/sitemap.xml", site, cap=0, lane=ctl)
    check(len(rows) == 3 and site.got[1:] == [u5, u7] and rows[2]["url"] == u7 and rows[2]["req"] == "R0000007",
          f"sitemap: an empty <loc> is dropped, a second URL for a req whose page answered is not read, a raw & is left as it is ({site.got[1:]})")
    check("1 of 3 untitled pages gave a title" in note and "1 more URLs for a req already read not read" in note
          and "1 pages answered with no JSON-LD title" in note, f"sitemap: the note counts titles, skipped copies and pages without a title ({note})")
    # a page whose JSON-LD identifier differs from the URL's id: the second locale is still not read
    u8, u9 = "https://careers.example.com/jobdetails?id=R0000008_en", "https://careers.example.com/jobdetails?id=R0000008_en-us"
    class _Site3:
        def __init__(self): self.got = []
        def get(self, url, **_):
            self.got.append(url)
            if url.endswith("sitemap.xml"): return Resp(text=f"<loc>{u8}</loc><loc>{u9}</loc>")
            return Resp(text=_ld("Senior Controller").replace('"description"', '"identifier":{"value":"5551234"},"description"'))
    site = _Site3()
    rows, note = js.sitemap("https://careers.example.com/sitemap.xml", site, cap=0, lane=ctl)
    check(site.got[1:] == [u8] and "1 lane rows read" in note and rows[0]["req"] == "5551234",
          f"sitemap: the URL's req, not the page's identifier, stops a second locale's read ({site.got[1:]}, {note})")
    check(js._xml_text("a&#38;b&#x26;c&amp;#38;d&region=e&#99999999999;") == "a&b&c&#38;d&region=e&#99999999999;",
          "sitemap: numeric references decoded, each entity once, a raw & and an impossible reference left as they are")
    check(js._xml_text("&lt;&gt;&quot;&apos;") == "<>\"'", "sitemap: XML's five entities are decoded")
    wd99 = "".join(f"<loc>https://acme.wd1.myworkdayjobs.com/Acme_Jobs/job/Springfield-IL/Cost-Analyst_R{k:07d}</loc>" for k in range(99))
    rows, note = js.sitemap("https://acme.wd1.myworkdayjobs.com/Acme_Jobs/siteMap.xml", _Site(wd99))
    check(len(rows) == 99 and "may be cut" not in note, f"sitemap: a list of 99 Workday URLs is not flagged ({note[-120:]})")
    # every page read counts against the cap: an untitled page read first leaves no read for a later lane row
    site = _Site(f"<loc>{u2.replace('&', '&amp;')}</loc><loc>{u4}</loc>")
    rows, note = js.sitemap("https://careers.example.com/sitemap.xml", site, cap=1, lane=ctl)
    check(site.got[1:] == [u2] and "CAPPED at 1 page reads: 1 of 1 lane rows and 0 of 1 untitled pages not read" in note,
          f"sitemap: an out-of-lane untitled read counts against the cap ({site.got[1:]}, {note})")
    # a refused page does not mark its req as answered: the next locale's URL is read
    u10, u11 = "https://careers.example.com/jobdetails?id=R0000010_en", "https://careers.example.com/jobdetails?id=R0000010_en-us"
    site = _Site(f"<loc>{u10}</loc><loc>{u11}</loc>")
    site.pages = {u11: _ld("Senior Controller")}
    rows, note = js.sitemap("https://careers.example.com/sitemap.xml", site, cap=0, lane=ctl)
    check(site.got[1:] == [u10, u11] and [r.get("unread") for r in rows] == ["YES", ""],
          f"sitemap: a refused first locale leaves the second to be read ({site.got[1:]})")
    # one posting under several locale paths: one page read, an English one when there is one; two places of one Workday req are both read
    t1, t2, t3 = ("https://careers.example.com/nl-nl/jobs/r-000101/senior-controller/", "https://careers.example.com/en/jobs/r-000101/senior-controller/",
                  "https://careers.example.com/en/jobs/r-000102/cost-controller/")
    site = _Site("".join(f"<loc>{u}</loc>" for u in (t1, t2, t3)))
    site.pages = {t1: _ld("Senior Controller"), t2: _ld("Senior Controller"), t3: _ld("Cost Controller")}
    rows, note = js.sitemap("https://careers.example.com/sitemap.xml", site, cap=0, lane=ctl)
    check(site.got[1:] == [t2, t3] and [r.get("unread") for r in rows] == ["YES", "", ""] and "1 more URLs for a req already read not read" in note,
          f"sitemap: a posting listed under two locale paths is read once, the English page ({site.got[1:]}, {note})")
    w1, w2 = ("https://acme.wd1.myworkdayjobs.com/en-US/External/job/Springfield-IL/Senior-Controller_R0001234",
              "https://acme.wd1.myworkdayjobs.com/en-US/External/job/Chicago-IL/Senior-Controller_R0001234")
    site = _Site(f"<loc>{w1}</loc><loc>{w2}</loc>")
    site.pages = {w1: _ld("Senior Controller"), w2: _ld("Senior Controller")}
    rows, note = js.sitemap("https://careers.example.com/sitemap.xml", site, cap=0, lane=ctl)
    check(site.got[1:] == [w1, w2], f"sitemap: two places of one req are two pages, both read ({site.got[1:]})")
    # a remote place whose JSON-LD gives the head office's address: the page's labelled Location(s) field names it
    def _hq(field=None, city="Peoria", region="IL", country="US", n=2):
        ld = {"@type": "JobPosting", "title": "Cost Controller", "description": "x",
              "jobLocation": [{"address": {"addressLocality": city, "addressRegion": region, "addressCountry": country}}] * n}
        return ('<script type="application/ld+json">' + json.dumps(ld) + '</script><li><span class="item--name">Position Type</span> '
                '<span class="item--value">Remote work policy</span></li>'
                + ("" if field is None else f'<li><span class="item--name">Location(s)</span> <span class="item--value">{field}</span></li>'))
    def _read(url, page):
        s_ = _Site(f"<loc>{url}</loc>"); s_.pages = {url: page}
        return js.sitemap("https://careers.example.com/sitemap.xml", s_, cap=0, lane=ctl)
    titled, untitled = "https://careers.example.com/us/en/job/R2000001/cost-controller", "https://careers.example.com/jobdetails?id=R2000001_en"
    cases = [   # field, JSON-LD place, the location wanted, does it pass the place gate
        ("<ul><li>Nebraska</li><li>United States - Remote</li></ul>", {}, "Peoria, IL, US; United States - Remote", True),
        (" United States &#45; Remote ", dict(n=1), "Peoria, IL, US; United States - Remote", True),
        ("<ul><li>Illinois - Peoria, 5 Anywhere Road</li><li>Iowa - Ames</li></ul>", dict(n=1), "Peoria, IL, US", False),
        # no country of its own: counts beside an office in the home country only
        ("<ul><li>AUSTIN - REMOTE</li><li>Telework</li></ul>", dict(n=1), "Peoria, IL, US; AUSTIN - REMOTE; Telework", True),
        ("Remote", dict(city="Pune", region="MH", country="IN", n=1), "Pune, MH, IN", False),
        ("Remote", dict(city="Pune", region="MH", country="India", n=1), "Pune, MH, India", False),
        ("Texas - Remote", dict(country="", n=1), "Peoria, IL", False),
        ("Remote", dict(n=0), "Remote", True),
        # a place abroad is never given the head office's country
        ("Canada - Remote", dict(n=1), "Peoria, IL, US; Canada - Remote", False),
        ("Bangalore - Remote", dict(n=1), "Peoria, IL, US; Bangalore - Remote", False),
        ("Remote - United Kingdom", dict(country="United States", n=1), "Peoria, IL, United States; Remote - United Kingdom", False),
        ("Canada - Remote", dict(n=0), "Canada - Remote", False),
        ("<ul><li>Canada - Remote</li><li>US - Remote</li></ul>", dict(n=1), "Peoria, IL, US; US - Remote", True),
        ("Ames, US (not remote)", dict(n=1), "Peoria, IL, US", False),
        ("<ul><li>Pune - Remote</li><li>Maharashtra, India - Remote</li></ul>", dict(city="Pune", region="MH", country="India", n=1), "Pune, MH, India; Maharashtra, India - Remote", False),
        # its own home-country mark counts whatever the office
        ("<ul><li>Remote</li><li>United States - Remote</li></ul>", dict(city="Makati", region="", country="Philippines", n=1), "Makati, Philippines; United States - Remote", True),
        (None, dict(n=1), "Peoria, IL, US", False)]
    for field, where, want, passes_place in cases:
        for url in (titled, untitled):
            rows, note = _read(url, _hq(field, **where))
            check(rows[0]["location"] == want and js.in_metro(rows[0]["location"]) is passes_place,
                  f"sitemap: the Location(s) field {field!r} beside {where or 'the head office twice'} ({rows[0]['location']!r})")
            if field == "Canada - Remote": check(js.with_remote(want, "Cost Controller (Remote)", "This role is remote.") == want, f"sitemap: a remote place abroad is not made the head office's ({want!r})")
    # a live Phenom page with no JobPosting JSON-LD: the posting in its own data is read
    def _ddo(job, tail=""):
        return "<title>x</title><script>var phApp = phApp || {}; phApp.ddo = " + json.dumps({"jobDetail": {"status": 200, "data": {"job": job}}, "siteConfig": {}}) + "; phApp.x = {};</script>" + tail
    job = dict(title="Cost Controller", description="<p>Close the books. $170,000 - $210,000</p>", postedDate="2026-12-16T00:00:00.000+0000", reqId="R2000001",
               cityStateCountry="Austin, Texas, United States of America", locationType="Not Remote",
               multi_location=[{"location": "Austin, Texas, United States of America"}, {"cityStateCountry": "Boulder, Colorado, United States of America"}, "Reno, Nevada", None, {}])
    rows, note = _read("https://careers.example.com/us/en/job/R2000009/cost-controller", _ddo(job))
    r = rows[0]
    check(r["location"] == "Austin, Texas, United States of America; Boulder, Colorado, United States of America; Reno, Nevada" and r["posted"] == "2026-12-16"
          and r["req"] == "R2000001" and r["text"].strip() == "Close the books. $170,000 - $210,000" and r["unread"] == "",
          f"page data: place, date, req and text of a page with no JSON-LD ({r['location']!r}, {r['posted']!r}, {r['req']!r}, {r['text']!r})")
    check("1 lane rows read;" in note + ";" and "no place" not in note, f"page data: the row has a place, so the note counts none without ({note})")
    rows, note = _read(untitled, _ddo(dict(job, multi_location=None, locationType=" Remote ")))
    check(rows[0]["title"] == "Cost Controller" and rows[0]["location"] == "Austin, Texas, United States of America; Austin, Texas, United States of America - Remote",
          f"page data: an untitled URL takes its title, and a location type of Remote is read ({rows[0]['title']!r}, {rows[0]['location']!r})")
    rows, note = _read(titled, _ddo(dict(job, multi_location=None)))
    check(rows[0]["location"] == "Austin, Texas, United States of America", f"page data: a location type of Not Remote marks nothing ({rows[0]['location']!r})")
    rows, note = _read(titled, _ddo(dict(job, title="Cost Controller, Canada (Remote)", multi_location=None, locationType="Remote")))
    check(rows[0]["location"] == "Austin, Texas, United States of America", f"page data: a location type of Remote under a title that names a place abroad marks nothing ({rows[0]['location']!r})")
    for one, many, want, passes_place in (("Bangalore, Karnataka, India", None, "Bangalore, Karnataka, India", False), ("Makati, Philippines", None, "Makati, Philippines", False),
                                          (None, ["Pune, India", "Reno, Nevada, US"], "Pune, India; Reno, Nevada, US; Reno, Nevada, US - Remote", True), (" ", None, "Remote", True)):
        rows, note = _read(titled, _ddo(dict(job, cityStateCountry=one, multi_location=many, locationType="Remote")))
        check(rows[0]["location"] == want and js.in_metro(want) is passes_place, f"page data: a location type of Remote marks the places in the home country only ({rows[0]['location']!r})")
    rows, note = _read(titled, _ddo(dict(job, multi_location=[], cityStateCountry=None, location="Reno, Nevada", description=["x"])))
    check(rows[0]["location"] == "Reno, Nevada" and rows[0]["_detail"] == "ok", f"page data: a description that is not a string, and an empty place list ({rows[0]['location']!r}, {rows[0]['_detail']})")
    for told in (None, ["x"], "", "<p> </p>"):
        rows, note = _read(titled, _ddo(dict(job, description=told), "<p>Active TS/SCI clearance required.</p>"))
        check("Active TS/SCI clearance required." in rows[0]["text"] and "phApp" not in rows[0]["text"], f"page data: with no description in it ({told!r}) the page's own text is read ({rows[0]['text']!r})")
    rows, note = _read(titled, _ld("Cost Controller") + _ddo(job))
    check(rows[0]["location"] == "Springfield, IL", f"page data: not read when the page has its JSON-LD ({rows[0]['location']!r})")
    for name, page in (("a posting that is gone", _ddo(None, "This job has been filled")), ("broken data", 'phApp.ddo = {"jobDetail": {, "This job has been filled"'),
                       ("a job with a null title", _ddo(dict(job, title=None), "This job has been filled")), ("no data", "This job has been filled")):
        rows, note = _read(titled, page)
        check(rows[0]["location"] == "" and "This job has been filled" in rows[0]["text"] and rows[0]["_detail"] == "ok" and "1 lane rows read (1 with no place: the place gate drops them unless the pay line names a home place)" in note,
              f"page data: {name}: the page's text is kept, and the note counts the row with no place ({rows[0]['location']!r}, {rows[0]['_detail']}, {note})")
    # a posting that says remote in its title or its text, filed under a town or a state
    said, plain = "Close the books each month. This role is remote, with two trips a year.", "Close the books each month."
    for where, title, text, want in [
            ("Texas, US", "Controller", said, "Texas, US; Texas, US - Remote"),
            ("Reno, NV, US; London, GB | Ohio, United States", "Controller", "This position is a fully remote one.", "Reno, NV, US; London, GB | Ohio, United States; Reno, NV, US - Remote; Ohio, United States - Remote"),
            ("Texas, US", "Controller", "Job Location: US - Remote", "Texas, US; Texas, US - Remote"),
            ("Texas, US", "Controller", "Work location:100% remote", "Texas, US; Texas, US - Remote"),
            ("Texas, US", "Controller", "Job Location: USA - Remote", "Texas, US; Texas, US - Remote"),
            ("Texas, US", "Controller", "Location: United States, Remote", "Texas, US; Texas, US - Remote"),
            ("Texas, US", "Cost Controller Remote", plain, "Texas, US; Texas, US - Remote"),
            ("Texas, US", "Cost Controller (Remote - US)", plain, "Texas, US; Texas, US - Remote"),
            ("Texas, US", "Cost Controller - Remote (US)", plain, "Texas, US; Texas, US - Remote"),
            ("Texas, US", "Cost Controller - Remote, United States", plain, "Texas, US; Texas, US - Remote"),
            ("Texas, US", "Cost Controller [Remote]", plain, "Texas, US; Texas, US - Remote"),
            ("Texas, US", "Cost Controller, not remote", plain, "Texas, US"),
            ("Texas, US", "Cost Controller (Not-Remote)", plain, "Texas, US"),
            ("Texas, US", "Cost Controller (No Remote)", plain, "Texas, US"),
            ("Texas, US", "Cost Controller - On-site, Non Remote", plain, "Texas, US"),
            ("Texas, US", "Remote Sensing Controller", plain, "Texas, US"),
            ("Texas, US", "Controller", "This role is not remote. Remote teams report to it.", "Texas, US"),
            ("Texas, US", "Controller", plain, "Texas, US"),
            ("Ottawa, ON, CA", "Controller", said, "Ottawa, ON, CA"),
            ("Denver, CO, US", "Controller", said, "Denver, CO, US"),
            # the remote place is abroad: the office at home is not marked remote in its stead
            ("Remote - Canada; United States", "Controller (Remote)", plain, "Remote - Canada; United States"),
            ("Remote - India; Boston, MA, US", "Controller", said, "Remote - India; Boston, MA, US"),
            ("Texas, US", "Controller, Canada (Remote)", plain, "Texas, US"),
            ("Texas, US", "Controller, Canada", said, "Texas, US"),
            ("Texas, US", "Controller, US or Canada (Remote)", plain, "Texas, US; Texas, US - Remote"),
            ("Texas, US", "Controller Us Or Canada Remote", plain, "Texas, US; Texas, US - Remote"),
            # an office that the posting itself calls "not remote" is not marked, and does not keep another from being marked
            ("Reno, NV, US (not remote); Texas, US", "Controller (Remote)", plain, "Reno, NV, US (not remote); Texas, US; Texas, US - Remote"),
            ("", "Controller (Remote)", said, "")]:
        got = js.with_remote(where, title, text)
        check(got == want, f"says remote: {where!r}, {title!r}, {text[:40]!r} -> {got!r}")
    for text, says in (("If this position is remote, you need a private workspace.", False), ("Ask us whether this role is remote.", False), ("Whether or not this role is remote, you need a desk.", False), ("When this job is remote, we ship a desk.", False),
                       ("Where this position is remote, a stipend is paid.", False), ("We lease a desk unless this role is remote.", False),
                       ("If this position is remote, you need a private workspace. Location: Remote", True), ("Location: Remote - India. Job Location: Remote", True),
                       ("Work Location: Remote work is not available for this role.", False), ("Location: Remote options are not offered.", False),
                       ("Location: Remote isn\u2019t offered.", False), ("Location: Remote working won't be considered.", False), ("Location: Remote Relocation is not offered.", True),
                       ("Location: Remote cannot be offered.", False), ("Location: Remote work can't be offered.", False), ("Location: Remote not available", False),
                       ("Location: Remote work: none", False), ("Location: Remote: N/A", False), ("Location: Remote eligible: No", False), ("Location: Remote Not a contract role", True),
                       ("Location: Remote: No", False), ("This position is remote? No.", False), ("Location: Remote - No travel", True), ("Location: Remote sensing laboratory", False),
                       ("Location: Remote - India", False), ("This role is remote within the United Kingdom.", False), ("Location: Remote - US or Canada", True),
                       ("Location: Remote (Canada or U.S.)", True), ("This role is remote. Our other office is in London.", True),
                       ("Location: Remote, with a stipend for a home desk and one trip to London", True)):
        got = js.with_remote("Texas, US", "Controller", text) != "Texas, US"
        check(got is says, f"says remote: {text!r} -> {got}")
    own, far = "This opening is Open To All States, paid monthly.", settings(metro={"places": ["denver"], "remote_wording": ["open to all states"]})
    check(js.with_remote("Texas, US", "Controller", own) == "Texas, US", "says remote: a wording the settings do not name is not read")
    js.configure(far); check(js.with_remote("Texas, US", "Controller", own) == "Texas, US; Texas, US - Remote", "says remote: metro.remote_wording adds a wording, in any case")
    js.configure(settings())
    js.configure(settings(metro={"places": ["denver"], "accept_remote": False}))
    check(js.with_remote("Texas, US", "Controller", said) == "Texas, US", "says remote: nothing is added when remote does not count as home")
    js.configure(settings())
    # a wall: three refusals in a row end the reads
    walled = [f"https://careers.example.com/jobdetails?id=R00000{k}_en" for k in range(20, 25)]
    class _Wall:
        def __init__(self): self.got = []
        def get(self, url, **_):
            self.got.append(url)
            return Resp(text="".join(f"<loc>{u}</loc>" for u in walled)) if url.endswith("sitemap.xml") else Resp({}, 403)
    site = _Wall()
    rows, note = js.sitemap("https://careers.example.com/sitemap.xml", site, cap=0, lane=ctl)
    check(site.got[1:] == walled[:3] and "STOPPED: refused 3 times in a row" in note and "2 rows after it not read" in note,
          f"sitemap: three refusals in a row stop the reads, flagged ({len(site.got) - 1} reads, {note})")
    old_max = js.SITEMAP_UNTITLED_MAX
    try:
        js.SITEMAP_UNTITLED_MAX = 1
        site = _Site(xml)
        rows, note = js.sitemap("https://careers.example.com/sitemap.xml", site, cap=0, lane=ctl)
    finally:
        js.SITEMAP_UNTITLED_MAX = old_max
    check(site.got[1:] == [u1, u4] and "2 untitled pages not read: at most 1 are read per sitemap, --cap 0 included" in note,
          f"sitemap: untitled reads stop at their own bound under --cap 0, flagged ({site.got[1:]}, {note})")

    # ---- workday: stops, a missing total, a failure part-way, the detail path
    class WDbig:
        def post(self, url, json=None, **_):
            return Resp({"total": 5000 if json["offset"] == 0 else 0,
                         "jobPostings": [{"title": "x", "externalPath": f"/job/{json['offset'] + i}"} for i in range(20)]})
    rows, note = js.workday("t|wd1|S", WDbig())
    check(len(rows) == 2000 and "2000 of total 5000" in note and "CAPPED: a total of 5,000 is more than one query pages (2,000); the list is longer." in note
          and "no facet to split by" in note and "STOPPED at 2,000 rows" not in note,
          f"workday: paging stops at 2,000 rows whatever the total; a total over 2,000 is capped, and with no facet the list is longer ({note})")
    class WDendlessmain:
        def post(self, url, json=None, **_):
            return Resp({"jobPostings": [{"title": "x", "externalPath": f"/job/{json['offset'] + i}"} for i in range(20)] if json["offset"] < 2500 else []})
    rows, note = js.workday("t|wd1|S", WDendlessmain())
    check(len(rows) == 2000 and "STOPPED at 2,000 rows" in note and "CAPPED" not in note,
          f"workday: with no total reported, paging stops at 2,000 rows and the note says the list is longer ({note})")
    class WDnototal:
        def post(self, url, json=None, **_):
            return Resp({"jobPostings": [{"title": "x", "externalPath": f"/job/{json['offset'] + i}"} for i in range(20)] if json["offset"] < 60 else []})
    rows, note = js.workday("t|wd1|S", WDnototal())
    check(len(rows) == 60 and "60 of total not reported" in note, f"workday: a first page with no total is paged until a page comes back empty ({note})")
    class WDbad:
        """Page one is fine; page two is the defect named by `how`."""
        def __init__(self, how): self.how = how
        def post(self, url, json=None, **_):
            if json["offset"] == 0:
                return Resp({"total": 60, "jobPostings": [{"title": "x", "externalPath": f"/job/{i}"} for i in range(20)]})
            if self.how == "list": return Resp([1, 2])
            if self.how == "posts": return Resp({"jobPostings": "x"})
            return Resp({"jobPostings": [{"title": "x", "externalPath": "/job/a"}, "junk"]})
    for how, said, n in (("list", "STOPPED: non-object JSON at offset=20", 20),
                         ("posts", "STOPPED: malformed jobPostings at offset=20", 20),
                         ("item", "STOPPED: malformed posting at offset=20", 21)):
        rows, note = js.workday("t|wd1|S", WDbad(how))
        check(len(rows) == n and said in note, f"workday: a defective second page ({how}) stops the list, keeps the rows held, and says so ({note})")
        posts, total, facets, stop = js._wd_pages("https://t.wd1.myworkdayjobs.com/wday/cxs/t/S/jobs", WDbad(how), {})
        want = {"list": "not a JSON object at offset=20", "posts": "malformed jobPostings at offset=20",
                "item": "malformed posting at offset=20"}[how]
        check(len(posts) == 20 and total == 60 and stop == want, f"workday split pages: a defective page ({how}) ends the slice with '{want}' ({stop})")
    class WDhalf:
        def post(self, url, json=None, **_):
            if json["offset"] >= 40: return Resp({}, 502)
            return Resp({"total": 100 if json["offset"] == 0 else 0, "jobPostings": [
                {"title": "Controller", "externalPath": f"/job/{json['offset'] + i}", "locationsText": "Boulder, CO"} for i in range(20)]})
        def get(self, url, **_):
            return Resp({"jobPostingInfo": {"jobDescription": "x", "location": "Boulder, CO"}})
    rows, note = js.workday("t|wd1|S", WDhalf())
    check(len(rows) == 40 and all(r.get("unread") == "YES" for r in rows) and not any(passes(r) for r in rows)
          and "40 of total 100" in note and "STOPPED: HTTP 502 at offset=40" in note,
          f"workday: a failure part-way keeps the rows already listed, marks them unread, and says where it stopped ({note})")
    rows, note = js.workday("t|wd1|S", WDhalf(), lane=lane, cap=0)
    check(len(rows) == 40 and not any(r.get("unread") for r in rows) and "40 lane rows read" in note and "STOPPED: HTTP 502" in note,
          "workday: with --lane the rows listed before the failure are still read")
    class WDsame:
        def __init__(self): self.got = []
        def post(self, url, json=None, **_):
            return Resp({"total": 1 if json["offset"] == 0 else 0,
                         "jobPostings": [{"title": "Controller", "externalPath": "/job/Denver/Controller_R1"}] if json["offset"] == 0 else []})
        def get(self, url, **_):
            self.got.append(url); return Resp({"jobPostingInfo": {"jobDescription": "x"}})
    rows, note = js.workday("t|wd1|S", WDhalf(), lane=lane, cap=5)
    check(sum(1 for r in rows if not r.get("unread")) == 5 and "5 lane rows read from the detail endpoint (capped at 5)" in note,
          "workday: --cap bounds the detail reads, and the note says so")
    class WDshort:
        def post(self, url, json=None, **_):
            return Resp({"total": 100 if json["offset"] == 0 else 0,
                         "jobPostings": [{"title": "x", "externalPath": f"/job/{i}"} for i in range(20)] if json["offset"] == 0 else []})
    rows, note = js.workday("t|wd1|S", WDshort())
    check(len(rows) == 20 and "SHORT: the list ended at 20 of a reported 100" in note, f"workday: a list that ends short of its reported total is flagged ({note})")
    class WDmalformed:
        def post(self, url, json=None, **_):
            if json["offset"] == 40 and self.calls > 1:
                class BadJSON:
                    status_code = 200
                    def json(self): raise ValueError("invalid JSON")
                return BadJSON()
            self.calls += 1
            return Resp({"total": 100 if json["offset"] == 0 else 0,
                         "jobPostings": [{"title": "Controller", "externalPath": f"/job/{json['offset'] + i}",
                                          "locationsText": "Boulder, CO"} for i in range(20)]})
        def __init__(self): self.calls = 0
    rows, note = js.workday("t|wd1|S", WDmalformed())
    check(len(rows) == 40 and "STOPPED: ValueError at offset=40" in note,
          "workday: malformed later-page JSON retains prior rows and marks the enumeration incomplete")
    ws = WDsame(); js.workday("acme|wd5|acme", ws, lane=lane)
    check(ws.got == ["https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/acme/job/Denver/Controller_R1"],
          "workday: the detail URL is built from the row's own path, also when the site is named like the tenant")

    # ---- eightfold: the bound, and a failure part-way
    class PXbig:
        def get(self, url, params=None, **_):
            return Resp({"data": {"count": 99999, "positions": [{"id": params["start"] + i, "name": "x"} for i in range(10)]}})
    rows, note = js.eightfold("t|t.example", PXbig())
    check(len(rows) == 5000 and "of count 99999" in note and "STOPPED at the 5,000-row bound" in note,
          "eightfold: the list stops at 5,000 rows; the note gives the reported count and the stop")
    class PXhalf:
        def __init__(self, detail=200): self.detail = detail
        def get(self, url, params=None, **_):
            if "/api/pcsx/search" in url:
                if params["start"] >= 10: return Resp({}, 500)
                return Resp({"data": {"count": 50, "positions": [{"id": i, "name": "Audit Lead", "standardizedLocations": ["Boulder, CO"]} for i in range(1, 11)]}})
            return Resp({"data": {"jobDescription": "<p>Text</p>"}}, self.detail)
    rows, note = js.eightfold("t|t.example", PXhalf())
    check(len(rows) == 10 and "of count 50" in note and "STOPPED: HTTP 500 at start=10" in note and "10 home or remote rows read" in note
          and not any(r.get("unread") for r in rows), f"eightfold: a failure part-way is flagged, and the rows already listed are still read ({note})")
    rows, note = js.eightfold("t|t.example", PXhalf(detail=500))
    check(all(r.get("unread") == "YES" for r in rows) and not any(passes(r) for r in rows),
          "eightfold: after a failure part-way, rows whose description could not be read are unread and cannot pass")

    # ---- phenom: a list that falls short of its total
    class PHshort(RouteSession):
        def post(self, url, json=None, headers=None, **_):
            return Resp({"refineSearch": {"totalHits": 500, "data": {"jobs": [{"jobId": str(i)} for i in range(100)] if json["from"] == 0 else []}}})
    rows, note = js.phenom_widget("https://careers.example.org", PHshort())
    check(len(rows) == 100 and "100 of totalHits 500" in note and "INCOMPLETE" in note and "5,000" not in note,
          f"phenom widget: a list under 90 percent of its total is marked INCOMPLETE ({note})")
    class PHnototal(RouteSession):
        def post(self, url, json=None, headers=None, **_):
            return Resp({"refineSearch": {"data": {"jobs": [{"jobId": str(json["from"] + i)} for i in range(100)] if json["from"] < 300 else []}}})
    rows, note = js.phenom_widget("https://careers.example.org", PHnototal())
    check(len(rows) == 300 and "300 of totalHits not reported" in note, f"phenom widget: with no total in the response, paging goes on until a page is empty ({note[:80]})")
    class PHhuge(RouteSession):
        total = 6000
        def post(self, url, json=None, headers=None, **_):
            return Resp({"refineSearch": {"totalHits": self.total, "data": {"jobs": [{"jobId": str(json["from"] + i)} for i in range(100)]}}})
    rows, note = js.phenom_widget("https://careers.example.org", PHhuge())
    check(len(rows) == 5000 and "INCOMPLETE" in note and "STOPPED: paging stops at 5,000 rows" in note, "phenom widget: paging stops at 5,000 rows, and the note says so")
    PHhuge.total = 5300
    rows, note = js.phenom_widget("https://careers.example.org", PHhuge())
    check(len(rows) == 5000 and "INCOMPLETE" not in note and "STOPPED: paging stops at 5,000 rows" in note,
          "phenom widget: the stop at 5,000 rows is flagged also when the list is over 90 percent of its total")

    # ---- a refused list call is a wall, for every adapter
    class Down:
        cookies = []
        def get(self, url, **_): return Resp({}, 503)
        def post(self, url, **_): return Resp({}, 503)
    for kind, spec in (("greenhouse", "b"), ("lever", "b"), ("ashby", "b"), ("icims", "b"), ("sitemap", "https://x.example/jobs_sitemap.xml"),
                       ("successfactors_rss", "jobs.example.com"), ("avature", "b"), ("eightfold", "t|t.example"), ("amazon", "cat|q"),
                       ("workday", "t|wd1|S"), ("phenom_widget", "https://careers.example.org")):
        rows, note = js.ADAPTERS[kind](spec, Down(), cap=0, lane=None, deep=False)
        check(rows == [] and "503" in note, f"{kind}: a refused list call returns no rows and a note with the status ({note[:70]})")

    # ---- phenom: the token in the page, a /global/ site; amazon: the country
    rs = RouteSession(); rs.cookies = []
    js.phenom_widget("https://careers.example.org", rs)
    check(rs.posts[0][2].get("x-csrf-token") == "HTMLTOK", "phenom widget: with no csrf cookie, the token in the search page is sent")
    class PHglobal(RouteSession):
        def get(self, url, params=None, **kw):
            if url.endswith("/us/en/search-results"): return Resp({}, 404)
            if url.endswith("/global/en/search-results"): return Resp(text='<script>phApp = {"refNum":"EXAMPLGLOBAL"}</script>')
            return RouteSession.get(self, url, params=params, **kw)
    rs = PHglobal(); js.phenom_widget("https://careers.example.org", rs)
    check(rs.posts[0][1]["country"] == "global" and rs.posts[0][1]["lang"] == "en_global" and rs.posts[0][1]["refNum"] == "EXAMPLGLOBAL"
          and rs.posts[0][2]["Referer"].endswith("/global/en/search-results"), "phenom widget: a site that answers only under /global/ is searched as 'global'")
    rs = RouteSession(); js.amazon("cat|query words", rs)
    check(all(p.get("country") == "USA" for u, p in rs.params) and len(rs.params) == 3, "amazon: every page of the search is fixed to the United States")

    # ---- spacing and headers
    sleeps, clock = [], js.time
    js.time = type("Clock", (), {"sleep": staticmethod(sleeps.append)})
    try:
        rs = RouteSession(); js.phenom_widget("https://careers.example.org", rs); phenom_gaps, phenom_posts = len(sleeps), len(rs.posts)
        del sleeps[:]; js.lever("slug", LeverSession()); lever_gaps = len(sleeps)
        class GHraise:
            def get(self, url, **_):
                if "pay_transparency" in url: raise RuntimeError("dropped")
                return Resp({"jobs": [{"id": i, "title": "Controller", "offices": [{"name": "Denver, CO"}], "content": ""} for i in (1, 2, 3)]})
        del sleeps[:]; rows, gh_note = js.greenhouse("b", GHraise()); gh_gaps = len(sleeps)
    finally:
        js.time = clock
    check(phenom_posts > 3 and phenom_gaps == phenom_posts - 1, f"phenom widget: a pause before every POST after the first, facet slices included ({phenom_posts} POSTs)")
    check(lever_gaps == 1, "lever: a pause between two pages of the list")
    check(gh_gaps == 3 and "3 detail reads FAILED" in gh_note, "greenhouse: a pay call that raises is counted, and is still followed by a pause")
    class GHfar:
        def __init__(self): self.paid = []
        def get(self, url, **_):
            if "pay_transparency" in url:
                self.paid.append(int(url.split("/jobs/")[1].split("?")[0]))
                return Resp({"pay_input_ranges": [{"min_cents": 6000000, "max_cents": 7000000, "title": "United States"}]})
            return Resp({"jobs": [{"id": i, "title": t, "location": {"name": "New York, NY, United States"}, "content": c} for i, t, c in
                                  ((1, "Senior Accountant (Remote)", "x"), (2, "Senior Accountant", "This role is remote."), (3, "Senior Accountant", "x"), (4, None, "x"))]})
    s = GHfar(); rows, _ = js.greenhouse("b", s)
    check(s.paid == [1, 2] and [r.get("pay_high") for r in rows] == [70000, 70000, None, None],
          f"greenhouse: pay is fetched for a posting elsewhere whose title or text says remote, not for one that does not ({s.paid})")
    rs = RouteSession()
    js.eightfold("tenant|tenant.example", rs, lane=lane); js.icims("c", rs, cap=0, lane=lane)
    js.avature("https://careers.example.com/portal", rs, cap=0); js.successfactors_rss("jobs.example.com", rs)
    js.amazon("cat|query words", rs); js.workday("x|wd1|Ext", rs); js.phenom_widget("https://careers.example.org", rs)
    heads = [h for _, h in rs.gets] + [h for _, _, h in rs.posts]
    check(len(heads) > 20 and all("job_scanner/" in h.get("User-Agent", "") and h.get("Accept") for h in heads),
          f"every adapter request names the tool in its User-Agent and sends an Accept header ({len(heads)} requests)")


# ------------------------------------------------------------------ a whole run
GH_LIST = {"jobs": [
    {"id": 1, "title": "Revenue Cycle Manager", "offices": [{"name": "Denver, CO"}],
     "content": "&lt;p&gt;Pay range: $150,000&amp;mdash;$190,000 USD&lt;/p&gt;", "absolute_url": "u1"},
    {"id": 2, "title": "Billing Specialist", "offices": [{"name": "Boulder, CO"}],
     "content": "&lt;p&gt;Build.&lt;/p&gt;", "absolute_url": "u2"},
    {"id": 3, "title": "Senior Collections Manager", "offices": [{"name": "Aurora, CO"}],
     "content": "", "absolute_url": "u3"},
    {"id": 4, "title": "Staff Accountant", "offices": [{"name": "San Francisco, CA"}],
     "content": "", "absolute_url": "u4"},
    {"id": 5, "title": "Accounting Intern", "location": {"name": "Denver, CO"}, "content": "", "absolute_url": "u5"},
    {"id": 6, "title": "Payments Analyst", "offices": [{"name": "Denver, CO"}], "content": "", "absolute_url": "u6"},
    {"id": 7, "title": "Ledger Analyst", "location": {"name": "Denver, CO"}, "offices": [{"name": "Regional HQ"}, {"name": None}],
     "content": "", "absolute_url": "u7"},
    {"id": 8, "requisition_id": "REQ-9", "title": "Close Manager", "offices": [{"name": "London"}], "content": "", "absolute_url": "u8"},
    {"id": 9, "requisition_id": "REQ-9", "title": "Close Manager", "offices": [{"name": "Denver, CO"}], "content": "", "absolute_url": "u9"},
    {"id": 10, "title": "Vault Custodian", "offices": [{"name": "Denver, CO"}], "content": "Must hold an active TS/SCI clearance.", "absolute_url": "u10"},
    {"id": 11, "title": "Vault Custodian", "offices": [{"name": "London"}], "content": "Must hold an active TS/SCI clearance.", "absolute_url": "u11"},
    {"id": 12, "title": "Ledger Lead (active TS/SCI)", "offices": [{"name": "Denver, CO"}], "content": "", "absolute_url": "u12"},
]}
GH_THREE = {"jobs": [{"id": 31, "title": "Candidate Board Role", "offices": [{"name": "Denver, CO"}], "content": "", "absolute_url": "u31"}]}
GH_PAY = {
    2: {"pay_input_ranges": [{"min_cents": 11000000, "max_cents": 13500000, "currency_type": "USD", "title": "Zone 1 (Coastal)"},
                             {"min_cents": 15000000, "max_cents": 18000000, "currency_type": "USD", "title": "Zone 2 (Denver)"}]},
    3: {"pay_input_ranges": [{"min_cents": 10000000, "max_cents": 13000000, "currency_type": "USD", "title": "US"}]},
}
ASHBY = {"jobs": [
    {"id": "a1", "title": "Payroll Partner", "location": "Denver, CO", "isListed": True,
     "descriptionPlain": "x", "jobUrl": "o1",
     "compensation": {"compensationTierSummary": "$165K – $215K • Offers Equity"}},
    {"id": "a2", "title": "Payroll Specialist", "location": "Denver, CO", "isListed": True,
     "descriptionPlain": "x", "jobUrl": "o2",
     "compensation": {"summaryComponents": [{"compensationType": "Salary", "interval": "1 YEAR",
                                             "currencyCode": "USD", "minValue": 100000, "maxValue": 130000}]}},
    {"id": "a3", "title": "Tax Partner", "location": "Remote - US", "isListed": True,
     "descriptionPlain": "x", "jobUrl": "o3", "compensation": {}},
    {"id": "a4", "title": "Unlisted Role", "location": "Denver, CO", "isListed": False, "descriptionPlain": "x", "jobUrl": "o4"},
    {"id": "a1", "title": "Payroll Partner (cross-post)", "location": "Boulder, CO", "isListed": True, "descriptionPlain": "x", "jobUrl": "o5"},
    {"id": "a6", "title": None, "location": "Denver, CO", "isListed": True, "descriptionPlain": "x", "jobUrl": "o6"},
]}
IC_PAGES = {
    "21": ld_page("Denver", '"baseSalary":{"currency":"USD","value":{"minValue":100000,"maxValue":195000,"unitText":"YEAR"}},',
                  "Denver: $150,000 - $170,000. Elsewhere: $180,000 - $195,000."),
    "22": ld_page("Boulder", '"baseSalary":{"currency":"USD","value":{"minValue":145000,"maxValue":175000,"unitText":"YEAR"}},',
                  "Sign-on bonus $30,000 - $50,000."),
    "23": ld_page("Denver", '"validThrough":"2020-01-01",', "An old posting."),
}


class FakeSession:
    """Five employers: a Greenhouse board (one pay call fails), an Ashby board (one unlisted job, one
    cross-post), an iCIMS sitemap (one page refused, one posting expired), a jobs sitemap whose
    URLs carry no id, and a Lever board whose connection drops. One candidate Greenhouse board."""
    seen = []
    def get(self, url, headers=None, **_):
        FakeSession.seen.append((url, headers or {}))
        if "api.lever.co" in url:
            raise RuntimeError("the connection dropped")
        if "boards-api.greenhouse.io" in url and "/jobs/" in url:
            jid = int(url.split("/jobs/")[1].split("?")[0])
            if jid == 6: return Resp({}, 500)
            return Resp(GH_PAY.get(jid, {"pay_input_ranges": []}))
        if "boards-api.greenhouse.io" in url:
            return Resp(GH_THREE if "/boardthree/" in url else GH_LIST)
        if "api.ashbyhq.com" in url:
            return Resp(ASHBY)
        if "icims.com/sitemap.xml" in url:
            return Resp(text="".join(f"<loc>https://c.icims.com/jobs/{i}/{t}/job</loc>" for i, t in
                                     (("21", "controller"), ("22", "treasury-analyst"), ("23", "auditor"), ("24", "senior-accountant"))))
        if "icims.com/jobs/" in url:
            jid = url.split("/jobs/")[1].split("/")[0]
            return Resp(text=IC_PAGES[jid]) if jid in IC_PAGES else Resp({}, 403)
        if url == "https://x.example/jobs_sitemap.xml":
            return Resp(text="<loc>https://x.example/jobs/controller/a/</loc><loc>https://x.example/jobs/audit-manager/b/</loc>")
        if url.startswith("https://x.example/jobs/"):
            return Resp(text=LD_PAGE)
        return Resp({}, 404)


def test_whole_run():
    js.requests.Session = FakeSession
    cfg = example()
    cfg["employers"] = {"gh": {"ats": "greenhouse", "spec": "boardone"}, "ab": {"ats": "ashby", "spec": "boardtwo"},
                        "ic": {"ats": "icims", "spec": "c"}, "sm": {"ats": "sitemap", "spec": "https://x.example/jobs_sitemap.xml"},
                        "boom": {"ats": "lever", "spec": "explode"}}
    cfg["candidates"] = {"blocked": {"ats": "offlimits", "spec": "robots"}, "q": {"ats": "unknown", "spec": "x.example"},
                         "cand": {"ats": "greenhouse", "spec": "boardthree"}}
    cfg["weekly"] = {}
    d = tempfile.mkdtemp()
    cfg_p, csv_p, md_p = os.path.join(d, "config.json"), os.path.join(d, "r.csv"), os.path.join(d, "delta.md")
    def write_cfg():
        with open(cfg_p, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
    def run(*args):
        sys.argv = ["x", "--config", cfg_p, "--out", csv_p] + list(args)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                js.main()
            return buf.getvalue(), ""
        except SystemExit as e:
            return buf.getvalue(), str(e)
    write_cfg()
    out, _ = run("--delta", md_p, "--lane")
    with open(csv_p, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    got = {r["title"]: r for r in rows if r["employer"] != "sm"}
    sm = {r["title"]: r for r in rows if r["employer"] == "sm"}
    md = open(md_p).read()
    kept_session = js.requests.Session
    class OneJob:
        """One sitemap with one posting filed under a state, whose text says the role is remote."""
        def __init__(self): self.cookies = []
        def get(self, url, **_):
            if url.endswith("sitemap.xml"): return Resp(text="<loc>https://careers.example.com/us/en/job/R2000099/Cost-Controller</loc>")
            return Resp(text='<script type="application/ld+json">' + json.dumps({"@type": "JobPosting", "title": "Cost Controller", "description":
                             "This role is remote, with two trips a year. $170,000 - $210,000", "jobLocation": {"address": {"addressRegion": "Texas", "addressCountry": "US"}}}) + "</script>")
    whole, js.requests.Session = dict(cfg), OneJob
    cfg.update(employers={"far": {"ats": "sitemap", "spec": "https://careers.example.com/sitemap.xml"}}, candidates={}); write_cfg()
    far_out, _ = run("--lane")
    with open(csv_p, newline="", encoding="utf-8") as fh: far_rows = list(csv.DictReader(fh))
    check([r["location"] for r in far_rows] == ["Texas, US; Texas, US - Remote"], f"a run keeps a posting whose text says remote, and the output shows why ({far_rows})")
    odd = [dict(req=5, title=77, location=["Denver, CO"], text=None, url="https://x.example/5", unread="YES"), dict(req="6", title=78, location=90210, text=9, url=None)]
    kept_adapter = js.ADAPTERS["sitemap"]; js.ADAPTERS["sitemap"] = lambda *a_, **k_: ([dict(r) for r in odd], "odd types")
    odd_out, odd_err = run("--lane"); js.ADAPTERS["sitemap"] = kept_adapter
    check("2 enumerated -> 0 pass the gates" in odd_out and odd_err == "", f"a run is not ended by a title, a location or a text that is a number or a list ({odd_err!r})")
    js.requests.Session = kept_session; cfg.clear(); cfg.update(whole); write_cfg()
    check("22 enumerated -> 14 pass the gates -> 7 clear $140,000" in out, "the run's summary line: " + [l for l in out.split("\n") if "enumerated" in l][0])
    for t in ("Revenue Cycle Manager", "Billing Specialist", "Payroll Partner", "Tax Partner"):
        check(t in got, f"passes the band gate: {t}")
        check(not js.title_gate({"title": t}), f"a title-word gate would have hidden it: {t}")
    check(got["Billing Specialist"]["band_high"] == "180000" and got["Billing Specialist"]["band_ctx"] == "Zone 2 (Denver)",
          "the band kept is the home zone's, though another zone tops out lower and under the floor")
    check("Payroll Specialist" not in got, "dropped: Ashby band top $130,000 is under the floor")
    check("Senior Collections Manager" not in got, "dropped: Greenhouse band top $130,000 is under the floor")
    check("Staff Accountant" not in got, "dropped: San Francisco fails the place gate")
    check(got.get("Ledger Analyst", {}).get("location") == "Denver, CO; Regional HQ",
          "Greenhouse: the job's own location is read with its offices, so an office named for a region does not hide it; a null office name is skipped")
    check(got.get("Close Manager", {}).get("location") == "Denver, CO",
          "of two rows with one req, the one that passes the gates is kept, though the other was listed first")
    check(got.get("Vault Custodian", {}).get("clearance") == "ACTIVE REQUIRED" and "left out by the clearance choice" not in out,
          'clearance "keep": the posting is in the output with its verdict')
    check(got.get("Ledger Lead (active TS/SCI)", {}).get("clearance") == "ACTIVE REQUIRED", "the clearance verdict reads the title as well as the text")
    check("" in got and "| ab |  | Denver, CO |" in md, "a job whose title is an explicit null is a row with an empty title, in the CSV and in the delta, not a crash")
    check(got.get("Controller", {}).get("band_top_all") == "195000", "band_top_all keeps the highest top among the text ranges, beside the band chosen")
    tops = [int(r["band_high"] or 0) for r in rows]
    check(tops == sorted(tops, reverse=True) and tops[0] > tops[-1], "the CSV is sorted by the top of the band, highest first")
    check("Enumerated 22; pass the band gate 14; pass the title gate 2." in md and "hidden by the title gate (13)" in md and "## Pass both gates (1)" in md,
          "the delta's three counts: " + md.split("\n")[2])
    check("boom: RuntimeError the connection dropped" in out and "Candidate Board Role" not in got,
          "an adapter that raises becomes a wall and the run goes on; a candidate does not run without --candidates")
    check(len(FakeSession.seen) > 10 and all("json" in h.get("Accept", "") and "job_scanner/" in h.get("User-Agent", "") for u, h in FakeSession.seen),
          f"every request of the run named the tool and sent an Accept header that includes JSON ({len(FakeSession.seen)} requests)")
    check("Accounting Intern" not in got, "dropped: a junior title")
    check("Unlisted Role" not in got, "dropped: an unlisted Ashby job")
    check("Payroll Partner (cross-post)" not in got, "a second row with the same employer and req collapses into the first")
    check("Payments Analyst" in got and "greenhouse boardone: 12 jobs (one call; the list is not paged); 1 detail reads FAILED" in out,
          "a failed Greenhouse pay call is counted in the note; the row keeps the text the list gave it")
    check(got.get("Controller", {}).get("band_src") == "text" and got.get("Controller", {}).get("band_high") == "170000",
          "a text band labelled with a home place beats the posting-wide JSON-LD range")
    check(got.get("Treasury Analyst", {}).get("band_src") == "JSON-LD" and got.get("Treasury Analyst", {}).get("band_high") == "175000",
          "JSON-LD range used when the text holds only a bonus range; the bonus is not read as the band")
    check("Auditor" not in got, "dropped: validThrough is in the past")
    check("Senior Accountant" not in got and "icims c: 4 job URLs in sitemap, 4 after the lane slug filter, 4 fetched; 1 detail reads FAILED" in out,
          "a refused detail page is counted in the note, and its row cannot pass")
    check(sorted(sm) == ["Audit Manager", "Controller"], "two sitemap rows with no req do not collapse into one")
    check("## Dropped by the band floor, passed by the title gate (1)" in md, "the delta counts the one row the floor dropped that a title gate passes")
    check("- blocked: offlimits: robots" in md and "- q: unknown: x.example; run --discover" in md, "never-fetched entries are written as walls")

    out, _ = run("--lane", "--candidates", "--floor", "175000")
    with open(csv_p, newline="", encoding="utf-8") as fh:
        hi = {(r["employer"], r["title"]) for r in csv.DictReader(fh)}
    check(("cand", "Candidate Board Role") in hi and ("gh", "Billing Specialist") in hi and ("gh", "Revenue Cycle Manager") in hi and ("ic", "Controller") not in hi,
          "--candidates adds the candidate board; --floor 175000 drops the $170,000 band and keeps $180,000 and $190,000")
    cfg["clearance"] = {"when_active_required": "drop"}; write_cfg()
    out, _ = run("--lane")
    with open(csv_p, newline="", encoding="utf-8") as fh:
        kept = {r["title"] for r in csv.DictReader(fh)}
    check("Vault Custodian" not in kept and 'left out by the clearance choice ("drop"): 2 that pass every other gate' in out,
          'clearance "drop": the postings are left out, and the run counts the two that passed every other gate, not the one in another city')
    cfg["clearance"] = {"when_active_required": "keep"}; write_cfg()

    out, _ = run("--only", "ab")
    check("blocked: offlimits: robots" in out and "q: unknown: x.example" in out and "greenhouse" not in out,
          "never-fetched entries are listed even with --only and without --candidates; nothing else runs")
    out, _ = run("--only", "ab,nosuch")
    check("--only names not defined (a candidate needs --candidates): nosuch" in out, "--only with an undefined name says so")

    del cfg["title_gate"]; write_cfg()
    _, stopped = run("--delta", md_p)
    check("--delta needs a `title_gate` section" in stopped, "--delta without a title gate in the settings stops with the reason")
    cfg["employers"]["wd"] = {"ats": "workday", "spec": "tenant|wd5"}; write_cfg()
    _, stopped = run()
    check("employers.wd: a workday spec is tenant|shard|site; got 'tenant|wd5'" in stopped, "a Workday spec with a part missing stops the run at load")

    class DiscoverSession:
        def get(self, url, **_):
            r = Resp(text='<a href="https://tenant.wd5.myworkdayjobs.com/en-US/Careers_Site">jobs</a> '
                          '<script src="https://boards.greenhouse.io/embed/job_board/js?for=boardone"></script> '
                          '<a href="https://jobs.lever.co/slugone">x</a> <a href="https://jobs.ashbyhq.com/Board-Two">y</a>' if "careers" in url else "<html></html>")
            r.url = url
            return r
    js.requests.Session = DiscoverSession
    sys.argv = ["x", "--config", os.path.join(d, "absent.json"), "--discover", "careers.example.com"]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        js.main()
    check("tenant|wd5|Careers_Site" in buf.getvalue() and "boardone" in buf.getvalue(),
          "--discover prints the Workday tenant|shard|site and the Greenhouse token, and needs no settings file")
    check("lever           slugone" in buf.getvalue() and "ashby           Board-Two" in buf.getvalue(), "--discover prints the Lever slug and the Ashby board name")
    sys.argv = ["x", "--discover", "blank.example.com"]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        js.main()
    check("no ATS fingerprint in the HTML" in buf.getvalue(), "--discover on a page with no fingerprint says so, and calls it a wall")
    class ProbeSession:
        def get(self, url, **_):
            r = Resp({}, 200 if "icims.com" in url else 404); r.content = b"x" * (500 if "icims.com" in url else 0)
            return r
    js.requests.Session = ProbeSession
    sys.argv = ["x", "--probe", "https://careers.acme.example/jobs"]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        js.main()
    check("HIT 200  icims      https://acme.icims.com/sitemap.xml" in buf.getvalue() and buf.getvalue().count("HIT ") == 1
          and "404  greenhouse" in buf.getvalue(), "--probe takes a URL or a domain, marks the one endpoint that answered with content, and prints the status of the others")
    sys.argv = ["x", "--config", os.path.join(d, "absent.json")]
    try:
        js.main(); stopped = ""
    except SystemExit as e:
        stopped = str(e)
    check("not found. Copy config.example.json" in stopped, "a sweep without a settings file stops and says what to copy")


def main():
    js.configure(settings())
    js.PAUSE = 0   # the adapters pause between requests; a fake session needs none
    test_bands()
    test_gates()
    test_adapters()
    test_whole_run()
    print("\nALL PASS" if OK else "\nFAILURES ABOVE")
    return 0 if OK else 1


if __name__ == "__main__":
    sys.exit(main())
