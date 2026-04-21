#!/usr/bin/env python3

import argparse
import json
import os
import shutil
import subprocess
import textwrap
from datetime import datetime, timezone
from pathlib import Path


WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_IBEX_ROOT = str(WORKSPACE_ROOT / "encarsia-ibex")
DEFAULT_SIM_BINARY_REL = "build/lowrisc_ibex_ibex_simple_system_0/sim-verilator/Vibex_simple_system"
DEFAULT_COMMON_DIR_REL = "examples/sw/simple_system/common"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Compile and simulate a plain instruction list on Ibex simple_system. "
            "Produces logs and a machine-readable result.json."
        )
    )
    parser.add_argument(
        "--instructions",
        required=True,
        help="Path to text file containing RISC-V instruction lines.",
    )
    parser.add_argument(
        "--workdir",
        required=True,
        help="Output working directory for generated files/logs/result.json.",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=int,
        default=30,
        help="Simulation timeout in seconds (default: 30).",
    )
    parser.add_argument(
        "--march",
        default="rv32imc",
        help="GCC -march value used for compilation (default: rv32imc).",
    )
    parser.add_argument(
        "--mabi",
        default="ilp32",
        help="GCC -mabi value used for compilation (default: ilp32).",
    )
    parser.add_argument(
        "--gcc",
        default="riscv32-unknown-elf-gcc",
        help="RISC-V GCC executable (default: riscv32-unknown-elf-gcc).",
    )
    parser.add_argument(
        "--ibex-root",
        default=DEFAULT_IBEX_ROOT,
        help=f"Path to lowRISC ibex repository root (default: {DEFAULT_IBEX_ROOT}).",
    )
    parser.add_argument(
        "--sim-binary",
        default=None,
        help=(
            "Path to Vibex_simple_system binary. If omitted, "
            "uses <ibex-root>/build/.../Vibex_simple_system."
        ),
    )
    parser.add_argument(
        "--build-sim-if-missing",
        action="store_true",
        help="Build simple_system simulator via fusesoc if the sim binary is missing.",
    )
    parser.add_argument(
        "--trace",
        action="store_true",
        help="Pass -t to simulator to generate an FST trace.",
    )
    return parser.parse_args()


def first_nonempty_line(path: Path) -> str | None:
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return None


def parse_instruction_lines(instructions_file: Path) -> list[str]:
    lines = instructions_file.read_text(encoding="utf-8").splitlines()
    cleaned = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            continue
        cleaned.append(stripped)
    return cleaned


def build_program_asm(instruction_lines: list[str]) -> str:
    body = "\n".join(f"  {inst}" for inst in instruction_lines)
    return textwrap.dedent(
        f"""\
        .section .text
        .global main
        main:
        {body}
          ret
        """
    )


def run_command(
    command: list[str],
    cwd: Path,
    stdout_path: Path,
    stderr_path: Path,
    timeout_seconds: int | None = None,
) -> tuple[int | None, bool, str | None]:
    with stdout_path.open("w", encoding="utf-8") as stdout_file, stderr_path.open(
        "w", encoding="utf-8"
    ) as stderr_file:
        try:
            completed = subprocess.run(
                command,
                cwd=str(cwd),
                stdout=stdout_file,
                stderr=stderr_file,
                timeout=timeout_seconds,
                check=False,
            )
            return completed.returncode, False, None
        except subprocess.TimeoutExpired:
            return None, True, None
        except FileNotFoundError as exc:
            stderr_file.write(str(exc) + "\n")
            return None, False, str(exc)


def maybe_build_sim_binary(ibex_root: Path, logs_dir: Path) -> tuple[bool, dict]:
    build_stdout = logs_dir / "sim_build.stdout.log"
    build_stderr = logs_dir / "sim_build.stderr.log"
    cmd = [
        "fusesoc",
        "--cores-root=.",
        "run",
        "--target=sim",
        "--setup",
        "--build",
        "lowrisc:ibex:ibex_simple_system",
        "--RV32E=0",
        "--RV32M=ibex_pkg::RV32MFast",
    ]
    returncode, timed_out, launch_error = run_command(
        cmd, ibex_root, build_stdout, build_stderr
    )
    return (
        (returncode == 0 and not timed_out and launch_error is None),
        {
            "sim_build_stdout": str(build_stdout),
            "sim_build_stderr": str(build_stderr),
            "sim_build_returncode": returncode,
            "sim_build_timed_out": timed_out,
            "sim_build_launch_error": launch_error,
        },
    )


def main() -> int:
    args = parse_args()

    workdir = Path(args.workdir).resolve()
    logs_dir = workdir / "logs"
    artifacts_dir = workdir / "artifacts"
    workdir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    instructions_file = Path(args.instructions).resolve()
    ibex_root = Path(args.ibex_root).resolve()
    gcc_executable = args.gcc
    if "/" in args.gcc:
        gcc_executable = str(Path(args.gcc).resolve())

    sim_binary = (
        Path(args.sim_binary).resolve()
        if args.sim_binary
        else ibex_root / DEFAULT_SIM_BINARY_REL
    )
    common_dir = ibex_root / DEFAULT_COMMON_DIR_REL

    result = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "input": {
            "instructions_file": str(instructions_file),
            "workdir": str(workdir),
            "timeout_seconds": args.timeout_seconds,
            "march": args.march,
            "mabi": args.mabi,
            "gcc": gcc_executable,
            "ibex_root": str(ibex_root),
            "sim_binary": str(sim_binary),
            "trace": args.trace,
        },
        "instruction_count": 0,
        "compile_ok": False,
        "sim_ok": False,
        "timed_out": False,
        "success": False,
        "stop_reason": None,
        "logs": {},
        "errors": {},
    }

    result_path = workdir / "result.json"

    if not instructions_file.is_file():
        result["stop_reason"] = "missing_instructions_file"
        result["errors"]["instructions"] = f"File not found: {instructions_file}"
        result_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(str(result_path))
        return 1

    if not ibex_root.is_dir():
        result["stop_reason"] = "missing_ibex_root"
        result["errors"]["ibex_root"] = f"Directory not found: {ibex_root}"
        result_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(str(result_path))
        return 1

    if not common_dir.is_dir():
        result["stop_reason"] = "missing_common_sources"
        result["errors"]["common_dir"] = f"Directory not found: {common_dir}"
        result_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(str(result_path))
        return 1

    instruction_lines = parse_instruction_lines(instructions_file)
    result["instruction_count"] = len(instruction_lines)
    if not instruction_lines:
        result["stop_reason"] = "empty_instruction_list"
        result["errors"]["instructions"] = "No non-empty, non-comment instruction lines found."
        result_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(str(result_path))
        return 1

    generated_asm = artifacts_dir / "generated_program.S"
    generated_elf = artifacts_dir / "generated_program.elf"
    compile_stdout = logs_dir / "compile.stdout.log"
    compile_stderr = logs_dir / "compile.stderr.log"
    sim_stdout = logs_dir / "sim.stdout.log"
    sim_stderr = logs_dir / "sim.stderr.log"
    asm_source_copy = artifacts_dir / "input_instructions.S"

    asm_source_copy.write_text(
        instructions_file.read_text(encoding="utf-8"), encoding="utf-8"
    )
    generated_asm.write_text(build_program_asm(instruction_lines), encoding="utf-8")

    compile_cmd = [
        gcc_executable,
        f"-march={args.march}",
        f"-mabi={args.mabi}",
        "-static",
        "-mcmodel=medany",
        "-fvisibility=hidden",
        "-nostdlib",
        "-nostartfiles",
        "-ffreestanding",
        "-Wall",
        "-g",
        "-Os",
        "-I",
        str(common_dir),
        str(common_dir / "crt0.S"),
        str(common_dir / "simple_system_common.c"),
        str(generated_asm),
        "-T",
        str(common_dir / "link.ld"),
        "-o",
        str(generated_elf),
    ]
    compile_returncode, compile_timed_out, compile_launch_error = run_command(
        compile_cmd,
        cwd=workdir,
        stdout_path=compile_stdout,
        stderr_path=compile_stderr,
    )
    result["logs"]["compile_stdout"] = str(compile_stdout)
    result["logs"]["compile_stderr"] = str(compile_stderr)
    result["compile_returncode"] = compile_returncode

    if compile_timed_out or compile_returncode != 0 or not generated_elf.exists():
        result["stop_reason"] = "compile_failed"
        result["errors"]["compile_first_stderr_line"] = first_nonempty_line(compile_stderr)
        if compile_launch_error:
            result["errors"]["compile_launch_error"] = compile_launch_error
        result_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(str(result_path))
        return 1

    result["compile_ok"] = True

    if not sim_binary.exists() and args.build_sim_if_missing:
        built_ok, build_logs = maybe_build_sim_binary(ibex_root, logs_dir)
        result["logs"].update(build_logs)
        if not built_ok:
            result["stop_reason"] = "sim_build_failed"
            result["errors"]["sim_build_first_stderr_line"] = first_nonempty_line(
                Path(build_logs["sim_build_stderr"])
            )
            result_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
            print(str(result_path))
            return 1

    if not sim_binary.exists():
        result["stop_reason"] = "missing_sim_binary"
        result["errors"]["sim_binary"] = (
            f"Simulator not found at {sim_binary}. "
            "Pass --sim-binary or use --build-sim-if-missing."
        )
        result_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(str(result_path))
        return 1

    sim_cmd = [str(sim_binary)]
    if args.trace:
        sim_cmd.append("-t")
    sim_cmd.append(f"--meminit=ram,{generated_elf}")

    sim_returncode, sim_timed_out, sim_launch_error = run_command(
        sim_cmd,
        cwd=workdir,
        stdout_path=sim_stdout,
        stderr_path=sim_stderr,
        timeout_seconds=args.timeout_seconds,
    )

    result["logs"]["sim_stdout"] = str(sim_stdout)
    result["logs"]["sim_stderr"] = str(sim_stderr)
    result["sim_returncode"] = sim_returncode
    result["timed_out"] = sim_timed_out

    for output_name in [
        "ibex_simple_system.log",
        "ibex_simple_system_pcount.csv",
        "trace_core_00000000.log",
        "ibex_simple_system.fst",
    ]:
        output_path = workdir / output_name
        if output_path.exists():
            result["logs"][output_name] = str(output_path)

    if sim_timed_out:
        result["stop_reason"] = "sim_timeout"
    elif sim_returncode != 0:
        result["stop_reason"] = "sim_nonzero_exit"
        result["errors"]["sim_first_stderr_line"] = first_nonempty_line(sim_stderr)
        if sim_launch_error:
            result["errors"]["sim_launch_error"] = sim_launch_error
    else:
        result["sim_ok"] = True
        result["success"] = True
        result["stop_reason"] = "ok"

    result_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(str(result_path))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
