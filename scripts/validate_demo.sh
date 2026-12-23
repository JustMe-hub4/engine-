#!/usr/bin/env bash
set -Eeuo pipefail

# Resolve the repository root from this script's location.
REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

# Activate the project virtual environment when available.
if [[ -f ".venv/bin/activate" ]]; then
    source .venv/bin/activate
fi

echo "=== FHIR INTEROP ENGINE: DEMO VALIDATION ==="

echo
echo "[1/5] Checking synthetic HL7 fixture and FHIR mapping"

python - <<'PY'
from pathlib import Path

from app.interoperability.hl7_mapper import map_adt_a01_to_fhir
from app.interoperability.hl7_parser import parse_hl7_message

fixture = Path("examples/adt-a01.hl7").read_text(encoding="utf-8")

parsed_message = parse_hl7_message(fixture)
patient, encounter = map_adt_a01_to_fhir(parsed_message)

assert patient["resourceType"] == "Patient"
assert encounter["resourceType"] == "Encounter"

print("PASS: HL7 v2.5.1 ADT A01 -> FHIR Patient + Encounter")
PY

echo
echo "[2/5] Checking provisioning CLI"

DATABASE_URL="${DATABASE_URL:-postgresql+psycopg://validation:validation@127.0.0.1:5432/validation}" \
API_KEY_PEPPER="${API_KEY_PEPPER:-validation-only-placeholder-secret}" \
    python scripts/provision_demo.py --help >/dev/null

echo "PASS: Provisioning CLI starts successfully"

echo
echo "[3/5] Running Ruff lint and format checks"

ruff check .
ruff format --check .

echo "PASS: Ruff checks"

echo
echo "[4/5] Running integration and unit tests"

if [[ -z "${DATABASE_URL:-}" ]]; then
    echo "ERROR: DATABASE_URL is required to run integration tests."
    echo "Export DATABASE_URL before running validation."
    exit 1
fi

if [[ -z "${API_KEY_PEPPER:-}" ]]; then
    echo "ERROR: API_KEY_PEPPER is required to run integration tests."
    echo "Export API_KEY_PEPPER before running validation."
    exit 1
fi

pytest -q

echo "PASS: Test suite"

echo
echo "[5/5] Checking Git whitespace"

git diff --check HEAD

echo "PASS: Git whitespace"

echo
echo "=============================================="
echo "ALL DEMO VALIDATION CHECKS PASSED"
echo "=============================================="
