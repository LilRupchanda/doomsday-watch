"""Run with:  python tests.py   (no browser, internet or Discord needed)"""
import os, tempfile
from datetime import date, datetime
import watcher as w

BC = "Bashundhara City Shopping Mall, Panthapath"
SKS = "SKS Tower, Mohakhali"
I_BC = "Hall 1\nPremium\n248 seats"
I_SKS = "Hall 2\nAtmos\n264 seats"
NOW = datetime(2026, 12, 17, 16, 0, tzinfo=w.DHAKA)
D = "2026-12-20"

def raw(branch, hall, info, label, text="", disabled=False):
    return {"branch": branch, "hall": hall, "hall_info": info, "label": label,
            "text": text or label, "disabled": disabled}

OPEN_A  = raw(BC,  "Hall 1", I_BC,  "1:15 PM 2D - Hall 1", "1:15 PM from ৳600")
OPEN_B  = raw(SKS, "Hall 2", I_SKS, "7:00 PM 3D - Hall 2", "7:00 PM from ৳800")
SOLD_A  = raw(BC,  "Hall 1", I_BC,  "1:15 PM 2D - Hall 1", "1:15 PM Sold out", True)
SOLD_B  = raw(SKS, "Hall 2", I_SKS, "7:00 PM 3D - Hall 2", "7:00 PM Sold out", True)

def snap(*shows, iso=D):
    return w.build_snapshot([{"iso": iso, "shows": list(shows)}])

def run(prev, s, first=False):
    return w.evaluate(prev, s, first_run=first, now=NOW)

def kinds(alerts):
    return [(k, iso, len(sh)) for k, iso, sh, _ in alerts]

def test_parse():
    s = w.parse_show(OPEN_A)
    assert (s["time"], s["format"], s["price"], s["status"], s["capacity"], s["hall_type"]) == \
           ("1:15 PM", "2D", "৳600", "open", 248, "Premium")
    assert w.parse_show(SOLD_A)["status"] == "sold_out"
    assert w.parse_show(raw(BC, "Hall 1", I_BC, "1:15 PM 2D - Hall 1 (Started)", disabled=True))["status"] == "started"
    assert w.parse_show(raw(BC, "Hall 1", I_BC, "4:00 PM 2D - Hall 1", "4:00 PM Housefull"))["status"] == "sold_out"

def test_dates():
    assert w.tab_to_iso("Fri 1 Jan", date(2026, 12, 28)) == "2027-01-01"
    os.environ.update(FROM_DATE="2099-01-02", TO_DATE="2099-01-04")
    assert w.date_range() == ["2099-01-02", "2099-01-03", "2099-01-04"]
    del os.environ["FROM_DATE"]; del os.environ["TO_DATE"]

def test_availability_story():
    a, st = run({}, snap(), first=True); assert a == []                       # baseline: nothing listed
    a, st = run(st, snap(OPEN_A, OPEN_B)); assert kinds(a) == [("SEATS AVAILABLE", D, 2)]
    a, st = run(st, snap(OPEN_A, OPEN_B)); assert a == []                     # no change, no message
    a, st = run(st, snap(SOLD_A, OPEN_B)); assert kinds(a) == [("SELLING OUT", D, 1)]
    msg = w.format_alert(*a[0]); assert "Still open: 1" in msg and "7:00 PM 3D ৳800" in msg
    a, st = run(st, snap(SOLD_A, SOLD_B)); assert kinds(a) == [("ALL SOLD OUT", D, 1)]
    a, st = run(st, snap(SOLD_A, SOLD_B)); assert a == []
    a, st = run(st, snap(SOLD_A, OPEN_B)); assert kinds(a) == [("SEATS AVAILABLE", D, 1)]   # reopened

def test_first_alert_message():
    a, st = run({}, snap(), first=True)
    a, st = run(st, snap(OPEN_A, OPEN_B, SOLD_A))
    msg = w.format_alert(*a[0])
    assert msg.startswith("**SEATS AVAILABLE: Avengers: Doomsday · Sun 20 Dec**")
    assert "– Hall 2 (Atmos, 264 seats): 7:00 PM 3D ৳800" in msg

def test_vanishing_show_counts_as_sold_out():
    a, st = run({}, snap(OPEN_A, OPEN_B), first=True)
    a, st = run(st, snap(OPEN_B)); assert a == []                            # missing once: wait
    a, st = run(st, snap(OPEN_B)); assert kinds(a) == [("SELLING OUT", D, 1)]
    a, st = run(st, snap()); a, st = run(st, snap())
    assert kinds(a) == [("ALL SOLD OUT", D, 1)]
    a, st = run(st, snap(OPEN_A)); assert kinds(a) == [("SEATS AVAILABLE", D, 1)]

def test_started_is_not_news():
    started = raw(BC, "Hall 1", I_BC, "1:15 PM 2D - Hall 1 (Started)", disabled=True)
    a, st = run({}, snap(OPEN_A), first=True)
    a, st = run(st, snap(started)); assert a == []

def test_unread_date_untouched():
    a, st = run({}, snap(OPEN_A), first=True)
    a, st2 = run(st, {}); assert a == [] and st2 == st                     # date unreadable this check

def test_branch_filter():
    os.environ["BRANCHES"] = "sks"
    try:
        a, st = run({}, snap(), first=True)
        a, st = run(st, snap(OPEN_A)); assert a == []
        a, st = run(st, snap(OPEN_A, OPEN_B)); assert kinds(a) == [("SEATS AVAILABLE", D, 1)]
    finally:
        del os.environ["BRANCHES"]

class FakeDiscord:
    def __init__(self): self.sent = []
    def send(self, content, quiet=False): self.sent.append((content, quiet)); return True

def test_check_flow():
    os.environ.update(FROM_DATE="2099-12-20", TO_DATE="2099-12-21")
    try:
        path = os.path.join(tempfile.mkdtemp(), "state.json")
        fake = FakeDiscord()
        o = raw(SKS, "Hall 2", I_SKS, "7:00 PM 3D - Hall 2", "from ৳800")
        x = raw(SKS, "Hall 2", I_SKS, "7:00 PM 3D - Hall 2", "Sold out", True)
        pg = lambda *days, bd="Coming soon": (lambda url: {"title": "x", "bd_release": bd, "label": "", "dates": list(days)})
        day = lambda iso, *sh: {"iso": iso, "shows": list(sh)}
        w.check_once(fake, path, fetch=pg(day("2099-12-20", o), day("2099-12-21")))
        assert len(fake.sent) == 1 and "Seats can be booked now" in fake.sent[0][0] and fake.sent[0][1] is False
        fake.sent.clear()
        w.check_once(fake, path, fetch=pg(day("2099-12-20", o), day("2099-12-21", o)))
        assert [m.split("\n")[0] for m, q in fake.sent] == ["**SEATS AVAILABLE: Avengers: Doomsday · Mon 21 Dec**"]
        fake.sent.clear()
        w.check_once(fake, path, fetch=pg(day("2099-12-20", x), day("2099-12-21", o)))
        assert fake.sent[0][0].startswith("**ALL SOLD OUT") and fake.sent[0][1] is False
        fake.sent.clear()
        def boom(url): raise TimeoutError("no load")
        for _ in range(4): w.check_once(fake, path, fetch=boom)
        assert len(fake.sent) == 1 and "BLIND" in fake.sent[0][0]
    finally:
        del os.environ["FROM_DATE"]; del os.environ["TO_DATE"]

def test_discord_calls():
    calls = []
    class R:
        def __init__(s, code, js): s.status_code, s._js, s.text = code, js, str(js)
        def json(s): return s._js
    d = w.Discord(); d.token, d.user_id, d.webhook = "T", "42", "https://discord.com/api/webhooks/1/x"
    def post(url, json=None, headers=None, timeout=0):
        calls.append((url, json))
        if url.endswith("/users/@me/channels"): return R(200, {"id": "c1"})
        if "/channels/c1/" in url: return R(403, {"message": "Cannot send messages to this user"})
        return R(204, {})
    d.session.post = post
    assert d.send("hello") and calls[-1][1]["content"].startswith("<@42>")

if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); print("ok  ", name)
    print("all passed")
