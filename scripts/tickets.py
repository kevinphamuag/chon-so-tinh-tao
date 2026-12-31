"""The owner's bought tickets, kept encrypted in data/tickets.enc, and result notifications.

Tickets arrive from the phone: an iOS Shortcut forwards each 9969 confirmation SMS to
this repo as a repository_dispatch event (client_payload.sms). Only game, draw and numbers
are kept; the file is AES-encrypted, so the public repo never shows which tickets were bought.
The key comes from a pairing code shared with the phone (client_payload.pair, sent once), or
from the GEMINI_API_KEY secret when no phone is paired.

Usage:
  python scripts/tickets.py add        # reads client_payload.sms of the repository_dispatch event
  python scripts/tickets.py list       # prints the stored tickets (for local debugging)
"""
import datetime as dt
import hashlib
import itertools
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE = os.path.join(ROOT, "data", "tickets.enc")
PAIR = os.path.join(ROOT, "data", "pair.enc")  # code shared with the phone, encrypted with the server's own key
CODE = re.compile(r"[A-Za-z0-9]{20,64}")
N = {"645": 45, "655": 55}
DAYS = {"645": {2, 4, 6}, "655": {1, 3, 5}}  # Python weekday(): Mon=0


def _hash(seed):
    return hashlib.sha256(("chon-so-tinh-tao/" + seed).encode()).hexdigest()


def _server_key():
    seed = os.environ.get("TICKETS_KEY", "").strip() or os.environ.get("GEMINI_API_KEY", "").strip()
    return _hash(seed) if seed else None


def _passphrase():
    """Key for the ticket list: the phone's pairing code once there is one, else the server's own key."""
    key = _server_key()
    if key and os.path.exists(PAIR):
        try:
            code = _openssl(["-d", "-a", "-A"], open(PAIR, "rb").read(), key).decode()
            if CODE.fullmatch(code):
                return _hash(code)
        except Exception:
            pass
        print("Không giải mã được mã ghép máy (khóa đã đổi?).")
    return key


def private_topic():
    """ntfy topic for the owner's ticket results. index.html derives the same name from the same key,
    so it never has to be written down in this public repo. Do not print it: run logs are public."""
    key = _passphrase()
    return "ve-" + hashlib.sha256(("ntfy/" + key).encode()).hexdigest()[:24] if key else None


def _openssl(args, data, key):
    env = dict(os.environ, TK=key)
    return subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-pass", "env:TK"] + args,
                          input=data, capture_output=True, env=env, check=True).stdout


def load():
    key = _passphrase()
    if not key or not os.path.exists(STORE):
        return []
    try:
        return json.loads(_openssl(["-d", "-a", "-A"], open(STORE, "rb").read(), key))
    except Exception:
        print("Không giải mã được danh sách vé (khóa đã đổi?) - bắt đầu danh sách mới.")
        return []


def save(tickets):
    key = _passphrase()
    if not key:
        raise SystemExit("Thiếu khóa để mã hóa vé (GEMINI_API_KEY hoặc TICKETS_KEY).")
    blob = _openssl(["-e", "-a", "-A", "-salt"], json.dumps(tickets, separators=(",", ":")).encode(), key)
    open(STORE, "wb").write(blob + b"\n")


def pair(code):
    """Re-encrypt the ticket list with a code the phone also has, so the app can read it."""
    if not CODE.fullmatch(code):
        raise SystemExit("Mã ghép máy không hợp lệ.")
    tickets, key = load(), _server_key()
    if not key:
        raise SystemExit("Thiếu khóa để mã hóa (GEMINI_API_KEY hoặc TICKETS_KEY).")
    blob = _openssl(["-e", "-a", "-A", "-salt"], code.encode(), key)
    with open(PAIR, "wb") as f:
        f.write(blob + b"\n")
    save(tickets)
    print("Đã ghép máy, giữ %d vé." % len(tickets))


def parse_sms(text):
    """Extract tickets from 9969 messages: [{'g','ky','date','n'}]. Mirrors parseSMS in index.html."""
    text = str(text or "").replace("\r", "")
    text = re.sub(r"[ \t]*-[ \t]*\n[ \t]*|\n[ \t]*-[ \t]*", "-", text)
    parts = [p for p in re.split(r"(?=Yeu cau dat ve|\(VE\)|(?:^|\n)\s*(?:645|655)\s+[A-Z]\s+\d)", text, flags=re.I) if p.strip()]
    out, seen = [], set()
    for part in parts:
        flat = re.sub(r"\s+", " ", part)
        if re.search(r"SP\s*:?\s*(645|Mega)|Mega\s*6\s*/\s*45", flat, re.I):
            g = "645"
        elif re.search(r"SP\s*:?\s*(655|Power)|Power\s*6\s*/\s*55", flat, re.I):
            g = "655"
        else:
            m = re.search(r"(?:^|\s)(645|655)(?=\s|,|$)", flat)
            g = m.group(1) if m else None
        if not g:
            continue
        m = re.search(r"ky\s*QSMT\s*:?\s*0*(\d{1,6})", part, re.I) or re.search(r"(?:^|\s)(?:645|655)\s+[A-Z]\s+0*(\d{3,6})\b", part, re.I)
        ky = int(m.group(1)) if m else None
        m = re.search(r"ngay\s*MT\s*:?\s*(\d{1,2})/(\d{1,2})/(\d{4})", part, re.I)
        date = "%s-%02d-%02d" % (m.group(3), int(m.group(2)), int(m.group(1))) if m else None
        m = re.search(r"(?:bo\s*so|BSDT)\s*:?\s*([\d\-#\s]+)", part, re.I)
        groups = [[int(x) for x in re.findall(r"\d{1,2}", s)] for s in m.group(1).split("#")] if m else []
        if not groups:
            groups = [[int(x) for x in re.findall(r"\d{1,2}", s)] for s in re.findall(r"\bS\s+((?:\d{1,2}[\s,.\-]+){5,}\d{1,2})\b", part)]
        for raw in groups:
            nums = sorted(set(raw))
            if not (6 <= len(nums) <= 18) or len(nums) != len(raw) or not all(1 <= x <= N[g] for x in nums):
                continue
            k = (g, ky, date, tuple(nums))
            if k in seen:
                continue
            seen.add(k)
            out.append({"g": g, "ky": ky, "date": date, "n": nums})
    return out


def add_from_sms(text):
    found = [t for t in parse_sms(text) if t["ky"] or t["date"]]
    if not found:
        print("Tin nhắn không có vé nào đọc được.")
        return 0
    tickets = load()
    have = {(t["g"], t.get("ky"), t.get("date"), tuple(t["n"])) for t in tickets}
    added = 0
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for t in found:
        k = (t["g"], t["ky"], t["date"], tuple(t["n"]))
        if k not in have:
            tickets.append(dict(t, added=now))
            have.add(k)
            added += 1
    # keep only recent tickets
    cutoff = (dt.date.today() - dt.timedelta(days=60)).isoformat()
    tickets = [t for t in tickets if (t.get("date") or t["added"][:10]) >= cutoff]
    save(tickets)
    print("Đã lưu %d vé mới (tổng %d)." % (added, len(tickets)))
    return added


def prize_of(g, combo, draw):
    """(prize name, fixed value or None for jackpots) for one 6-number combination."""
    main = set(draw[2:8])
    bonus = draw[8] if g == "655" and len(draw) > 8 else None
    m = len(main & set(combo))
    if m == 6:
        return ("Jackpot 1" if g == "655" else "Jackpot"), None
    if m == 5 and g == "655" and bonus and bonus in combo:
        return "Jackpot 2", None
    fixed = {"645": {5: ("Giải nhất", 10_000_000), 4: ("Giải nhì", 300_000), 3: ("Giải ba", 30_000)},
             "655": {5: ("Giải nhất", 40_000_000), 4: ("Giải nhì", 500_000), 3: ("Giải ba", 50_000)}}[g]
    return fixed.get(m, (None, 0))


def money(v):
    return format(int(v), ",").replace(",", ".") + " đ"


def pair_up(nums):
    return ", ".join("%02d" % x for x in nums)


def describe(g, d, mine):
    """Title, message lines and tags telling how the tickets `mine` did in draw `d`."""
    ky = d[0]
    bonus = d[8] if g == "655" and len(d) > 8 else None
    wins, total, jackpots, lines, hits = {}, 0, [], [], []
    for t in mine:
        hit = sorted(set(t["n"]) & set(d[2:8]))
        hits.append(hit)
        names = {}
        for combo in itertools.combinations(t["n"], 6):
            name, value = prize_of(g, combo, d)
            if name:
                names[name] = names.get(name, 0) + 1
                wins[name] = wins.get(name, 0) + 1
                if value is None:
                    jackpots.append(name)
                else:
                    total += value
        got = "trùng %s" % pair_up(hit) if hit else "không trùng số nào"
        if bonus in t["n"]:
            got += " và số đặc biệt %02d" % bonus
        lines.append((" ".join("%02d" % x for x in t["n"]), got, ", ".join(names)))
    head = "%s #%05d: " % ("Mega" if g == "645" else "Power", ky)
    drawn = "Kết quả: " + " ".join("%02d" % x for x in d[2:8]) + (" + %02d" % bonus if bonus else "")
    if wins:
        prize = ", ".join(("%d× " % c if c > 1 else "") + n for n, c in wins.items())
        title = head + "TRÚNG %s!" % prize
        parts = ([money(total)] if total else []) + (["giải %s theo giá trị Vietlott công bố" % "/".join(sorted(set(jackpots)))] if jackpots else [])
        body = ["Tiền thưởng: " + " + ".join(parts) + " (trước thuế)"]
        body += ["Vé %s: %s%s" % (n, got, " → " + p if p else "") for n, got, p in lines]
        body += [drawn, "Nhớ kiểm tra và nhận thưởng trên app Vietlott SMS."]
        tags = ["tada", "moneybag"]
    else:
        if len(mine) == 1:
            title = head + ("chỉ " if hits[0] else "") + lines[0][1]
            body = ["Vé: " + lines[0][0], drawn]
        else:
            title = head + "%d vé không có giải" % len(mine)
            body = ["%s: %s" % (n, ("chỉ " if h else "") + got) for (n, got, _), h in zip(lines, hits)] + [drawn]
        tags = ["ticket"]
    return title, body, tags


def draw_of(t, draws):
    return next((r for r in draws.get(t["g"], []) if (t.get("ky") and r[0] == t["ky"]) or (not t.get("ky") and t.get("date") == r[1])), None)


def recap(draws, day):
    """One line per draw on `day` that had tickets, to open the evening message with."""
    groups = {}
    for t in load():
        d = draw_of(t, draws)
        if d and d[1] == day:
            groups.setdefault((t["g"], d[0]), (d, []))[1].append(t)
    out = []
    for (g, _), (d, mine) in groups.items():
        out.append(describe(g, d, mine)[0])
    return "\n".join(out)


def check(draws, meta, notify):
    """Notify the result of the stored tickets whose draw is now in `draws`, one message per draw.
    Returns True if tickets changed."""
    tickets = load()
    groups = {}
    for t in tickets:
        if t.get("notified"):
            continue
        d = draw_of(t, draws)
        if d:
            groups.setdefault((t["g"], d[0]), (d, []))[1].append(t)
    changed = False
    for (g, ky), (d, mine) in groups.items():
        title, body, tags = describe(g, d, mine)
        if notify(title, "\n".join(body), tags, hash_="#ve", private=True):
            # the phone sometimes never gets the first push, so the same message goes out once more
            notify(title, "\n".join(body), tags, hash_="#ve", private=True, delay="5m")
            for t in mine:
                t["notified"] = True
            changed = True
    if changed:
        save(tickets)
    return changed


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "add":
        # read the SMS from the event file rather than an env var, so it never appears in public logs
        event = json.load(open(os.environ["GITHUB_EVENT_PATH"])) if os.environ.get("GITHUB_EVENT_PATH") else {}
        payload = event.get("client_payload") or {}
        if payload.get("pair"):
            pair(str(payload["pair"]))
        else:
            add_from_sms(payload.get("sms") or os.environ.get("TICKET_SMS", ""))
        import pick
        pick.publish(dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=7))  # Vietnam time
    elif cmd == "list":
        for t in load():
            print(t)
    else:
        print(__doc__)
