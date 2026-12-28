"""SIDE-STOCKS-DIAG-001: אבחון חד פעמי של מקורות המשיכה מתוך מכונת GitHub.

בלי סודות, בלי התראות, בלי נתונים פרטיים. נייר ציבורי אחד מקובץ הדוגמה.
מדפיס לכל מקור: קוד HTTP או סוג החריגה, זמן, והאם נמצא שער אחרון. לא מדפיס מחירים.
"""
import sys, time, pathlib, urllib.parse, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "checker"))
import checker

SEC = "1096049"  # נייר מקובץ הדוגמה הציבורי
url = checker.DEFAULT_URL.format(id=SEC)
cands = [
    ("bizportal direct", url),
    ("allorigins", "https://api.allorigins.win/raw?url=" + urllib.parse.quote(url, safe="")),
    ("codetabs", "https://api.codetabs.com/v1/proxy?quest=" + url),
    ("tase market home", "https://market.tase.co.il/"),
]
hdr = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
       "Accept-Language": "he-IL,he;q=0.9", "Accept": "text/html,application/xhtml+xml"}
for attempt in (1, 2):
    for name, u in cands:
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers=hdr), timeout=20) as r:
                html = r.read().decode("utf-8", errors="replace")
                code = r.status
            parsed = "n/a"
            if name != "tase market home":
                b = checker.parse_bizportal(html)
                parsed = "last=yes" if b["last"] is not None else "last=no"
                parsed += f" bids={'yes' if b['bids'] else 'no'} asks={'yes' if b['asks'] else 'no'}"
            res = f"HTTP {code} size={len(html)} {parsed}"
        except urllib.error.HTTPError as e:
            res = f"HTTP {e.code}"
        except Exception as e:
            res = f"{type(e).__name__}: {str(e)[:80]}"
        print(f"DIAG try{attempt} {name}: {res} t={time.monotonic()-t0:.1f}s", flush=True)
    time.sleep(5)
