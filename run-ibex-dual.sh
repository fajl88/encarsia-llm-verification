#!/usr/bin/env bash
set -euo pipefail

# Force tool resolution through encarsia-venv first.
export PATH="/home/franc/encarsia/encarsia-venv/bin:${PATH}"

RUN_ID="$(date +%Y%m%d_%H%M%S)"

# Required campaign parameters (override per run as needed).
CAMPAIGN_ROOT="${CAMPAIGN_ROOT:-/home/franc/encarsia/llm-verification/runs/campaign_${RUN_ID}}"
BUG_ID="${BUG_ID:-1}"
ATTEMPT="${ATTEMPT:-1}"

# Optional behavior toggles.
SELF_CHECK="${SELF_CHECK:-0}"
# Canonical fixed wave file path (agent edits this file).
WAVE_JSON="${CAMPAIGN_ROOT}/current_wave.json"
# Worker count is runner-managed and fixed.
MAX_WORKERS=1
RETRY_LIMIT="${RETRY_LIMIT:-2}"
RETRY_BACKOFF_SECONDS="${RETRY_BACKOFF_SECONDS:-2}"

WORKSPACE_ROOT="/home/franc/encarsia"
WRAPPER_PY="/home/franc/encarsia/llm-verification/run_ibex_attempt_with_manifest.py"
PYTHON_BIN="/home/franc/encarsia/encarsia-venv/bin/python3"
REFERENCE_V="/home/franc/encarsia/encarsia-meta/out/Injection2/ibex/reference.v"
IBEX_ROOT="/home/franc/encarsia/encarsia-ibex"
INSTRUCTIONS_FILE="/home/franc/encarsia/llm-verification/candidate.S"

invoke_single() {
  local bug_id="$1"
  local attempt="$2"
  local instructions_file="$3"
  local prior_ref="${4:-}"
  local delta="${5:-}"

  local cmd=("${PYTHON_BIN}" "${WRAPPER_PY}"
    --campaign-root "${CAMPAIGN_ROOT}"
    --bug-id "${bug_id}"
    --attempt "${attempt}"
    --instructions "${instructions_file}"
    --bug-host-v "/home/franc/encarsia/encarsia-meta/out/Injection2/ibex/driver/${bug_id}/host.v"
    --reference-v "${REFERENCE_V}"
    --ibex-root "${IBEX_ROOT}"
    --gcc riscv64-unknown-elf-gcc
    --march rv32imc_zicsr
    --build-sim-if-missing
    --prior-attempt-ref "${prior_ref}"
    --delta-from-prior "${delta}"
  )

  if [[ "${SELF_CHECK}" == "1" ]]; then
    cmd+=(--self-check-ref-vs-ref)
  fi
  "${cmd[@]}"
}

run_with_retry() {
  local bug_id="$1"
  local attempt="$2"
  local instructions_file="$3"
  local prior_ref="${4:-}"
  local delta="${5:-}"
  local rationale="${6:-}"
  local retries=0

  while true; do
    local rationale_file="${CAMPAIGN_ROOT}/bug_${bug_id}/attempt_${attempt}/rationale.txt"
    if [[ -n "${rationale:-}" ]]; then
      mkdir -p "$(dirname "${rationale_file}")"
      printf "%s\n" "${rationale}" > "${rationale_file}"
    fi
    invoke_single "${bug_id}" "${attempt}" "${instructions_file}" "${prior_ref}" "${delta}" || true
    local result_path="${CAMPAIGN_ROOT}/bug_${bug_id}/attempt_${attempt}/result.json"
    if [[ ! -f "${result_path}" ]]; then
      return 1
    fi
    local stop_reason
    stop_reason="$("${PYTHON_BIN}" - <<'PY' "${result_path}"
import json,sys
try:
    data=json.load(open(sys.argv[1]))
except Exception:
    print("invalid_result")
    raise SystemExit(0)
print(data.get("stop_reason",""))
PY
)"
    if [[ "${stop_reason}" != "fusesoc_miter_failed" ]]; then
      return 0
    fi
    if (( retries >= RETRY_LIMIT )); then
      return 0
    fi
    retries=$((retries + 1))
    sleep "${RETRY_BACKOFF_SECONDS}"
  done
}

run_batch_mode() {
  local batch_file="${WAVE_JSON}"
  if [[ ! -f "${batch_file}" ]]; then
    echo "Batch mode requires fixed wave file: ${WAVE_JSON}" >&2
    return 2
  fi

  mkdir -p "${CAMPAIGN_ROOT}/_batch_inputs"
  local entries_file="${CAMPAIGN_ROOT}/_batch_inputs/entries.tsv"
  "${PYTHON_BIN}" - <<'PY' "${batch_file}" "${CAMPAIGN_ROOT}" "${entries_file}"
import json, pathlib, sys
batch_path = pathlib.Path(sys.argv[1])
campaign_root = pathlib.Path(sys.argv[2])
entries_out = pathlib.Path(sys.argv[3])
data = json.loads(batch_path.read_text(encoding="utf-8"))
if not isinstance(data, list):
    raise SystemExit("Batch JSON must be a list of objects.")
lines = []
for idx, item in enumerate(data, start=1):
    if not isinstance(item, dict):
        raise SystemExit(f"Entry {idx} must be an object.")
    bug_id = int(item["bug_id"])
    attempt = int(item["attempt"])
    instructions = item["instructions"]
    rationale = item.get("rationale")
    if not isinstance(instructions, list) or not instructions:
        raise SystemExit(f"Entry {idx} instructions must be a non-empty list.")
    if not isinstance(rationale, str) or not rationale.strip():
        raise SystemExit(f"Entry {idx} rationale must be a non-empty string.")
    prior_ref = str(item.get("prior_attempt_ref", ""))
    delta = str(item.get("delta_from_prior", ""))
    attempt_dir = campaign_root / f"bug_{bug_id}" / f"attempt_{attempt}"
    attempt_dir.mkdir(parents=True, exist_ok=True)
    candidate_path = attempt_dir / "candidate_batch.S"
    candidate_path.write_text("\n".join(str(x) for x in instructions) + "\n", encoding="utf-8")
    (attempt_dir / "rationale.txt").write_text(rationale.strip() + "\n", encoding="utf-8")
    clean_rationale = rationale.replace("\t", " ").replace("\n", " ").strip()
    lines.append(f"{bug_id}\t{attempt}\t{candidate_path}\t{prior_ref}\t{delta}\t{clean_rationale}")
entries_out.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
PY

  local pids=()
  while IFS=$'\t' read -r bug_id attempt candidate prior_ref delta rationale; do
    while (( $(jobs -pr | wc -l) >= MAX_WORKERS )); do
      wait -n
    done
    run_with_retry "${bug_id}" "${attempt}" "${candidate}" "${prior_ref}" "${delta}" "${rationale}" &
    pids+=("$!")
  done < "${entries_file}"

  local rc=0
  for pid in "${pids[@]}"; do
    if ! wait "${pid}"; then
      rc=1
    fi
  done
  return "${rc}"
}

if [[ -f "${WAVE_JSON}" ]]; then
  run_batch_mode
else
  # Legacy single-run path (serialized for safety).
  LOCKFILE="/tmp/encarsia_run_ibex_dual.lock"
  exec 9>"${LOCKFILE}"
  flock 9
  run_with_retry "${BUG_ID}" "${ATTEMPT}" "${INSTRUCTIONS_FILE}"
fi
