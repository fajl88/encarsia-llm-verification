#!/usr/bin/env python3
"""Run one Ibex miter attempt with manifest output."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

WORKSPACE_ROOT = Path("/home/franc/encarsia")
VENV_BIN = WORKSPACE_ROOT / "encarsia-venv/bin"
SIM_SCRIPT = WORKSPACE_ROOT / "llm-verification/simulate_ibex_cellift_dual.py"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run a single bug/attempt with manifest.")
    p.add_argument("--campaign-root", required=True, help="Campaign root directory.")
    p.add_argument("--bug-id", required=True, type=int, help="Bug ID.")
    p.add_argument("--attempt", required=True, type=int, help="Attempt number.")
    p.add_argument("--instructions", required=True, help="Path to candidate.S.")
    p.add_argument("--bug-host-v", required=True, help="Path to buggy host.v.")
    p.add_argument(
        "--reference-v",
        default=str(WORKSPACE_ROOT / "encarsia-meta/out/Injection2/ibex/reference.v"),
    )
    p.add_argument("--ibex-root", default=str(WORKSPACE_ROOT / "encarsia-ibex"))
    p.add_argument("--gcc", default="riscv64-unknown-elf-gcc")
    p.add_argument("--march", default="rv32imc_zicsr")
    p.add_argument("--timeout-seconds", default=30, type=int)
    p.add_argument(
        "--self-check-ref-vs-ref",
        action="store_true",
        help="Optional: build/run ref-vs-ref control (extra build time); omit for normal attempts.",
    )
    p.add_argument("--build-sim-if-missing", action="store_true")
    p.add_argument("--prior-attempt-ref", default="")
    p.add_argument("--delta-from-prior", default="")
    return p.parse_args()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def resolve_sim_python() -> str:
    """Prefer workspace venv so the child sim always uses the right interpreter."""
    p = VENV_BIN / "python3"
    return str(p) if p.is_file() else sys.executable


def runtime_paths_record() -> dict:
    return {
        "python_path": resolve_sim_python(),
        "fusesoc_path": shutil.which("fusesoc") or "",
    }


def main() -> int:
    args = parse_args()
    campaign_root = Path(args.campaign_root).resolve()
    workdir = campaign_root / f"bug_{args.bug_id}" / f"attempt_{args.attempt}"
    workdir.mkdir(parents=True, exist_ok=True)

    instructions = Path(args.instructions).resolve()
    manifest_path = workdir / "attempt_manifest.json"
    result_path = workdir / "result.json"

    sim_py = resolve_sim_python()
    runtime_paths = runtime_paths_record()
    if not instructions.is_file():
        write_json(
            result_path,
            {
                "execution_ok": False,
                "execution_error": True,
                "triggered": None,
                "stop_reason": "missing_instructions_file",
                "errors": {"instructions": f"Missing file: {instructions}"},
            },
        )
        print(str(result_path))
        return 1

    cmd = [
        sim_py,
        str(SIM_SCRIPT),
        "--instructions",
        str(instructions),
        "--workdir",
        str(workdir),
        "--bug-host-v",
        str(Path(args.bug_host_v).resolve()),
        "--reference-v",
        str(Path(args.reference_v).resolve()),
        "--ibex-root",
        str(Path(args.ibex_root).resolve()),
        "--gcc",
        args.gcc,
        "--march",
        args.march,
        "--timeout-seconds",
        str(args.timeout_seconds),
    ]
    if args.self_check_ref_vs_ref:
        cmd.append("--self-check-ref-vs-ref")
    if args.build_sim_if_missing:
        cmd.append("--build-sim-if-missing")

    manifest = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "bug_id": args.bug_id,
        "attempt": args.attempt,
        "workdir": str(workdir),
        "command_exact": " ".join(cmd),
        "candidate_sha256": sha256_file(instructions),
        "python_path": runtime_paths.get("python_path", sim_py),
        "fusesoc_path": runtime_paths.get("fusesoc_path", ""),
        "prior_attempt_ref": args.prior_attempt_ref,
        "delta_from_prior": args.delta_from_prior,
        "sim_python_used": sim_py,
    }
    write_json(manifest_path, manifest)

    env = dict(os.environ)
    env["CELLIFT_DESIGN_PROCESSING_ROOT"] = str(WORKSPACE_ROOT / "encarsia-cellift/design-processing")
    proc = subprocess.run(cmd, cwd=str(WORKSPACE_ROOT), env=env)
    return int(proc.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
