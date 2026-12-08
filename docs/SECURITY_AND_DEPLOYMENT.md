# Security and Deployment Safeguards

## Authentication and secrets

- API requests use a custom REQUEST authorizer.
- The authorizer validates the bearer token using a secret stored in AWS Secrets Manager.
- Never commit credentials, tokens, secret values, or private keys.
- Never print secret values into terminal output, logs, test reports, or handoff documents.
- Preserve least-privilege IAM permissions.

## Production environment reference

The following details describe the previously observed production environment. They are reference information, not authorization to access or change it.

- AWS account: `<AWS_ACCOUNT_ID>` (kept privately by the project owner)
- Region: eu-west-1
- SAM stack: sentineliq
- API Gateway REST API: `<API_ID>`
- API stage: Prod
- Endpoint: `https://<API_ID>.execute-api.eu-west-1.amazonaws.com/Prod`
- Scoring route: POST /score
- Custom authorizer: RuztIQApiAuthorizer
- DynamoDB tables: Transactions, CustomerProfiles, FraudResults

Verify account identity, region, resource identifiers, configuration, and live status independently before any operational work. Do not assume the candidate code is deployed.

## Data protection and recovery

DynamoDB point-in-time recovery and retained backups were previously reported as enabled or configured. This does not establish that a complete recovery window exists or that restoration has been tested.

A previous recovery exercise identified a protected local recovery directory:

/private/tmp/ruztiq-prod-recovery-9abrv6rd

Do not delete, overwrite, move, or modify recovery assets without explicit approval. Do not expose backup contents or sensitive identifiers unnecessarily.

A backup is not a tested disaster-recovery procedure. Any recovery exercise must define its scope, target, data-integrity checks, and rollback plan before execution.

## Demonstration environment

A demonstration environment must be separate from production.

Before creating one, define and verify separate:
- API Gateway API and stage
- Lambda functions and execution roles
- DynamoDB tables
- Authentication secret
- CloudWatch log groups, metrics, and alarms

Use synthetic demonstration data only. Do not copy production customer data or credentials into the demo environment.

Creating or deploying this environment requires explicit approval.

Per-client API keys (DECISIONS §15) are stored as hashes in the `ApiClients` table and issued with `scripts/manage_api_clients.py`.

Issuing a key (the key is printed once; give it to the partner through a secure channel, never email or chat in plain text):

```bash
python3 -m venv ~/.venvs/ruztiq && ~/.venvs/ruztiq/bin/pip install boto3==1.43.62   # once
~/.venvs/ruztiq/bin/python scripts/manage_api_clients.py --env staging create --client <client-id> --note "<label>"
~/.venvs/ruztiq/bin/python scripts/manage_api_clients.py --env staging list
~/.venvs/ruztiq/bin/python scripts/manage_api_clients.py --env staging revoke --key-id <key id>
``` Until customer data is scoped per client (DECISIONS §17), give each partner its own environment.

The template now supports this directly. `ResourceNameSuffix` (empty for production) scopes table names, the custom-metrics namespace is per environment, and the authorizer reads whichever secret its stack is given. `./infrastructure/deploy.sh staging` deploys stack `ruztiq-staging` with `-staging` tables and refuses any secret whose name lacks `staging`. Every item in the list above is separate per stack, and `tests/test_infrastructure_template.py` enforces it. The concrete plan is `docs/STAGING_DEPLOYMENT_PLAN.md`.

`./infrastructure/deploy.sh` with no argument still deploys production (stack `sentineliq`) with unchanged table names.

### Alarm notifications

Each stack has an SNS topic (`AlarmTopic` output). All six alarms publish to it when they fire and when they recover: fraud Lambda errors and throttles, authorizer errors, API Gateway 4XX, 5XX and latency. To receive them by email, export `ALARM_EMAIL` before every deploy:

```bash
export ALARM_EMAIL="you@example.com"
./infrastructure/deploy.sh staging
```

AWS then sends a confirmation email; alerts only arrive after you click **Confirm subscription**. The address is passed as a parameter and never committed. Deploying without `ALARM_EMAIL` prints a warning and removes the email subscription, so always set it.

The 4XX alarm (≥ 5 client errors in 5 minutes) also fires when a partner's integration sends invalid requests or a wrong key. During a pilot, that is useful early warning.

### After a deploy that adds or changes API routes

A new API Gateway deployment takes a short time to reach every API Gateway node. For about a minute after such a deploy, a request can still reach the previous deployment. A route it lacks then answers HTTP 403 with `Invalid key=value pair (missing equal-sign) in Authorization header`, which is API Gateway's response for an unknown route, not RuztIQ's. Observed once on staging on 2026-12-08, immediately after `/feedback` was added; five retries a minute later all behaved correctly. Wait a minute after such deploys before testing or handing over.

### Lambda concurrency (account limit)

Lambda's concurrent-execution limit is **per AWS account and region, shared by every stack**: production, staging and any partner environment compete for it. The load test on 2026-12-08 found this account limited to **10**. During a cold start, 10 requests per second needed more than 10 concurrent executions; 34 requests were throttled (18 scoring, 16 authorizer), and API Gateway returned each as HTTP 500. Warm, the same rate ran at 100%.

The fix is a quota increase to the standard 1,000 (Service Quotas → AWS Lambda → Concurrent executions, quota code `L-B99A9384`, region `eu-west-1`). Both Lambdas have throttle alarms, so this cannot fail silently. Once the limit is raised, consider reserved concurrency for production so staging tests can never starve it.

### Log retention

Each Lambda writes to a stack-owned log group, `/ruztiq/<stack>/authorizer` and `/ruztiq/<stack>/fraud-detection`, kept for `LogRetentionDays` (default 90) and then deleted by CloudWatch. The groups are retained if the stack is deleted.

Logs written before this change sit in the implicit `/aws/lambda/<function name>` groups, which have no retention period. To expire them too (an AWS write; run once per group after review):

```bash
aws logs put-retention-policy --region eu-west-1 --retention-in-days 90 \
  --log-group-name /aws/lambda/<function name>
```

## Automated staging deploys

Merges to `main` can deploy to staging (never production) through GitHub Actions with short-lived OIDC credentials and an automatic change-set safety check. Setup and security properties: `docs/AUTOMATED_DEPLOYS.md`.

## AWS change approval protocol

Before any AWS write operation:

1. State the exact AWS account and region.
2. Verify the active caller identity.
3. Identify every resource that will be changed.
4. Inspect the proposed template, build output, and change set.
5. Explain IAM, data, availability, replacement, and deletion impacts.
6. Define rollback and recovery steps.
7. Present the exact proposed actions and wait for explicit approval.

Stop if the account, region, resource identity, change set, or expected impact differs from the approved plan.

## Prohibited without explicit approval

- Production deployments.
- Changes to API Gateway, Lambda, IAM, DynamoDB, Secrets Manager, or CloudWatch.
- Backup, recovery, or retention changes.
- Resource deletion or replacement.
- Creation or deployment of a demonstration environment.
- Git push, merge, release, or publication.

Local read-only inspection and local testing may proceed within the repository safeguards in AGENTS.md.

## Ambiguous transaction outcomes

A DynamoDB transaction may commit even when the caller experiences a timeout or transport failure. Do not interpret every transport error as proof of rollback.

Preserve the original error. Use the same transaction_reference when safely retrying so idempotency can identify an already persisted result. Do not introduce blind retries with a new transaction reference.
