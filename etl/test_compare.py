"""Quick check of the competitor comparison tool. Run: .venv/Scripts/python etl/test_compare.py"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
sys.stdout.reconfigure(encoding="utf-8")
from app.compare import compare_with_competitors  # noqa: E402

CASES = [
    ("home loan interest rate", "salaried", ""),
    ("senior citizen fixed deposit rate 1 year", "", "SBI, ICICI"),
]
for args in CASES:
    t0 = time.time()
    r = compare_with_competitors(*args)
    print(f"=== {args}  ({time.time() - t0:.1f}s)")
    for row in r["rows"]:
        print(f"   {row['bank']:<15} | {row.get('rate')} | {row.get('verification')} | {row.get('source')} | {row.get('effective_date')}")
    print("   pitch:", r["pitch_points"])
    print("   summary:", r["summary"])
