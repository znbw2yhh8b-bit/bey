#!/usr/bin/env python3
"""BEY Fare Tracker collector: fetch fares, store in SQLite, export JSON, alert via Telegram.
Env: APIFY_TOKEN, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID. Set MOCK=1 to test with fake prices."""
import json, os, random, sqlite3, statistics, sys, urllib.parse, urllib.request
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(ROOT, "config.json")))
DB = os.path.join(ROOT, "fares.db")
OUT = os.path.join(ROOT, "data.json")
TODAY = date.today()


def due_today(days_out):
    """Tiered schedule: weekly >180d, every 3 days 90-180d, daily <90d."""
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch" or os.environ.get("FORCE"):
        return True
    if days_out > 180:
        return TODAY.weekday() == 0
    if days_out > 90:
        return TODAY.toordinal() % 3 == 0
    return True


def find_prices(node, found):
    """Defensively walk the actor's JSON and collect (price, airline, stops)."""
    if isinstance(node, dict):
        p = node.get("price")
        total = p.get("grandTotal") or p.get("total") if isinstance(p, dict) else p if isinstance(p, (int, float, str)) else None
        if total is not None:
            try:
                itins = node.get("itineraries") or []
                stops = max((len(i.get("segments", [])) - 1 for i in itins), default=0)
                airline = (node.get("validatingAirlineCodes") or [node.get("airline", "")])[0]
                found.append((float(str(total).replace(",", "")), airline or "", max(stops, 0)))
            except (ValueError, TypeError):
                pass
        for v in node.values():
            find_prices(v, found)
    elif isinstance(node, list):
        for v in node:
            find_prices(v, found)


def num(v):
    """Turn 123, '123.4', or '\u20ac123' into a float, else None."""
    import re
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"\d[\d,.]*", str(v or ""))
    try:
        return float(m.group().replace(",", "")) if m else None
    except ValueError:
        return None


def fetch_free(dep, ret):
    """Free provider: fast-flights (Google Flights scraper, no key)."""
    try:
        from fast_flights import FlightQuery, Passengers, create_query, get_flights
    except ImportError:
        import subprocess
        subprocess.run([sys.executable, "-m", "pip", "uninstall", "-y", "fast-flights"], check=False)
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "faster-flights"], check=False)
        from fast_flights import FlightQuery, Passengers, create_query, get_flights
    q = create_query(
        flights=[FlightQuery(date=dep, from_airport=CFG["origin_airports"], to_airport=CFG["destination"]),
                 FlightQuery(date=ret, from_airport=CFG["destination"], to_airport=CFG["origin_airports"])],
        trip="round-trip", passengers=Passengers(adults=CFG["adults"]),
        language="en-US", currency=CFG["currency"])
    res = get_flights(q)
    best = None
    for f in list(res):
        price, stops = num(getattr(f, "price", None)), getattr(f, "stops", 0) or 0
        if price and price > 20 and stops <= CFG["max_stops"]:
            air = getattr(f, "airlines", "") or ""
            air = ", ".join(air) if isinstance(air, (list, tuple)) else str(air)
            if best is None or price < best[0]:
                best = (price, air[:40], int(stops))
    return best


def fetch(dep, ret):
    if os.environ.get("MOCK"):
        return round(random.uniform(180, 520), 2), "AF", random.choice([0, 0, 1])
    if CFG.get("provider", "fast_flights") == "fast_flights":
        return fetch_free(dep, ret)
    url = "https://api.apify.com/v2/acts/%s/run-sync-get-dataset-items?token=%s" % (
        CFG["apify_actor"], os.environ["APIFY_TOKEN"])
    body = {"endpoint": "flight-offers", "originLocationCode": CFG["origin"],
            "destinationLocationCode": CFG["destination"], "departureDate": dep,
            "returnDate": ret, "adults": CFG["adults"], "currencyCode": CFG["currency"], "max": 20}
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        data = json.load(r)
    found = []
    find_prices(data, found)
    found = [f for f in found if f[2] <= CFG["max_stops"] and f[0] > 20]
    return min(found) if found else None


def telegram(text):
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (tok and chat):
        print("[telegram skipped]", text)
        return
    data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
    urllib.request.urlopen("https://api.telegram.org/bot%s/sendMessage" % tok, data, timeout=30)


ERRORS = []


def main():
    db = sqlite3.connect(DB)
    db.execute("""CREATE TABLE IF NOT EXISTS fares(obs_date TEXT, win TEXT, depart TEXT, ret TEXT,
        days_before INTEGER, price REAL, airline TEXT, stops INTEGER,
        PRIMARY KEY(obs_date, depart, ret))""")
    alerts = []
    for win, dates in CFG["windows"].items():
        for target in dates:
            t = date.fromisoformat(target)
            days_out = (t - TODAY).days
            if days_out < 1 or not due_today(days_out):
                continue
            prev = db.execute("SELECT MIN(price) FROM fares WHERE win=? AND substr(depart,1,4)=?",
                              (win, target[:4])).fetchone()[0]
            todays = []
            for off in CFG["sample_offsets"]:
                dep = t + timedelta(days=off)
                ret = dep + timedelta(days=CFG["stay_days"])
                try:
                    res = fetch(dep.isoformat(), ret.isoformat())
                except Exception as e:
                    import traceback
                    traceback.print_exc()
                    ERRORS.append("%s %s: %s: %s" % (win, dep, type(e).__name__, str(e)[:200]))
                    continue
                if not res:
                    ERRORS.append("%s %s: no fares found in response" % (win, dep))
                    continue
                price, airline, stops = res
                db.execute("INSERT OR REPLACE INTO fares VALUES(?,?,?,?,?,?,?,?)",
                           (TODAY.isoformat(), win, dep.isoformat(), ret.isoformat(),
                            (dep - TODAY).days, price, airline, stops))
                todays.append(price)
            db.commit()
            if todays:
                low = min(todays)
                if prev is None:
                    pass
                elif low < prev:
                    alerts.append("New low for %s (%s): %.0f EUR (was %.0f)" % (win, target, low, prev))
                elif low <= prev * (1 - CFG["alert_drop_pct"] / 100):
                    alerts.append("%s fare down %d%%: %.0f EUR" % (win, CFG["alert_drop_pct"], low))
    rows = db.execute("SELECT obs_date,win,depart,days_before,price,airline,stops FROM fares ORDER BY obs_date").fetchall()
    json.dump({"updated": TODAY.isoformat(), "rows": rows, "errors": ERRORS[:5]}, open(OUT, "w"))
    for a in alerts:
        telegram("BEY tracker: " + a)
    if TODAY.weekday() == 6 and rows:  # Sunday summary
        lines = []
        for win in CFG["windows"]:
            p = [r[4] for r in rows if r[1] == win]
            if p:
                lines.append("%s: now %.0f, best %.0f, median %.0f" % (win, p[-1], min(p), statistics.median(p)))
        telegram("Weekly summary\n" + "\n".join(lines))
    print("done;", len(alerts), "alerts;", len(rows), "rows")


if __name__ == "__main__":
    main()
