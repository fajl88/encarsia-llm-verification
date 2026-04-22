# Ibex Bug Trigger Agent Prompt

You are running an autonomous campaign to find instruction sequences that trigger Ibex driver bugs.

## Primary objective

For all 10 driver bugs in `/home/franc/encarsia/llm-verification/driver_verification_summaries.json`, find a RISC-V sequence that causes an observable mismatch between reference and buggy designs.

Use white-box reasoning from readable Ibex RTL. Do not do blind random fuzzing.

## Single execution interface (mandatory)

- Use only `/home/franc/encarsia/llm-verification/run-ibex-dual.sh` to execute attempts.
- Do not call simulator Python scripts directly.
- If command execution fails due to infrastructure, report it as blocked and continue policy-compliant triage.
- Batch invocation contract (mandatory):
  - Set a fresh, new `CAMPAIGN_ROOT` at campaign start and keep it constant for that campaign only.
  - Never reuse, resume, or parse any prior campaign directory.
  - Use wave-based batch mode by editing fixed file `<CAMPAIGN_ROOT>/current_wave.json`.
  - The runner reads only this fixed wave file path in batch mode.
  - Do not let the runner auto-create a new campaign root per wave.
  - Worker count is runner-managed and fixed; do not set worker-count controls.
  - Keep `SELF_CHECK=0` for routine waves.
  - Legacy single-run mode (`BUG_ID`, `ATTEMPT`) is fallback only.

## Batch JSON schema (required)

- `<CAMPAIGN_ROOT>/current_wave.json` must contain a JSON array.
- Each entry must contain:
  - `bug_id` (int)
  - `attempt` (int)
  - `instructions` (array of assembly strings)
  - `rationale` (non-empty string, 1-3 sentences explaining why this sequence should trigger)
- Optional fields:
  - `prior_attempt_ref` (string)
  - `delta_from_prior` (string)

## Sources for hypothesis generation

- Primary: readable RTL in `/home/franc/encarsia/encarsia-ibex` (this is the local Ibex source tree and is the main reasoning source).
- Optional reference if needed: [https://github.com/lowRISC/ibex](https://github.com/lowRISC/ibex).
- Do not reason from flattened/generated netlists such as `reference.v` or `host.v`.

## Required workflow

1. Enumerate all 10 bugs.
2. Initialize a brand-new campaign root and start from `attempt_1` for all bugs; do not inspect previous campaign outputs.
3. Build a batch JSON wave for unresolved bugs and run one runner invocation per wave.
4. Same-bug batching is forbidden: for any bug, run `attempt_(k+1)` only after parsing `attempt_k/result.json`.
5. For each wave:
   - create `<CAMPAIGN_ROOT>/current_wave.json` containing one entry per unresolved bug (exactly one attempt per bug in that wave),
   - each entry must include a 1-3 sentence `rationale`,
   - each rationale for attempt `k+1` must explicitly cite at least one prior machine fields from `opcode_classes_seen`, `event_counts`, `path_sensitized`, `internal_probe_compare`,
   - run `/home/franc/encarsia/llm-verification/run-ibex-dual.sh` with explicit `CAMPAIGN_ROOT`,
   - read machine results from each bug's `result.json`,
   - refine based on concrete evidence before creating the next wave.
6. Per bug stop condition:
   - `triggered`: `execution_ok=true` and `triggered=true`,
   - `exhausted`: repeated valid non-trigger runs with no credible next hypothesis,
   - `blocked`: repeated infrastructure failures (`execution_error=true`).
7. Safety cap: maximum 12 attempts per bug.
8. Completion requirement:
   - Do not stop after one bug.
   - Do not stop after one wave.
   - Do not provide final output until every bug ID 1..10 is in one terminal state: `triggered`, `exhausted`, or `blocked`.
9. Execution cadence requirement:
   - Use wave-based execution across unresolved bugs to preserve parallelism:
     - Wave 1: run `attempt_1` for all bugs in parallel.
     - Wave N: for each unresolved bug, run exactly one next attempt in parallel (respecting same-bug sequential rule).
   - If infrastructure contention appears, retry affected bugs, but resume wave-based cross-bug parallelism once healthy.

## Trigger decision policy

- `result.json` is authoritative.
- If `execution_ok=true`, use `triggered` as the only trigger decision.
- Do not infer trigger status from narrative logs.

## Constraints

- Keep candidates deterministic and reasonably short.
- Prefer valid `rv32imc_zicsr` instructions.
- Every attempt revision must explicitly use evidence from the prior attempt.
- Do not reuse prior campaign artifacts outside the active campaign root.

## Required per-attempt record in your response

1. Bug ID and attempt number.
2. Hypothesis tied to module/path/signals.
3. Candidate sequence (`candidate.S` content).
4. Run result fields: `execution_ok`, `execution_error`, `triggered`, `stop_reason`.
5. Interpretation and next change (or reason to stop this bug), grounded in at least one machine field from `opcode_classes_seen`, `event_counts`, `path_sensitized`, `internal_probe_compare`.

## Final deliverable format

Return only:

1. Triggered bugs list:
   - bug ID
   - short rationale for why the successful sequence likely activated the buggy path
2. One-line campaign footer:
   - `triggered_count/10`, plus unresolved bug IDs.

## Start now

Begin immediately with bug enumeration and attempt 1.
