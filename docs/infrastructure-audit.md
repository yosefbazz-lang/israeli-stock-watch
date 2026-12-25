# תשתית מהמאגר המקביל — בדיקה מקיפה והתאמה

נבדק מאגר CRM-tool-2: AGENTS.md, מרכז הודעות, מסמכי docs, תבניות Issue ו־PR, workflows ובדיקות. מה שרלוונטי הותאם לכאן. מה ששייך לאפליקציית CRM בלבד לא הועתק.

## מה הותאם

1. מחלקות דינמיות: docs/departments.md
2. מרכז הודעות: outbox/ ותבניות Issue
3. חבילת פתיחה: docs/STATE.md
4. החלפת בעלות: docs/model-handoff.md
5. הפרדת אחריות: docs/RESPONSIBILITY-SEPARATION.md
6. תוכנית בדיקות ותחזוקה: docs/TEST-PLAN.md, docs/MAINTENANCE.md
7. יומן החלטות: docs/decisions.md
8. בדיקות אוטומטיות: tests/ ו־tools/check.py, כולל ניקיון סודות ונאמנות כללים
9. תבנית PR עם בעלים נוכחי, תגית מחלקה וראיות

## מה לא הועתק ולמה

1. בדיקות פריסה בשישה רוחבים וצילומי מסך: שייכות לממשק CRM, לא למעקב מניות. הן גם אכלו מכסת Actions.
2. גרסאות, מזהי IMP ופרסום לכלי חי: אין כאן כלי חי לפרסם.
3. גיבוי דרייב ומבנה נתוני CRM: הנתונים כאן בקובץ פרטי בימות המשיח.
4. שמות חתימה קבועים של שיחות CRM: כאן שם קבוע לכל מודל שמצטרף, לפי הודעת הקבלה.

## ממתין להתקנה ידנית של המשתמש

גיטהב לא נותן למודל להעלות קבצי תזמון. שלושת הקבצים הבאים מוכנים כאן להעתקה, אחד בכל פעם, מתוך החשבון: הריפו, Add file, Create new file, שם הקובץ, הדבקת התוכן, Commit changes.


### .github/workflows/ci.yml

```yaml
name: בדיקות
on:
  push:
  pull_request:
permissions:
  contents: read
jobs:
  check:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - name: כל הבדיקות
        run: python3 tools/check.py
```


### .github/workflows/pr-rules.yml

```yaml
name: כללי PR
on:
  pull_request:
permissions:
  contents: read
jobs:
  rules:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - name: שורת בעלים נוכחי ותגית מחלקה
        env:
          BODY: ${{ github.event.pull_request.body }}
        run: |
          echo "$BODY" | grep -q "בעלים נוכחי:" || { echo "חסרה שורת בעלים נוכחי"; exit 1; }
          echo "$BODY" | grep -q "\[מחלקה:" || { echo "חסרה תגית מחלקה"; exit 1; }
          echo "כללי PR עברו."
```


### .github/workflows/watchdog.yml

```yaml
name: שומר עצירות
on:
  schedule:
    - cron: "15 11,14,17 * * 1-4"
      timezone: "Asia/Jerusalem"
    - cron: "15 11,13 * * 5"
      timezone: "Asia/Jerusalem"
  workflow_dispatch:
permissions:
  contents: read
  actions: read
jobs:
  watchdog:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - name: בדיקת הרצה אחרונה של מעקב מניות
        env:
          GH_TOKEN: ${{ github.token }}
        run: |
          last=$(gh api "repos/${{ github.repository }}/actions/workflows/stock-watch.yml/runs?per_page=1" --jq '.workflow_runs[0] | "\(.status) \(.conclusion) \(.created_at)"')
          echo "הרצה אחרונה: $last"
          echo "$last" | grep -q "completed success" || { echo "ההרצה האחרונה לא הצליחה או לא הסתיימה"; exit 1; }
```
