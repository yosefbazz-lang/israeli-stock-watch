"""בדיקת נאמנות כללים: המסמך המרכזי חייב להכיל את הספים והנוסחים."""
import pathlib, sys
doc = (pathlib.Path(__file__).parent.parent / "docs" / "rules-and-messages.md").read_text(encoding="utf-8")
required = ["1.5%", "3%", "5%", "500", "דחייה", "לא למכור", "לחכות לחמישה אחוזים",
            "ivr2:/checker/lots.json", "10:30", "17:05", "13:25"]
missing = [x for x in required if x not in doc]
if missing:
    print("חסר במסמך הכללים:", missing); sys.exit(1)
print("נאמנות כללים עברה.")
