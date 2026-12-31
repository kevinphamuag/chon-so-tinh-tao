"""Fetch new Vietlott Mega 6/45 and Power 6/55 results into data/*.json.

Runs in GitHub Actions. Sources, in order:
  1. vietvudanh/vietlott-data on GitHub (structured, trusted)
  2. Result pages (xskt, minhngoc, ketquadientoan, minhchinh...) read directly by parse_page(),
     or by Gemini when a page mentions the draw but its layout is not understood
  3. Gemini with Google Search, for draws still missing late in the evening
A draw is accepted when a trusted source has it, or when two different
sources agree on the date and all numbers. Needs GEMINI_API_KEY for 2 and 3.

Usage: python scripts/update.py [--probe | --watch numbers | --watch prizes]
  --watch  wait for tonight's draw: until two sources agree on the numbers, or until the
           winner counts are out. Returns at once when there is nothing to wait for.
  --probe  fetch every source page and report reachability, even with nothing missing
"""
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DRAWS = os.path.join(ROOT, "data", "draws.json")
META = os.path.join(ROOT, "data", "meta.json")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
GEMINI = "https://generativelanguage.googleapis.com/v1beta/"
# --fast: direct page reading only, so results go out before any slow Gemini call
KEY = "" if "--fast" in sys.argv else os.environ.get("GEMINI_API_KEY", "").strip()
APP_URL = "https://kevinphamuag.github.io/chon-so-tinh-tao/"
# This default topic is readable by anyone who reads this repo, so it only gets public news.
# Results of the owner's own tickets go to tickets.private_topic() instead, which only the app can show.
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip() or "chonso-xaaj3p2elfs6"
NTFY_SERVER = (os.environ.get("NTFY_SERVER", "").strip() or "https://ntfy.sh").rstrip("/") + "/"
NTFY_TOKEN = os.environ.get("NTFY_TOKEN", "").strip()

GAMES = {
    "645": {"name": "Mega 6/45", "N": 45, "weekdays": {2, 4, 6}, "bonus": False,
            "jsonl": "https://raw.githubusercontent.com/vietvudanh/vietlott-data/master/data/power645.jsonl",
            "pages": ["https://vietlott.vn/vi/trung-thuong/ket-qua-trung-thuong/winning-number-645",
                      "https://xskt.com.vn/xsmega645",
                      "https://www.minhngoc.net.vn/ket-qua-xo-so/dien-toan-vietlott/mega-6x45.html",
                      "https://www.ketquadientoan.com/",
                      "https://www.minhchinh.com/truc-tiep-xo-so-tu-chon-mega-645.html"]},
    "655": {"name": "Power 6/55", "N": 55, "weekdays": {1, 3, 5}, "bonus": True,
            "jsonl": "https://raw.githubusercontent.com/vietvudanh/vietlott-data/master/data/power655.jsonl",
            "pages": ["https://vietlott.vn/vi/trung-thuong/ket-qua-trung-thuong/winning-number-655",
                      "https://xskt.com.vn/xspower",
                      "https://www.minhngoc.net.vn/ket-qua-xo-so/dien-toan-vietlott/power-6x55.html",
                      "https://www.ketquadientoan.com/",
                      "https://www.minhchinh.com/truc-tiep-xo-so-tu-chon-power-655.html",
                      "https://xsmn.mobi/xs-power.html"]},
}
TRUSTED = {"vietvudanh", "vietlott.vn"}
REPORT = []  # rows for the run summary


def log(*a):
    print(*a, flush=True)


def vn_now():
    return dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=7)


def fetch(url, data=None, headers=None, timeout=30):
    h = {"User-Agent": UA, "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.5", "Accept": "*/*"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:  # network error, timeout
        return 0, str(e)


def page_text(raw):
    raw = re.sub(r"(?is)<(script|style|noscript|svg)\b.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d|table|section)>", "\n", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    raw = html.unescape(raw)
    lines = [re.sub(r"[ \t ]+", " ", l).strip() for l in raw.split("\n")]
    return "\n".join(l for l in lines if l)


def is_blocked(status, raw):
    return status != 200 or "challenges.cloudflare.com" in raw or "cf-mitigated" in raw or "Just a moment" in raw


# ---------- Reading result pages without Gemini ----------
DRAW = re.compile(r"(?:Kỳ vé|Kỳ mở thưởng|QSMT kỳ)\s*:?\s*#\s*0*(\d{3,5})")
AMOUNT = r"(\d{1,3}(?:[.,]\d{3}){2,})"


def parse_page(g, text):
    """Draws of game g found in a page's text, shaped like Gemini's answers. Winner counts are only
    reported once the prize table is filled in: right after the draw some sites show 0 everywhere."""
    out, marks = [], list(DRAW.finditer(text))
    for k, m in enumerate(marks):
        head = text[max(0, m.start() - 120):m.start()]
        body = text[m.end():marks[k + 1].start() if k + 1 < len(marks) else m.end() + 1500]
        d = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", body[:80])
        if d:
            date = "%s-%02d-%02d" % (d.group(3), int(d.group(2)), int(d.group(1)))
        else:
            d = (re.findall(r"ngày\s+(\d{1,2})/(\d{1,2})", head) or [None])[-1]
            if not d:
                continue
            today = vn_now().date()
            year = today.year - (int(d[1]) > today.month)
            date = "%d-%02d-%02d" % (year, int(d[1]), int(d[0]))
        nums = re.search(r"(?<![\d/.,])\d{2}(?:\s+\d{2}){5,6}(?![\d/.,])", body)
        if not nums:
            continue
        nums = [int(x) for x in nums.group(0).split()]
        jp2 = re.search(r"Số JP2\s+(\d{1,2})\b", body)
        item = {"id": int(m.group(1)), "date": date, "numbers": nums[:6],
                "bonus": nums[6] if len(nums) > 6 else int(jp2.group(1)) if jp2 else None}

        def prize(name):
            r = re.search(r"(?:%s)\s+(?:\d x\s+)?(\d[\d.,]*)\s+%s" % (name, AMOUNT), body)
            return (int(re.sub(r"\D", "", r.group(1))), int(re.sub(r"\D", "", r.group(2)))) if r else (None, None)

        third = re.search(r"(?:G\.3|Giải ba)\s+(?:\d x\s+)?(\d[\d.,]*)\s", body)
        w1, item["jackpot"] = prize(r"J\.pot|Jackpot 1" if GAMES[g]["bonus"] else r"J\.pot|Jackpot")
        if third and int(re.sub(r"\D", "", third.group(1))) > 0:
            item["jackpot_winners"] = w1
            item["jackpot2_winners"] = prize(r"Jpot2|Jackpot 2")[0]
        out.append(item)
    return out


def mentions(text, i):
    return re.search(r"(?<!\d)0*%d(?!\d)" % i, text) is not None


# ---------- Gemini ----------
_models = None


def gemini_models():
    global _models
    if _models is not None:
        return _models
    env = os.environ.get("GEMINI_MODEL", "").strip()
    if env:
        _models = [env]
        return _models
    st, body = fetch(GEMINI + "models?pageSize=200", headers={"x-goog-api-key": KEY})
    if st != 200:
        raise RuntimeError("Gemini models list failed: %s %s" % (st, body[:200]))
    names = [m["name"].split("/", 1)[1] for m in json.loads(body).get("models", [])
             if "generateContent" in m.get("supportedGenerationMethods", [])]

    def score(n):
        m = re.match(r"^gemini-(\d+(?:\.\d+)?)-flash(?:-latest)?$", n)
        return float(m.group(1)) if m else -1

    ranked = sorted([n for n in names if score(n) >= 0], key=score, reverse=True)
    bad = re.compile(r"image|tts|audio|live|embedding|exp|preview")
    lite = sorted([n for n in names if re.match(r"^gemini-\d+(\.\d+)?-flash-lite(-latest)?$", n)],
                  key=lambda n: float(re.findall(r"\d+(?:\.\d+)?", n)[0]), reverse=True)
    rest = [n for n in names if "flash" in n and not bad.search(n) and n not in ranked + lite]
    order = ranked[:1] + lite[:1] + ranked[1:2] + rest
    _models = order[:4] or names[:1]
    log("Gemini models:", _models)
    return _models


_last_call = [0.0]
_gemini_down = [False]
DEADLINE = time.time() + 10 * 60  # stay well inside the 15-minute job limit


def gemini(prompt, search=False):
    """Call Gemini with pacing, a few retries on overload/rate limit, and model fallback.
    After one call fails all retries, skip Gemini for the rest of this run."""
    if _gemini_down[0] or time.time() > DEADLINE:
        raise RuntimeError("Gemini bỏ qua lần này (quá tải hoặc hết giờ)")
    err = None
    for model in gemini_models()[:3]:
        for attempt in range(2):
            wait = 7 - (time.time() - _last_call[0])
            if wait > 0:
                time.sleep(wait)
            _last_call[0] = time.time()
            try:
                return gemini_once(model, prompt, search)
            except RuntimeError as e:
                err = e
                code = str(e)[7:10]
                if code not in ("429", "503", "500"):
                    raise
                if code == "429" and search:
                    raise  # search grounding quota: retrying will not help this run
                if time.time() > DEADLINE:
                    break
                time.sleep(20)
    _gemini_down[0] = True
    raise err


def gemini_once(model, prompt, search):
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0}}
    if search:
        body["tools"] = [{"google_search": {}}]
    else:
        body["generationConfig"]["responseMimeType"] = "application/json"
    st, out = fetch(GEMINI + "models/%s:generateContent" % model, data=json.dumps(body).encode(),
                    headers={"Content-Type": "application/json", "x-goog-api-key": KEY}, timeout=120)
    if st != 200:
        raise RuntimeError("Gemini %s: %s" % (st, out[:300]))
    cand = (json.loads(out).get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))
    m = re.search(r"\[.*\]|\{.*\}", text, re.S)
    if not m:
        return []
    try:
        val = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    return val if isinstance(val, list) else [val] if isinstance(val, dict) else []


EXTRACT = """Dưới đây là văn bản lấy từ trang web {url}.
Liệt kê TẤT CẢ các kỳ quay xổ số {name} xuất hiện trong văn bản mà có ghi rõ đủ các số trúng thưởng.
Trả về một mảng JSON, mỗi phần tử có dạng:
{{"id": số kỳ quay (số nguyên, ví dụ 1570), "date": "YYYY-MM-DD", "numbers": [6 số chính], "bonus": {bonus}, "jackpot": giá trị giải Jackpot{j1} của kỳ đó tính bằng đồng (số nguyên) nếu văn bản có ghi, nếu không thì null, "jackpot_winners": số vé trúng giải Jackpot{j1} của kỳ đó (0 nếu văn bản ghi rõ không có người trúng hoặc "vô chủ"; null nếu không ghi), "jackpot2_winners": {j2w}}}
Chỉ chép đúng những gì văn bản ghi, không suy đoán. Nếu không có kỳ nào, trả về [].

VĂN BẢN:
\"\"\"
{text}
\"\"\""""

SEARCH = """Tìm trên Google kết quả xổ số Vietlott {name} kỳ quay #{id:05d} (dự kiến ngày {date}).
Trả lời CHỈ bằng một đối tượng JSON, không thêm chữ nào khác:
{{"id": {id}, "date": "YYYY-MM-DD", "numbers": [6 số chính], "bonus": {bonus}, "jackpot": giá trị Jackpot{j1} của kỳ đó tính bằng đồng hoặc null, "jackpot_winners": số vé trúng Jackpot{j1} (0 nếu không ai trúng, null nếu không rõ), "jackpot2_winners": {j2w}}}
Nếu không tìm thấy kết quả chính xác của đúng kỳ này, trả lời: null"""


def norm(g, item, source):
    """Validate one extracted draw; return (id, date, nums, bonus, jackpot) or None."""
    try:
        i = int(str(item.get("id")).lstrip("#"))
        d = dt.date.fromisoformat(str(item.get("date"))[:10])
        nums = sorted(int(x) for x in item.get("numbers") or [])
        b = item.get("bonus")
        b = int(b) if b not in (None, "", "null") else None
        j = item.get("jackpot")
        j = int(float(str(j).replace(".", "").replace(",", ""))) if j not in (None, "", "null") else None
    except (TypeError, ValueError):
        return None
    G = GAMES[g]
    if len(nums) != 6 or len(set(nums)) != 6 or not all(1 <= x <= G["N"] for x in nums):
        return None
    if d.weekday() not in G["weekdays"]:
        return None
    if G["bonus"] and (b is None or not 1 <= b <= G["N"] or b in nums):
        return None
    if not G["bonus"]:
        b = None
    if j is not None and not (1e9 <= j <= 1e13):
        j = None

    def count(v):
        try:
            v = int(v) if v not in (None, "", "null") else None
        except (TypeError, ValueError):
            return None
        return v if v is not None and 0 <= v <= 1000 else None

    return (i, d.isoformat(), tuple(nums), b, j, source, count(item.get("jackpot_winners")),
            count(item.get("jackpot2_winners")) if G["bonus"] else None)


def money_vn(v):
    if v >= 1e9:
        return ("%.1f" % (v / 1e9)).replace(".", ",").replace(",0", "") + " tỷ"
    return format(int(v), ",").replace(",", ".") + " đ"


def notify(title, message, tags=None, hash_="", priority=4, private=False, click=None, delay=None):
    """Push a phone notification through ntfy.sh. `private` uses the owner's secret topic and keeps
    the title out of the public run log."""
    import tickets
    topic = tickets.private_topic() if private else NTFY_TOPIC
    if not topic:
        return False
    body = json.dumps({"topic": topic, "title": title, "message": message, "tags": tags or [],
                       "priority": priority, "click": click or APP_URL + hash_, **({"delay": delay} if delay else {})}).encode()
    headers = {"Content-Type": "application/json"}
    if NTFY_TOKEN:
        headers["Authorization"] = "Bearer " + NTFY_TOKEN
    st, out = fetch(NTFY_SERVER, data=body, headers=headers)
    log("  Gửi thông báo (%s): %s" % (st, "kết quả vé" if private else title))
    return st == 200


def fmt_args(G):
    return {"bonus": "số đặc biệt (số nguyên)" if G["bonus"] else "null", "j1": " 1" if G["bonus"] else "",
            "j2w": "số vé trúng Jackpot 2 (0 nếu không ai trúng, null nếu không ghi)" if G["bonus"] else "null"}


def most_common(vals):
    vals = [v for v in vals if v is not None]
    return max(set(vals), key=vals.count) if vals else None


def expected_dates(g, last_date):
    """Scheduled draw dates after last_date whose results should exist by now."""
    now = vn_now()
    d, out = dt.date.fromisoformat(last_date) + dt.timedelta(days=1), []
    while d <= now.date():
        if d.weekday() in GAMES[g]["weekdays"] and (d < now.date() or now.hour * 60 + now.minute >= 18 * 60 + 5):
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def update_info(g, G, rows, cands, meta):
    """Record jackpot amount and winner counts of the newest draw in meta['info'],
    and push a phone notification when someone wins the top jackpot."""
    changed = False
    latest = rows[-1]
    key = (latest[1], tuple(latest[2:8]), latest[8] if G["bonus"] else None)
    info_all = meta.setdefault("info", {})
    notified = meta.setdefault("notified", {})
    prev = info_all.get(g) or {}
    jn = "Jackpot 1" if G["bonus"] else "Jackpot"
    match = [c for c in cands.get(latest[0], []) if c[1:4] == key]
    fresh = (vn_now().date() - dt.date.fromisoformat(latest[1])).days <= 2
    tries = prev.get("tries", 0) if prev.get("id") == latest[0] else 0
    unknown = (prev.get("id") != latest[0] or prev.get("winners") is None) and tries < 6
    asked = False
    if fresh and unknown and all(c[6] is None for c in match):
        for url in G["pages"]:
            st, raw = fetch(url)
            text = "" if is_blocked(st, raw) else page_text(raw)
            if not mentions(text, latest[0]):
                continue
            items = [x for x in parse_page(g, text) if x["id"] == latest[0]]
            if not items and KEY:
                asked = True
                try:
                    items = gemini(EXTRACT.format(url=url, name=G["name"], text=text[:60000], **fmt_args(G)))
                except Exception as e:
                    REPORT.append((G["name"], url + " (jackpot)", st, len(raw), "lỗi Gemini: %s" % str(e)[:80], 0))
                    continue
            got = [n for n in (norm(g, it, url) for it in items if isinstance(it, dict)) if n and n[0] == latest[0] and n[1:4] == key]
            REPORT.append((G["name"], url + " (jackpot)", st, len(raw), "", len(got)))
            match += got
            if any(c[6] is not None for c in got):
                break
    if asked and all(c[6] is None for c in match):
        # remember how often we asked, so a draw whose winners no page reports stops costing Gemini calls
        if prev.get("id") == latest[0]:
            prev["tries"] = tries + 1
            changed = True
    if not match:
        return changed
    j, w1, w2 = most_common([c[4] for c in match]), most_common([c[6] for c in match]), most_common([c[7] for c in match])
    old_j = meta.get("jackpot" + g)
    if prev.get("id") == latest[0] - 1 and prev.get("jackpot") and j:
        if not prev.get("winners") and j < prev["jackpot"] * 0.6 and notified.get(g) != prev["id"]:
            # jackpot fell back toward the minimum: the previous draw had a winner we did not catch
            if notify("%s: có người trúng %s!" % (G["name"], jn),
                      "Kỳ #%05d có vé trúng %s trị giá khoảng %s. Jackpot đã quay lại mức %s."
                      % (prev["id"], jn, money_vn(prev["jackpot"]), money_vn(j)), ["tada", "moneybag"]):
                notified[g] = prev["id"]
                changed = True
    info = {"id": latest[0], "date": latest[1], "jackpot": j or old_j, "winners": w1}
    if w1 is None:
        info["tries"] = tries + asked
    if G["bonus"]:
        info["winners2"] = w2
    if info != prev:
        info_all[g] = info
        changed = True
        log("  Kỳ #%d: jackpot %s đ, số vé trúng jackpot: %s%s" % (latest[0], format(info["jackpot"] or 0, ","), w1,
                                                                ", jackpot 2: %s" % w2 if G["bonus"] else ""))
    if w1 and w1 > 0 and notified.get(g) != latest[0]:
        d = latest[1].split("-")
        if notify("%s: có người trúng %s!" % (G["name"], jn),
                  "Kỳ #%05d (%s/%s): %d vé trúng %s trị giá %s. Kỳ tới %s quay lại từ mức tối thiểu."
                  % (latest[0], d[2], d[1], w1, jn, money_vn(info["jackpot"] or 0), jn), ["tada", "moneybag"]):
            notified[g] = latest[0]
            changed = True
    if j and old_j != j:
        meta["jackpot" + g] = j
        meta["jackpotAt"] = latest[1]
        changed = True
    return changed


def watch(stage):
    """Sleep until tonight's draw, then poll the result pages every minute (no Gemini)."""
    now = vn_now()
    g = next((g for g, G in GAMES.items() if now.weekday() in G["weekdays"]), None)
    if not g or now.hour * 60 + now.minute < 16 * 60 + 30:
        return
    today, rows = now.date().isoformat(), json.load(open(DRAWS))[g]
    info = (json.load(open(META)).get("info") or {}).get(g) or {}
    if stage == "numbers" and rows[-1][1] == today:
        return
    if stage == "prizes" and (rows[-1][1] != today or (info.get("id") == rows[-1][0] and info.get("winners") is not None)):
        return
    start, end = 18 * 60 + 5, (20 if stage == "numbers" else 21) * 60 + 30
    while True:
        now = vn_now()
        minute = now.hour * 60 + now.minute
        if now.date().isoformat() != today or minute >= end:
            log("Hết giờ chờ (%s)." % stage)
            return
        if minute < start:
            time.sleep(min(60, (start - minute) * 60))
            continue
        votes = {}
        for url in GAMES[g]["pages"]:
            st, raw = fetch(url, timeout=15)
            if is_blocked(st, raw):
                continue
            host = urllib.parse.urlparse(url).netloc
            for n in (norm(g, it, host) for it in parse_page(g, page_text(raw))):
                if n and n[1] == today and (stage == "numbers" or n[6] is not None):
                    votes.setdefault(n[1:4], set()).add(host)
        if any(len(v) >= (2 if stage == "numbers" else 1) for v in votes.values()):
            log("%s: có kết quả lúc %s." % (stage, now.strftime("%H:%M:%S")))
            return
        time.sleep(60)


def main():
    if "--watch" in sys.argv:
        return watch(sys.argv[sys.argv.index("--watch") + 1])
    probe = "--probe" in sys.argv
    if "--test-notify" in sys.argv:
        notify("Thử thông báo Chọn Số Tỉnh Táo",
               "Bạn sẽ nhận thông báo như thế này khi có người trúng Jackpot 1 Mega 6/45 hoặc Power 6/55.", ["bell"])
        notify("Kênh kết quả vé đã hoạt động",
               "Sau mỗi kỳ quay, vé bạn mua trùng số nào, trúng hay không và được bao nhiêu tiền sẽ báo ở đây.",
               ["ticket"], hash_="#ve", private=True)
    draws = json.load(open(DRAWS))
    meta = json.load(open(META)) if os.path.exists(META) else {}
    changed = False

    for g, G in GAMES.items():
        rows = draws[g]
        last_id, last_date = rows[-1][0], rows[-1][1]
        exp = expected_dates(g, last_date)
        log("\n== %s: có đến kỳ #%d (%s); đang thiếu %d kỳ: %s" % (G["name"], last_id, last_date, len(exp), exp))
        cands = {}  # id -> list of normalized candidates
        if not exp and not probe:
            changed = update_info(g, G, rows, cands, meta) or changed
            continue

        def add(item, source):
            n = norm(g, item, source)
            if n and n[0] > last_id:
                cands.setdefault(n[0], []).append(n)
                return n
            return None

        # 1) structured GitHub dataset
        st, body = fetch(G["jsonl"])
        got = 0
        if st == 200:
            for line in body.splitlines():
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                res = r.get("result") or []
                item = {"id": r.get("id"), "date": r.get("date"), "numbers": res[:6], "bonus": res[6] if len(res) > 6 else None}
                if add(item, "vietvudanh"):
                    got += 1
        REPORT.append((G["name"], "github vietvudanh", st, len(body), "", got))

        # 2) result pages read by Gemini
        def confirmed(i):
            groups = {}
            for c in cands.get(i, []):
                if c[5] in TRUSTED:
                    return True
                groups.setdefault(c[1:4], set()).add(c[5])
            return any(len(v) >= 2 for v in groups.values())

        need = lambda: [i for i in range(last_id + 1, last_id + 1 + len(exp)) if not confirmed(i)]
        if need() or probe:
            for url in G["pages"]:
                st, raw = fetch(url)
                blocked = is_blocked(st, raw)
                text = "" if blocked else page_text(raw)
                if probe and text:
                    for i in (last_id, last_id - 1):
                        k = text.find("%05d" % i)
                        k = k if k >= 0 else text.find(str(i))
                        if k >= 0:
                            log("---- %s quanh kỳ %d ----\n%s\n----" % (url, i, text[max(0, k - 300):k + 900]))
                            break
                    else:
                        log("---- %s: không thấy số kỳ; đầu trang ----\n%s\n----" % (url, text[:1200]))
                note = "bị chặn" if blocked else ""
                got = 0
                host = urllib.parse.urlparse(url).netloc.replace("www.", "")
                if not blocked:
                    got = sum(1 for it in parse_page(g, text) if add(it, host))
                if got or blocked:
                    pass
                elif not any(mentions(text, i) for i in need()):
                    note = "chưa có kỳ mới"
                elif KEY:
                    try:
                        items = gemini(EXTRACT.format(url=url, name=G["name"], text=text[:60000], **fmt_args(G)))
                        got = sum(1 for it in items if isinstance(it, dict) and add(it, host))
                    except Exception as e:
                        note = "lỗi Gemini: %s" % str(e)[:80]
                else:
                    note = "chưa có GEMINI_API_KEY"
                REPORT.append((G["name"], url, st, len(raw), note, got))

        # 3) Gemini + Google Search for draws still unconfirmed
        if KEY:
            for k, i in enumerate(range(last_id + 1, last_id + 1 + len(exp))):
                if exp[k] == vn_now().date().isoformat() and vn_now().hour < 21:
                    continue  # the result pages usually have it within the hour; save the search quota
                groups = {}
                for c in cands.get(i, []):
                    groups.setdefault(c[1:4], set()).add(c[5])
                if any(c[5] in TRUSTED for c in cands.get(i, [])) or any(len(s) >= 2 for s in groups.values()):
                    continue
                try:
                    items = gemini(SEARCH.format(name=G["name"], id=i, date=exp[k], **fmt_args(G)), search=True)
                    got = sum(1 for it in items if isinstance(it, dict) and add(it, "google-search"))
                    REPORT.append((G["name"], "Gemini + Google Search #%d" % i, 200, 0, "", got))
                except Exception as e:
                    REPORT.append((G["name"], "Gemini + Google Search #%d" % i, 0, 0, str(e)[:80], 0))

        # accept consecutive draws only
        nxt, newest = last_id + 1, None
        while nxt in cands:
            cs = cands[nxt]
            trusted = [c for c in cs if c[5] in TRUSTED]
            groups = {}
            for c in cs:
                groups.setdefault(c[1:4], set()).add(c[5])
            pick = trusted[0][1:4] if trusted else next((k for k, s in groups.items() if len(s) >= 2), None)
            if not pick:
                log("  Kỳ #%d: chưa đủ nguồn khớp nhau -> bỏ qua lần này. Ứng viên: %s" % (nxt, [(c[5], c[1], c[2], c[3]) for c in cs]))
                break
            date, nums, b = pick
            if date <= rows[-1][1]:
                log("  Kỳ #%d: ngày %s không sau kỳ trước -> bỏ qua" % (nxt, date))
                break
            row = [nxt, date] + list(nums) + ([b] if G["bonus"] else [])
            rows.append(row)
            changed = True
            newest = nxt
            log("  + Thêm kỳ #%d %s %s%s (nguồn: %s)" % (nxt, date, list(nums), " + %d" % b if b else "",
                                                    ", ".join(sorted(groups.get(pick, set())))))
            nxt += 1

        changed = update_info(g, G, rows, cands, meta) or changed

    try:
        import tickets
        tickets.check(draws, meta, notify)
    except Exception as e:  # never let ticket alerts break the results update
        log("Kiểm tra vé lỗi: %s" % type(e).__name__)
    try:
        import pick
        pick.run(draws, meta, vn_now(), notify)
    except Exception as e:
        log("Bộ số hôm nay lỗi: %s" % e)

    if changed:
        meta["updatedAt"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        meta.pop("notes", None)
        json.dump(draws, open(DRAWS, "w"), separators=(",", ":"))
        json.dump(meta, open(META, "w"), ensure_ascii=False, indent=1)

    lines = ["| Trò chơi | Nguồn | HTTP | Byte | Ghi chú | Số kỳ đọc được |", "|---|---|---|---|---|---|"]
    lines += ["| %s | %s | %s | %s | %s | %s |" % r for r in REPORT]
    lines.append("\n" + ("Đã cập nhật dữ liệu." if changed else "Không có gì mới."))
    summary = "\n".join(lines)
    log("\n" + summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a").write(summary + "\n")


if __name__ == "__main__":
    main()
