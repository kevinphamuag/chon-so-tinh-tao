"""One suggested combination per draw day, kept in data/picks.json with its later result.

Every combination has the same chance of winning, so the pick is random; the only thing it
optimises is avoiding combinations many people play, which makes sharing a prize less likely.
The rules mirror popularity() in index.html.
"""
import datetime as dt
import json
import os
import random

import tickets

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE = os.path.join(ROOT, "data", "picks.json")
TODAY = os.path.join(ROOT, "data", "today.txt")
RNG = random.SystemRandom()
LUCKY = {6, 8, 9, 38, 39}
PRICE = 10_000
OPEN_HOUR, CLOSE_HOUR = 6, 17  # Vietnam time; draws are at 18:00
# game: total combinations, minimum jackpot, [(winning combinations, fixed prize)]
ODDS = {
    "645": (8145060, 12e9, [(234, 10e6), (11115, 300e3), (182780, 30e3)]),
    "655": (28989675, 30e9, [(6, 3e9), (288, 40e6), (17640, 500e3), (368480, 50e3)]),
}


def load():
    try:
        with open(STORE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def is_popular(nums, rows):
    """True when the combination looks like one many people would play."""
    s = sorted(nums)
    if sum(x <= 31 for x in s) >= 5:
        return True
    gaps = [b - a for a, b in zip(s, s[1:])]
    if len(set(gaps)) == 1 or any(gaps[i] == gaps[i + 1] == 1 for i in range(4)):
        return True
    if any(all(x % k == 0 for x in s) for k in range(2, 11)):
        return True
    tails = [x % 10 for x in s]
    if max(tails.count(t) for t in tails) >= 3 or s[5] - s[0] <= 15 or len(LUCKY & set(s)) >= 3:
        return True
    if len(set(s) & set(rows[-1][2:8])) >= 3:
        return True
    return any(sorted(r[2:8]) == s for r in rows)


def choose(g, rows, used):
    while True:
        nums = sorted(RNG.sample(range(1, tickets.N[g] + 1), 6))
        if nums not in used and not is_popular(nums, rows):
            return nums


def ticket_value(g, jackpot):
    """Average return of one 10.000 đ ticket after the 10% tax above 10 million, ignoring jackpot sharing."""
    total, _, fixed = ODDS[g]
    net = lambda v: v - 0.1 * (v - 10e6) if v > 10e6 else v
    return round((net(jackpot) + sum(w * net(v) for w, v in fixed)) / total)


def jackpot_now(g, rows, meta):
    info = (meta.get("info") or {}).get(g) or {}
    if info.get("id") == rows[-1][0] and info.get("winners"):
        return ODDS[g][1]
    return meta.get("jackpot" + g) or ODDS[g][1]


def settle(picks, draws):
    """Fill in the result of every pick whose draw is known."""
    changed = False
    for p in picks:
        if "m" in p:
            continue
        d = next((r for r in draws[p["g"]] if r[1] == p["date"]), None)
        if d:
            name, value = tickets.prize_of(p["g"], p["n"], d)
            p.update(ky=d[0], m=len(set(p["n"]) & set(d[2:8])), prize=name, value=value or 0)
            changed = True
    return changed


def publish(now):
    """Write data/today.txt, which the owner's phone texts to 9969 once a day: the message buying today's
    pick, or "-" when there is nothing to buy (no draw, sales closing, or a ticket for this draw exists)."""
    text = "-"
    p = next((p for p in load() if p["date"] == now.date().isoformat()), None)
    if p and now.hour < CLOSE_HOUR:
        owned = any(t["g"] == p["g"] and (t.get("date") == p["date"] or t.get("ky") == p["ky"]) for t in tickets.load())
        if not owned:
            text = "%s K1 S %s" % (p["g"], " ".join("%02d" % x for x in p["n"]))
    if not os.path.exists(TODAY) or open(TODAY).read() != text:
        with open(TODAY, "w") as f:
            f.write(text)


def run(draws, meta, now, notify):
    """Settle past picks and, on a draw day before sales close, add and announce today's pick."""
    picks = load()
    changed = settle(picks, draws)
    today = now.date()
    g = next((k for k, days in tickets.DAYS.items() if today.weekday() in days), None)
    due = g and OPEN_HOUR <= now.hour < CLOSE_HOUR and not any(p["date"] == today.isoformat() for p in picks)
    if due:
        rows = draws[g]
        # draws of this game between the last known one and today, in case results are late
        start = dt.date.fromisoformat(rows[-1][1])
        ahead = sum((start + dt.timedelta(days=i)).weekday() in tickets.DAYS[g] for i in range(1, (today - start).days + 1))
        jackpot = jackpot_now(g, rows, meta)
        pick = {"date": today.isoformat(), "g": g, "ky": rows[-1][0] + ahead,
                "n": choose(g, rows, [p["n"] for p in picks if p["g"] == g]),
                "jackpot": jackpot, "ev": ticket_value(g, jackpot)}
        picks.append(pick)
        changed = True
        nums = " ".join("%02d" % x for x in pick["n"])
        value = tickets.money(pick["ev"])
        notify("Bộ số hôm nay · %s" % ("Mega 6/45" if g == "645" else "Power 6/55"),
               "%s\nKỳ #%05d, quay 18:00 hôm nay. Mỗi vé 10.000 đ trung bình thu về khoảng %s.\nBấm để mở app và mua." % (nums, pick["ky"], value),
               ["game_die"], hash_="#homnay", priority=3)
    if changed:
        with open(STORE, "w") as f:
            json.dump(picks, f, ensure_ascii=False, separators=(",", ":"))
    return changed
