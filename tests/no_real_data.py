"""בדיקת ניקיון: אסור סוד, טלפון ישראלי, או טוקן במאגר הציבורי."""
import pathlib, re, sys
ROOT = pathlib.Path(__file__).parent.parent
PATTERNS = [r"05\d[- ]?\d{7}", r"07\d[- ]?\d{7}", r"token\s*=\s*['\"][^'\"]{8,}",
            r"YEMOT_TOKEN\s*=\s*(?!<|\.\.\.)\S{6,}", r"password\s*[:=]\s*\S+"]
bad = []
for p in ROOT.rglob("*"):
    if p.is_file() and ".git" not in p.parts and p.suffix in {".py", ".md", ".json", ".yml", ".txt"}:
        if p.name == "no_real_data.py":
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for pat in PATTERNS:
            if re.search(pat, text):
                bad.append(f"{p.relative_to(ROOT)}: {pat}")
if bad:
    print("נמצא חשד לנתון אמיתי:"); print("\n".join(bad)); sys.exit(1)
print("ניקיון עבר: אין סוד, טלפון או טוקן במאגר.")
