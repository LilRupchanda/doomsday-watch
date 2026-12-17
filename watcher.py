#!/usr/bin/env python3
"""
Star Cineplex seat-availability watcher (v4) for Avengers: Doomsday

Question it answers: on the dates I care about, can I still get a seat?

Every 2 minutes it opens the film page on Dhaka time, reads every date from
FROM_DATE (default 20 Dec) to TO_DATE (default 14 days ahead), and sorts each
show into one of:
  open      the time button can be clicked: seats can still be booked
  sold out  the site marks it sold out / unavailable, or it disappears from
            the list before its start time (2 checks in a row)
  started   the show has begun (not counted either way)

Discord messages
  SEATS AVAILABLE  (push)    a date gets open shows, or a show opens up again
  ALL SOLD OUT     (push)    a date that had open shows has none left
  SELLING OUT      (silent)  some shows on a date sold out; lists what is still open
  BD RELEASE / WATCHER IS BLIND (push)
  A summary on the first run (push if anything is open) and a silent one daily.

The bot never opens the seat maps (/shows/), which robots.txt asks bots to
avoid, so "open" means bookable, not a count of seats left.

Run
  python watcher.py                 check every INTERVAL_MINUTES until stopped
  python watcher.py --once          one check
  python watcher.py --show          print what it reads now, send nothing
  python watcher.py --dry-run       one check, print messages instead of sending
  python watcher.py --test-discord  send one test message

Settings (environment or a .env file next to this script)
  DISCORD_BOT_TOKEN, DISCORD_USER_ID   your bot token and your own user ID
  DISCORD_WEBHOOK_URL   optional fallback channel webhook
  FROM_DATE             first date to watch, default 2026-12-20
  TO_DATE               last date, default: 14 days after today
  BRANCHES              optional, comma separated parts of branch names
  LOUD_SELLING_OUT      1 = push notifications for SELLING OUT too (default silent)
  INTERVAL_MINUTES      default 2 (measured start to start)
  FILM_SLUG, FILM_NAME  default avengers-doomsday / Avengers: Doomsday
  STATE_PATH            default state/state.json
  BOT_CONTACT           your email for the User-Agent
  CHROME_PATH           optional: use an installed Chrome
"""

import argparse
import json
import os
import random
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

DHAKA = timezone(timedelta(hours=6))
DISCORD_API = "https://discord.com/api/v10"
SUPPRESS_NOTIFICATIONS = 1 << 12
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
TIME_RE = re.compile(r"(\d{1,2}:\d{2})\s?([AP]M)\s*([0-9A-Za-z+]+)?", re.IGNORECASE)
PRICE_RE = re.compile(r"৳\s?[\d,]+")
UNAVAILABLE_RE = re.compile(r"\bsold\s*out\b|\bhouse\s*full\b|\bhousefull\b|\bfully\s+booked\b|\bunavailable\b",
                            re.IGNORECASE)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def load_dotenv(path=None):
    p = Path(path or Path(__file__).with_name(".env"))
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def cfg(name, default=""):
    return os.environ.get(name, default).strip() or default


def now_dhaka():
    return datetime.now(DHAKA)


def today():
    return now_dhaka().date()


def log(msg):
    print(f"[{now_dhaka():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def film_name():
    return cfg("FILM_NAME", "Avengers: Doomsday")


def film_url():
    base = cfg("BASE_URL", "https://starcineplex.com").rstrip("/")
    return f"{base}/movies/{cfg('FILM_SLUG', 'avengers-doomsday')}"


def date_range():
    """The dates to watch, as ISO strings, never before today."""
    start = max(date.fromisoformat(cfg("FROM_DATE", "2026-12-20")), today())
    end_s = cfg("TO_DATE")
    end = date.fromisoformat(end_s) if end_s else today() + timedelta(days=14)
    out, d = [], start
    while d <= end:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def tab_to_iso(label, ref=None):
    """'Tomorrow 18 Dec' -> '2026-12-18' (year chosen closest to today)."""
    ref = ref or today()
    m = re.search(r"(\d{1,2})\s*([A-Za-z]{3})", label or "")
    if not m or m.group(2).lower() not in MONTHS:
        return None
    day, mon = int(m.group(1)), MONTHS[m.group(2).lower()]
    opts = []
    for y in (ref.year - 1, ref.year, ref.year + 1):
        try:
            opts.append(date(y, mon, day))
        except ValueError:
            pass
    return min(opts, key=lambda d: abs((d - ref).days)).isoformat()


def nice_date(iso):
    return date.fromisoformat(iso).strftime("%a %d %b").replace(" 0", " ")


def short_branch(name):
    return (name or "").split(",")[0].strip() or name


def branch_allowed(branch):
    wanted = [b.strip().lower() for b in cfg("BRANCHES").split(",") if b.strip()]
    return not wanted or any(w in (branch or "").lower() for w in wanted)


def time_key(t):
    try:
        return datetime.strptime(t, "%I:%M %p").time()
    except ValueError:
        return datetime.min.time()


# ---------------------------------------------------------------------------
# Parsing (pure, tested without a browser)
# ---------------------------------------------------------------------------

def parse_show(raw):
    """raw = {'branch','hall','hall_info','label','text','disabled'} -> dict or None."""
    m = TIME_RE.search(raw.get("label") or raw.get("text") or "")
    if not m:
        return None
    t = f"{m.group(1)} {m.group(2).upper()}"
    fmt = (m.group(3) or "").upper()
    text = f"{raw.get('label', '')} {raw.get('text', '')}"
    price = PRICE_RE.search(text)
    if re.search(r"started", text, re.IGNORECASE):
        status = "started"
    elif UNAVAILABLE_RE.search(text.replace(raw.get("hall", ""), "")):
        status = "sold_out"
    elif raw.get("disabled"):
        status = "sold_out"
    else:
        status = "open"
    info = raw.get("hall_info", "")
    cap = re.search(r"(\d[\d,]*)\s*seats", info, re.IGNORECASE)
    kinds = [s.strip() for s in info.split("\n")
             if s.strip() and s.strip() != raw.get("hall") and "seats" not in s.lower()]
    return {
        "branch": raw.get("branch", ""), "hall": raw.get("hall", ""),
        "hall_type": kinds[0] if kinds else "",
        "capacity": int(cap.group(1).replace(",", "")) if cap else None,
        "time": t, "format": fmt,
        "price": price.group(0).replace(" ", "") if price else "",
        "status": status,
    }


def build_snapshot(raw_dates):
    """[{'iso','shows':[raw...]}] -> {iso: {key: show}}; dates that could not be
    read carry 'error' and are left out, so they never look empty."""
    snap = {}
    for d in raw_dates:
        if d.get("error"):
            continue
        shows = {}
        for raw in d.get("shows", []):
            s = parse_show(raw)
            if s:
                shows[f"{s['branch']}|{s['hall']}|{s['time']}|{s['format']}"] = s
        snap[d["iso"]] = shows
    return snap


STATUS_WORD = {"open": "", "sold_out": "SOLD OUT", "started": "started", "gone": "gone"}


def hall_label(s):
    extra = ", ".join(x for x in [s.get("hall_type"),
                                  f"{s['capacity']} seats" if s.get("capacity") else ""] if x)
    return f"{s['hall']} ({extra})" if extra else s["hall"]


def show_label(s):
    tail = s.get("price", "") if s["status"] == "open" else STATUS_WORD.get(s["status"], s["status"])
    return " ".join(x for x in [s["time"], s["format"], tail] if x)


def describe(shows, with_halls=True):
    """Lines grouped by branch, then hall, times in order."""
    by = {}
    for s in shows:
        hall = hall_label(s) if with_halls else s["hall"]
        by.setdefault(short_branch(s["branch"]), {}).setdefault(hall, []).append(s)
    lines = []
    for br in sorted(by):
        lines.append(f"**{br}**")
        for hall in sorted(by[br]):
            items = sorted(by[br][hall], key=lambda s: time_key(s["time"]))
            lines.append(f"– {hall}: " + " · ".join(show_label(s) for s in items))
    return lines


def plural(n, word, many=None):
    return f"{n} {word if n == 1 else (many or word + 's')}"


def tally(shows):
    """'9 open of 12 shows · 3 sold out · 4 branches'"""
    n_open = sum(1 for s in shows if s["status"] == "open")
    sold = sum(1 for s in shows if s["status"] in ("sold_out", "gone"))
    live = [s for s in shows if s["status"] != "started"]
    br = len({s["branch"] for s in shows if s["status"] == "open"})
    out = f"{n_open} open of {plural(len(live), 'show')}"
    if sold:
        out += f" · {sold} sold out"
    if n_open:
        out += f" · {plural(br, 'branch', 'branches')} open"
    return out


def show_dt(iso, t):
    try:
        return datetime.combine(date.fromisoformat(iso),
                                datetime.strptime(t, "%I:%M %p").time(), DHAKA)
    except ValueError:
        return None


def evaluate(prev, snap, first_run=False, now=None):
    """prev:  {iso: {key: {"status", "miss", "info"}}}   (from state)
    snap:  {iso: {key: show}}                         (this check; unread dates absent)
    Returns (alerts, new_prev). Alert = (kind, iso, shows, day_shows)."""
    now = now or now_dhaka()
    out = {iso: {k: dict(v) for k, v in d.items()} for iso, d in prev.items()}
    alerts = []
    for iso, cur_all in sorted(snap.items()):
        cur = {k: v for k, v in cur_all.items() if branch_allowed(v["branch"])}
        before = out.get(iso, {})
        had_open = any(v["status"] == "open" for v in before.values())
        opened, closed = [], []
        day = {}
        for k, show in cur.items():
            old = before.get(k, {}).get("status")
            if show["status"] == "open" and old != "open":
                opened.append(show)
            if show["status"] == "sold_out" and old == "open":
                closed.append(show)
            day[k] = {"status": show["status"], "miss": 0, "info": show}
        # shows that vanished: after 2 missing checks, a future show counts as sold out
        for k, rec in before.items():
            if k in cur:
                continue
            rec = dict(rec, miss=rec.get("miss", 0) + 1)
            info = rec["info"]
            when = show_dt(iso, info["time"])
            if rec["miss"] >= 2 and rec["status"] == "open" and when and when > now:
                rec["status"] = "gone"
                closed.append(dict(info, status="gone"))
            day[k] = rec
        out[iso] = day
        if first_run:
            continue
        day_shows = [dict(r["info"], status=r["status"]) for r in day.values()]
        has_open = any(r["status"] == "open" for r in day.values())
        if opened:
            alerts.append(("SEATS AVAILABLE", iso, opened, day_shows))
        if had_open and not has_open and any(r["status"] in ("sold_out", "gone") for r in day.values()):
            alerts.append(("ALL SOLD OUT", iso, closed, day_shows))
        elif closed and has_open:
            alerts.append(("SELLING OUT", iso, closed, day_shows))
    return alerts, out


def format_alert(kind, iso, shows, day_shows):
    url = film_url() + "#showtimes"
    head = f"**{kind}: {film_name()} · {nice_date(iso)}**"
    if kind == "SEATS AVAILABLE":
        body = [f"{plural(len(shows), 'show')} open now. Whole day: {tally(day_shows)}", *describe(shows)]
    elif kind == "SELLING OUT":
        still = [s for s in day_shows if s["status"] == "open"]
        body = [f"{plural(len(shows), 'show')} just sold out. Still open: {len(still)}",
                *describe(still, with_halls=False)]
    else:  # ALL SOLD OUT
        body = ["No open shows left on this date. You'll hear if any open up again."]
    return "\n".join([head, *body, f"Book: {url}"])


def summary_lines(snap, dates):
    lines = []
    for iso in dates:
        if iso not in snap:
            lines.append(f"{nice_date(iso)}: could not read")
            continue
        shows = [s for s in snap[iso].values() if branch_allowed(s["branch"])]
        if not shows:
            lines.append(f"{nice_date(iso)}: no shows listed yet")
        elif any(s["status"] == "open" for s in shows):
            lines.append(f"✅ {nice_date(iso)}: {tally(shows)}")
        elif all(s["status"] == "started" for s in shows):
            lines.append(f"{nice_date(iso)}: all shows started")
        else:
            lines.append(f"❌ {nice_date(iso)}: all sold out")
    return lines


def chunk(text, limit=1900):
    out, cur = [], ""
    for line in text.split("\n"):
        if cur and len(cur) + len(line) + 1 > limit:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{line}" if cur else line
    if cur:
        out.append(cur)
    return out


# ---------------------------------------------------------------------------
# Browser
# ---------------------------------------------------------------------------

EXTRACT_JS = r"""
() => {
  const root = document.querySelector('#showtimes') || document.body;
  const text = root.innerText || '';
  const shows = [];
  root.querySelectorAll('[role="list"][aria-label]').forEach(list => {
    const label = list.getAttribute('aria-label') || '';
    const cut = label.indexOf(', ');
    const hall = cut >= 0 ? label.slice(0, cut) : label;
    let branch = cut >= 0 ? label.slice(cut + 2) : '';
    let el = list;
    for (let i = 0; i < 8 && el; i++) {
      el = el.parentElement;
      const h3 = el && el.querySelector('h3');
      if (h3) { branch = h3.innerText.trim(); break; }
    }
    const li = list.closest('li');
    let hallInfo = '';
    if (li) {
      const first = [...li.children].find(c => c !== list && !c.contains(list));
      if (first) {
        // one line per leaf element: "Hall 1", "Premium", "248 seats"
        const leaves = [...first.querySelectorAll('*')].filter(e => !e.children.length && e.textContent.trim());
        hallInfo = (leaves.length ? leaves.map(e => e.textContent.trim()) : [first.innerText]).join('\n');
      }
    }
    list.querySelectorAll('[role="listitem"]').forEach(b => {
      shows.push({branch, hall, hall_info: hallInfo,
                  label: b.getAttribute('aria-label') || '',
                  text: b.innerText || '',
                  disabled: b.disabled || b.getAttribute('aria-disabled') === 'true'});
    });
  });
  return {empty: /no shows at/i.test(text), shows};
}
"""

FACTS_JS = r"""
() => {
  const body = document.body.innerText || '';
  const m = body.match(/BD release\s*\n?\s*([^\n]+)/i);
  const h1 = document.querySelector('h1');
  const at = h1 ? body.indexOf(h1.innerText) : -1;
  const top = at > 0 ? body.slice(0, at) : '';
  const tail = top.split('\n').map(s => s.trim()).filter(Boolean).slice(-2).join(' ').toLowerCase();
  const label = tail.includes('coming soon') ? 'Coming Soon' : tail.includes('now showing') ? 'Now Showing' : '';
  return {title: document.title, bd_release: m ? m[1].trim() : '', label};
}
"""

# Set the hidden calendar input the way a person's pick would (works with React).
PICK_JS = r"""
(iso) => {
  const el = document.querySelector('input[type="date"][aria-label="Pick a custom date"]')
          || document.querySelector('#showtimes input[type="date"]');
  if (!el) return 'no-input';
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  setter.call(el, iso);
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  return 'ok';
}
"""

PICKED_JS = r"""
(iso) => {
  const el = document.querySelector('input[type="date"][aria-label="Pick a custom date"]')
          || document.querySelector('#showtimes input[type="date"]');
  if (!el || el.value !== iso) return false;
  const tabs = [...document.querySelectorAll('[role="tablist"][aria-label="Select date"] button[role="tab"]')];
  return !tabs.some(t => t.getAttribute('aria-selected') === 'true');
}
"""


def user_agent():
    return cfg("BOT_USER_AGENT", f"release-watch-bot/4.0 ({cfg('BOT_CONTACT', 'personal use')})")


def read_shows(page, min_wait=2.5, max_wait=12):
    """Wait until the show list stops changing, then read it."""
    time.sleep(min_wait)
    deadline, last = time.time() + max_wait, None
    while True:
        data = page.evaluate(EXTRACT_JS)
        sig = json.dumps(data, sort_keys=True)
        if (sig == last and (data["empty"] or data["shows"])) or time.time() > deadline:
            return data
        last = sig
        time.sleep(1.2)


def fetch_film(url, wanted=None, timeout_ms=30000):
    """Read the shows for each date in `wanted` (ISO strings)."""
    from playwright.sync_api import sync_playwright

    wanted = list(wanted or date_range())
    with sync_playwright() as pw:
        exe = cfg("CHROME_PATH") or None
        browser = pw.chromium.launch(headless=True, executable_path=exe,
                                     args=["--no-sandbox"] if exe else [])
        try:
            ctx = browser.new_context(user_agent=user_agent(), timezone_id="Asia/Dhaka",
                                      locale="en-US", viewport={"width": 1280, "height": 1000})
            ctx.route("**/*", lambda r: r.abort()
                      if r.request.resource_type in ("image", "font", "media") else r.continue_())
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            tabs_sel = '[role="tablist"][aria-label="Select date"] button[role="tab"]'
            try:
                page.wait_for_selector(tabs_sel, timeout=20000)
            except Exception:
                facts = page.evaluate(FACTS_JS)
                if "not found" in facts["title"].lower():
                    return {**facts, "dates": [], "not_found": True}
                raise RuntimeError(f"no date strip on the page (title: {facts['title']!r})")
            facts = page.evaluate(FACTS_JS)
            results = {}

            # 1. dates that are in the strip: click their tab
            tabs = page.locator(tabs_sel)
            for i in range(tabs.count()):
                tab = tabs.nth(i)
                iso = tab_to_iso(re.sub(r"\s+", " ", tab.inner_text()))
                if iso not in wanted:
                    continue
                tab.click()
                page.wait_for_function("(el) => el.getAttribute('aria-selected') === 'true'",
                                       arg=tab.element_handle(), timeout=10000)
                results[iso] = {"iso": iso, **read_shows(page)}

            # 2. later dates: use the "Pick date" calendar, and check it took
            for iso in wanted:
                if iso in results:
                    continue
                try:
                    if page.evaluate(PICK_JS, iso) != "ok":
                        raise RuntimeError("calendar input not found")
                    page.wait_for_function(PICKED_JS, arg=iso, timeout=8000)
                    results[iso] = {"iso": iso, **read_shows(page)}
                except Exception as exc:
                    results[iso] = {"iso": iso, "error": f"calendar pick failed: {exc}"[:200]}
            return {**facts, "dates": [results[i] for i in wanted if i in results]}
        finally:
            browser.close()


# ---------------------------------------------------------------------------
# Discord
# ---------------------------------------------------------------------------

class Discord:
    def __init__(self):
        self.token = cfg("DISCORD_BOT_TOKEN")
        self.user_id = cfg("DISCORD_USER_ID")
        self.webhook = cfg("DISCORD_WEBHOOK_URL")
        self._dm = None
        self.session = requests.Session()

    def _headers(self):
        return {"Authorization": f"Bot {self.token}", "Content-Type": "application/json",
                "User-Agent": "DiscordBot (https://github.com, 3.0) release-watch"}

    def _post(self, url, payload, headers):
        r = None
        for _ in range(3):
            r = self.session.post(url, json=payload, headers=headers, timeout=20)
            if r.status_code != 429:
                return r
            try:
                wait = float(r.json().get("retry_after", 2))
            except Exception:
                wait = 2
            time.sleep(min(wait, 30))
        return r

    def _open_dm(self):
        if not self._dm:
            r = self._post(f"{DISCORD_API}/users/@me/channels",
                           {"recipient_id": self.user_id}, self._headers())
            if r.status_code >= 300:
                raise RuntimeError(f"open DM failed: {r.status_code} {r.text[:200]}")
            self._dm = r.json()["id"]
        return self._dm

    def send(self, content, quiet=False):
        ok = True
        for part in chunk(content):
            ok = self._send_one(part, quiet) and ok
        return ok

    def _send_one(self, content, quiet):
        payload = {"content": content}
        if quiet:
            payload["flags"] = SUPPRESS_NOTIFICATIONS
        errors = []
        if self.token and self.user_id:
            try:
                r = self._post(f"{DISCORD_API}/channels/{self._open_dm()}/messages",
                               payload, self._headers())
                if r.status_code < 300:
                    return True
                errors.append(f"DM {r.status_code} {r.text[:200]}")
            except Exception as exc:
                errors.append(f"DM {exc}")
        if self.webhook:
            hook = dict(payload)
            if self.user_id and not quiet:
                hook["content"] = f"<@{self.user_id}> {content}"
                hook["allowed_mentions"] = {"users": [self.user_id]}
            r = self._post(self.webhook, hook, {"Content-Type": "application/json"})
            if r.status_code < 300:
                return True
            errors.append(f"webhook {r.status_code} {r.text[:200]}")
        log("Discord send failed: " + " | ".join(errors or ["no Discord settings"]))
        return False


# ---------------------------------------------------------------------------
# State and one check
# ---------------------------------------------------------------------------

DEFAULT_STATE = {"shows": {}, "bd_release": None, "label": None, "blind": 0,
                 "blind_alerted": False, "last_heartbeat": "", "started": False}


def load_state(path):
    p = Path(path)
    if p.exists():
        try:
            return {**DEFAULT_STATE, **json.loads(p.read_text(encoding="utf-8"))}
        except Exception:
            log("state file unreadable, starting fresh")
    return json.loads(json.dumps(DEFAULT_STATE))


def save_state(path, state):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(p)


def check_once(discord, state_path, dry_run=False, fetch=None):
    fetch = fetch or (lambda url: fetch_film(url))
    state = load_state(state_path)
    send = (lambda m, quiet=False: print("\n--- would send" + (" (silent)" if quiet else "")
                                        + " ---\n" + m) or True) if dry_run else discord.send
    url = film_url()
    dates = date_range()

    try:
        page = fetch(url)
        if page.get("not_found"):
            raise RuntimeError("the site says this film is not listed")
        readable = [d for d in page["dates"] if not d.get("error")]
        if not readable:
            errs = "; ".join(d.get("error", "") for d in page["dates"])[:300]
            raise RuntimeError(f"no date could be read {errs}")
    except Exception as exc:
        state["blind"] += 1
        log(f"read failed ({state['blind']} in a row): {exc}")
        if state["blind"] >= 3 and not state["blind_alerted"]:
            if send(f"**WATCHER IS BLIND**\nThe last {state['blind']} checks failed: {exc}\n"
                    f"Check by hand: {url}"):
                state["blind_alerted"] = True
        if not dry_run:
            save_state(state_path, state)
        return
    if state["blind_alerted"]:
        send("Watcher can read the page again.", quiet=True)
    state["blind"], state["blind_alerted"] = 0, False

    snap = build_snapshot(page["dates"])
    for d in page["dates"]:
        if d.get("error"):
            log(f"{d['iso']}: {d['error']}")
        else:
            shows = list(snap[d["iso"]].values())
            log(f"{d['iso']}: {tally(shows) if shows else 'no shows'}")

    first_run = not state["started"]
    alerts, state["shows"] = evaluate(state.get("shows", {}), snap, first_run=first_run)

    if state["bd_release"] and page.get("bd_release") and page["bd_release"] != state["bd_release"]:
        send(f"**BD RELEASE UPDATED: {film_name()}**\n{state['bd_release']} → **{page['bd_release']}**\n{url}")
    state["bd_release"] = page.get("bd_release") or state["bd_release"]
    state["label"] = page.get("label") or state["label"]

    loud_selling = cfg("LOUD_SELLING_OUT", "0") == "1"
    for kind, iso, shows, day_shows in alerts:
        msg = format_alert(kind, iso, shows, day_shows)
        log("ALERT " + msg.splitlines()[0])
        send(msg, quiet=(kind == "SELLING OUT" and not loud_selling))

    today_iso = today().isoformat()
    any_open = any(s["status"] == "open" for d in snap.values() for s in d.values()
                   if branch_allowed(s["branch"]))
    if first_run:
        send(f"**Watching {film_name()}** from {nice_date(dates[0])} to {nice_date(dates[-1])}\n"
             + ("Seats can be booked now:" if any_open else "Nothing open yet.") + "\n"
             + "\n".join(summary_lines(snap, dates))
             + "\nYou'll get a push when a date opens up, and when a date sells out.\n" + url,
             quiet=not any_open)
        state["last_heartbeat"] = today_iso
    elif state["last_heartbeat"] != today_iso and now_dhaka().hour >= 9:
        if send("Daily check-in.\n" + "\n".join(summary_lines(snap, dates)), quiet=True):
            state["last_heartbeat"] = today_iso

    state["shows"] = {k: v for k, v in state["shows"].items() if k >= today_iso}
    state["started"] = True
    if not dry_run:
        save_state(state_path, state)


def show_mode():
    dates = date_range()
    page = fetch_film(film_url(), dates)
    print(f"title: {page.get('title')}\nlabel: {page.get('label')}\nBD release: {page.get('bd_release')}")
    print(f"watching {dates[0]} to {dates[-1]}")
    snap = build_snapshot(page["dates"])
    for d in page["dates"]:
        if d.get("error"):
            print(f"\n{d['iso']}: ERROR {d['error']}")
            continue
        shows = list(snap[d["iso"]].values())
        print(f"\n{nice_date(d['iso'])}: " + (tally(shows) if shows else "no shows"))
        for line in describe(shows):
            print("  " + line.replace("**", ""))


def run_forever(discord, state_path):
    interval = float(cfg("INTERVAL_MINUTES", "2")) * 60
    while True:
        started = time.time()
        try:
            check_once(discord, state_path)
        except Exception as exc:
            log(f"check crashed: {exc}")
        took = time.time() - started
        wait = max(20.0, interval - took + random.uniform(-10, 10))
        log(f"check took {took:.0f}s, next in {wait:.0f}s")
        time.sleep(wait)


def main():
    load_dotenv()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--test-discord", action="store_true")
    args = ap.parse_args()
    state_path = cfg("STATE_PATH", "state/state.json")
    discord = Discord()
    if args.test_discord:
        ok = discord.send(f"Test from your {film_name()} showtime bot. Discord is set up.")
        print("sent" if ok else "FAILED")
        sys.exit(0 if ok else 1)
    if args.show:
        return show_mode()
    if args.dry_run:
        return check_once(discord, state_path, dry_run=True)
    if args.once:
        return check_once(discord, state_path)
    run_forever(discord, state_path)


if __name__ == "__main__":
    main()
