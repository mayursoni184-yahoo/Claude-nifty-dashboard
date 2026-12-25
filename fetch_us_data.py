"""
fetch_us_data.py
-----------------
Needs:  pip install -U yfinance pandas        (update yfinance - older versions break more often)

TWO OUTPUT FILES, because Yahoo treats the two kinds of data very differently:
  us_data.json          5 years of daily prices + volume for each stock, plus SPY and ^VIX.
                        Works everywhere, including GitHub's servers. (~35-45 MB for the full S&P 500)
  us_fundamentals.json  market cap, margins, returns, debt, growth, analyst targets, earnings dates.
                        Small (<1 MB). Yahoo often refuses these requests from cloud servers
                        ("HTTP 401 Invalid Crumb"), so refresh it from YOUR OWN computer.

COMMANDS
    python fetch_us_data.py                          everything (prices + fundamentals); ~30-40 min
    python fetch_us_data.py --limit 25               quick trial on the first 25 stocks
    python fetch_us_data.py --fundamentals-only      only fundamentals, ~5-8 min  <- run this on your PC, then
                                                     upload us_fundamentals.json next to the dashboard
    python fetch_us_data.py --prices-only            only prices (fast; what the GitHub job uses)
    python fetch_us_data.py --fundamentals-only --if-older-than-days 7     skip if the file is already fresh
    python fetch_us_data.py --csv my_list.csv        your own list (Symbol column; Name, Sector optional)
    python fetch_us_data.py --symbols AAPL,MSFT      explicit list

If Yahoo refuses the fundamentals requests the script says so after a handful of tries, stops asking, keeps
any existing us_fundamentals.json untouched, and tells you what to do. Stocks whose fundamentals fail
individually reuse their previous values (marked stale) rather than disappearing.

NOTES
  * Prices are split- and dividend-adjusted, so returns are total returns; SPY (also total return) is the benchmark.
  * Fundamentals are a CURRENT snapshot, so the dashboard's backtest cannot use them (look-ahead) and says so.
  * If the Wikipedia download is blocked, a built-in list of ~120 large US companies is used instead.
"""
import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser

GICS_SECTORS = {
    "Information Technology", "Health Care", "Financials", "Consumer Discretionary", "Communication Services",
    "Industrials", "Consumer Staples", "Energy", "Utilities", "Real Estate", "Materials",
}

# Fallback if Wikipedia can't be reached: (symbol, name, GICS sector). Approximate and slightly stale by nature;
# a ticker that Yahoo no longer recognises is simply skipped.
FALLBACK = [
    ("AAPL","Apple","Information Technology"),("MSFT","Microsoft","Information Technology"),("NVDA","NVIDIA","Information Technology"),
    ("AVGO","Broadcom","Information Technology"),("ORCL","Oracle","Information Technology"),("CRM","Salesforce","Information Technology"),
    ("AMD","Advanced Micro Devices","Information Technology"),("ADBE","Adobe","Information Technology"),("CSCO","Cisco","Information Technology"),
    ("ACN","Accenture","Information Technology"),("IBM","IBM","Information Technology"),("INTU","Intuit","Information Technology"),
    ("QCOM","Qualcomm","Information Technology"),("TXN","Texas Instruments","Information Technology"),("NOW","ServiceNow","Information Technology"),
    ("AMAT","Applied Materials","Information Technology"),("PANW","Palo Alto Networks","Information Technology"),("ADI","Analog Devices","Information Technology"),
    ("KLAC","KLA","Information Technology"),("LRCX","Lam Research","Information Technology"),("MU","Micron","Information Technology"),
    ("SNPS","Synopsys","Information Technology"),("CDNS","Cadence Design","Information Technology"),("ANET","Arista Networks","Information Technology"),
    ("GOOGL","Alphabet","Communication Services"),("META","Meta Platforms","Communication Services"),("NFLX","Netflix","Communication Services"),
    ("DIS","Walt Disney","Communication Services"),("VZ","Verizon","Communication Services"),("T","AT&T","Communication Services"),
    ("CMCSA","Comcast","Communication Services"),("TMUS","T-Mobile US","Communication Services"),
    ("AMZN","Amazon","Consumer Discretionary"),("TSLA","Tesla","Consumer Discretionary"),("HD","Home Depot","Consumer Discretionary"),
    ("MCD","McDonald's","Consumer Discretionary"),("LOW","Lowe's","Consumer Discretionary"),("BKNG","Booking Holdings","Consumer Discretionary"),
    ("TJX","TJX Companies","Consumer Discretionary"),("SBUX","Starbucks","Consumer Discretionary"),("NKE","Nike","Consumer Discretionary"),
    ("CMG","Chipotle","Consumer Discretionary"),("ORLY","O'Reilly Automotive","Consumer Discretionary"),("MAR","Marriott","Consumer Discretionary"),
    ("WMT","Walmart","Consumer Staples"),("PG","Procter & Gamble","Consumer Staples"),("COST","Costco","Consumer Staples"),
    ("KO","Coca-Cola","Consumer Staples"),("PEP","PepsiCo","Consumer Staples"),("PM","Philip Morris","Consumer Staples"),
    ("MDLZ","Mondelez","Consumer Staples"),("MO","Altria","Consumer Staples"),("CL","Colgate-Palmolive","Consumer Staples"),("TGT","Target","Consumer Staples"),
    ("LLY","Eli Lilly","Health Care"),("UNH","UnitedHealth","Health Care"),("JNJ","Johnson & Johnson","Health Care"),("ABBV","AbbVie","Health Care"),
    ("MRK","Merck","Health Care"),("TMO","Thermo Fisher","Health Care"),("ABT","Abbott","Health Care"),("AMGN","Amgen","Health Care"),
    ("PFE","Pfizer","Health Care"),("DHR","Danaher","Health Care"),("ISRG","Intuitive Surgical","Health Care"),("ELV","Elevance Health","Health Care"),
    ("SYK","Stryker","Health Care"),("VRTX","Vertex","Health Care"),("BSX","Boston Scientific","Health Care"),("MDT","Medtronic","Health Care"),
    ("GILD","Gilead","Health Care"),("REGN","Regeneron","Health Care"),("BMY","Bristol-Myers Squibb","Health Care"),("CVS","CVS Health","Health Care"),
    ("CI","Cigna","Health Care"),("ZTS","Zoetis","Health Care"),
    ("BRK-B","Berkshire Hathaway","Financials"),("JPM","JPMorgan Chase","Financials"),("V","Visa","Financials"),("MA","Mastercard","Financials"),
    ("BAC","Bank of America","Financials"),("WFC","Wells Fargo","Financials"),("GS","Goldman Sachs","Financials"),("MS","Morgan Stanley","Financials"),
    ("SPGI","S&P Global","Financials"),("AXP","American Express","Financials"),("PGR","Progressive","Financials"),("BLK","BlackRock","Financials"),
    ("SCHW","Charles Schwab","Financials"),("C","Citigroup","Financials"),("MMC","Marsh & McLennan","Financials"),("CB","Chubb","Financials"),
    ("ICE","Intercontinental Exchange","Financials"),("CME","CME Group","Financials"),
    ("GE","GE Aerospace","Industrials"),("CAT","Caterpillar","Industrials"),("UNP","Union Pacific","Industrials"),("RTX","RTX","Industrials"),
    ("HON","Honeywell","Industrials"),("ETN","Eaton","Industrials"),("LMT","Lockheed Martin","Industrials"),("ADP","ADP","Industrials"),
    ("DE","Deere","Industrials"),("UPS","UPS","Industrials"),("BA","Boeing","Industrials"),("UBER","Uber","Industrials"),("WM","Waste Management","Industrials"),
    ("ITW","Illinois Tool Works","Industrials"),
    ("XOM","Exxon Mobil","Energy"),("CVX","Chevron","Energy"),("COP","ConocoPhillips","Energy"),("EOG","EOG Resources","Energy"),("SLB","Schlumberger","Energy"),
    ("NEE","NextEra Energy","Utilities"),("SO","Southern Company","Utilities"),("DUK","Duke Energy","Utilities"),
    ("PLD","Prologis","Real Estate"),("AMT","American Tower","Real Estate"),("EQIX","Equinix","Real Estate"),
    ("LIN","Linde","Materials"),("SHW","Sherwin-Williams","Materials"),("APD","Air Products","Materials"),("FCX","Freeport-McMoRan","Materials"),("ECL","Ecolab","Materials"),
]

WIKI_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
TICKER_RE = re.compile(r"^[A-Z]{1,5}([.\-][A-Z]{1,2})?$")
LAST_ERROR = {}


class _RowParser(HTMLParser):
    """Collects the text of every <td> in every <tr> (structure-light so a small page change doesn't break it)."""
    def __init__(self):
        super().__init__()
        self.rows, self._row, self._cell, self._in_td = [], None, [], False

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag == "td" and self._row is not None:
            self._in_td, self._cell = True, []

    def handle_endtag(self, tag):
        if tag == "td" and self._in_td:
            self._in_td = False
            if self._row is not None:
                self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._in_td:
            self._cell.append(data)


def parse_sp500_html(html):
    """-> [(symbol, name, gics_sector)] from the Wikipedia constituents table."""
    p = _RowParser()
    p.feed(html)
    out, seen = [], set()
    for cells in p.rows:
        if len(cells) < 4:
            continue
        sym = cells[0].strip().replace(".", "-")
        sector = next((c for c in cells[1:6] if c in GICS_SECTORS), None)
        if sector and TICKER_RE.match(sym) and sym not in seen:
            seen.add(sym)
            out.append((sym, cells[1], sector))
    return out


def download_sp500():
    try:
        req = urllib.request.Request(WIKI_URL, headers={"User-Agent": "Mozilla/5.0 (research script)"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            rows = parse_sp500_html(resp.read().decode("utf-8", errors="ignore"))
        return rows if len(rows) >= 400 else None
    except Exception as e:
        print(f"  (could not download the S&P 500 list: {e})")
        return None


def load_csv(path):
    out = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        cols = {c.lower(): c for c in (r.fieldnames or [])}
        sc = cols.get("symbol") or cols.get("ticker") or (r.fieldnames or [None])[0]
        nc, gc = cols.get("name") or cols.get("security"), cols.get("sector") or cols.get("gics sector")
        for row in r:
            if row.get(sc):
                out.append((row[sc].strip().upper().replace(".", "-"), (row.get(nc) or "").strip(), (row.get(gc) or "").strip()))
    return out


def get_universe(args):
    if args.symbols:
        return [(s.strip().upper().replace(".", "-"), "", "") for s in args.symbols.split(",") if s.strip()]
    if args.csv:
        return load_csv(args.csv)
    print("Downloading the S&P 500 list from Wikipedia ...")
    rows = download_sp500()
    if rows:
        print(f"  got {len(rows)} constituents")
        return rows
    print(f"  falling back to the built-in list of {len(FALLBACK)} large companies "
          "(use --csv with your own list for a different universe)")
    return list(FALLBACK)


def _iso(ts):
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d") if ts else None
    except Exception:
        return None


def fetch_prices(yf, ticker, period, retries=3, retry_empty=False):
    t = yf.Ticker(ticker)
    for attempt in range(retries):
        try:
            df = t.history(period=period, interval="1d")
            if df.empty:
                LAST_ERROR[ticker] = "Yahoo returned no data"
                if retry_empty and attempt < retries - 1:
                    time.sleep(2 * (attempt + 1))
                    continue
                return None, t
            df = df.dropna(subset=["Open", "High", "Low", "Close"])
            return {
                "dates": [d.strftime("%Y-%m-%d") for d in df.index],
                "open": [round(float(v), 2) for v in df["Open"]],
                "high": [round(float(v), 2) for v in df["High"]],
                "low": [round(float(v), 2) for v in df["Low"]],
                "close": [round(float(v), 2) for v in df["Close"]],
                "volume": [int(v) for v in df["Volume"]],
            }, t
        except Exception as e:
            LAST_ERROR[ticker] = str(e)[:120]
            if attempt == retries - 1:
                print(f"  x {ticker}: {e}")
                return None, t
            time.sleep(2 * (attempt + 1))
    return None, t

FUND_KEYS = ["trailingPE", "forwardPE", "priceToBook", "pegRatio", "returnOnEquity", "returnOnAssets", "profitMargins",
             "operatingMargins", "grossMargins", "debtToEquity", "currentRatio", "revenueGrowth", "earningsGrowth",
             "freeCashflow", "operatingCashflow", "totalRevenue", "totalCash", "totalDebt", "beta",
             "targetMeanPrice", "recommendationMean", "numberOfAnalystOpinions"]

INFO = {"ok": 0, "fail": 0, "blocked": False, "last_error": ""}
ABORT_AFTER = 12     # this many fundamentals requests in a row with zero successes => Yahoo is refusing us


def fetch_fundamentals(t, sym, last_price=None):
    """-> fundamentals record, or None. Never raises. Stops trying once Yahoo is clearly refusing."""
    info, err = {}, ""
    for attempt in range(0 if INFO["blocked"] else 2):
        try:
            info = t.get_info() or {}
            if info and (info.get("marketCap") or info.get("returnOnEquity") is not None or info.get("longName")):
                break
            err, info = "Yahoo returned an empty record", {}
        except Exception as e:
            err, info = str(e)[:140], {}
        time.sleep(1.5)
    if info:
        INFO["ok"] += 1
        mc = info.get("marketCap")
        px = info.get("currentPrice") or info.get("regularMarketPrice") or info.get("previousClose") or last_price
        fund = {k: info.get(k) for k in FUND_KEYS}
        fund["sector"], fund["industry"] = info.get("sector"), info.get("industry")
        return {
            "name": info.get("longName") or info.get("shortName"),
            "marketCapB": round(mc / 1e9, 2) if mc else None,
            "mcapPrice": round(float(px), 2) if px else None,
            "exchange": info.get("fullExchangeName") or info.get("exchange"),
            "fundamentals": fund,
            "events": {
                "earnings": sorted({d for d in (_iso(info.get("earningsTimestamp")), _iso(info.get("earningsTimestampStart")),
                                                _iso(info.get("earningsTimestampEnd"))) if d}),
                "exDividend": _iso(info.get("exDividendDate")),
            },
        }
    if not INFO["blocked"]:
        INFO["fail"] += 1
        INFO["last_error"] = err or INFO["last_error"]
    # partial fallback: market cap alone (a different Yahoo endpoint that usually needs no crumb)
    rec = None
    try:
        fi = t.fast_info
        mc, px = getattr(fi, "market_cap", None), getattr(fi, "last_price", None)
        if mc:
            rec = {"name": None, "marketCapB": round(float(mc) / 1e9, 2), "mcapPrice": round(float(px), 2) if px else last_price,
                   "exchange": None, "fundamentals": {}, "events": {}, "partial": True}
    except Exception:
        pass
    if INFO["ok"] == 0 and INFO["fail"] >= ABORT_AFTER and not INFO["blocked"]:
        INFO["blocked"] = True
        print("\n" + "!" * 78)
        print(f"Yahoo is refusing the fundamentals requests ({INFO['last_error'] or 'no data'}).")
        print("This is common on cloud servers (e.g. GitHub Actions) and sometimes on shared networks.")
        print("The script will stop asking and carry on with prices only. To get fundamentals:")
        print("  * run  python fetch_us_data.py --fundamentals-only  on your own computer, and")
        print("  * make sure yfinance is current:  pip install -U yfinance")
        print("!" * 78 + "\n")
    return rec


def fetch_stock_prices(yf, sym, name, gics, period):
    res, t = fetch_prices(yf, sym, period)
    if not res:
        return None, t
    res["name"], res["gicsSector"] = name or None, gics or None
    return res, t


CONTEXT = [("_SPY", "SPY", "S&P 500 ETF (benchmark, total return)"), ("_VIX", "^VIX", "volatility index")]


def fetch_context(yf, period):
    status, data = {}, {}
    for key, tkr, label in CONTEXT:
        print(f"Fetching {tkr} ({label}) ...", end=" ", flush=True)
        res, _ = fetch_prices(yf, tkr, period, retries=5, retry_empty=True)
        if res:
            data[key] = res
            status[key] = {"ticker": tkr, "ok": True, "bars": len(res["dates"])}
            print(f"ok ({len(res['dates'])} sessions)")
        else:
            status[key] = {"ticker": tkr, "ok": False, "bars": 0, "error": LAST_ERROR.get(tkr, "unknown error")}
            print(f"FAILED ({LAST_ERROR.get(tkr, 'unknown error')})")
        time.sleep(0.3)
    return data, status


def load_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return None


def age_days(generated):
    try:
        return (datetime.now() - datetime.strptime(generated, "%Y-%m-%d %H:%M:%S")).total_seconds() / 86400
    except Exception:
        return None


def write_fundamentals(path, new, old, universe_syms):
    """merge new records over old ones (failed stocks keep their previous values, marked stale)."""
    out, reused = {}, 0
    for sym in universe_syms:
        if sym in new and new[sym].get("partial") and sym in old and not old[sym].get("partial"):
            rec = dict(old[sym]); rec["marketCapB"] = new[sym].get("marketCapB") or rec.get("marketCapB")
            rec["mcapPrice"] = new[sym].get("mcapPrice") or rec.get("mcapPrice"); rec["stale"] = True; out[sym] = rec; reused += 1
        elif sym in new:
            out[sym] = new[sym]
        elif sym in old:
            rec = dict(old[sym]); rec["stale"] = True; out[sym] = rec; reused += 1
    ok = len([k for k in out if not out[k].get("stale") and not out[k].get("partial")])
    partial = len([k for k in out if out[k].get("partial")])
    with open(path, "w") as f:
        json.dump({"kind": "us_fundamentals", "generated": time.strftime("%Y-%m-%d %H:%M:%S"), "data": out,
                   "stats": {"fresh": ok, "reused": reused, "marketCapOnly": partial, "total": len(universe_syms)}}, f)
    return ok, reused, partial


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", help="comma separated tickers")
    ap.add_argument("--csv", help="CSV with a Symbol column (Name, Sector optional)")
    ap.add_argument("--limit", type=int, help="only the first N stocks (quick trial)")
    ap.add_argument("--out", default="us_data.json", help="prices file")
    ap.add_argument("--fund-out", default="us_fundamentals.json", help="fundamentals file")
    ap.add_argument("--period", default="5y")
    ap.add_argument("--prices-only", action="store_true", help="skip fundamentals (fast; works on cloud servers)")
    ap.add_argument("--fundamentals-only", action="store_true", help="only fundamentals (~5-8 min); run on your own computer")
    ap.add_argument("--if-older-than-days", type=float, help="with --fundamentals-only: do nothing if the file is newer than this")
    args = ap.parse_args()
    try:
        import yfinance as yf
    except ImportError:
        print("Missing dependency. Run: pip install -U yfinance pandas")
        sys.exit(1)
    if args.prices_only and args.fundamentals_only:
        print("Choose either --prices-only or --fundamentals-only (or neither for both).")
        sys.exit(1)

    old_f = load_json(args.fund_out) or {}
    if args.fundamentals_only and args.if_older_than_days is not None and old_f.get("generated"):
        a = age_days(old_f["generated"])
        if a is not None and a < args.if_older_than_days:
            print(f"{args.fund_out} is only {a:.1f} days old (limit {args.if_older_than_days}); nothing to do.")
            return

    universe = get_universe(args)
    if args.limit:
        universe = universe[:args.limit]
    syms = [u[0] for u in universe]
    old_recs = old_f.get("data", {})

    # ---------------- fundamentals only ----------------
    if args.fundamentals_only:
        print(f"Fetching fundamentals for {len(universe)} stocks (no prices) ...")
        new = {}
        for i, (sym, name, gics) in enumerate(universe, 1):
            if INFO["blocked"]:
                break
            print(f"[{i}/{len(universe)}] {sym} ...", end=" ", flush=True)
            rec = fetch_fundamentals(yf.Ticker(sym), sym)
            if rec:
                rec["gicsSector"] = gics or None; rec["name"] = rec.get("name") or name or sym
                new[sym] = rec; print("ok" if not rec.get("partial") else "market cap only")
            else:
                print("failed")
            time.sleep(0.25)
        if INFO["blocked"] or INFO["ok"] == 0:
            print(f"\nNo fundamentals could be fetched, so {args.fund_out} was NOT changed.")
            sys.exit(2)
        ok, reused, partial = write_fundamentals(args.fund_out, new, old_recs, syms)
        print(f"\nSaved {args.fund_out}: {ok} fresh, {reused} reused from the previous file{f', {partial} market-cap-only' if partial else ''}, {len(syms)-ok-reused-partial} missing.")
        print("Put it next to us-picks-dashboard.html (on GitHub: Add file -> Upload files).")
        return

    # ---------------- prices (+ fundamentals unless --prices-only) ----------------
    data, status = fetch_context(yf, args.period)
    print(f"Fetching {len(universe)} stocks at period={args.period}"
          f"{'' if args.prices_only else ' (with fundamentals, so this is slow)'} ...")
    failed, new = [], {}
    for i, (sym, name, gics) in enumerate(universe, 1):
        print(f"[{i}/{len(universe)}] {sym} ...", end=" ", flush=True)
        res, t = fetch_stock_prices(yf, sym, name, gics, args.period)
        if not res:
            failed.append(sym); print("failed"); time.sleep(0.3); continue
        data[sym] = res
        note = ""
        if not args.prices_only:
            rec = fetch_fundamentals(t, sym, res["close"][-1])
            if rec:
                rec["gicsSector"] = gics or None; rec["name"] = rec.get("name") or name or sym; new[sym] = rec
                mc = rec.get("marketCapB"); note = f", mcap={'$'+format(mc, ',.1f')+'B' if mc else 'n/a'}"
            else:
                note = ", fundamentals unavailable"
        print(f"ok ({len(res['dates'])} sessions{note})")
        time.sleep(0.3)

    with open(args.out, "w") as f:
        json.dump({"kind": "us_prices", "generated": time.strftime("%Y-%m-%d %H:%M:%S"), "data": data, "context_status": status}, f)
    n_stocks = len([k for k in data if not k.startswith("_")])
    print(f"\nSaved {n_stocks}/{len(universe)} stocks (+ {len(data) - n_stocks} context series) to {args.out}")
    if failed:
        print(f"Price fetch failed ({len(failed)}): {', '.join(failed)}")
    bad = [v["ticker"] for v in status.values() if not v["ok"]]
    if bad:
        print("Context series that FAILED (the dashboard will be limited): " + ", ".join(bad) + " -- re-run in a few minutes.")
    if not args.prices_only:
        if new or INFO["ok"]:
            ok, reused, partial = write_fundamentals(args.fund_out, new, old_recs, [s for s in syms if s in data])
            print(f"Saved {args.fund_out}: {ok} fresh, {reused} reused from the previous file{f', {partial} market-cap-only (no quality data)' if partial else ''}.")
        else:
            print(f"\nNo fundamentals were fetched, so {args.fund_out} was left as it was"
                  f"{' (none exists yet)' if not old_recs else ''}. Without it the dashboard shows prices only:")
            print("  run  python fetch_us_data.py --fundamentals-only  from your own computer.")
    print("Now open us-picks-dashboard.html (serve it from the same folder, or use 'Load data file').")


if __name__ == "__main__":
    main()
