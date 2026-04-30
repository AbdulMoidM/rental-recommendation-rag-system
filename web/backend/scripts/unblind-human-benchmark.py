#!/usr/bin/env python3
import argparse
import csv
import json
from pathlib import Path

try:
    from numbers_parser import Document
except Exception:  # pragma: no cover
    Document = None


def load_blind_key(path):
    mapping = {}
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            mapping[row["benchmark_id"]] = {
                "A": row["response_a_model"],
                "B": row["response_b_model"],
            }
    return mapping


def read_human_rows(path):
    path = Path(path)
    if path.suffix.lower() == ".numbers":
        if Document is None:
            raise SystemExit("numbers_parser is required to read .numbers reviewer files")
        doc = Document(str(path))
        table = doc.sheets[0].tables[0]
        rows = table.rows(values_only=True)
        if not rows:
            return []
        headers = rows[0]
        return [dict(zip(headers, row)) for row in rows[1:]]

    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def parse_float(value):
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None


def normalize_choice(value):
    text = str(value or "").strip().lower()
    if text in {"a", "response_a", "response a"}:
        return "A"
    if text in {"b", "response_b", "response b"}:
        return "B"
    if text == "tie":
        return "tie"
    return ""


def score_winner(base_score, rag_score):
    if base_score is None or rag_score is None:
        return ""
    if rag_score > base_score:
        return "rag"
    if base_score > rag_score:
        return "base"
    return "tie"


def summarize_winners(values):
    return {
        "rag_wins": sum(1 for value in values if value == "rag"),
        "base_wins": sum(1 for value in values if value == "base"),
        "ties": sum(1 for value in values if value == "tie"),
    }


def mean(values):
    clean = [value for value in values if value is not None]
    return (sum(clean) / len(clean)) if clean else None


def unblind_rows(rows, blind_key):
    output_rows = []
    overall_winners = []
    url_winners = []
    content_winners = []
    url_diffs = []
    content_diffs = []

    for row in rows:
        benchmark_id = row.get("benchmark_id")
        mapping = blind_key.get(benchmark_id)
        if not mapping:
            continue

        response_a_model = mapping["A"]
        response_b_model = mapping["B"]

        a_url = parse_float(row.get("response_a_url_score"))
        b_url = parse_float(row.get("response_b_url_score"))
        a_content = parse_float(row.get("response_a_content_score"))
        b_content = parse_float(row.get("response_b_content_score"))

        base_url = a_url if response_a_model == "base" else b_url
        rag_url = a_url if response_a_model == "rag" else b_url
        base_content = a_content if response_a_model == "base" else b_content
        rag_content = a_content if response_a_model == "rag" else b_content

        overall_choice = normalize_choice(row.get("overall_winner") or row.get("winner"))
        if overall_choice == "tie":
            overall_winner = "tie"
        elif overall_choice in {"A", "B"}:
            overall_winner = mapping[overall_choice]
        else:
            overall_winner = ""

        url_winner = score_winner(base_url, rag_url)
        content_winner = score_winner(base_content, rag_content)

        if overall_winner:
            overall_winners.append(overall_winner)
        if url_winner:
            url_winners.append(url_winner)
        if content_winner:
            content_winners.append(content_winner)
        if base_url is not None and rag_url is not None:
            url_diffs.append(rag_url - base_url)
        if base_content is not None and rag_content is not None:
            content_diffs.append(rag_content - base_content)

        output_row = dict(row)
        output_row.update(
            {
                "response_a_model": response_a_model,
                "response_b_model": response_b_model,
                "base_model_position": "A" if response_a_model == "base" else "B",
                "rag_model_position": "A" if response_a_model == "rag" else "B",
                "base_url_score": "" if base_url is None else base_url,
                "rag_url_score": "" if rag_url is None else rag_url,
                "base_content_score": "" if base_content is None else base_content,
                "rag_content_score": "" if rag_content is None else rag_content,
                "overall_winner_unblinded": overall_winner,
                "url_winner_unblinded": url_winner,
                "content_winner_unblinded": content_winner,
            }
        )
        output_rows.append(output_row)

    summary = {
        "n": len(output_rows),
        "overall_eval": summarize_winners(overall_winners),
        "url_eval": summarize_winners(url_winners),
        "content_eval": summarize_winners(content_winners),
        "mean_url_score_diff_rag_minus_base": mean(url_diffs),
        "mean_content_score_diff_rag_minus_base": mean(content_diffs),
    }
    return output_rows, summary


def write_csv(path, rows):
    fieldnames = []
    for row in rows:
        for key in row.keys():
            if key not in fieldnames:
                fieldnames.append(key)

    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--human-input", required=True, help="CSV or .numbers reviewer file")
    parser.add_argument("--blind-key", required=True, help="Blind key CSV")
    parser.add_argument("--output-csv", required=True, help="Output unblinded CSV")
    parser.add_argument("--output-json", required=True, help="Output summary JSON")
    args = parser.parse_args()

    rows = read_human_rows(args.human_input)
    blind_key = load_blind_key(args.blind_key)
    output_rows, summary = unblind_rows(rows, blind_key)

    output_csv = Path(args.output_csv)
    output_json = Path(args.output_json)
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    output_json.parent.mkdir(parents=True, exist_ok=True)

    write_csv(output_csv, output_rows)
    output_json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({"output_csv": str(output_csv), "output_json": str(output_json), "summary": summary}, indent=2))


if __name__ == "__main__":
    main()
