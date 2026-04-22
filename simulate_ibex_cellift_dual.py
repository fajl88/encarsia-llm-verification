#!/usr/bin/env python3

"""Compile instructions and adjudicate bug trigger via runtime miter simulation."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from simulate_ibex_instructions import (
    DEFAULT_COMMON_DIR_REL,
    build_program_asm,
    first_nonempty_line,
    parse_instruction_lines,
    run_command,
)

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_IBEX_ROOT = str(WORKSPACE_ROOT / "encarsia-ibex")
DEFAULT_REFERENCE_V = str(WORKSPACE_ROOT / "encarsia-meta/out/Injection2/ibex/reference.v")
DEFAULT_CONFIG_PY = str(WORKSPACE_ROOT / "encarsia-meta/config.py")
MITER_SIM_NAME = "Vcellift_runtime_miter_system"


def resolve_tool(tool_name: str, fallback_path: Path | None = None) -> str | None:
    resolved = shutil.which(tool_name)
    if resolved:
        return resolved
    if fallback_path is not None and fallback_path.is_file() and os.access(fallback_path, os.X_OK):
        return str(fallback_path)
    return None


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=(
            "Compile instruction list to ELF and adjudicate trigger with a single "
            "runtime miter simulation (reference+bug side-by-side)."
        )
    )
    p.add_argument("--instructions", required=True, help="Instruction list file.")
    p.add_argument("--workdir", required=True, help="Output directory.")
    p.add_argument("--bug-host-v", required=True, help="Path to bug host.v netlist.")
    p.add_argument("--reference-v", default=DEFAULT_REFERENCE_V)
    p.add_argument("--ibex-root", default=DEFAULT_IBEX_ROOT)
    p.add_argument("--timeout-seconds", type=int, default=30)
    p.add_argument("--march", default="rv32imc_zicsr")
    p.add_argument("--mabi", default="ilp32")
    p.add_argument("--gcc", default="riscv32-unknown-elf-gcc")
    p.add_argument("--config-py", default=DEFAULT_CONFIG_PY)
    p.add_argument("--build-sim-if-missing", action="store_true")
    p.add_argument("--trace", action="store_true")
    p.add_argument("--miter-sim-binary", default=None)
    p.add_argument("--self-check-ref-vs-ref", action="store_true")
    return p.parse_args()


def classify_instruction(inst: str) -> tuple[str | None, str | None]:
    token = inst.strip().split()
    if not token:
        return None, None
    op = token[0].lower()
    branch_ops = {"beq", "bne", "blt", "bge", "bltu", "bgeu"}
    load_ops = {"lb", "lh", "lw", "lbu", "lhu"}
    store_ops = {"sb", "sh", "sw"}
    csr_ops = {
        "csrrw",
        "csrrs",
        "csrrc",
        "csrrwi",
        "csrrsi",
        "csrrci",
        "csrw",
        "csrs",
        "csrc",
        "csrr",
    }
    muldiv_ops = {"mul", "mulh", "mulhsu", "mulhu", "div", "divu", "rem", "remu"}
    alu_reg_ops = {
        "add",
        "sub",
        "sll",
        "slt",
        "sltu",
        "xor",
        "srl",
        "sra",
        "or",
        "and",
        "andn",
        "orn",
        "xnor",
        "max",
        "maxu",
        "min",
        "minu",
    }
    alu_imm_ops = {"addi", "slti", "sltiu", "xori", "ori", "andi", "slli", "srli", "srai"}
    if op in branch_ops:
        return "branch", "branch"
    if op == "jal":
        return "jal", "jal"
    if op == "jalr":
        return "jalr", "jalr"
    if op in load_ops:
        return "load", "load"
    if op in store_ops:
        return "store", "store"
    if op in csr_ops:
        return "csr", "csr"
    if op in muldiv_ops:
        return "muldiv", "muldiv"
    if op in alu_imm_ops:
        return "alu_imm", "alu_imm"
    if op in alu_reg_ops:
        return "alu_reg", "alu_reg"
    if op in {"auipc", "lui"}:
        return "u_type", "u_type"
    if op in {"ecall", "ebreak", "mret", "wfi"}:
        return "system", "system"
    return "other", None


def collect_instruction_feedback(instruction_lines: list[str]) -> tuple[list[str], dict[str, int]]:
    opcode_classes: set[str] = set()
    event_counts: dict[str, int] = {
        "branch": 0,
        "jal": 0,
        "jalr": 0,
        "load": 0,
        "store": 0,
        "csr": 0,
        "muldiv": 0,
        "alu_imm": 0,
        "alu_reg": 0,
        "u_type": 0,
        "system": 0,
        "other": 0,
    }
    for inst in instruction_lines:
        cls, event_key = classify_instruction(inst)
        if cls is not None:
            opcode_classes.add(cls)
        if event_key is not None and event_key in event_counts:
            event_counts[event_key] += 1
        elif cls == "other":
            event_counts["other"] += 1
    return sorted(opcode_classes), event_counts


def file_sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    import hashlib

    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def file_fingerprint(path: Path) -> str:
    digest = file_sha256(path)
    return digest[:12] if digest else "missing"


def load_ibex_observables(config_py: Path) -> list[str]:
    spec = importlib.util.spec_from_file_location("encarsia_runtime_config", str(config_py))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load config module from {config_py}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    host_cfg = module.get_host_config("ibex")
    return list(host_cfg.observables)


def check_mako_dependency() -> tuple[bool, str | None]:
    try:
        import mako  # type: ignore

        _ = mako.__version__
        return True, None
    except Exception as exc:
        return False, str(exc)


def namespace_cellift_modules(verilog_text: str, prefix: str) -> str:
    # Namespace all cellift module symbols to avoid duplicate module definitions
    # when both designs include shared library modules.
    return re.sub(r"\bcellift_", f"{prefix}cellift_", verilog_text)


def pick_observable_expr(namespaced_verilog_text: str, inst_name: str) -> str:
    escaped = r"\gen_regfile_ff.register_file_i.rf_reg"
    if escaped in namespaced_verilog_text:
        return f"{inst_name}.{escaped} "
    return f"{inst_name}.gen_regfile_ff.register_file_i.rf_reg"


def render_observable_wrapper(wrapper_name: str, top_name: str, obs_expr: str) -> str:
    return f"""module {wrapper_name}(
  input wire clk_i,
  input wire rst_ni,
  input wire test_en_i,
  input wire [9:0] ram_cfg_i,
  input wire [31:0] hart_id_i,
  input wire [31:0] boot_addr_i,
  output wire instr_req_o,
  input wire instr_gnt_i,
  input wire instr_rvalid_i,
  output wire [31:0] instr_addr_o,
  input wire [31:0] instr_rdata_i,
  input wire instr_err_i,
  output wire data_req_o,
  input wire data_gnt_i,
  input wire data_rvalid_i,
  output wire data_we_o,
  output wire [3:0] data_be_o,
  output wire [31:0] data_addr_o,
  output wire [31:0] data_wdata_o,
  input wire [31:0] data_rdata_i,
  input wire data_err_i,
  input wire irq_software_i,
  input wire irq_timer_i,
  input wire irq_external_i,
  input wire [14:0] irq_fast_i,
  input wire irq_nm_i,
  input wire debug_req_i,
  output wire [287:0] crash_dump_o,
  input wire fetch_enable_i,
  output wire alert_minor_o,
  output wire alert_major_o,
  output wire core_sleep_o,
  output wire [1023:0] observables_o
);
  {top_name} u_core (
    .clk_i(clk_i),
    .rst_ni(rst_ni),
    .test_en_i(test_en_i),
    .ram_cfg_i(ram_cfg_i),
    .hart_id_i(hart_id_i),
    .boot_addr_i(boot_addr_i),
    .instr_req_o(instr_req_o),
    .instr_gnt_i(instr_gnt_i),
    .instr_rvalid_i(instr_rvalid_i),
    .instr_addr_o(instr_addr_o),
    .instr_rdata_i(instr_rdata_i),
    .instr_err_i(instr_err_i),
    .data_req_o(data_req_o),
    .data_gnt_i(data_gnt_i),
    .data_rvalid_i(data_rvalid_i),
    .data_we_o(data_we_o),
    .data_be_o(data_be_o),
    .data_addr_o(data_addr_o),
    .data_wdata_o(data_wdata_o),
    .data_rdata_i(data_rdata_i),
    .data_err_i(data_err_i),
    .irq_software_i(irq_software_i),
    .irq_timer_i(irq_timer_i),
    .irq_external_i(irq_external_i),
    .irq_fast_i(irq_fast_i),
    .irq_nm_i(irq_nm_i),
    .debug_req_i(debug_req_i),
    .crash_dump_o(crash_dump_o),
    .fetch_enable_i(fetch_enable_i),
    .alert_minor_o(alert_minor_o),
    .alert_major_o(alert_major_o),
    .core_sleep_o(core_sleep_o)
  );
  assign observables_o = {obs_expr};
endmodule
"""


def write_staged_dual_dut_core(cores_dir: Path, ref_v: Path, bug_v: Path) -> None:
    cores_dir.mkdir(parents=True, exist_ok=True)
    ref_text = namespace_cellift_modules(ref_v.read_text(encoding="utf-8"), "ref_")
    bug_text = namespace_cellift_modules(bug_v.read_text(encoding="utf-8"), "bug_")
    (cores_dir / "cellift_ref_dut.v").write_text(ref_text, encoding="utf-8")
    (cores_dir / "cellift_bug_dut.v").write_text(bug_text, encoding="utf-8")
    ref_obs_expr = pick_observable_expr(ref_text, "u_core")
    bug_obs_expr = pick_observable_expr(bug_text, "u_core")
    wrappers = (
        render_observable_wrapper("ref_cellift_obs_wrap", "ref_cellift_ibex_top", ref_obs_expr)
        + "\n"
        + render_observable_wrapper("bug_cellift_obs_wrap", "bug_cellift_ibex_top", bug_obs_expr)
    )
    (cores_dir / "cellift_obs_wrap.v").write_text(wrappers, encoding="utf-8")

    core_text = """CAPI=2:
name: encarsia:cellift:staged_dut_dual
description: Generated staged reference and bug netlists for runtime miter
filesets:
  rtl:
    files:
      - cellift_ref_dut.v
      - cellift_bug_dut.v
      - cellift_obs_wrap.v
    file_type: verilogSource

targets:
  default:
    filesets:
      - rtl
"""
    (cores_dir / "staged_dut_dual.core").write_text(core_text, encoding="utf-8")


def find_miter_sim_binary(ibex_root: Path) -> Path | None:
    build_root = ibex_root / "build"
    if not build_root.is_dir():
        return None
    for dirpath, _dirnames, filenames in os.walk(build_root):
        if MITER_SIM_NAME in filenames:
            candidate = Path(dirpath) / MITER_SIM_NAME
            if os.access(candidate, os.X_OK):
                return candidate
    return None


def fusesoc_build_miter(
    ibex_root: Path, cores_dir: Path, logs_dir: Path, fusesoc_bin: str
) -> tuple[bool, dict]:
    stdout_p = logs_dir / "fusesoc_miter.stdout.log"
    stderr_p = logs_dir / "fusesoc_miter.stderr.log"
    cmd = [
        fusesoc_bin,
        f"--cores-root={ibex_root}",
        f"--cores-root={cores_dir}",
        "run",
        "--target=sim",
        "--setup",
        "--build",
        "lowrisc:ibex:cellift_runtime_miter_system",
    ]
    rc, timed_out, launch_err = run_command(cmd, ibex_root, stdout_p, stderr_p)
    ok = rc == 0 and not timed_out and launch_err is None
    return ok, {
        "fusesoc_miter_stdout": str(stdout_p),
        "fusesoc_miter_stderr": str(stderr_p),
        "fusesoc_miter_returncode": rc,
        "fusesoc_miter_timed_out": timed_out,
        "fusesoc_miter_launch_error": launch_err,
    }


def run_miter_sim(
    sim_binary: Path,
    run_dir: Path,
    logs_dir: Path,
    elf_abs: str,
    timeout_seconds: int,
    trace: bool,
    label: str,
) -> tuple[dict, Path, Path, Path]:
    run_dir.mkdir(parents=True, exist_ok=True)
    sim_out = logs_dir / f"sim_{label}.stdout.log"
    sim_err = logs_dir / f"sim_{label}.stderr.log"
    cmd = [str(sim_binary)]
    if trace:
        cmd.append("-t")
    cmd.append(f"--meminit=ram_ref,{elf_abs}")
    cmd.append(f"--meminit=ram_bug,{elf_abs}")
    rc, timed_out, launch_err = run_command(
        cmd, run_dir, sim_out, sim_err, timeout_seconds=timeout_seconds
    )

    miter_json = run_dir / "cellift_runtime_miter_result.json"
    parsed = None
    if miter_json.is_file():
        try:
            parsed = json.loads(miter_json.read_text(encoding="utf-8"))
        except Exception:
            parsed = None

    info = {
        "sim_returncode": rc,
        "sim_timed_out": timed_out,
        "sim_launch_error": launch_err,
        "sim_stdout_log": str(sim_out),
        "sim_stderr_log": str(sim_err),
        "miter_result_path": str(miter_json) if miter_json.is_file() else None,
        "miter_result": parsed,
        "sim_ok": rc == 0 and not timed_out and launch_err is None,
    }
    return info, sim_out, sim_err, miter_json


def main() -> int:
    args = parse_args()

    workdir = Path(args.workdir).resolve()
    logs_dir = workdir / "logs"
    artifacts_dir = workdir / "artifacts"
    miter_run = workdir / "miter_run"
    selfcheck_run = workdir / "selfcheck_run"
    fusesoc_cores = workdir / "fusesoc_cores"
    for d in (logs_dir, artifacts_dir, miter_run):
        d.mkdir(parents=True, exist_ok=True)

    ibex_root = Path(args.ibex_root).resolve()
    instructions_file = Path(args.instructions).resolve()
    reference_v = Path(args.reference_v).resolve()
    bug_host_v = Path(args.bug_host_v).resolve()
    config_py = Path(args.config_py).resolve()

    gcc_executable = args.gcc
    if "/" in args.gcc:
        gcc_executable = str(Path(args.gcc).resolve())
    elif shutil.which(gcc_executable) is None:
        gcc_fallback = WORKSPACE_ROOT / "encarsia-venv/bin" / gcc_executable
        if gcc_fallback.is_file() and os.access(gcc_fallback, os.X_OK):
            gcc_executable = str(gcc_fallback)

    fusesoc_bin = resolve_tool("fusesoc", WORKSPACE_ROOT / "encarsia-venv/bin/fusesoc")

    common_dir = ibex_root / DEFAULT_COMMON_DIR_REL
    result_path = workdir / "result.json"

    result: dict = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "cellift_runtime_miter",
        "input": {
            "instructions_file": str(instructions_file),
            "workdir": str(workdir),
            "reference_v": str(reference_v),
            "bug_host_v": str(bug_host_v),
            "ibex_root": str(ibex_root),
            "timeout_seconds": args.timeout_seconds,
            "march": args.march,
            "mabi": args.mabi,
            "gcc": gcc_executable,
            "trace": args.trace,
            "config_py": str(config_py),
            "self_check_ref_vs_ref": args.self_check_ref_vs_ref,
        },
        "instruction_count": 0,
        "opcode_classes_seen": [],
        "event_counts": {},
        "path_sensitized": "unknown",
        "compile_ok": False,
        "triggered": None,
        "execution_ok": False,
        "execution_error": False,
        "observable_compare": {},
        "internal_probe_compare": {},
        "observable_source": str(config_py),
        "controls": {},
        "miter_run": {},
        "success": False,
        "stop_reason": None,
        "logs": {},
        "errors": {},
    }

    def write_result() -> None:
        result_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")

    # upfront checks
    if not instructions_file.is_file():
        result["execution_error"] = True
        result["stop_reason"] = "missing_instructions_file"
        result["errors"]["instructions"] = f"File not found: {instructions_file}"
        write_result()
        print(str(result_path))
        return 1

    if not ibex_root.is_dir():
        result["execution_error"] = True
        result["stop_reason"] = "missing_ibex_root"
        result["errors"]["ibex_root"] = f"Directory not found: {ibex_root}"
        write_result()
        print(str(result_path))
        return 1

    if not common_dir.is_dir():
        result["execution_error"] = True
        result["stop_reason"] = "missing_common_sources"
        result["errors"]["common_dir"] = f"Directory not found: {common_dir}"
        write_result()
        print(str(result_path))
        return 1

    if not reference_v.is_file() or not bug_host_v.is_file() or not config_py.is_file():
        result["execution_error"] = True
        result["stop_reason"] = "missing_required_input"
        if not reference_v.is_file():
            result["errors"]["reference_v"] = f"File not found: {reference_v}"
        if not bug_host_v.is_file():
            result["errors"]["bug_host_v"] = f"File not found: {bug_host_v}"
        if not config_py.is_file():
            result["errors"]["config_py"] = f"File not found: {config_py}"
        write_result()
        print(str(result_path))
        return 1

    if fusesoc_bin is None:
        result["execution_error"] = True
        result["stop_reason"] = "missing_fusesoc"
        result["errors"]["fusesoc"] = (
            "Could not find executable 'fusesoc' in PATH or at "
            f"{WORKSPACE_ROOT / 'encarsia-venv/bin/fusesoc'}"
        )
        write_result()
        print(str(result_path))
        return 1

    mako_ok, mako_err = check_mako_dependency()
    if not mako_ok:
        result["execution_error"] = True
        result["stop_reason"] = "missing_python_dep_mako"
        result["errors"]["mako"] = (
            "Python dependency 'mako' not importable in active interpreter "
            f"({sys.executable}): {mako_err}"
        )
        write_result()
        print(str(result_path))
        return 1

    result["logs"]["fusesoc_bin"] = fusesoc_bin
    result["logs"]["python_executable"] = sys.executable

    try:
        observables = load_ibex_observables(config_py)
    except Exception as exc:
        result["execution_error"] = True
        result["stop_reason"] = "config_load_failed"
        result["errors"]["config_load"] = str(exc)
        write_result()
        print(str(result_path))
        return 1

    result["observable_compare"]["observables_configured"] = observables

    # compile
    instruction_lines = parse_instruction_lines(instructions_file)
    result["instruction_count"] = len(instruction_lines)
    opcode_classes, event_counts = collect_instruction_feedback(instruction_lines)
    result["opcode_classes_seen"] = opcode_classes
    result["event_counts"] = event_counts
    if not instruction_lines:
        result["execution_error"] = True
        result["stop_reason"] = "empty_instruction_list"
        result["errors"]["instructions"] = "No instructions."
        write_result()
        print(str(result_path))
        return 1

    generated_asm = artifacts_dir / "generated_program.S"
    generated_elf = artifacts_dir / "generated_program.elf"
    compile_stdout = logs_dir / "compile.stdout.log"
    compile_stderr = logs_dir / "compile.stderr.log"
    generated_asm.write_text(build_program_asm(instruction_lines), encoding="utf-8")
    (artifacts_dir / "input_instructions.S").write_text(
        instructions_file.read_text(encoding="utf-8"), encoding="utf-8"
    )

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
    compile_rc, compile_to, compile_le = run_command(
        compile_cmd, workdir, compile_stdout, compile_stderr
    )
    result["logs"]["compile_stdout"] = str(compile_stdout)
    result["logs"]["compile_stderr"] = str(compile_stderr)
    result["compile_returncode"] = compile_rc

    if compile_to or compile_rc != 0 or not generated_elf.is_file():
        result["execution_error"] = True
        result["stop_reason"] = "compile_failed"
        result["errors"]["compile_first_stderr_line"] = first_nonempty_line(compile_stderr)
        if compile_le:
            result["errors"]["compile_launch_error"] = compile_le
        write_result()
        print(str(result_path))
        return 1

    result["compile_ok"] = True
    result["logs"]["generated_elf"] = str(generated_elf)

    # build or reuse simulator
    ref_fp = file_fingerprint(reference_v)
    bug_fp = file_fingerprint(bug_host_v)
    cached_miter = artifacts_dir / f"{MITER_SIM_NAME}_{ref_fp}_{bug_fp}"
    miter_sim = Path(args.miter_sim_binary).resolve() if args.miter_sim_binary else None

    if miter_sim is None and cached_miter.is_file() and os.access(cached_miter, os.X_OK):
        miter_sim = cached_miter

    if miter_sim is None:
        if not args.build_sim_if_missing:
            result["execution_error"] = True
            result["stop_reason"] = "missing_miter_sim"
            result["errors"]["miter_sim"] = (
                "No miter simulator. Pass --miter-sim-binary or --build-sim-if-missing."
            )
            write_result()
            print(str(result_path))
            return 1

        write_staged_dual_dut_core(fusesoc_cores, reference_v, bug_host_v)
        ok, build_logs = fusesoc_build_miter(ibex_root, fusesoc_cores, logs_dir, fusesoc_bin)
        result["logs"].update(build_logs)
        if not ok:
            result["execution_error"] = True
            result["stop_reason"] = "fusesoc_miter_failed"
            result["errors"]["fusesoc_miter_first_stderr_line"] = first_nonempty_line(
                Path(build_logs["fusesoc_miter_stderr"])
            )
            write_result()
            print(str(result_path))
            return 1

        found = find_miter_sim_binary(ibex_root)
        if not found:
            result["execution_error"] = True
            result["stop_reason"] = "miter_sim_not_found_after_build"
            write_result()
            print(str(result_path))
            return 1
        shutil.copy2(found, cached_miter)
        miter_sim = cached_miter

    assert miter_sim is not None
    result["logs"]["miter_sim_binary"] = str(miter_sim)

    # optional self-check control
    elf_abs = str(generated_elf.resolve())
    if args.self_check_ref_vs_ref:
        write_staged_dual_dut_core(fusesoc_cores, reference_v, reference_v)
        ok, build_logs = fusesoc_build_miter(ibex_root, fusesoc_cores, logs_dir, fusesoc_bin)
        result["logs"]["selfcheck_fusesoc_miter_stdout"] = build_logs["fusesoc_miter_stdout"]
        result["logs"]["selfcheck_fusesoc_miter_stderr"] = build_logs["fusesoc_miter_stderr"]
        if ok:
            self_found = find_miter_sim_binary(ibex_root)
            if self_found:
                self_info, _, _, _ = run_miter_sim(
                    self_found,
                    selfcheck_run,
                    logs_dir,
                    elf_abs,
                    args.timeout_seconds,
                    args.trace,
                    "selfcheck",
                )
                result["controls"]["ref_vs_ref_miter"] = self_info

        # restore staged bug build input for next invocation consistency
        write_staged_dual_dut_core(fusesoc_cores, reference_v, bug_host_v)

    # adjudication run
    miter_info, miter_so, miter_se, _ = run_miter_sim(
        miter_sim,
        miter_run,
        logs_dir,
        elf_abs,
        args.timeout_seconds,
        args.trace,
        "miter",
    )
    result["miter_run"] = miter_info

    if not miter_info["sim_ok"]:
        result["execution_error"] = True
        if bool(miter_info.get("sim_timed_out")):
            result["stop_reason"] = "sim_miter_timeout"
        elif miter_info.get("sim_launch_error"):
            result["stop_reason"] = "sim_miter_launch_failed"
        else:
            result["stop_reason"] = "sim_miter_failed"
        result["errors"]["miter_sim_stderr"] = first_nonempty_line(miter_se)
        result["path_sensitized"] = "unknown"
        write_result()
        print(str(result_path))
        return 1

    parsed = miter_info.get("miter_result") or {}
    if "mismatch_seen" not in parsed:
        result["execution_error"] = True
        result["stop_reason"] = "missing_miter_result"
        result["errors"]["miter_result"] = "Missing mismatch_seen in cellift_runtime_miter_result.json"
        result["path_sensitized"] = "unknown"
        write_result()
        print(str(result_path))
        return 1

    result["execution_ok"] = True
    mismatch = bool(parsed.get("mismatch_seen"))
    probe_mismatch = bool(parsed.get("probe_mismatch_seen", False))
    result["triggered"] = mismatch
    result["internal_probe_compare"] = {
        "comparison_ok": True,
        "probe_source": "runtime_miter_internal_probes",
        "mismatch_seen": probe_mismatch,
        "mismatch_now": bool(parsed.get("probe_mismatch_now", False)),
        "mismatch_cycle": int(parsed.get("probe_mismatch_cycle", 0)),
        "probe_groups": [
            "instr_bus",
            "data_bus",
            "timer_irq",
            "core_alert_sleep",
        ],
    }
    result["path_sensitized"] = True if probe_mismatch else False
    result["observable_compare"] = {
        "comparison_ok": True,
        "observable_source": "runtime_miter_comparator",
        "observables_configured": observables,
        "mismatch": mismatch,
        "witness": {
            "mismatch_seen": mismatch,
            "mismatch_now": bool(parsed.get("mismatch_now", False)),
            "mismatch_cycle": int(parsed.get("mismatch_cycle", 0)),
        },
    }
    result["stop_reason"] = "ok"
    result["success"] = True

    write_result()
    print(str(result_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
