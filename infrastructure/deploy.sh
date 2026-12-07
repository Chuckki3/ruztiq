#!/bin/bash

set -euo pipefail

# Usage:
#   ./infrastructure/deploy.sh            # production (stack: sentineliq)
#   ./infrastructure/deploy.sh staging    # isolated staging (stack: ruztiq-staging)
ENVIRONMENT="${1:-production}"

case "$ENVIRONMENT" in
    production)
        CONFIG_ENV="default"
        RESOURCE_NAME_SUFFIX=""
        ;;
    staging)
        CONFIG_ENV="staging"
        RESOURCE_NAME_SUFFIX="-staging"
        ;;
    *)
        echo "Unknown environment: $ENVIRONMENT (expected production or staging)" >&2
        exit 1
        ;;
esac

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

# Each environment must use its own token. A staging deploy refuses any
# secret whose name does not say "staging", so it can never be pointed
# at the production secret by mistake.
if [ "$ENVIRONMENT" = "staging" ]; then
    case "$API_AUTH_SECRET_ARN" in
        *staging*) ;;
        *)
            echo "Refusing staging deploy: API_AUTH_SECRET_ARN must name a staging secret." >&2
            exit 1
            ;;
    esac
fi

echo "Environment: $ENVIRONMENT (samconfig: $CONFIG_ENV, table suffix: '${RESOURCE_NAME_SUFFIX}')"

# Production passes no ResourceNameSuffix, so the template default (empty)
# applies and production table names stay exactly as they are today.
PARAMETER_OVERRIDES=("ApiAuthSecretArn=$API_AUTH_SECRET_ARN")
if [ -n "$RESOURCE_NAME_SUFFIX" ]; then
    PARAMETER_OVERRIDES+=("ResourceNameSuffix=$RESOURCE_NAME_SUFFIX")
fi

# Alarm notifications go to ALARM_EMAIL. It is read from the environment
# so no address is committed. Omitting it on a later deploy removes the
# email subscription, so always export it.
if [ -n "${ALARM_EMAIL:-}" ]; then
    PARAMETER_OVERRIDES+=("AlarmEmail=$ALARM_EMAIL")
    echo "Alarm notifications: ${ALARM_EMAIL}"
else
    echo "WARNING: ALARM_EMAIL is not set; alarms will notify nobody." >&2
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
    --config-env "$CONFIG_ENV" \
    --parameter-overrides "${PARAMETER_OVERRIDES[@]}"

echo
echo "========================================"
echo "Deployment completed."
echo "========================================"