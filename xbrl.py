"""Figures of one quarterly result filing (NSE XBRL file)."""
import io
import xml.etree.ElementTree as ET
from datetime import date

REVENUE_TAGS = ("RevenueFromOperations", "TotalRevenueFromOperations", "InterestEarned")
INCOME_TAGS = ("Income", "TotalIncome")
PROFIT_TAGS = ("ProfitLossForPeriod", "ProfitLossForThePeriod",
               "ProfitLossAfterTaxesMinorityInterestAndShareOfProfitLossOfAssociates",
               "ProfitOrLossAttributableToOwnersOfParent")
EPS_B = ("BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
         "BasicEarningsLossPerShareFromContinuingOperations",
         "BasicEarningsPerShareAfterExtraordinaryItems",
         "BasicEarningsPerShareBeforeExtraordinaryItems")
EPS_D = ("DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
         "DilutedEarningsLossPerShareFromContinuingOperations",
         "DilutedEarningsPerShareAfterExtraordinaryItems",
         "DilutedEarningsPerShareBeforeExtraordinaryItems")


def local(tag):
    return tag.rsplit("}", 1)[-1]


def to_num(text):
    try:
        return float((text or "").replace(",", "").strip())
    except ValueError:
        return None


def contexts(root):
    """Company-level periods in the file: {context id: (days, end date text)}. Segment-wise contexts are left out."""
    out = {}
    for c in root.iter():
        if local(c.tag) != "context":
            continue
        d, seg = {}, False
        for e in c.iter():
            n = local(e.tag)
            seg = seg or n in ("segment", "scenario")
            d[n] = (e.text or "").strip()
        try:
            a, b = date.fromisoformat(d["startDate"][:10]), date.fromisoformat(d["endDate"][:10])
        except (KeyError, ValueError):
            continue
        if not seg:
            out[c.get("id")] = ((b - a).days + 1, b.isoformat())
    return out


def quarter_context(root, period_end=None):
    """20-Dec-2026 fix: choose the context by its DATES (80-100 days, ending on the quarter end), not by its name.
    'OneD' is normally the quarter, but some filings use it for the half-year (183 days).
    Returns (context id, days). No 3-month period in the file -> 'OneD' with its real length, so the caller knows."""
    cx = contexts(root)
    days, end = cx.get("OneD", (None, None))
    end = period_end or end
    if days is None and "OneD" in {e.get("contextRef") for e in root.iter()}:
        return "OneD", None                  # older files without usable dates: unchanged behaviour
    good = {k for k, (n, e) in cx.items() if 80 <= n <= 100 and (end is None or e == end)}
    if "OneD" in good:
        return "OneD", days
    tags = set(REVENUE_TAGS) | set(INCOME_TAGS) | set(PROFIT_TAGS)
    for e in root.iter():
        if e.get("contextRef") in good and local(e.tag) in tags and to_num(e.text) is not None:
            return e.get("contextRef"), cx[e.get("contextRef")][0]
    return "OneD", days


def parse_xbrl(raw, period_end=None):
    """Quarter figures = facts of the 3-month context (see quarter_context). 'period_days' = real length of the period."""
    try:
        root = ET.parse(io.BytesIO(raw)).getroot()
    except ET.ParseError:
        return None
    ctx, days = quarter_context(root, period_end)
    facts = {}
    for el in root.iter():
        if el.get("contextRef") != ctx:
            continue
        name = local(el.tag)
        val = to_num(el.text)
        if val is not None and name not in facts:
            facts[name] = val

    def first(tags):
        for t in tags:
            if t in facts:
                return facts[t]
        return None

    bank = "InterestEarned" in facts and "RevenueFromOperations" not in facts
    rev = first(("InterestEarned",) + REVENUE_TAGS) if bank else first(REVENUE_TAGS)
    res = {"revenue": rev, "total_income": first(INCOME_TAGS), "net_profit": first(PROFIT_TAGS),
           "eps_basic": first(EPS_B), "eps_diluted": first(EPS_D)}
    if all(v is None for v in res.values()):
        return None
    res["period_days"] = days                # not in FIELDS, so the results CSV layout stays the same
    return res


