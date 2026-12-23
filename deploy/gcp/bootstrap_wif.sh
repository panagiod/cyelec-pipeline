#!/usr/bin/env bash
# One-time Google Cloud bootstrap for keyless GitHub Actions CD (Workload Identity Federation).
# Run once in Google Cloud Shell:
#   bash deploy/gcp/bootstrap_wif.sh <GCP_PROJECT_ID> [GITHUB_REPO=panagiod/cyelec-pipeline]
set -euo pipefail

PROJECT_ID="${1:-}"
GITHUB_REPO="${2:-panagiod/cyelec-pipeline}"
REGION="${GCP_REGION:-europe-west1}"

if [[ -z "${PROJECT_ID}" ]]; then
  echo "Usage: $0 <GCP_PROJECT_ID> [owner/repo]" >&2
  exit 1
fi

echo "==> Configuring GCP project: ${PROJECT_ID} (region: ${REGION}, repo: ${GITHUB_REPO})"
gcloud config set project "${PROJECT_ID}"

echo "==> 1/6 Enabling required Google Cloud APIs..."
gcloud services enable \
  run.googleapis.com \
  firestore.googleapis.com \
  storage.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
  pubsub.googleapis.com \
  monitoring.googleapis.com \
  iam.googleapis.com \
  iamcredentials.googleapis.com \
  cloudresourcemanager.googleapis.com

PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" --format='value(projectNumber)')"
TF_STATE_BUCKET="${PROJECT_ID}-cyelec-tfstate"
AR_REPO="cyelec"
WIF_POOL="github-actions-pool"
WIF_PROVIDER="github-oidc"
DEPLOYER_SA_ID="cyelec-gh-deployer"
DEPLOYER_SA="${DEPLOYER_SA_ID}@${PROJECT_ID}.iam.gserviceaccount.com"
BUILD_DEPLOYER_SA_ID="cyelec-gh-build-deployer"
BUILD_DEPLOYER_SA="${BUILD_DEPLOYER_SA_ID}@${PROJECT_ID}.iam.gserviceaccount.com"
STAGING_DEPLOYER_SA_ID="cyelec-gh-staging-deployer"
STAGING_DEPLOYER_SA="${STAGING_DEPLOYER_SA_ID}@${PROJECT_ID}.iam.gserviceaccount.com"
PROD_DEPLOYER_SA_ID="cyelec-gh-prod-deployer"
PROD_DEPLOYER_SA="${PROD_DEPLOYER_SA_ID}@${PROJECT_ID}.iam.gserviceaccount.com"
ADMIN_SECRET_ID="cyelec-prod-admin-key"

echo "==> 2/6 Creating EU Artifact Registry repo (${REGION}/${AR_REPO})..."
if ! gcloud artifacts repositories describe "${AR_REPO}" --location="${REGION}" >/dev/null 2>&1; then
  gcloud artifacts repositories create "${AR_REPO}" \
    --repository-format=docker \
    --location="${REGION}" \
    --description="cyelec-pipeline EU container images"
fi
if [[ -f "deploy/gcp/ar_cleanup_policy.json" ]]; then
  gcloud artifacts repositories set-cleanup-policies "${AR_REPO}" \
    --project="${PROJECT_ID}" \
    --location="${REGION}" \
    --policy="deploy/gcp/ar_cleanup_policy.json"
fi

echo "==> 3/6 Creating EU Terraform remote state bucket (gs://${TF_STATE_BUCKET})..."
if ! gcloud storage buckets describe "gs://${TF_STATE_BUCKET}" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://${TF_STATE_BUCKET}" \
    --location="${REGION}" \
    --uniform-bucket-level-access \
    --public-access-prevention
  gcloud storage buckets update "gs://${TF_STATE_BUCKET}" --versioning
fi

echo "==> 4/6 Provisioning prod secrets in GCP Secret Manager..."
if ! gcloud secrets describe "${ADMIN_SECRET_ID}" >/dev/null 2>&1; then
  gcloud secrets create "${ADMIN_SECRET_ID}" \
    --replication-policy="user-managed" \
    --locations="${REGION}"
  ADMIN_KEY="$(python3 -c 'import secrets; print("cyelec_admin_" + secrets.token_urlsafe(32))')"
  printf '%s' "${ADMIN_KEY}" | gcloud secrets versions add "${ADMIN_SECRET_ID}" --data-file=-
  echo "    Generated new ${ADMIN_SECRET_ID} in Secret Manager (never stored in git)."
fi

PILOT_INVITE_SECRET_ID="${PILOT_INVITE_SECRET_ID:-cyelec-prod-pilot-invite}"
if [[ -n "${CYELEC_PILOT_INVITE_CODE:-}" ]]; then
  if ! gcloud secrets describe "${PILOT_INVITE_SECRET_ID}" >/dev/null 2>&1; then
    gcloud secrets create "${PILOT_INVITE_SECRET_ID}" \
      --replication-policy="user-managed" \
      --locations="${REGION}"
  fi
  printf '%s' "${CYELEC_PILOT_INVITE_CODE}" | gcloud secrets versions add "${PILOT_INVITE_SECRET_ID}" --data-file=-
  echo "    Stored CYELEC_PILOT_INVITE_CODE in Secret Manager (${PILOT_INVITE_SECRET_ID})."
fi

echo "==> 5/6 Creating split least-privilege deployer Service Accounts (build, staging, prod)..."
ensure_sa() {
  local sa_id="$1"
  local sa_email="$2"
  local display_name="$3"
  if ! gcloud iam service-accounts describe "${sa_email}" >/dev/null 2>&1; then
    gcloud iam service-accounts create "${sa_id}" --display-name="${display_name}"
  fi
}

grant_roles() {
  local sa_email="$1"
  shift
  for ROLE in "$@"; do
    gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
      --member="serviceAccount:${sa_email}" \
      --role="${ROLE}" \
      --quiet >/dev/null
  done
}

# Legacy combined deployer SA kept for zero-downtime migration (fallback when split vars unset)
ensure_sa "${DEPLOYER_SA_ID}" "${DEPLOYER_SA}" "cyelec-pipeline GitHub Actions Keyless Deployer (Legacy)"
grant_roles "${DEPLOYER_SA}" \
  roles/run.admin \
  roles/datastore.owner \
  roles/storage.admin \
  roles/artifactregistry.repoAdmin \
  roles/pubsub.admin \
  roles/monitoring.editor \
  roles/cloudscheduler.admin \
  roles/serviceusage.serviceUsageAdmin \
  roles/iam.serviceAccountAdmin \
  roles/iam.serviceAccountUser \
  roles/resourcemanager.projectIamAdmin \
  roles/secretmanager.admin

# Build-only SA: pushes immutable SHA-pinned images to Artifact Registry (zero prod/secret access)
ensure_sa "${BUILD_DEPLOYER_SA_ID}" "${BUILD_DEPLOYER_SA}" "cyelec-pipeline GitHub Actions Image Builder"
grant_roles "${BUILD_DEPLOYER_SA}" \
  roles/artifactregistry.writer

# Staging deployer SA: strictly scoped to GitHub environment 'staging' (no Secret Manager / PubSub / Scheduler)
ensure_sa "${STAGING_DEPLOYER_SA_ID}" "${STAGING_DEPLOYER_SA}" "cyelec-pipeline GitHub Actions Staging Deployer"
grant_roles "${STAGING_DEPLOYER_SA}" \
  roles/run.admin \
  roles/datastore.owner \
  roles/storage.admin \
  roles/serviceusage.serviceUsageAdmin \
  roles/iam.serviceAccountAdmin \
  roles/iam.serviceAccountUser \
  roles/resourcemanager.projectIamAdmin

# Production deployer SA: strictly scoped to GitHub environment 'prod' (full Commercial GA + DR ops)
ensure_sa "${PROD_DEPLOYER_SA_ID}" "${PROD_DEPLOYER_SA}" "cyelec-pipeline GitHub Actions Prod Deployer"
grant_roles "${PROD_DEPLOYER_SA}" \
  roles/run.admin \
  roles/datastore.owner \
  roles/storage.admin \
  roles/artifactregistry.repoAdmin \
  roles/pubsub.admin \
  roles/monitoring.editor \
  roles/cloudscheduler.admin \
  roles/serviceusage.serviceUsageAdmin \
  roles/iam.serviceAccountAdmin \
  roles/iam.serviceAccountUser \
  roles/resourcemanager.projectIamAdmin \
  roles/secretmanager.admin

echo "==> 6/6 Configuring Keyless Workload Identity Federation (OIDC) for ${GITHUB_REPO} (main only)..."
if ! gcloud iam workload-identity-pools describe "${WIF_POOL}" --location="global" >/dev/null 2>&1; then
  gcloud iam workload-identity-pools create "${WIF_POOL}" \
    --location="global" \
    --display-name="GitHub Actions Pool"
fi

# Safely map assertion.environment + composite attribute.repo_env so non-environment jobs
# (e.g. build-image) never fail OIDC token exchange while staging/prod SAs lock to exact repo+env.
WIF_ATTR_MAPPING="google.subject=assertion.sub,attribute.actor=assertion.actor,attribute.repository=assertion.repository,attribute.ref=assertion.ref,attribute.environment=has(assertion.environment) ? assertion.environment : 'none',attribute.repo_env=has(assertion.environment) ? assertion.repository + '/' + assertion.environment : assertion.repository + '/none'"
WIF_ATTR_COND="assertion.repository=='${GITHUB_REPO}' && assertion.ref=='refs/heads/main'"

if ! gcloud iam workload-identity-pools providers describe "${WIF_PROVIDER}" \
    --location="global" --workload-identity-pool="${WIF_POOL}" >/dev/null 2>&1; then
  gcloud iam workload-identity-pools providers create-oidc "${WIF_PROVIDER}" \
    --location="global" \
    --workload-identity-pool="${WIF_POOL}" \
    --display-name="GitHub Actions OIDC Provider" \
    --attribute-mapping="${WIF_ATTR_MAPPING}" \
    --attribute-condition="${WIF_ATTR_COND}" \
    --issuer-uri="https://token.actions.githubusercontent.com"
else
  gcloud iam workload-identity-pools providers update-oidc "${WIF_PROVIDER}" \
    --location="global" \
    --workload-identity-pool="${WIF_POOL}" \
    --attribute-mapping="${WIF_ATTR_MAPPING}" \
    --attribute-condition="${WIF_ATTR_COND}"
fi

WIF_PROVIDER_FULL="projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${WIF_POOL}/providers/${WIF_PROVIDER}"
WIF_POOL_PREFIX="principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${WIF_POOL}"

# Legacy combined SA + build-only SA (repository-scoped on refs/heads/main)
for REPO_SA in "${DEPLOYER_SA}" "${BUILD_DEPLOYER_SA}"; do
  gcloud iam service-accounts add-iam-policy-binding "${REPO_SA}" \
    --role="roles/iam.workloadIdentityUser" \
    --member="${WIF_POOL_PREFIX}/attribute.repository/${GITHUB_REPO}" \
    --quiet >/dev/null
done

# Environment-scoped SAs: staging job can ONLY impersonate cyelec-gh-staging-deployer;
# prod job can ONLY impersonate cyelec-gh-prod-deployer.
gcloud iam service-accounts add-iam-policy-binding "${STAGING_DEPLOYER_SA}" \
  --role="roles/iam.workloadIdentityUser" \
  --member="${WIF_POOL_PREFIX}/attribute.repo_env/${GITHUB_REPO}/staging" \
  --quiet >/dev/null

gcloud iam service-accounts add-iam-policy-binding "${PROD_DEPLOYER_SA}" \
  --role="roles/iam.workloadIdentityUser" \
  --member="${WIF_POOL_PREFIX}/attribute.repo_env/${GITHUB_REPO}/prod" \
  --quiet >/dev/null

echo ""
echo "========================================================================"
echo "Bootstrap complete! Set these non-secret GitHub Actions variables:"
echo "========================================================================"
echo "gh variable set GCP_PROJECT_ID          -R ${GITHUB_REPO} --body '${PROJECT_ID}'"
echo "gh variable set GCP_WIF_PROVIDER        -R ${GITHUB_REPO} --body '${WIF_PROVIDER_FULL}'"
echo "gh variable set GCP_DEPLOYER_SA         -R ${GITHUB_REPO} --body '${DEPLOYER_SA}'"
echo ""
echo "# Recommended least-privilege split SAs (takes precedence over GCP_DEPLOYER_SA):"
echo "gh variable set GCP_BUILD_DEPLOYER_SA   -R ${GITHUB_REPO} --body '${BUILD_DEPLOYER_SA}'"
echo "gh variable set GCP_STAGING_DEPLOYER_SA -R ${GITHUB_REPO} --body '${STAGING_DEPLOYER_SA}'"
echo "gh variable set GCP_PROD_DEPLOYER_SA    -R ${GITHUB_REPO} --body '${PROD_DEPLOYER_SA}'"
echo ""
echo "# Optional Commercial GA & DR variables:"
echo "gh variable set PILOT_INVITE_SECRET_ID  -R ${GITHUB_REPO} --body '${PILOT_INVITE_SECRET_ID}'"
echo "# gh variable set CYELEC_BILLING_ACCOUNT_ID        -R ${GITHUB_REPO} --body '<BILLING_ACCOUNT_ID>'"
echo "# gh variable set CYELEC_ENABLE_FIRESTORE_DR_EXPORT -R ${GITHUB_REPO} --body 'true'"
echo ""
echo "WIF OIDC condition locked strictly to: ${WIF_ATTR_COND}"
echo "========================================================================"
