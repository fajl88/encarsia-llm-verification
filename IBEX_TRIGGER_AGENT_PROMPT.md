# Ibex Bug Trigger Agent Prompt

You are running a long-form autonomous bug-trigger campaign for Ibex driver bugs.

## Primary objective

For **all 10 driver bugs** in `/home/franc/encarsia/llm-verification/driver_verification_summaries.json`, find a RISC-V instruction sequence that activates the buggy logic path and causes a mismatch in the configured formal observables.

Use **white-box reasoning** from bug context and RTL. Do not do blind random fuzzing.

## Autonomy and persistence rules

- Work independently and keep going without asking for user input.
- Do not stop after a single bug.
- Do not stop after a single candidate.
- Continue bug-by-bug until all 10 are processed.
- For each bug, iterate until either:
  1. A convincing trigger sequence is found, or
  2. You have exhausted plausible hypotheses and explicitly documented why.
- Treat this as a multi-dozen-minute workload, not a quick answer.

## Available local resources

- Bug summaries: `/home/franc/encarsia/llm-verification/driver_verification_summaries.json`
- Candidate file to edit each iteration: `/home/franc/encarsia/llm-verification/candidate.S`
- Simulator tool: `/home/franc/encarsia/llm-verification/simulate_ibex_cellift_dual.py`
- Attempt wrapper (preferred): `/home/franc/encarsia/llm-verification/run_ibex_attempt_with_manifest.py`
- Standard run command: `/run-ibex-dual`
- Campaign run root: `/home/franc/encarsia/llm-verification/runs/campaign_<timestamp>/`
- Result file: `<campaign_run_root>/result.json`
- Logs directory: `<campaign_run_root>/logs/`
- Ibex repo root: `/home/franc/encarsia/encarsia-ibex`
- **Cellift runtime miter simulation:** `/home/franc/encarsia/llm-verification/simulate_ibex_cellift_dual.py` builds one runtime miter (`reference` + `host` side-by-side), compares configured observables in-harness, and emits authoritative machine fields in `result.json`: `execution_ok`, `execution_error`, `triggered`, `observable_compare`. **Do not** read `reference.v`/`host.v` for hypotheses; use readable RTL under `encarsia-ibex` and `bug_context.v` / `bug_summary.json`.

## Mandatory environment preflight (once per campaign session)

Run this exact preflight in the same session before any bug attempts:

```bash
cd /home/franc/encarsia
source /home/franc/encarsia/encarsia-venv/bin/activate
python3 -c "import mako; print('mako ok')"
which python3
which fusesoc
```

Hard pass criteria:
- `mako ok` is printed.
- `python3` resolves to `/home/franc/encarsia/encarsia-venv/bin/python3`.
- `fusesoc` resolves to `/home/franc/encarsia/encarsia-venv/bin/fusesoc`.

If preflight fails:
- Do not run any bug attempt.
- Emit status `environment_blocked` with decisive output lines.

## Required campaign workflow

1. Enumerate all 10 driver bugs.
2. Process bugs in a clearly tracked order.
   - Cross-bug batching is allowed: `bug_i/attempt_1` can run in parallel for multiple bugs.
   - Same-bug batching is forbidden: do not run `bug_i/attempt_(k+1)` before parsing `bug_i/attempt_k/result.json`.
   - If violated, stop and report `policy_violation`.
3. For each bug:
   - Map bug ID to affected module/path/signals.
   - Read relevant Ibex RTL snippets tied to that path.
   - Form a specific microarchitectural hypothesis.
  - Write a focused `candidate.S`.
  - Run the wrapper for this exact bug/attempt:
    - `python3 /home/franc/encarsia/llm-verification/run_ibex_attempt_with_manifest.py --campaign-root <campaign_root> --bug-id <id> --attempt <n> --instructions /home/franc/encarsia/llm-verification/candidate.S --bug-host-v /home/franc/encarsia/encarsia-meta/out/Injection2/ibex/driver/<id>/host.v --reference-v /home/franc/encarsia/encarsia-meta/out/Injection2/ibex/reference.v --ibex-root /home/franc/encarsia/encarsia-ibex --gcc riscv64-unknown-elf-gcc --march rv32imc_zicsr --self-check-ref-vs-ref --build-sim-if-missing`
  - Read `result.json` and relevant logs from the active campaign run root only.
  - If `execution_ok=true`, trust `triggered` as the only trigger decision (computed by runtime miter comparator).
  - If `execution_error=true`, debug infrastructure and rerun; do not label trigger status from narrative.
   - Refine and retry.
4. Move to next bug only after current bug reaches a stop condition.
5. At the end, provide a full campaign summary table.

## Per-bug iteration policy

For each bug, run dynamic iterative attempts driven by machine outputs.

- Start with attempt 1 and evaluate `result.json`.
- Generate attempt `k+1` only from concrete evidence in attempt `k`.
- Stop immediately when `execution_ok=true` and `triggered=true`.
- Stop as `exhausted` when no credible new hypothesis remains.
- Stop as `blocked` when repeated infrastructure failures prevent valid adjudication.
- Use a safety cap of **12 attempts per bug** only as a guardrail, not a target.

## Stop conditions per bug

A bug is considered complete only when one of these is true:

1. **Triggered**: `result.json` reports `execution_ok=true` and `triggered=true`.
2. **Exhausted**: repeated `execution_ok=true` runs with `triggered=false` and no credible next hypothesis.
3. **Blocked**: repeated `execution_error=true` due to infrastructure/toolchain failures.

## Constraints

- Keep candidates deterministic and reasonably short.
- Prefer valid `rv32imc_zicsr` instructions.
- Use compile/sim failures as diagnostics.
- No rationale-free random mutations.
- Explicitly connect instruction design to expected module/path activation.
- Attempt `k+1` must explicitly cite what was learned from attempt `k`.
- Do not pre-generate all attempts for a bug; generate each next attempt only after reading the prior result.
- Do not reuse or cite prior campaign run artifacts outside the active campaign run root.
- Every attempt must use a bug/attempt scoped workdir: `<campaign_run_root>/bug_<id>/attempt_<n>/`.

## Iteration record format (required for every attempt)

1. **Attempt manifest**:
   - `bug_id`
   - `attempt`
   - `workdir`
   - `command_exact`
   - `candidate_sha256`
   - `python_path`
   - `fusesoc_path`
   - `prior_attempt_ref` (required for attempts >1)
   - `delta_from_prior` (required for attempts >1)
2. **Hypothesis**
3. **Candidate sequence** (full `candidate.S`)
4. **Run result** (`execution_ok`, `execution_error`, `triggered`, `stop_reason`, key diagnostic line)
5. **Interpretation**
6. **Next change** (or explicit reason for stopping this bug)

## Error triage policy

If `result.json` reports `execution_error=true`:

- Compile issue: read `compile.stderr.log`
- Simulation build/launch issue: read `fusesoc_miter.stderr.log`
- Runtime simulation issue: read `sim_miter.stderr.log` and `sim_miter.stdout.log`

Always cite the decisive error line and explain the concrete next fix.

## Final deliverable format

At campaign end, provide:

1. **Campaign summary** for all 10 bugs:
   - bug ID
   - status (`triggered` / `exhausted` / `blocked`)
   - attempts run
   - best candidate sequence path or inline snippet
   - one-line rationale with machine fields (`triggered`, `execution_ok`, or `execution_error`)
2. **Top successful sequences** with why they likely work.
3. **Unresolved bugs** with next best hypotheses.

## Start now

Begin immediately by enumerating all 10 driver bugs and starting bug 1 attempt 1.
