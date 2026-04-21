#!/usr/bin/env python3
"""Audit campaign outputs for batching and manifest policy violations."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path


REQUIRED_MANIFEST_KEYS = {
    "bug_id",
    "attempt",
    "workdir",
    "command_exact",
    "candidate_sha256",
    "python_path",
    "fusesoc_path",
}


@dataclass
class Violation:
    code: str
    path: str
    detail: str


def load_json(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def iter_attempt_dirs(campaign_root: Path) -> list[tuple[int, int, Path]]:
    out: list[tuple[int, int, Path]] = []
    for bug_dir in sorted(campaign_root.glob("bug_*")):
        if not bug_dir.is_dir():
            continue
        try:
            bug_id = int(bug_dir.name.split("_", 1)[1])
        except Exception:
            continue
        for attempt_dir in sorted(bug_dir.glob("attempt_*")):
            if not attempt_dir.is_dir():
                continue
            try:
                attempt = int(attempt_dir.name.split("_", 1)[1])
            except Exception:
                continue
            out.append((bug_id, attempt, attempt_dir))
    return out


def audit(campaign_root: Path) -> list[Violation]:
    violations: list[Violation] = []
    attempts = iter_attempt_dirs(campaign_root)
    by_bug: dict[int, list[tuple[int, Path]]] = {}
    for bug_id, attempt, adir in attempts:
        by_bug.setdefault(bug_id, []).append((attempt, adir))

    for bug_id, items in by_bug.items():
        items.sort(key=lambda x: x[0])
        expected = 1
        for attempt, adir in items:
            if attempt != expected:
                violations.append(
                    Violation(
                        "attempt_gap_or_reorder",
                        str(adir),
                        f"Bug {bug_id}: expected attempt_{expected}, found attempt_{attempt}",
                    )
                )
                expected = attempt
            expected += 1

            manifest_path = adir / "attempt_manifest.json"
            manifest = load_json(manifest_path)
            if manifest is None:
                violations.append(
                    Violation("missing_manifest", str(adir), "attempt_manifest.json missing or invalid")
                )
                continue

            missing = sorted(REQUIRED_MANIFEST_KEYS - set(manifest.keys()))
            if missing:
                violations.append(
                    Violation(
                        "manifest_missing_fields",
                        str(manifest_path),
                        f"Missing keys: {', '.join(missing)}",
                    )
                )

            if attempt > 1:
                if not manifest.get("prior_attempt_ref"):
                    violations.append(
                        Violation(
                            "missing_prior_attempt_ref",
                            str(manifest_path),
                            "Attempts >1 must include prior_attempt_ref",
                        )
                    )
                if not manifest.get("delta_from_prior"):
                    violations.append(
                        Violation(
                            "missing_delta_from_prior",
                            str(manifest_path),
                            "Attempts >1 must include delta_from_prior",
                        )
                    )
                prior_result = adir.parent / f"attempt_{attempt-1}" / "result.json"
                if not prior_result.is_file():
                    violations.append(
                        Violation(
                            "prior_result_missing",
                            str(adir),
                            f"Missing prior result.json for attempt_{attempt-1}",
                        )
                    )

            result = load_json(adir / "result.json")
            if result is None:
                violations.append(Violation("missing_result", str(adir), "result.json missing or invalid"))
                continue

            if result.get("execution_error") and result.get("triggered") is True:
                violations.append(
                    Violation(
                        "infra_outcome_misinterpreted",
                        str(adir / "result.json"),
                        "execution_error=true cannot be treated as triggered=true",
                    )
                )

    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit campaign policy compliance.")
    parser.add_argument("campaign_root", help="Campaign root directory path")
    args = parser.parse_args()

    root = Path(args.campaign_root).resolve()
    if not root.is_dir():
        print(json.dumps({"ok": False, "error": f"Not a directory: {root}"}, indent=2))
        return 2

    violations = audit(root)
    payload = {
        "ok": len(violations) == 0,
        "campaign_root": str(root),
        "violations_count": len(violations),
        "violations": [v.__dict__ for v in violations],
    }
    print(json.dumps(payload, indent=2))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
