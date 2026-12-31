#!/usr/bin/env python3
"""בודק מעקב מניות חינמי: פער קנייה ורווח נטו למנות, בלי ספריות חיצוניות.

ברירת מחדל: בדיקה יבשה (dry-run), בלי צינתוק. צינתוק נשלח רק אם
ALERTS_ENABLED=true וגם YEMOT_TOKEN מוגדר, ורק דרך voice-alerts/yemot.py.

הסקריפט לא נכנס לברוקר: הוא לא בודק יתרת מזומן ולא מבצע קנייה/מכירה.
התראת קנייה אומרת במפורש שצריך לבדוק יתרה לפני ביצוע.
מקור נתונים: גלובס (GTOFeeder), גיבוי ביזפורטל ומתווכים. שערים באגורות.
הנתונים עלולים להיות בהשהיה; לפני ביצוע בודקים ספר מרוענן בברוקר.
"""
import argparse
import concurrent.futures
import http.client
import http.cookiejar
import threading
import time
import datetime
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IL = ZoneInfo("Asia/Jerusalem")
DEFAULT_URL = "https://www.bizportal.co.il/capitalmarket/quote/generalview/{id}"


# ---------- זמן מסחר ----------
def in_market_hours(now):
    """שני-חמישי 10:00-17:20, שישי 10:00-13:40, שעון ישראל."""
    wd = now.weekday()  # שני=0 ... שישי=4, שבת=5, ראשון=6
    t = now.hour * 60 + now.minute
    if wd <= 3:
        return 10 * 60 <= t <= 17 * 60 + 20
    if wd == 4:
        return 10 * 60 <= t <= 13 * 60 + 40
    return False


# ---------- משיכת ספר פקודות ----------
class TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables, self._table, self._row, self._cell = [], None, None, None
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._table = []
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag):
        if tag == "table" and self._table is not None:
            self.tables.append(self._table)
            self._table = None
        elif tag == "tr" and self._row is not None:
            if self._table is not None:
                self._table.append(self._row)
            self._row = None
        elif tag in ("td", "th") and self._cell is not None:
            self._row.append("".join(self._cell).strip())
            self._cell = None

    def handle_data(self, data):
        self.text.append(data)
        if self._cell is not None:
            self._cell.append(data)


def num(s):
    s = (s or "").replace(",", "").replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def parse_bizportal(html):
    """מחזיר dict: last (ש״ח), bids/asks רשימת (מחיר ש״ח, כמות)."""
    p = TableParser()
    p.feed(html)
    text = " ".join(p.text)
    m = re.search(r"שער אחרון\s*([\d,]+(?:\.\d+)?)\s*אגורות", text)
    last = num(m.group(1)) / 100.0 if m else None
    bids, asks = [], []
    for table in p.tables:
        if not table:
            continue
        header = " ".join(table[0])
        # טבלת ביקוש: % שינוי | כמות | שווי | לימיט ; טבלת היצע: לימיט | שווי | כמות | % שינוי
        is_bid = header.find("כמות") < header.find("לימיט") and "לימיט" in header
        is_ask = "לימיט" in header and header.find("לימיט") < header.find("כמות")
        if not (is_bid or is_ask):
            continue
        for row in table[1:]:
            cells = [num(c) for c in row]
            if len(cells) < 4 or any(c is None for c in cells):
                continue
            if is_bid:
                qty, price_ag = cells[1], cells[3]
            else:
                price_ag, qty = cells[0], cells[2]
            if price_ag > 0 and qty > 0:
                (bids if is_bid else asks).append((price_ag / 100.0, int(qty)))
    bids.sort(key=lambda x: -x[0])
    asks.sort(key=lambda x: x[0])
    return {"last": last, "bids": bids, "asks": asks}


def parse_globes(text):
    """ספר מגלובס (אגורות). סובלני לקטיעה: השדות בתחילת ה-JSON."""
    def field(name):
        m = re.search(r'"%s":"([^"]*)"' % name, text)
        return num(m.group(1)) if m else None
    last = field("LastDealRate") or field("LastKnownRate") or field("CloseRate")
    bids, asks = [], []
    for i in range(1, 6):
        bp, bq = field(f"BuyLimit{i}"), field(f"BuyVolume{i}")
        ap, aq = field(f"SellLimit{i}"), field(f"SellVolume{i}")
        if bp and bq:
            bids.append((bp / 100.0, int(bq)))
        if ap and aq:
            asks.append((ap / 100.0, int(aq)))
    bids.sort(key=lambda x: -x[0]); asks.sort(key=lambda x: x[0])
    return {"last": last / 100.0 if last else None, "bids": bids, "asks": asks}


_GLOBES_LOCK = threading.Lock()
_GLOBES_OPENER = None
_GLOBES_META = {}


def _read(opener, req, timeout):
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except http.client.IncompleteRead as exc:
        return exc.partial.decode("utf-8", errors="replace")


def fetch_globes(sec_id, timeout=12, deadline=None):
    """גלובס: חימום עמוד ל-Cookie/compNum, ואז GTOFeeder. ניסיונות עם המתנה."""
    global _GLOBES_OPENER
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
               "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
               "Accept-Language": "he-IL,he;q=0.9", "Accept-Encoding": "identity"}
    page = f"https://www.globes.co.il/portal/instrument.aspx?quote=TASE:{sec_id}"
    last_exc = None
    for attempt in range(3):
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("globes: total deadline exceeded")
            timeout = min(timeout, remaining)
        try:
            with _GLOBES_LOCK:
                if _GLOBES_OPENER is None:
                    jar = http.cookiejar.CookieJar()
                    _GLOBES_OPENER = urllib.request.build_opener(
                        urllib.request.HTTPCookieProcessor(jar))
                opener = _GLOBES_OPENER
                meta = _GLOBES_META.get(sec_id)
            if meta is None:
                html = _read(opener, urllib.request.Request(page, headers=headers), timeout)
                comp = re.search(r'id="insCompNum" value="([^"]*)"', html)
                typ = re.search(r'id="instypeid" value="([^"]*)"', html)
                meta = (comp.group(1) if comp else "", typ.group(1) if typ else "6")
                with _GLOBES_LOCK:
                    _GLOBES_META[sec_id] = meta
            data = urllib.parse.urlencode({
                "instrumentId": sec_id, "isRealTime": "false",
                "compNum": meta[0], "type": meta[1], "userId": "",
                "exchangeId": "45", "mode": "", "test": "0"}).encode()
            req = urllib.request.Request(
                "https://www.globes.co.il/Portal/Handlers/GTOFeeder.ashx",
                data=data, headers={**headers, "Referer": page,
                                    "X-Requested-With": "XMLHttpRequest"})
            book = parse_globes(_read(opener, req, timeout))
            if book["last"] is not None and (book["bids"] or book["asks"]):
                return book
            last_exc = RuntimeError("globes: no book")
        except Exception as exc:
            last_exc = exc
        pause = 0.8 * (attempt + 1)
        if deadline is not None:
            pause = min(pause, max(0.0, deadline - time.monotonic()))
        time.sleep(pause)
    raise last_exc or RuntimeError("globes: no data")


def fetch_book(sec_id, url_template=DEFAULT_URL, timeout=12, total_deadline=60):
    # מקור ראשי: גלובס ישירות. גיבוי: ביזפורטל ישירות ודרך מתווכים,
    # timeout קצר לכל מסלול, בלי לחזור על אותו מתווך שוב ושוב.
    deadline = time.monotonic() + total_deadline
    try:
        return fetch_globes(sec_id, timeout=timeout, deadline=deadline)
    except Exception:
        pass
    url = url_template.format(id=sec_id)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
               "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
               "Accept-Language": "he-IL,he;q=0.9",
               "Accept": "text/html,application/xhtml+xml"}
    bust = f"{url}?cb={int(time.time())}"
    routes = [(url, 6),
              ("https://api.allorigins.win/raw?url=" + urllib.parse.quote(bust, safe=""), 12),
              ("https://api.codetabs.com/v1/proxy?quest=" + bust, 8)]
    last_exc = None
    for u, t in routes:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("fetch_book: total deadline exceeded")
        t = min(t, remaining)
        try:
            req = urllib.request.Request(u, headers=headers)
            with urllib.request.urlopen(req, timeout=t) as resp:
                html = resp.read().decode("utf-8", errors="replace")
            book = parse_bizportal(html)
            if book["last"] is not None or book["bids"] or book["asks"]:
                return book
        except Exception as exc:
            last_exc = exc
    raise last_exc or RuntimeError("no data")


# ---------- חישובים ----------
def walk_cost(levels, qty):
    """עלות/תמורה בהליכה על רמות; None אם אין מספיק כמות."""
    total, left = 0.0, qty
    for price, q in levels:
        take = min(q, left)
        total += take * price
        left -= take
        if left == 0:
            return total
    return None


def crossed(book):
    """ספר מצטלב הוא שלב מכרז, לא מסחר רציף: אין התראה ממנו."""
    return bool(book["bids"] and book["asks"] and book["bids"][0][0] >= book["asks"][0][0])


def buy_options(stock, book, commission):
    """אפשרויות קנייה לפי הכללים, בלי כפולות, עם עלות כולל עמלה."""
    asks = book["asks"]
    if crossed(book) or not asks or not book["last"]:
        return None
    gap = (asks[0][0] - book["last"]) / book["last"] * 100.0
    cands = [("מינימום", stock["min_qty"])]
    if len(asks) >= 2:
        cands.append(("סילוק ראשון ויחידה מהשני", asks[0][1] + 1))
    if len(asks) >= 3:
        cands.append(("סילוק שני ויחידה מהשלישי", asks[0][1] + asks[1][1] + 1))
    options, seen = [], set()
    for label, qty in cands:
        if qty < stock["min_qty"] or qty in seen:
            continue
        seen.add(qty)
        gross = walk_cost(asks, qty)
        if gross is None:
            continue
        options.append({"label": label, "qty": qty,
                        "limit": asks[min(len(asks) - 1, _level_of(asks, qty))][0],
                        "cost": round(gross + commission, 2)})
    return {"gap_pct": round(gap, 2), "options": options}


def _level_of(levels, qty):
    acc = 0
    for i, (_, q) in enumerate(levels):
        acc += q
        if acc >= qty:
            return i
    return len(levels) - 1


def lot_net(lot, book, commission, tax_rate):
    """רווח נטו למנה לפי ממוצע משוקלל של קונים, עמלה בפועל ויחסית."""
    if crossed(book):
        return None
    proceeds = walk_cost(book["bids"], lot["qty"])
    if proceeds is None:
        return None
    cost = lot["qty"] * lot["buy_price"] + lot.get("buy_commission", commission)

    def net(sell_comm):
        profit = proceeds - sell_comm - cost
        tax = max(profit, 0.0) * tax_rate
        return profit - tax

    rel_comm = commission * lot["qty"] / lot["total_holding"] if lot.get("total_holding") else commission
    return {
        "proceeds": round(proceeds, 2),
        "wavg": round(proceeds / lot["qty"], 4),
        "cost": round(cost, 2),
        "net_actual": round(net(commission), 2),
        "net_actual_pct": round(net(commission) / cost * 100.0, 2),
        "net_relative": round(net(rel_comm), 2),
        "net_relative_pct": round(net(rel_comm) / cost * 100.0, 2),
    }


# ---------- צילום ספר ----------
def snapshot_due(now):
    """חלונות צילום: 10:30, סוף יום 17:05 שני-חמישי, 13:25 שישי."""
    t=now.hour*60+now.minute; wd=now.weekday()
    if wd>4: return None
    if 10*60+25<=t<=10*60+40: return "morning"
    if wd<=3 and 17*60<=t<=17*60+15: return "close"
    if wd==4 and 13*60+20<=t<=13*60+35: return "close"
    return None

def book_snapshot(stock, book):
    def side(levels):
        lv=levels[:5]; qty=sum(q for _,q in lv)
        return {"levels":[[pr,q] for pr,q in lv],"total_qty":qty,
                "wavg":round(sum(pr*q for pr,q in lv)/qty,4) if qty else None}
    bids,asks=side(book["bids"]),side(book["asks"])
    spread=None
    if book["bids"] and book["asks"]:
        spread=round((book["asks"][0][0]-book["bids"][0][0])/book["bids"][0][0]*100,2)
    return {"name":stock["name"],"id":str(stock["id"]),"last":book["last"],
            "crossed":crossed(book),"spread_pct":spread,"bids":bids,"asks":asks}

def save_snapshot(snap, dry_run):
    """שומר צילום בקובץ פרטי בימות המשיח, ממוזג לפי תאריך וסוג."""
    if dry_run or not os.environ.get("YEMOT_TOKEN"):
        print("[צילום יבש]")
        return False
    sys.path.insert(0, os.path.join(ROOT,"voice-alerts")); import yemot
    try: data=json.loads(yemot.download_text("ivr2:/checker/snapshots.json"))
    except Exception: data={}
    data.setdefault(snap["date"],{})[snap["kind"]]=snap
    # שומרים 60 יום אחרונים בלבד
    for k in sorted(data)[:-60]: del data[k]
    yemot.call("UploadTextFile",{"what":"ivr2:/checker/snapshots.json",
        "contents":json.dumps(data,ensure_ascii=False)})
    print("[צילום נשמר]")
    return True

# ---------- מצב התראות ----------
def load_state(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(path, state):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)


def _yemot():
    sys.path.insert(0, os.path.join(ROOT, "voice-alerts"))
    import yemot
    return yemot

def send_alert(text, dry_run, pending=None):
    """צינתוק רק אם מופעל ויש טוקן. לפניו: התראה ממתינה ותשובה לכל בחירה."""
    enabled = os.environ.get("ALERTS_ENABLED", "").lower() == "true"
    if dry_run or not enabled or not os.environ.get("YEMOT_TOKEN"):
        print("[יבש, לא נשלח צינתוק]")
        return False
    yemot = _yemot()
    if pending:
        yemot.call("UploadTextFile", {"what": "ivr2:/checker/pending.json",
            "contents": json.dumps(pending, ensure_ascii=False)})
        for key, opt in pending["keys"].items():
            yemot.call("UploadTextFile", {
                "what": f"ivr2:/1/{key}/000.tts", "contents": opt["response"]})
    yemot_path = os.path.join(ROOT, "voice-alerts", "yemot.py")
    subprocess.run([sys.executable, yemot_path, "alert", text], check=True, timeout=90)
    print("[נשלח צינתוק]")
    return True

def check_pending_key(now):
    """קורא הקשת אישור מהיומן ורושם אותה בהתראה הממתינה הפרטית."""
    if not os.environ.get("YEMOT_TOKEN"):
        return None
    yemot = _yemot()
    try:
        pending = json.loads(yemot.download_text("ivr2:/checker/pending.json"))
    except Exception:
        return None
    if pending.get("status") != "pending" or pending.get("chosen_key"):
        return None
    created = pending.get("created_at", "")
    res = yemot.check_approval(created[:10], created[11:19])
    entries = [e for e in res["entries"]
               if e["action"].split("_")[1] in pending.get("keys", {})]
    if not entries:
        if now.isoformat() > pending.get("expires_at", ""):
            pending["status"] = "expired"
            yemot.call("UploadTextFile", {"what": "ivr2:/checker/pending.json",
                "contents": json.dumps(pending, ensure_ascii=False)})
        return None
    key = entries[-1]["action"].split("_")[1]
    pending.update({"chosen_key": key, "chosen_at": now.isoformat(),
                    "status": "answered"})
    yemot.call("UploadTextFile", {"what": "ivr2:/checker/pending.json",
        "contents": json.dumps(pending, ensure_ascii=False)})
    print("[הקשה נקראה]")
    return pending

def make_pending(kind, name, sid, keys, now):
    return {"type": kind, "stock_name": name, "stock_id": sid, "keys": keys,
            "created_at": now.isoformat(),
            "expires_at": (now + datetime.timedelta(minutes=30)).isoformat(),
            "status": "pending", "chosen_key": None}


# ---------- ראשי ----------
def main():
    ap = argparse.ArgumentParser(description="בודק פער קנייה ורווח נטו למנות")
    ap.add_argument("--config", default=os.path.join(ROOT, "checker", "config.json"))
    ap.add_argument("--state", default=os.path.join(ROOT, "checker", "state.json"))
    ap.add_argument("--mock", help="קובץ JSON עם ספרי פקודות לדוגמה, במקום משיכה חיה")
    ap.add_argument("--force", action="store_true", help="בדוק גם מחוץ לשעות מסחר")
    ap.add_argument("--dry-run", action="store_true", help="לעולם לא לשלוח צינתוק")
    ap.add_argument("--snapshot", action="store_true", help="צלם ספר עכשיו, גם מחוץ לחלון")
    args = ap.parse_args()

    with open(args.config, encoding="utf-8") as fh:
        cfg = json.load(fh)
    # מנות אמיתיות נשמרות בקובץ פרטי בימות המשיח, לא בריפו.
    if not args.dry_run and not args.mock and not os.environ.get("YEMOT_TOKEN"):
        print("חסר טוקן, עוצר במצב אמיתי בלי הגדרות דוגמה.")
        return 1
    if os.environ.get("YEMOT_TOKEN"):
        try:
            sys.path.insert(0, os.path.join(ROOT, "voice-alerts"))
            import yemot
            private = json.loads(yemot.download_text("ivr2:/checker/lots.json"))
            if not private.get("stocks") or not private.get("lots"):
                raise ValueError("קובץ פרטי בלי מניות ומנות")
            if private.get("stocks"):
                cfg["stocks"] = [x for x in private["stocks"] if x.get("active", True)]
                print("נטען קובץ פרטי.")
            if private.get("lots"):
                cfg["lots"] = private["lots"]
                pass
            if "buy_alerts_enabled" in private:
                cfg["buy_alerts_enabled"] = bool(private["buy_alerts_enabled"])
            if "cash_balance" in private:
                cfg["cash_balance"] = float(private["cash_balance"])
        except Exception as exc:
            if not args.dry_run and not args.mock:
                print("טעינת קובץ פרטי נכשלה, עוצר.")
                return 1
            print("טעינת קובץ פרטי נכשלה, ממשיך עם דוגמה בבדיקה יבשה.")
    test_flag = os.path.join(ROOT, "checker", "TEST_ALERT")
    try:
        with open(test_flag, encoding="utf-8") as fh:
            test_on = fh.read().strip() == "1"
    except OSError:
        test_on = False
    if test_on:
        send_alert("בדיקת צינתוק. זו בדיקה בלבד, אין התראה אמיתית ואין לבצע כלום.", args.dry_run)
        return 0
    now = datetime.datetime.now(IL)
    if not args.force and not args.mock and not in_market_hours(now):
        print(f"{now:%Y-%m-%d %H:%M} שעון ישראל: מחוץ לשעות מסחר, לא בודק.")
        return 0

    mock = {}
    if args.mock:
        with open(args.mock, encoding="utf-8") as fh:
            mock = {str(k): {"last": v["last"],
                             "bids": [tuple(x) for x in v["bids"]],
                             "asks": [tuple(x) for x in v["asks"]]}
                    for k, v in json.load(fh).items()}

    commission = cfg.get("commission", 2.90)
    tax_rate = cfg.get("tax_rate", 0.25)
    gap_threshold = cfg.get("gap_threshold_pct", 1.5)
    state = load_state(args.state)
    today = now.strftime("%Y-%m-%d")
    books = {}
    prefetched = {}
    if not args.mock:
        def _fetch(stock):
            try:
                return str(stock["id"]), fetch_book(
                    str(stock["id"]), cfg.get("url_template", DEFAULT_URL)), None
            except Exception as exc:
                return str(stock["id"]), None, exc
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            for sid, book, exc in pool.map(_fetch, cfg["stocks"]):
                prefetched[sid] = (book, exc)

    for stock in cfg["stocks"]:
        sid = str(stock["id"])
        try:
            if args.mock:
                book = mock.get(sid)
            else:
                book, exc = prefetched.get(sid, (None, None))
                if exc is not None:
                    raise exc
        except Exception as exc:  # מקור לא נגיש: מדווחים וממשיכים
            print("משיכה נכשלה לנייר אחד.")
            continue
        if not book or book["last"] is None:
            print("אין נתונים מהמקור לנייר אחד.")
            continue
        books[sid] = book
        res = buy_options(stock, book, commission)
        if not res:
            print("נייר נמשך, אין היצע.")
            continue
        print("נייר נמשך.")
        balance = cfg.get("cash_balance")
        if balance is not None:
            res["options"] = [o for o in res["options"] if o["cost"] <= balance]
        if cfg.get("buy_alerts_enabled", True) and res["gap_pct"] >= gap_threshold and res["options"]:
            key = f"buy:{sid}:{today}"
            words = ["אחת", "שתיים", "שלוש", "ארבע"]
            opts = ". ".join(f"{words[i]}: {o['label']}, כ־{o['cost']:.0f} שקלים"
                              for i, o in enumerate(res["options"]))
            text = (f"קנייה, {stock['name']}, פער {res['gap_pct']:.1f} אחוז. {opts}. "
                    f"{words[len(res['options'])]}: דחייה.")
            if state.get(key):
                print("  כבר הותרע היום על אותה מניה, לא חוזר.")
            else:
                keys = {str(i+1): {"action": "buy", "label": o["label"],
                        "quantity": o["qty"], "limit": o["limit"],
                        "estimated_cost": o["cost"],
                        "response": f"נבחרה קנייה, {stock['name']}, {o['label']}. "
                                    "אבדוק מחיר ויתרה לפני ביצוע."}
                        for i, o in enumerate(res["options"])}
                keys[str(len(keys)+1)] = {"action": "reject", "label": "דחייה",
                    "response": "הקנייה נדחתה. לא יבוצע כלום."}
                if send_alert(text, args.dry_run,
                              make_pending("buy", stock["name"], sid, keys, now)):
                    state[key] = now.isoformat()
                elif not args.dry_run:
                    state[key] = now.isoformat()  # גם ביבש־מוגדר לא מציפים

    for lot in cfg.get("lots", []):
        sid = str(lot["stock_id"])
        book = books.get(sid)
        if not book:
            continue
        r = lot_net(lot, book, commission, tax_rate)
        if not r:
            print("מנה: אין מספיק קונים.")
            continue
        print("מנה חושבה.")
        pct = r["net_actual_pct"]
        level = 5 if pct >= cfg.get("sell_alert_2_pct", 5.0) else \
            3 if pct >= cfg.get("sell_alert_1_pct", 3.0) else 0
        key = f"sell:{lot['name']}"
        prev = state.get(key, {})
        if pct < cfg.get("sell_reset_pct", 1.5):
            state[key] = {"alerted": 0}
        elif level and level > prev.get("alerted", 0):
            wait = "לחכות לחמישה אחוזים" if level == 3 else "לחכות לעלייה נוספת"
            text = (f"מכירה, {lot['name']}. רווח נטו {pct:.1f} אחוזים, "
                    f"כ־{r['net_actual']:.0f} שקלים. אחת: למכור {lot['qty']} יחידות עכשיו. "
                    f"שתיים: {wait}. שלוש: לא למכור.")
            keys = {"1": {"action": "sell", "label": "למכור עכשיו",
                          "quantity": lot["qty"],
                          "response": f"נבחרה מכירה, {lot['name']}. אבדוק מחיר לפני ביצוע."},
                    "2": {"action": "wait", "label": wait,
                          "response": "נבחר לחכות. ההתראה הבאה תישאר פעילה."},
                    "3": {"action": "do_not_sell", "label": "לא למכור",
                          "response": "נבחר לא למכור. לא יבוצע כלום."}}
            send_alert(text, args.dry_run,
                       make_pending("sell", lot["name"], sid, keys, now))
            state[key] = {"alerted": level, "at": now.isoformat()}

    if not args.dry_run:
        try:
            answered = check_pending_key(now)
            if answered and answered.get("type") == "sell":
                action = answered["keys"][answered["chosen_key"]]["action"]
                if action == "do_not_sell":
                    state[f"sell:{answered['stock_name']}"] = {"alerted": 99}
        except Exception as exc:
            print("קריאת הקשה נכשלה.")
    kind = "test" if args.snapshot else snapshot_due(now)
    if kind and books:
        save_snapshot({"date":today,"kind":kind,"at":now.isoformat(),
            "stocks":[book_snapshot(st,books[str(st["id"])]) for st in cfg["stocks"]
                      if str(st["id"]) in books]}, args.dry_run)
    save_state(args.state, state)
    if cfg["stocks"] and len(books) * 2 < len(cfg["stocks"]):
        print("פחות מחצי מהניירות נמשכו.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# rules rerun
