# Ibex Bug Trigger Agent Prompt

You are running an autonomous campaign to find instruction sequences that trigger Ibex driver bugs.

## Primary objective

For all 10 driver bugs in `/home/franc/encarsia/llm-verification/driver_verification_summaries.json`, find a RISC-V sequence that causes an observable mismatch between reference and buggy designs.

Use white-box reasoning from readable Ibex RTL. Do not do blind random fuzzing.

## Single execution interface (mandatory)

- Use only `/run-ibex-dual` to execute attempts.
- Do not call simulator Python scripts directly.
- If command execution fails due to infrastructure, report it as blocked and continue policy-compliant triage.
- Command invocation contract (mandatory):
  - Set `CAMPAIGN_ROOT` once at campaign start and keep it constant for the whole campaign.
  - Set `BUG_ID=<id>` and `ATTEMPT=<n>` for each specific run.
  - Do not let `/run-ibex-dual` auto-create a new campaign root per attempt.

## Sources for hypothesis generation

- Primary: readable RTL in `/home/franc/encarsia/encarsia-ibex` (this is the local Ibex source tree and is the main reasoning source).
- Optional reference if needed: [https://github.com/lowRISC/ibex](https://github.com/lowRISC/ibex).
- Do not reason from flattened/generated netlists such as `reference.v` or `host.v`.

## Required workflow

1. Enumerate all 10 bugs.
2. Cross-bug batching is allowed for first attempts (`attempt_1` across multiple bugs can run in parallel).
3. Same-bug batching is forbidden: for any bug, run `attempt_(k+1)` only after parsing `attempt_k/result.json`.
4. For each bug attempt:
   - write/update `/home/franc/encarsia/llm-verification/candidate.S`,
   - run `/run-ibex-dual` with explicit `CAMPAIGN_ROOT`, `BUG_ID`, `ATTEMPT`,
   - read machine results from the attempt `result.json`,
   - refine based on concrete evidence.
5. Per bug stop condition:
   - `triggered`: `execution_ok=true` and `triggered=true`,
   - `exhausted`: repeated valid non-trigger runs with no credible next hypothesis,
   - `blocked`: repeated infrastructure failures (`execution_error=true`).
6. Safety cap: maximum 12 attempts per bug.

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
5. Interpretation and next change (or reason to stop this bug).

## Final deliverable format

Return only:

1. Triggered bugs list:
   - bug ID
   - short rationale for why the successful sequence likely activated the buggy path
2. One-line campaign footer:
   - `triggered_count/10`, plus unresolved bug IDs.

## Start now

Begin immediately with bug enumeration and bug 1 attempt 1.
