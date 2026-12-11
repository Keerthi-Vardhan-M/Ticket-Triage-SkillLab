"""Run the hand-labeled eval set through the triage function and report accuracy.

Usage:  python evaluate.py
Needs GROQ_API_KEY. Writes eval_results.json (shown in the app's header badge).
"""
import json
import sys
import time
from pathlib import Path

from main import TriageError, triage_text

BASE_DIR = Path(__file__).resolve().parent
FIELDS = ["category", "priority", "sentiment", "team"]


def main() -> int:
    dataset = json.loads((BASE_DIR / "eval_dataset.json").read_text(encoding="utf-8"))
    total = len(dataset)
    correct = {f: 0 for f in FIELDS}
    mismatches, failures = [], 0

    for i, item in enumerate(dataset, start=1):
        print(f"[{i:>2}/{total}] {item['text'][:70]}")
        try:
            pred = triage_text(item["text"])
        except TriageError as exc:
            failures += 1
            print(f"        FAILED: {exc}")
            continue
        for field in FIELDS:
            got = getattr(pred, field)
            if got == item[field]:
                correct[field] += 1
            else:
                mismatches.append((i, field, item[field], got, item["text"]))
        time.sleep(0.5)  # be gentle with rate limits

    print("\n=== Accuracy report ===")
    for field in FIELDS:
        print(f"{field:<10} {correct[field]:>2}/{total}  {correct[field] / total * 100:5.1f}%")
    overall = sum(correct.values()) / (total * len(FIELDS)) * 100
    print(f"\n{overall:.0f}% accuracy on {total} hand-labeled tickets (all fields combined)")
    if failures:
        print(f"{failures} ticket(s) failed to triage and count as wrong.")

    if mismatches:
        print("\n=== Mismatches ===")
        for i, field, expected, got, text in mismatches:
            print(f"#{i} {field}: expected {expected!r}, got {got!r}\n    {text}")

    (BASE_DIR / "eval_results.json").write_text(
        json.dumps({"overall_accuracy": round(overall, 1), "per_field": {f: round(correct[f] / total * 100, 1) for f in FIELDS}, "tickets": total}, indent=2),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
