# Simulate Ibex Instructions

This tool compiles a plain list of RISC-V instructions and runs it on the
Ibex `simple_system` Verilator simulator.

- Script: `simulate_ibex_instructions.py`
- Input: instruction text file (`.S`-style body, one instruction per line)
- Output: `result.json` plus compile/sim logs in `--workdir`

## Quick Start

```bash
python3 simulate_ibex_instructions.py \
  --instructions ./candidate.S \
  --workdir ./ibex_run \
  --timeout-seconds 20
```

The script prints the full path to `result.json` on stdout.

## Instruction File Format

- One instruction per line.
- Empty lines and lines starting with `#` are ignored.
- The tool wraps your lines into a generated `main` function and appends `ret`.
- Do not include labels or full linker/runtime boilerplate unless you know you need it.

Example `candidate.S`:

```asm
c.li a0, 1
c.addi a0, 2
addi a1, a0, 5
```

## Important Ibex ISA Note

Default compile flags are:

- `--march rv32imc`
- `--mabi ilp32`

If instructions are not valid for Ibex (for example `c.ld`, which is RV64),
compilation fails and `result.json` reports `compile_failed`.

## Output Contract (`result.json`)

Example:

```json
{
  "compile_ok": true,
  "sim_ok": true,
  "timed_out": false,
  "success": true,
  "stop_reason": "ok",
  "instruction_count": 3,
  "logs": {
    "compile_stdout": "/abs/path/ibex_run/logs/compile.stdout.log",
    "compile_stderr": "/abs/path/ibex_run/logs/compile.stderr.log",
    "sim_stdout": "/abs/path/ibex_run/logs/sim.stdout.log",
    "sim_stderr": "/abs/path/ibex_run/logs/sim.stderr.log",
    "ibex_simple_system.log": "/abs/path/ibex_run/ibex_simple_system.log"
  }
}
```

Key fields:

- `compile_ok`: compile stage succeeded
- `sim_ok`: simulator run exited successfully
- `timed_out`: simulation hit timeout
- `success`: `compile_ok && sim_ok && !timed_out`
- `stop_reason`: one of `ok`, `compile_failed`, `sim_timeout`,
  `sim_nonzero_exit`, `missing_sim_binary`, etc.
- `errors`: short diagnostics (for failures)

## Optional Arguments

- `--ibex-root <path>`: ibex repo root
- `--sim-binary <path>`: direct simulator path
- `--build-sim-if-missing`: build simulator via FuseSoC when missing
- `--trace`: pass `-t` to simulator for waveform trace
- `--march`, `--mabi`, `--gcc`: toolchain flags/executable

## Cellift runtime miter simulation (reference vs buggy netlist)

Encarsia exports flattened `cellift_ibex_top` as **`reference.v`** (clean baseline after the RTLIL round-trip) and per-bug **`host.v`**. Those files are for **Verilator only**; they are not meant for human/LLM reading. For white-box reasoning, use structured Ibex RTL under your `encarsia-ibex` tree plus `bug_context.v` / `bug_summary.json` in each bug directory.

Script: **`simulate_ibex_cellift_dual.py`**

- Builds (via FuseSoC) one runtime-miter simulator (`lowrisc:ibex:cellift_runtime_miter_system`) containing both `reference` and `host` side-by-side.
- Runs one adjudication simulation (`miter_run`) and compares observables in-harness.
- Optional self-check (`--self-check-ref-vs-ref`) rebuilds miter with reference on both sides.
- Emits machine-only trigger fields in `result.json`:
  - `execution_ok`: reference vs buggy were comparable.
  - `execution_error`: infrastructure/runtime failure prevented comparison.
  - `triggered`: authoritative binary trigger result (`true` iff observable mismatch).
  - `observable_compare`: mismatch witness and configured observables.

Trigger semantics are deterministic:
- `execution_ok=true` and `triggered=true` => bug triggered.
- `execution_ok=true` and `triggered=false` => bug not triggered.
- `execution_error=true` => run invalid for trigger adjudication.

Example:

```bash
python3 simulate_ibex_cellift_dual.py \
  --instructions ./candidate.S \
  --workdir ./runs/ibex_cellift_dual_run \
  --bug-host-v /home/franc/encarsia/encarsia-meta/out/Injection2/ibex/driver/10/host.v \
  --reference-v /home/franc/encarsia/encarsia-meta/out/Injection2/ibex/reference.v \
  --ibex-root /home/franc/encarsia/encarsia-ibex \
  --march rv32imc_zicsr \
  --self-check-ref-vs-ref \
  --build-sim-if-missing
```

Caches simulator binaries under `workdir/artifacts/` as `Vcellift_runtime_miter_system_<reffp>_<bugfp>`. First Verilator build of the large netlists can take a long time.

## Cursor Agent Prompt Snippet

Use this snippet in a Cursor agent:

```text
You are trying to find an instruction sequence that triggers a behavior on Ibex.
Only edit candidate.S and run:

python3 simulate_ibex_instructions.py --instructions candidate.S --workdir ./ibex_run --timeout-seconds 20

Then read result.json from the printed path.
Use compile/sim logs in ibex_run/logs/ to diagnose and refine.
Prefer short deterministic sequences.
```
