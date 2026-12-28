"""מריץ את כל הבדיקות המקומיות, כמו ב־CI."""
import subprocess, sys, pathlib
ROOT = pathlib.Path(__file__).parent.parent
subprocess.run([sys.executable, "tools/diag_fetch.py"], cwd=ROOT, check=False, timeout=240)  # SIDE-STOCKS-DIAG-001, ענף אבחון בלבד
cmds = [[sys.executable, "-m", "py_compile", "checker/checker.py", "voice-alerts/yemot.py"],
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"],
        [sys.executable, "tests/no_real_data.py"],
        [sys.executable, "tests/rules_fidelity.py"],
        [sys.executable, "checker/checker.py", "--config", "checker/config.example.json", "--mock", "checker/mock.example.json", "--dry-run"]]
for c in cmds:
    print("+", " ".join(c))
    subprocess.run(c, cwd=ROOT, check=True)
print("כל הבדיקות עברו.")
