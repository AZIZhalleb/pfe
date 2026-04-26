"""Evaluate categorization quality on a labeled Tunisian dataset."""

from __future__ import annotations

import csv
import sys
from collections import Counter
from pathlib import Path


def _safe_div(a: int, b: int) -> float:
    if b == 0:
        return 0.0
    return a / b


def main() -> None:
    base = Path(__file__).resolve().parent.parent
    if str(base) not in sys.path:
        sys.path.insert(0, str(base))

    from app.services.categorize import categorize_text_detail

    csv_path = base / "data" / "tunisian_feedback_labeled.csv"
    if not csv_path.exists():
        raise FileNotFoundError(f"Dataset introuvable: {csv_path}")

    rows: list[dict[str, str]] = []
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(row)

    if not rows:
        print("Dataset vide.")
        return

    total = len(rows)
    ok_category = 0
    ok_urgency = 0
    ok_sentiment = 0
    ok_all = 0
    by_source: Counter[str] = Counter()
    sentiment_confusions: Counter[tuple[str, str]] = Counter()

    for row in rows:
        text = (row.get("text") or "").strip()
        expected_cat = (row.get("category") or "").strip()
        expected_urg = (row.get("urgency") or "").strip()
        expected_sent = (row.get("sentiment") or "").strip()

        pred_cat, pred_urg, pred_sent, src = categorize_text_detail(text)
        by_source[src] += 1

        c_ok = pred_cat == expected_cat
        u_ok = pred_urg == expected_urg
        s_ok = pred_sent == expected_sent
        if c_ok:
            ok_category += 1
        if u_ok:
            ok_urgency += 1
        if s_ok:
            ok_sentiment += 1
        if c_ok and u_ok and s_ok:
            ok_all += 1

        sentiment_confusions[(expected_sent, pred_sent)] += 1

    print("=== Evaluation Tunisien ===")
    print(f"Rows: {total}")
    print(f"Category accuracy: {_safe_div(ok_category, total):.2%}")
    print(f"Urgency accuracy : {_safe_div(ok_urgency, total):.2%}")
    print(f"Sentiment accuracy: {_safe_div(ok_sentiment, total):.2%}")
    print(f"Exact match (3 labels): {_safe_div(ok_all, total):.2%}")
    print()

    print("By source:")
    for src, count in by_source.most_common():
        print(f"- {src}: {count}")
    print()

    print("Sentiment confusion matrix (expected -> predicted):")
    labels = ("positif", "neutre", "négatif")
    for e in labels:
        parts = []
        for p in labels:
            parts.append(f"{p}:{sentiment_confusions[(e, p)]}")
        print(f"- {e} -> " + ", ".join(parts))


if __name__ == "__main__":
    main()
