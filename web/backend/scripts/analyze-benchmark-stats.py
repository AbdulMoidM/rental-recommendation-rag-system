#!/usr/bin/env python3
import argparse
import csv
import json
import math
from pathlib import Path

try:
    from numbers_parser import Document
except Exception:  # pragma: no cover
    Document = None


def two_sided_sign_test_pvalue(successes, trials):
    if trials <= 0:
        return 1.0
    tail = sum(math.comb(trials, k) for k in range(0, successes + 1)) / (2 ** trials)
    upper = sum(math.comb(trials, k) for k in range(successes, trials + 1)) / (2 ** trials)
    return min(1.0, 2.0 * min(tail, upper))


def paired_t_statistic(differences):
    clean = [float(value) for value in differences if value is not None]
    n = len(clean)
    if n < 2:
        return None
    mean_diff = sum(clean) / n
    variance = sum((value - mean_diff) ** 2 for value in clean) / (n - 1)
    std = math.sqrt(variance)
    if std == 0:
        return None
    return mean_diff / (std / math.sqrt(n))


def summarize_winners(winners):
    rag_wins = sum(1 for winner in winners if winner == "rag")
    base_wins = sum(1 for winner in winners if winner == "base")
    ties = sum(1 for winner in winners if winner == "tie")
    decisive = rag_wins + base_wins
    sign_successes = min(rag_wins, base_wins)

    return {
        "rag_wins": rag_wins,
        "base_wins": base_wins,
        "ties": ties,
        "decisive_pairs": decisive,
        "sign_test_pvalue": two_sided_sign_test_pvalue(sign_successes, decisive) if decisive else 1.0,
    }


def summarize_block(records, block_name, winner_key="winner", base_key="base_score", rag_key="rag_score"):
    winners = [record.get(winner_key, "tie") for record in records]
    score_diffs = []
    for record in records:
        base_score = record.get(base_key)
        rag_score = record.get(rag_key)
        if base_score is not None and rag_score is not None:
            score_diffs.append(float(rag_score) - float(base_score))

    return {
        "block": block_name,
        "winner_summary": summarize_winners(winners),
        "mean_score_diff_rag_minus_base": (sum(score_diffs) / len(score_diffs)) if score_diffs else None,
        "paired_t_statistic_score_diff": paired_t_statistic(score_diffs),
    }


def analyze_judge_json(path):
    data = json.loads(Path(path).read_text())
    judgments = data.get("judgments", [])
    url_records = []
    content_records = []
    for item in judgments:
        url_eval = item.get("url_eval", {})
        content_eval = item.get("content_eval", {})
        url_records.append(url_eval)
        content_records.append(content_eval)
    return {
        "source_type": "llm_judge_json",
        "path": str(path),
        "n": len(judgments),
        "url_eval": summarize_block(url_records, "url_eval"),
        "content_eval": summarize_block(content_records, "content_eval"),
    }


def load_blind_key(path):
    mapping = {}
    with open(path, newline="") as handle:
        for row in csv.DictReader(handle):
            mapping[row["benchmark_id"]] = {
                "A": row["response_a_model"],
                "B": row["response_b_model"],
            }
    return mapping


def normalize_winner(value):
    text = str(value or "").strip().lower()
    if text in {"a", "response_a", "response a"}:
        return "A"
    if text in {"b", "response_b", "response b"}:
        return "B"
    if text == "tie":
        return "tie"
    return ""


def read_human_rows(path):
    path = Path(path)
    if path.suffix.lower() == ".numbers":
        if Document is None:
            raise SystemExit("numbers_parser is required to read .numbers human review files")
        doc = Document(str(path))
        table = doc.sheets[0].tables[0]
        rows = table.rows(values_only=True)
        if not rows:
            return []
        headers = rows[0]
        return [dict(zip(headers, row)) for row in rows[1:]]

    with open(path, newline="") as handle:
        return list(csv.DictReader(handle))


def analyze_human_csv(path, blind_key_path):
    blind_key = load_blind_key(blind_key_path)
    rows = read_human_rows(path)
    overall_records = []
    url_records = []
    content_records = []

    for row in rows:
        benchmark_id = row["benchmark_id"]
        mapping = blind_key.get(benchmark_id)
        if not mapping:
            continue

        overall_token = normalize_winner(row.get("overall_winner") or row.get("winner"))
        if overall_token == "tie":
            overall_records.append({"winner": "tie"})
        elif overall_token in {"A", "B"}:
            overall_records.append({"winner": mapping[overall_token]})

        def parse_float(value):
            try:
                return float(value) if value not in (None, "") else None
            except ValueError:
                return None

        a_url = parse_float(row.get("response_a_url_score"))
        b_url = parse_float(row.get("response_b_url_score"))
        if a_url is not None and b_url is not None:
            rag_url = a_url if mapping["A"] == "rag" else b_url
            base_url = a_url if mapping["A"] == "base" else b_url
            url_records.append({
                "winner": "rag" if rag_url > base_url else "base" if base_url > rag_url else "tie",
                "base_score": base_url,
                "rag_score": rag_url,
            })

        a_content = parse_float(row.get("response_a_content_score"))
        b_content = parse_float(row.get("response_b_content_score"))
        if a_content is not None and b_content is not None:
            rag_content = a_content if mapping["A"] == "rag" else b_content
            base_content = a_content if mapping["A"] == "base" else b_content
            content_records.append({
                "winner": "rag" if rag_content > base_content else "base" if base_content > rag_content else "tie",
                "base_score": base_content,
                "rag_score": rag_content,
            })

    return {
        "source_type": "human_rating_csv",
        "path": str(path),
        "blind_key_path": str(blind_key_path),
        "n": len(rows),
        "overall_eval": {
            "block": "overall_eval",
            "winner_summary": summarize_winners([record["winner"] for record in overall_records]),
            "mean_score_diff_rag_minus_base": None,
            "paired_t_statistic_score_diff": None,
        },
        "url_eval": summarize_block(url_records, "url_eval"),
        "content_eval": summarize_block(content_records, "content_eval"),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--judge-json", action="append", default=[], help="Path to LLM judge JSON output.")
    parser.add_argument(
        "--human-csv",
        action="append",
        default=[],
        help="Path to a human reviewer CSV. Use with --blind-key.",
    )
    parser.add_argument("--blind-key", help="Blind key CSV for human reviewer files.")
    args = parser.parse_args()

    reports = []

    for path in args.judge_json:
        reports.append(analyze_judge_json(path))

    if args.human_csv:
        if not args.blind_key:
            raise SystemExit("--blind-key is required when using --human-csv")
        for path in args.human_csv:
            reports.append(analyze_human_csv(path, args.blind_key))

    print(json.dumps({"reports": reports}, indent=2))


if __name__ == "__main__":
    main()
