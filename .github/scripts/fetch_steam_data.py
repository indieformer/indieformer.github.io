#!/usr/bin/env python3
"""
Fetch copies sold for the game pages and write data/<game>.json, which the page
reads client-side.

data/ is public, so it holds only figures a page shows. Don't add wishlists or
other unpublished numbers here.

units is EXACT lifetime copies sold, GROSS (ignoring returns): summed from
GetDetailedSales `gross_units_sold` per app, backfilled from the launch date.
Uses the Steamworks/Pacific sales day. The backfill is capped per run and
resumes from the stored "unitsThrough" date.

Needs STEAM_FINANCIAL_KEY (a partner WebAPI key with the Sales Data permission).
"""
import os, sys, json, time, datetime, urllib.request, urllib.error
from zoneinfo import ZoneInfo

KEY      = os.environ.get("STEAM_FINANCIAL_KEY", "").strip()
DATA_DIR = os.environ.get("STEAM_DATA_DIR", "data")
PARTNER  = "https://partner.steam-api.com"
TIMEOUT  = 30
UNITS_CAP = 120         # max sales days per run (short history, one run covers it)
PACIFIC  = ZoneInfo("America/Los_Angeles")   # Steamworks closes the sales day on Pacific time
UA = {"User-Agent": "indieformer-stats (indieformer.com)"}

GAMES = {"scorchpot": 3966510}
# first sales day (store launch) per game — where the units backfill starts.
UNITS_START = {"scorchpot": "2026-08-20"}


def http_json(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=TIMEOUT) as r:
        return json.loads(r.read().decode("utf-8", "replace"))

def d(s):    return datetime.date.fromisoformat(s)
def ymd(dt): return dt.isoformat()


def gross_units_by_app(date_str):
    """{appid: gross_units_sold} (units IGNORING returns) for a Pacific sales date."""
    per, hwm = {}, 0
    for _ in range(1000):
        r = http_json(f"{PARTNER}/IPartnerFinancialsService/GetDetailedSales/v001/"
                      f"?key={KEY}&date={date_str}&highwatermark_id={hwm}").get("response", {})
        rows = r.get("results", []) or []
        for it in rows:
            aid = it.get("primary_appid")
            per[aid] = per.get(aid, 0) + int(it.get("gross_units_sold", 0) or 0)
        mx = r.get("max_id")
        if not rows or not mx or mx == hwm:
            break
        hwm = mx
        time.sleep(0.1)
    return per


def load(slug):
    path = os.path.join(DATA_DIR, f"{slug}.json")
    if os.path.exists(path):
        try:
            with open(path) as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def update_units(slug, appid, data, target):
    """Backfill EXACT gross units (ignore returns) from launch up to `target`."""
    if "units" not in data or "unitsThrough" not in data:
        s = UNITS_START.get(slug)
        start = d(s) if s else (target - datetime.timedelta(days=45))
        data["units"] = 0
        data["unitsThrough"] = ymd(start - datetime.timedelta(days=1))
        print(f"  units: backfilling gross from launch {start}")

    cur, total, processed = d(data["unitsThrough"]), int(data["units"]), 0
    while cur < target and processed < UNITS_CAP:
        day = cur + datetime.timedelta(days=1)
        try:
            per = gross_units_by_app(ymd(day))
        except Exception as e:
            print(f"  units: stop at {day} ({e})", file=sys.stderr)
            break
        total += int(per.get(appid, 0)); cur = day; processed += 1
        time.sleep(0.1)
    data["units"], data["unitsThrough"] = total, ymd(cur)
    print(f"  units: {total} through {cur} [{'caught up' if cur >= target else f'backfilling ({processed})'}]")


def main():
    if not KEY:
        print("no STEAM_FINANCIAL_KEY: nothing to fetch.", file=sys.stderr)
        return
    os.makedirs(DATA_DIR, exist_ok=True)
    target = datetime.datetime.now(PACIFIC).date() - datetime.timedelta(days=1)

    for slug, appid in GAMES.items():
        print(f"[{slug}] appid {appid}")
        data = {k: v for k, v in load(slug).items() if k in ("units", "unitsThrough")}
        update_units(slug, appid, data, target)
        with open(os.path.join(DATA_DIR, f"{slug}.json"), "w") as f:
            json.dump(data, f, indent=2); f.write("\n")
        print(f"  -> data/{slug}.json")


if __name__ == "__main__":
    main()
