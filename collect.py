"""Keeps a permanent list of the quarterly results filed at NSE.

NSE's public feed shows only the last 20 filings, so older ones disappear from it. This script looks at the feed,
reads the figures of every new filing and adds one line per filing to data/results_YYYY-MM.csv (month of the filing).
  python collect.py                 one look
  python collect.py --minutes 50    look every 4 minutes (every minute in a results season) for 50 minutes
  python collect.py --auto          one look, or almost 3 hours of looks in the busy weeks of a results season
  python collect.py --selftest      no network
data/other.txt   filings read but without quarterly figures (half-year files and similar)
data/todo.csv    filings that could not be downloaded yet; tried again on every look, for 10 days
data/gaps.csv    moments when the whole feed was new, so that older filings may be missing
data/status.json last good look
"""
import argparse, csv, datetime as dt, html, json, re, subprocess, sys, time, urllib.request
from pathlib import Path

from xbrl import parse_xbrl

FEED = "https://nsearchives.nseindia.com/content/RSS/Integrated_Filing_Financials.xml"
HOSTS = ("https://nsearchives.nseindia.com/", "https://nsearchives.nseindia.in/")
FIELDS = ["symbol", "period_end", "basis", "filing_date", "broadcast", "source", "revenue", "total_income", "net_profit",
          "eps_basic", "eps_diluted", "bank", "xbrl_url", "period_days"]
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
BUSY = [((1, 8), (2, 20)), ((4, 8), (6, 5)), ((7, 8), (8, 20)), ((10, 8), (11, 20))]


def now(): return dt.datetime.now(IST)
def key(url): return url.rsplit("/", 1)[-1]
def busy(d): return any(a <= (d.month, d.day) <= b for a, b in BUSY)


def get(url):
    if not url.startswith(HOSTS): raise ValueError("not an NSE archive address: " + url[:80])
    for k in range(3):
        try:
            req = urllib.request.Request(url.replace("nseindia.in/", "nseindia.com/"), headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=25) as r: return r.read()
        except Exception as e:
            err = e; time.sleep(2 + 2 * k)
    raise err


def items(text):
    """[(address, time)] of the filings in the feed, newest first"""
    found = re.findall(r"<item>.*?<link>(.*?)</link>.*?<pubDate>(.*?)</pubDate>", text, re.S)
    return [(html.unescape(u).strip(), d.strip()) for u, d in found if "/xbrl/" in u]


def tag(raw, name):
    m = re.search(r"<[\w-]+:" + name + r"\b[^>]*>([^<]*)<", raw)
    return html.unescape(m.group(1)).strip() if m else ""


def read(raw, url, when):
    """one filing -> row, or None when it holds no quarterly figures. A damaged download raises ValueError and is tried again."""
    text = raw.decode("utf-8", "replace")
    if not re.search(r"</[\w:-]+>\s*$", text): raise ValueError("incomplete file")
    symbol, end = tag(text, "Symbol").upper(), tag(text, "DateOfEndOfReportingPeriod")
    v = parse_xbrl(raw, end or None)
    if not symbol or not end or v is None or v["net_profit"] is None: return None
    if v["period_days"] and not 80 <= v["period_days"] <= 100: return None
    con = tag(text, "NatureOfReportStandaloneConsolidated").lower().startswith("con")
    row = dict(symbol=symbol, period_end=end, basis="consolidated" if con else "standalone",
               filing_date=str(dt.datetime.strptime(when[:11], "%d-%b-%Y").date()), broadcast=when, source="integrated", bank="", xbrl_url=url)
    return dict(row, **{k: v[k] for k in ("revenue", "total_income", "net_profit", "eps_basic", "eps_diluted", "period_days")})


def rows(path):
    if not path.exists(): return []
    with open(path, newline="", encoding="utf-8") as f: return list(csv.DictReader(f))


def add(path, fields, new):
    head = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fields, lineterminator="\n")
        if head: w.writeheader()
        w.writerows(new)


def look(data, fetch=get):
    """one look at the feed -> (filings in the feed, saved, waiting, gap)"""
    data.mkdir(exist_ok=True)
    other, todo_f = data / "other.txt", data / "todo.csv"
    seen = {key(r["xbrl_url"]) for p in data.glob("results_*.csv") for r in rows(p)}
    seen |= set(other.read_text(encoding="utf-8").split()) if other.exists() else set()
    todo = {r["url"]: r["time"] for r in rows(todo_f)}
    first = not seen and not todo
    feed = items(fetch(FEED).decode("utf-8", "replace"))
    if not feed: raise ValueError("the feed is empty")
    fresh = [(u, d) for u, d in feed[::-1] if key(u) not in seen and u not in todo]
    gap = len(fresh) == len(feed) and not first
    if gap: add(data / "gaps.csv", ["seen_at", "oldest_in_feed"], [dict(seen_at=f"{now():%Y-%m-%d %H:%M}", oldest_in_feed=feed[-1][1])])
    left, saved = [], 0
    for u, d in list(todo.items()) + fresh:
        try: r = read(fetch(u), u, d)
        except Exception as e:
            old = (now().date() - dt.datetime.strptime(d[:11], "%d-%b-%Y").date()).days > 10
            print("not read:", key(u), type(e).__name__, "given up" if old else "tried again later", flush=True)
            if old:
                with open(other, "a", encoding="utf-8") as f: f.write(key(u) + "\n")
            else: left.append(dict(url=u, time=d))
            continue
        if r: add(data / f"results_{r['filing_date'][:7]}.csv", FIELDS, [r]); saved += 1
        else:
            with open(other, "a", encoding="utf-8") as f: f.write(key(u) + "\n")
        time.sleep(.3 if fetch is get else 0)
    todo_f.unlink(missing_ok=True)
    if left: add(todo_f, ["url", "time"], left)
    return len(feed), saved, len(left), gap


def git(*a): return subprocess.run(["git", *a], capture_output=True, text=True)


def hours_since_good(data):
    try: return (now() - dt.datetime.strptime(json.loads((data / "status.json").read_text())["last_look"], "%Y-%m-%d %H:%M").replace(tzinfo=IST)).total_seconds() / 3600
    except Exception: return 999.


def plan(is_busy, auto, minutes, streak, age):
    """-> (minutes to go on looking, stop now?). NSE sometimes refuses one GitHub machine (403) and answers the next one, so a
    machine that got no answer for 12 minutes stops, and the run that is waiting starts on another machine."""
    if not auto: return minutes, False
    return (170 if is_busy else 12 if streak else 0), streak > 0 and age >= 12


def push(data, force):
    """commit when something was collected, or (force) to renew the time in status.json"""
    changed = bool(git("status", "--porcelain", "--", "data").stdout.strip())
    if not changed and not force: return True
    (data / "status.json").write_text(json.dumps(dict(last_look=f"{now():%Y-%m-%d %H:%M}")) + "\n", encoding="utf-8")
    git("add", "data"); git("commit", "-m", f"data {now():%Y-%m-%d %H:%M}")
    for k in range(4):
        if git("push").returncode == 0: return True
        git("pull", "--rebase"); time.sleep(3 + 3 * k)
    print("push failed", flush=True); return False


def selftest():
    import tempfile
    def doc(start="2026-07-01", profit="<x:ProfitLossForPeriod contextRef='OneD'>9</x:ProfitLossForPeriod>"):
        return (f"<r xmlns:x='u' xmlns:i='i'><i:context id='OneD'><i:period><i:startDate>{start}</i:startDate><i:endDate>2026-09-30</i:endDate></i:period></i:context>"
                "<x:Symbol contextRef='OneD'>J&amp;KBANK</x:Symbol><x:DateOfEndOfReportingPeriod contextRef='OneD'>2026-09-30</x:DateOfEndOfReportingPeriod>"
                "<x:NatureOfReportStandaloneConsolidated contextRef='OneD'>Consolidated</x:NatureOfReportStandaloneConsolidated>"
                f"<x:RevenueFromOperations contextRef='OneD'>100</x:RevenueFromOperations>{profit}</r>").encode()
    when = f"{now():%d-%b-%Y} 11:25:06"; L = lambda n: HOSTS[0] + f"corporate/xbrl/{n}.xml"
    feed = lambda *n: "".join(f"<item><link>{L(k)}</link><pubDate>{when}</pubDate></item>" for k in n).encode()
    st = dict(feed=feed("a", "b", "h"), down={"b"}, cut=set())
    def fetch(u):
        n = key(u)[:-4]
        if u == FEED: return st["feed"]
        if n in st["down"]: raise OSError("down")
        return doc()[:-40] if n in st["cut"] else doc("2026-04-01") if n == "h" else doc()
    with tempfile.TemporaryDirectory() as t:
        D = Path(t); a = look(D, fetch); f = next(D.glob("results_*.csv")); r = rows(f)[0]
        st["down"] = set(); st["feed"] = feed("a", "h"); b = look(D, fetch); c = look(D, fetch)
        st["cut"] = {"c"}; st["feed"] = feed("c", "d"); d = look(D, fetch); st["cut"] = set(); e = look(D, fetch)
        st["feed"] = b"<html>busy</html>"
        try: look(D, fetch); empty = False
        except ValueError: empty = True
        T = [("figures and symbol", (r["symbol"], r["net_profit"], r["revenue"], r["basis"], r["period_days"]) == ("J&KBANK", "9.0", "100.0", "consolidated", "92")),
             ("half year goes to other.txt", (D / "other.txt").read_text() == "h.xml\n"), ("failed filing waits", a == (3, 1, 1, False)),
             ("it is read later, even when it has left the feed", b == (2, 1, 0, False)), ("nothing twice", c == (2, 0, 0, False)),
             ("whole feed new = gap", d == (2, 1, 1, True) and len(rows(D / "gaps.csv")) == 1), ("cut-off file is read again", e == (2, 1, 0, False)),
             ("four filings, four rows", len(rows(f)) == 4 and len({x["xbrl_url"] for x in rows(f)}) == 4), ("no feed = error", empty)]
    try: get("https://example.com/x"); T.append(("other hosts refused", False))
    except ValueError: T.append(("other hosts refused", True))
    T.append(("busy weeks", busy(dt.date(2027, 1, 20)) and not busy(dt.date(2026, 12, 24))))
    T.append(("off season: one look, 12 minutes when refused", plan(False, True, 0, 0, 0) == (0, False) and plan(False, True, 0, 1, 0) == (12, False) and plan(False, True, 0, 4, 12) == (12, True)))
    T.append(("results season: a refused machine stops after 12 minutes", plan(True, True, 0, 0, 0) == (170, False) and plan(True, True, 0, 5, 5) == (170, False) and plan(True, True, 0, 12, 12) == (170, True)))
    with tempfile.TemporaryDirectory() as t:
        D = Path(t); x = hours_since_good(D); (D / "status.json").write_text(json.dumps(dict(last_look=f"{now() - dt.timedelta(hours=3):%Y-%m-%d %H:%M}")))
        T.append(("hours since the last good look", x > 12 and 2.9 < hours_since_good(D) < 3.1))
    for n, ok in T: print("PASS" if ok else "FAIL", n)
    print(f"{sum(ok for _, ok in T)}/{len(T)}"); return all(ok for _, ok in T)


def main():
    a = argparse.ArgumentParser(); a.add_argument("--minutes", type=float, default=0); a.add_argument("--auto", action="store_true")
    a.add_argument("--push", action="store_true"); a.add_argument("--selftest", action="store_true"); a = a.parse_args()
    if a.selftest: sys.exit(0 if selftest() else 1)
    data = Path(__file__).resolve().parent / "data"; begin = ok = time.time(); good = bad = streak = 0
    while True:
        try: n, saved, left, gap = look(data); good += 1; streak = 0; ok = time.time(); print(f"{now():%H:%M} feed {n}, saved {saved}, waiting {left}{', GAP' if gap else ''}", flush=True)
        except Exception as e: bad += 1; streak += 1; print(f"{now():%H:%M} feed not read: {type(e).__name__} {str(e)[:100]}", flush=True)
        wait = 60 if busy(now()) else 240      # on result days more than 20 filings can arrive within minutes
        go_on, stop = plan(busy(now()), a.auto, a.minutes, streak, (time.time() - ok) / 60)
        last = stop or time.time() + wait > begin + 60 * go_on + 5
        if a.push and good and not push(data, force=last) and last: sys.exit(1)
        if last: break
        time.sleep(wait)
    if good: sys.exit(0)
    age = hours_since_good(data)      # one refused machine is only a warning; a failure means nothing was read for 12 hours
    print(f"::{'error' if age > 12 else 'warning'}::NSE gave no answer to this machine; last good look {age:.1f} hours ago", flush=True)
    sys.exit(1 if age > 12 else 0)


if __name__ == "__main__": main()
