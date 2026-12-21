# FHIR R4 Validation

## Validator
- Tool: HL7 FHIR Validation CLI
- Tested version: 7.0.10
- FHIR release: 4.0.1
- Java runtime: OpenJDK 25
- Tested JAR SHA-256: `ffbde7e60e6a949a0bc6f73461732f06f47fad96e2df13bd95094c83e5143e37`

Keep the validator JAR outside this repository.
Default location: `~/.cache/fhir-validator/validator_cli.jar`.
Override using `FHIR_VALIDATOR_JAR`.

## Usage
Run `./scripts/validate_fhir_r4.sh patient.json encounter.json` after generating the resources.

## Limitations
The script uses `-tx n/a`, disabling external terminology server requests. Structural validation does not establish comprehensive terminology conformance.

## Baseline results
- Patient: zero validation errors.
- Patient with extended XPN names: zero validation errors.
- Encounter: zero validation errors.
- The validator reported the `dom-6` narrative best-practice warning.

## Quality checks
- `ruff check app tests`
- `pytest -q`
- `python -m pip check`
