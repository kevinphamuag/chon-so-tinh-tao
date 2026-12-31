"""One suggested combination per buying day, kept in data/picks.json with its later result.

Which game to buy follows the owner's rule: skip a game whose jackpot is under MIN_JACKPOT. With both
games above it, buy whichever is drawn that day; with one, buy that one every day, even when the other
is drawn; with none, buy nothing. Mondays have no draw: with both above it, buy the bigger jackpot.

Every combination has the same chance of winning, so the pick is random; the only thing it
optimises is avoiding combinations many people play, which makes sharing a prize less likely.
The rules mirror popularity() in index.html.
"""
import datetime as dt
import urllib.parse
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
MIN_JACKPOT = 30e9
WAIT_HOUR = 10  # until then, wait for last night's result: a won jackpot changes which game to buy
CLOSE_HOUR = 17  # Vietnam time; from here on the next pick is for tomorrow. Draws are at 18:00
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


def next_draw(g, day):
    while day.weekday() not in tickets.DAYS[g]:
        day += dt.timedelta(days=1)
    return day


def target_day(now):
    """The day the next automatic purchase (14:00) falls on: today, or tomorrow once sales are closing."""
    return now.date() + dt.timedelta(days=now.hour >= CLOSE_HOUR)


def buy_day(p):
    return p.get("buy") or p["date"]


def ty(v):
    return ("%.1f" % (v / 1e9)).replace(".", ",").replace(",0", "") + " tỷ"


def up_to_date(g, rows, meta, today):
    """True when the last draw before today is in, including whether its jackpot was won."""
    day = today - dt.timedelta(days=1)
    while day.weekday() not in tickets.DAYS[g]:
        day -= dt.timedelta(days=1)
    info = (meta.get("info") or {}).get(g) or {}
    return rows[-1][1] >= day.isoformat() and info.get("id") == rows[-1][0] and info.get("winners") is not None


def game_for(today, jackpots):
    good = [g for g, j in jackpots.items() if j >= MIN_JACKPOT]
    if len(good) == 2 and today.weekday() == 0:
        return max(good, key=jackpots.get)
    if len(good) == 2:
        return next(g for g in good if today.weekday() in tickets.DAYS[g])
    return good[0] if good else None


def bought(p, today):
    """True when a ticket was added today, or this exact pick is already among the tickets."""
    vn_day = lambda t: (dt.datetime.fromisoformat(t["added"].replace("Z", "+00:00")) + dt.timedelta(hours=7)).date().isoformat()
    return any(vn_day(t) == today or (t["g"], t.get("date"), t["n"]) == (p["g"], p["date"], p["n"]) for t in tickets.load())


def remind(picks, now, notify):
    """Tell the owner once when the phone's 14:00 purchase left no ticket. Returns True if it was sent."""
    today = now.date().isoformat()
    p = next((p for p in picks if buy_day(p) == today), None)
    if not p or p.get("reminded") or not (14, 10) <= (now.hour, now.minute) < (CLOSE_HOUR, 0) or bought(p, today):
        return False
    p["reminded"] = notify("Chưa thấy vé hôm nay", "Quá 14:00 mà máy chủ chưa nhận được vé %s %s.\nXem tin nhắn 9969: nếu chưa mua thì chạm vào đây "
                           "để mở tin mua soạn sẵn, rồi bấm Gửi (trước 17:00)." % ("Mega" if p["g"] == "645" else "Power", " ".join("%02d" % x for x in p["n"])),
                           ["warning"], private=True, click=smslink(p))
    return bool(p["reminded"])


def publish(now, skip="", notify=None):
    """Write data/today.txt, which the phone reads once a day at 14:00: the message buying that day's pick
    (tomorrow's from CLOSE_HOUR on), or a line starting with "-" when there is nothing to buy (no pick yet,
    already bought, or `skip`: the reason the jackpot rule says to buy nothing, announced once)."""
    today = target_day(now).isoformat()
    old = open(TODAY).read() if os.path.exists(TODAY) else ""
    text = "-"
    p = next((p for p in load() if buy_day(p) == today), None)
    if p:
        if not bought(p, today):
            text = smstext(p)
    elif skip or old == "- " + today:
        text = "- " + today
    if text != old:
        with open(TODAY, "w") as f:
            f.write(text)
        if skip and text == "- " + today and notify:
            notify("%s không mua vé" % ("Hôm nay" if today == now.date().isoformat() else "Ngày mai"), skip, ["no_entry_sign"], priority=3)


def smslink(p):
    """Opens Messages with today's purchase filled in; the owner still presses Send."""
    return "sms:9969?&body=" + urllib.parse.quote(smstext(p))


def smstext(p):
    return "%s K1 S %s" % (p["g"], " ".join("%02d" % x for x in p["n"]))


def run(draws, meta, now, notify):
    """Settle past picks, then add and announce the next buying day's pick as soon as results allow."""
    picks = load()
    changed = settle(picks, draws)
    today, skip = target_day(now), ""
    tomorrow = today != now.date()
    if not any(buy_day(p) == today.isoformat() for p in picks):
        # late results only hold the pick back until WAIT_HOUR of the buying day itself
        if (tomorrow or now.hour < WAIT_HOUR) and not all(up_to_date(g, draws[g], meta, today) for g in tickets.N):
            print("Chờ đủ kết quả rồi mới chọn số.")
        else:
            jackpots = {g: jackpot_now(g, draws[g], meta) for g in tickets.N}
            state = "Mega %s, Power %s" % (ty(jackpots["645"]), ty(jackpots["655"]))
            g = game_for(today, jackpots)
            if not g:
                skip = "Cả hai jackpot đều dưới %s (%s). Khi có bên nào từ mức đó trở lên thì mua lại." % (ty(MIN_JACKPOT), state)
            else:
                rows, day = draws[g], next_draw(g, today)
                # draws of this game between the last known one and the target, in case results are late
                start = dt.date.fromisoformat(rows[-1][1])
                ahead = sum((start + dt.timedelta(days=i)).weekday() in tickets.DAYS[g] for i in range(1, (day - start).days + 1))
                pick = {"date": day.isoformat(), "buy": today.isoformat(), "g": g, "ky": rows[-1][0] + ahead,
                        "n": choose(g, rows, [p["n"] for p in picks if p["g"] == g]),
                        "jackpot": jackpots[g], "ev": ticket_value(g, jackpots[g])}
                picks.append(pick)
                changed = True
                other = "655" if g == "645" else "645"
                why = "" if jackpots[other] >= MIN_JACKPOT else "\nBỏ %s vì jackpot %s, dưới %s." % (
                    "Mega" if other == "645" else "Power", ty(jackpots[other]), ty(MIN_JACKPOT))
                if not why and today.weekday() == 0:
                    why = "\nThứ Hai không quay nên mua bên jackpot lớn hơn (%s)." % state
                title = "Bộ số %s · %s" % ("ngày mai" if tomorrow else "hôm nay", "Mega 6/45" if g == "645" else "Power 6/55")
                text = ("%s\nKỳ #%05d, quay 18:00 %s. Jackpot %s.%s"
                       % (" ".join("%02d" % x for x in pick["n"]), pick["ky"],
                          "hôm nay" if day == now.date() else "ngày %02d/%02d" % (day.day, day.month), ty(jackpots[g]), why))
                auto = "" if not tomorrow and now.hour >= 14 else "\n14:00%s điện thoại tự mua, bạn không cần làm gì." % (" mai" if tomorrow else "")
                last = tickets.recap(draws, now.date().isoformat()) if tomorrow else ""
                shown = "Tối nay, %s\n\n%s" % (last, text) if last else text
                level = 3 if now.hour >= 6 else 2  # silent at night
                notify(title, shown + auto, ["game_die"], hash_="#homnay", priority=level, private=True) or notify(
                    title, text, ["game_die"], hash_="#homnay", priority=level)
    changed = remind(picks, now, notify) or changed
    if changed:
        with open(STORE, "w") as f:
            json.dump(picks, f, ensure_ascii=False, separators=(",", ":"))
    publish(now, skip, notify)
    return changed
