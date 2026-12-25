"""בדיקת ניקיון: אסור סוד, טלפון, דוא״ל אמיתי או מזהה תיקייה במאגר הציבורי.

הדיווח נותן קובץ, שורה וקטגוריה בלבד, בלי הערך עצמו.
"""
import pathlib, re, sys
ROOT = pathlib.Path(__file__).parent.parent
OK_MAIL = re.compile(r"(?i)^(noreply@(anthropic|openai|github)\.com|[^@]*@users\.noreply\.github\.com|[^@]*@(t\.)?test|[^@]*@example\.(com|org))$")
PATTERNS = [
    ("טלפון ישראלי", re.compile(r"05\d[- ]?\d{7}|07\d[- ]?\d{7}")),
    ("טוקן", re.compile(r"token\s*=\s*['\"][^'\"]{8,}", re.I)),
    ("טוקן ימות המשיח", re.compile(r"YEMOT_TOKEN\s*=\s*(?!<|\.\.\.)\S{6,}")),
    ("סיסמה", re.compile(r"password\s*[:=]\s*\S+", re.I)),
    ("מזהה תיקייה", re.compile(r"(?:BK_FOLDER|FILES_FOLDER|FOLDER_ID|FILE_ID|DRIVE_ID)\s*=\s*['\"][A-Za-z0-9_-]{20,}['\"]")),
    ("מזהה תיקייה בקישור", re.compile(r"(?:drive|docs)\.google\.com/\S*(?:folders/|/d/|open\?id=)[A-Za-z0-9_-]{20,}")),
]
MAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

def scan(root):
    bad = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or ".git" in p.parts or p.suffix not in {".py", ".md", ".json", ".yml", ".txt"}:
            continue
        if p.name == "no_real_data.py":
            continue
        for lineno, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            for category, pat in PATTERNS:
                if pat.search(line):
                    bad.append(f"{p.relative_to(root)}:{lineno}: {category}")
            for mail in MAIL.findall(line):
                if not OK_MAIL.match(mail):
                    bad.append(f"{p.relative_to(root)}:{lineno}: דוא״ל שאינו דמה")
    return bad

def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        root = pathlib.Path(d)
        (root / "bad.txt").write_text("BK_FOLDER = 'AAAAAAAAAAAAAAAAAAAAAAAA'\nmail someone@real-domain.co.il\nhttps://drive.google.com/drive/folders/BBBBBBBBBBBBBBBBBBBBBBBB\n", encoding="utf-8")
        (root / "good.txt").write_text("BK_FOLDER = ''\nmail noreply@github.com\n", encoding="utf-8")
        bad = scan(root)
        assert any("מזהה תיקייה" in b for b in bad), bad
        assert any("מזהה תיקייה בקישור" in b for b in bad), bad
        assert any("דוא״ל" in b for b in bad), bad
        assert not any("good.txt" in b for b in bad), bad
        assert not any("AAAA" in b or "BBBB" in b or "someone@" in b for b in bad), bad
    print("מבחן שלילי עבר: מזהה מדומה נתפס, קובץ נקי עובר, בלי הדפסת ערכים.")

if "--selftest" in sys.argv:
    selftest()
    sys.exit(0)
selftest()
bad = scan(ROOT)
if bad:
    print("נמצא חשד לנתון אמיתי:"); print("\n".join(bad)); sys.exit(1)
print("ניקיון עבר: אין סוד, טלפון, דוא״ל אמיתי או מזהה תיקייה במאגר.")
