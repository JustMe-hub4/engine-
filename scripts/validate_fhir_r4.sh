#!/usr/bin/env bash
set -euo pipefail

VALIDATOR_JAR="${FHIR_VALIDATOR_JAR:-$HOME/.cache/fhir-validator/validator_cli.jar}"

if [[ ! -f "$VALIDATOR_JAR" ]]; then
    echo "FHIR validator JAR not found: $VALIDATOR_JAR" >&2
    echo "Set FHIR_VALIDATOR_JAR to its location." >&2
    exit 1
fi

if [[ "$#" -eq 0 ]]; then
    echo "Usage: $0 resource1.json [resource2.json ...]" >&2
    exit 2
fi

for resource in "$@"; do
    if [[ ! -f "$resource" ]]; then
        echo "Resource not found: $resource" >&2
        exit 1
    fi

    echo "Validating: $resource"
    java -jar "$VALIDATOR_JAR" "$resource" -version 4.0.1 -tx n/a
done
