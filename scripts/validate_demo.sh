#!/usr/bin/env bash
set -Eeuo pipefail

cd /workspaces/codespaces-blank/fhir-interop-engine
source .venv/bin/activate

echo "=== FHIR INTEROP ENGINE: DEMO VALIDATION ==="

echo
echo "[1/5] Checking synthetic HL7 fixture and FHIR mapping"

python -c '
from pathlib import Path
from app.interoperability.hl7_parser import parse_hl7_message
from app.interoperability.hl7_mapper import map_adt_a01_to_fhir

parsed = parse_hl7_message(Path("examples/adt-a01.hl7").read_text())
patient, encounter = map_adt_a01_to_fhir(parsed)

assert parsed.version == "2.5.1"
assert parsed.message_code == "ADT"
assert parsed.trigger_event == "A01"
assert patient["resourceType"] == "Patient"
assert encounter["resourceType"] == "Encounter"

print("PASS: HL7 v2.5.1 ADT A01 -> FHIR Patient + Encounter")
'

echo
echo "[2/5] Checking provisioning CLI"
python scripts/provision_demo.py --help >/dev/null
echo "PASS: Provisioning CLI"

echo
echo "[3/5] Running Ruff"
ruff check .
ruff format --check .

echo
echo "[4/5] Running automated tests"
pytest -q

echo
echo "[5/5] Checking Git whitespace"
git diff --check

echo
echo "======================================"
echo "ALL DEMO VALIDATION CHECKS PASSED"
echo "======================================"
