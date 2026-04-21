#!/usr/bin/env python3

import argparse
import json
import os
from collections import Counter, defaultdict


def parse_args():
    parser = argparse.ArgumentParser(
        description=(
            "Aggregate Encarsia verification_summary.json files and print "
            "an overall summary table."
        )
    )
    parser.add_argument(
        "-r",
        "--root",
        default=".",
        help="Root directory to search recursively (default: current directory).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum number of per-bug rows to print (default: 50).",
    )
    parser.add_argument(
        "--show-all",
        action="store_true",
        help="Show all per-bug rows (overrides --limit).",
    )
    parser.add_argument(
        "--host",
        default="ibex",
        help="Host directory under root (default: ibex).",
    )
    return parser.parse_args()


def find_summary_files(root, host):
    paths = []
    host_root = os.path.join(root, host)
    bug_type_dirs = [os.path.join(host_root, "driver"), os.path.join(host_root, "multiplexer")]

    for bug_type_dir in bug_type_dirs:
        if not os.path.isdir(bug_type_dir):
            continue
        for bug_id in sorted(os.listdir(bug_type_dir)):
            bug_dir = os.path.join(bug_type_dir, bug_id)
            if not os.path.isdir(bug_dir):
                continue
            summary_path = os.path.join(bug_dir, "verification_summary.json")
            if os.path.isfile(summary_path):
                paths.append(summary_path)
    return sorted(paths)


def load_summary(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    result = data.get("result", {})
    timing_ms = data.get("timing_ms", {})
    attempts = data.get("attempts", {})
    cegar = data.get("cegar", {})

    return {
        "path": path,
        "method": data.get("propagation_method", "-"),
        "sensitized": bool(result.get("sensitized", False)),
        "propagated": bool(result.get("propagated", False)),
        "failure_phase": result.get("failure_phase", "-"),
        "timeout_sens": bool(result.get("timeout_in_sensitization", False)),
        "timeout_prop": bool(result.get("timeout_in_propagation", False)),
        "total_ms": timing_ms.get("total"),
        "sens_ms": timing_ms.get("sensitization"),
        "prop_ms": timing_ms.get("propagation"),
        "attempts_sens": attempts.get("sensitization"),
        "attempts_prop": attempts.get("propagation"),
        "cegar_rounds": cegar.get("rounds"),
        "cegar_spurious": cegar.get("spurious_counterexamples"),
    }


def mean(values):
    cleaned = [v for v in values if isinstance(v, (int, float))]
    if not cleaned:
        return "-"
    return sum(cleaned) / len(cleaned)


def fmt_ms(value):
    if not isinstance(value, (int, float)):
        return "-"
    return f"{value / 1000.0:.3f}s"


def print_table(headers, rows):
    # Minimal ASCII table printer to avoid external dependencies.
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(str(cell)))

    def sep():
        return "+-" + "-+-".join("-" * w for w in widths) + "-+"

    def render_row(row):
        cells = [str(c).ljust(widths[i]) for i, c in enumerate(row)]
        return "| " + " | ".join(cells) + " |"

    print(sep())
    print(render_row(headers))
    print(sep())
    for row in rows:
        print(render_row(row))
    print(sep())


def main():
    args = parse_args()
    root = os.path.abspath(args.root)
    files = find_summary_files(root, args.host)

    if not files:
        print(
            "No verification_summary.json files found under: "
            f"{os.path.join(root, args.host, 'driver')} or "
            f"{os.path.join(root, args.host, 'multiplexer')}"
        )
        return 0

    summaries = []
    invalid_files = []
    for path in files:
        try:
            summaries.append(load_summary(path))
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            invalid_files.append((path, str(exc)))

    if not summaries:
        print("Found files, but none could be parsed successfully.")
        if invalid_files:
            print("\nParse errors:")
            for path, err in invalid_files:
                print(f"- {path}: {err}")
        return 1

    total = len(summaries)
    successes = sum(1 for s in summaries if s["propagated"])
    success_rate = (100.0 * successes / total) if total else 0.0

    by_phase = Counter(s["failure_phase"] for s in summaries)
    by_method = defaultdict(list)
    for s in summaries:
        by_method[s["method"]].append(s)

    print("\nOverall verification summary")
    overall_headers = ["Metric", "Value"]
    overall_rows = [
        ["Root", root],
        ["Parsed summaries", total],
        ["Propagated (success)", f"{successes} ({success_rate:.2f}%)"],
        ["Avg total time", fmt_ms(mean([s["total_ms"] for s in summaries]))],
        ["Avg sensitization time", fmt_ms(mean([s["sens_ms"] for s in summaries]))],
        ["Avg propagation time", fmt_ms(mean([s["prop_ms"] for s in summaries]))],
    ]
    print_table(overall_headers, overall_rows)

    print("\nBreakdown by propagation method")
    method_headers = [
        "Method",
        "Count",
        "Success",
        "Success %",
        "Avg total time",
        "Avg cegar rounds",
    ]
    method_rows = []
    for method in sorted(by_method.keys()):
        items = by_method[method]
        count = len(items)
        method_success = sum(1 for s in items if s["propagated"])
        method_rate = (100.0 * method_success / count) if count else 0.0
        method_rows.append(
            [
                method,
                count,
                method_success,
                f"{method_rate:.2f}%",
                fmt_ms(mean([s["total_ms"] for s in items])),
                f"{mean([s['cegar_rounds'] for s in items]):.2f}"
                if isinstance(mean([s["cegar_rounds"] for s in items]), (int, float))
                else "-",
            ]
        )
    print_table(method_headers, method_rows)

    print("\nBreakdown by failure_phase")
    phase_headers = ["failure_phase", "Count", "%"]
    phase_rows = []
    for phase, count in sorted(by_phase.items(), key=lambda x: (-x[1], x[0])):
        phase_rows.append([phase, count, f"{(100.0 * count / total):.2f}%"])
    print_table(phase_headers, phase_rows)

    print("\nPer-summary rows")
    detail_headers = [
        "method",
        "sensitized",
        "propagated",
        "failure_phase",
        "total_time",
        "file",
    ]
    detail_rows = [
        [
            s["method"],
            s["sensitized"],
            s["propagated"],
            s["failure_phase"],
            fmt_ms(s["total_ms"]),
            os.path.relpath(s["path"], root),
        ]
        for s in summaries
    ]
    detail_rows.sort(key=lambda r: (r[0], r[3], r[5]))
    if not args.show_all:
        detail_rows = detail_rows[: max(0, args.limit)]
    print_table(detail_headers, detail_rows)
    if not args.show_all and len(summaries) > len(detail_rows):
        print(
            f"Showing {len(detail_rows)} of {len(summaries)} rows. "
            "Use --show-all to print everything."
        )

    if invalid_files:
        print("\nSkipped unreadable files:")
        for path, err in invalid_files:
            print(f"- {path}: {err}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
