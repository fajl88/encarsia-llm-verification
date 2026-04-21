#!/usr/bin/env python3

"""Shared helpers for Ibex instruction simulation runners."""

from __future__ import annotations

import subprocess
from pathlib import Path

DEFAULT_COMMON_DIR_REL = "examples/sw/simple_system/common"


def parse_instruction_lines(path: Path) -> list[str]:
    lines: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        lines.append(line)
    return lines


def build_program_asm(instructions: list[str]) -> str:
    body = "\n".join(f"  {inst}" for inst in instructions)
    return (
        '.section .text\n'
        ".globl _start\n"
        "_start:\n"
        f"{body}\n"
        "  li a0, 0\n"
        "  ecall\n"
    )


def first_nonempty_line(path: Path) -> str | None:
    if not path.is_file():
        return None
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if line:
            return line
    return None


def run_command(
    cmd: list[str],
    cwd: Path,
    stdout_path: Path,
    stderr_path: Path,
    timeout_seconds: int | None = None,
) -> tuple[int, bool, str | None]:
    stdout_path.parent.mkdir(parents=True, exist_ok=True)
    stderr_path.parent.mkdir(parents=True, exist_ok=True)
    launch_error: str | None = None
    timed_out = False
    rc = 1
    with stdout_path.open("w", encoding="utf-8") as out_f, stderr_path.open(
        "w", encoding="utf-8"
    ) as err_f:
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(cwd),
                stdout=out_f,
                stderr=err_f,
                timeout=timeout_seconds,
                check=False,
            )
            rc = int(proc.returncode)
        except subprocess.TimeoutExpired:
            timed_out = True
            rc = 124
        except Exception as exc:
            launch_error = str(exc)
            rc = 1
    return rc, timed_out, launch_error
