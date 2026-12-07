#!/bin/bash

set -e

PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

TEMPLATE="$PROJECT_ROOT/infrastructure/template.yaml"
CONFIG="$PROJECT_ROOT/infrastructure/samconfig.toml"
BUILT_TEMPLATE="$PROJECT_ROOT/.aws-sam/build/template.yaml"

# The Secrets Manager ARN for the API auth secret is environment-specific
# and is not committed to the repository. Export it before deploying:
#   export API_AUTH_SECRET_ARN="arn:aws:secretsmanager:<region>:<account>:secret:<name>"
if [ -z "${API_AUTH_SECRET_ARN:-}" ]; then
    echo "API_AUTH_SECRET_ARN is not set. Export the secret ARN before deploying." >&2
    exit 1
fi

SYMLINKS="$(cd "$PROJECT_ROOT" && find src -type l -print)"
if [ -n "$SYMLINKS" ]; then
    echo "Refusing to build: symlinks found under src/:"
    printf '%s\n' "$SYMLINKS"
    exit 1
fi

echo "========================================"
echo "Building application..."
echo "========================================"

sam build \
    --template-file "$TEMPLATE"

echo
echo "========================================"
echo "Deploying built SAM application..."
echo "========================================"

sam deploy \
    --template-file "$BUILT_TEMPLATE" \
    --config-file "$CONFIG" \
    --parameter-overrides "ApiAuthSecretArn=$API_AUTH_SECRET_ARN"

echo
echo "========================================"
echo "Deployment completed."
echo "========================================"