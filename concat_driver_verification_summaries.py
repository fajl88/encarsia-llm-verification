#!/usr/bin/env python3

import argparse
import json
import os


def parse_args():
    parser = argparse.ArgumentParser(
        description=(
            "Collect all driver verification_summary.json files into "
            "a single JSON document."
        )
    )
    parser.add_argument(
        "-r",
        "--root",
        default=".",
        help="Injection root directory (default: current directory).",
    )
    parser.add_argument(
        "--host",
        default="ibex",
        help="Host directory under root (default: ibex).",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="driver_verification_summaries.json",
        help="Output JSON file path (default: driver_verification_summaries.json).",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    root = os.path.abspath(args.root)
    driver_root = os.path.join(root, args.host, "driver")

    if not os.path.isdir(driver_root):
        print(f"Driver directory not found: {driver_root}")
        return 1

    combined = {}
    skipped = {}

    for bug_name in sorted(os.listdir(driver_root)):
        bug_dir = os.path.join(driver_root, bug_name)
        if not os.path.isdir(bug_dir):
            continue

        summary_path = os.path.join(bug_dir, "verification_summary.json")
        if not os.path.isfile(summary_path):
            continue

        try:
            with open(summary_path, "r", encoding="utf-8") as f:
                combined[bug_name] = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            skipped[bug_name] = str(exc)

    output_path = os.path.abspath(args.output)
    output_payload = {
        "root": root,
        "host": args.host,
        "driver_directory": driver_root,
        "count": len(combined),
        "summaries": combined,
    }
    if skipped:
        output_payload["skipped"] = skipped

    with open(output_path, "w", encoding="utf-8") as out:
        json.dump(output_payload, out, indent=2, sort_keys=True)
        out.write("\n")

    print(f"Wrote {len(combined)} summaries to: {output_path}")
    if skipped:
        print(f"Skipped {len(skipped)} summaries due to parse/read errors.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
