data "google_project" "current" {
  project_id = var.project_id
}

locals {
  service_name            = "cyelec-${var.environment}"
  firestore_db_name       = "cyelec-${var.environment}"
  gcs_bucket_name         = "${var.project_id}-cyelec-${var.environment}-blobs"
  is_prod                 = var.environment == "prod"
  admin_secret_id         = "cyelec-prod-admin-key"
  effective_max_instances = var.max_instances != null ? var.max_instances : (local.is_prod ? 4 : 2)
  effective_rate_limit    = var.rate_limit_rpm != null ? var.rate_limit_rpm : (local.is_prod ? 120 : 60)
  canonical_app_base_url  = var.custom_domain != "" ? "https://${var.custom_domain}" : trimsuffix(var.app_base_url, "/")
  gcs_cors_origins = distinct(compact([
    var.custom_domain != "" ? "https://${var.custom_domain}" : "",
    trimsuffix(var.app_base_url, "/"),
  ]))
}

# ----------------------------------------------------------------------
# 1. Dedicated Named Firestore Native Database (europe-west1, €0 idle)
# ----------------------------------------------------------------------
resource "google_firestore_database" "workspace" {
  project                           = var.project_id
  name                              = local.firestore_db_name
  location_id                       = var.region
  type                              = "FIRESTORE_NATIVE"
  concurrency_mode                  = "OPTIMISTIC"
  app_engine_integration_mode       = "DISABLED"
  delete_protection_state           = local.is_prod ? "DELETE_PROTECTION_ENABLED" : "DELETE_PROTECTION_DISABLED"
  point_in_time_recovery_enablement = local.is_prod && var.enable_pitr ? "POINT_IN_TIME_RECOVERY_ENABLED" : "POINT_IN_TIME_RECOVERY_DISABLED"
}

# ----------------------------------------------------------------------
# 2. Dedicated EU GCS Bucket for Gzipped Phase2DesignResult Snapshots
# ----------------------------------------------------------------------
resource "google_storage_bucket" "revision_blobs" {
  project                     = var.project_id
  name                        = local.gcs_bucket_name
  location                    = upper(var.region)
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = !local.is_prod

  versioning {
    enabled = local.is_prod
  }

  cors {
    origin          = length(local.gcs_cors_origins) > 0 ? local.gcs_cors_origins : ["*"]
    method          = ["PUT", "OPTIONS"]
    response_header = ["Content-Type", "ETag", "x-goog-resumable", "x-goog-content-length-range"]
    max_age_seconds = 3600
  }

  lifecycle_rule {
    condition {
      age            = 1
      matches_prefix = ["uploads/", "sheet_cache/"]
    }
    action {
      type = "Delete"
    }
  }

  dynamic "lifecycle_rule" {
    for_each = local.is_prod ? [1] : []
    content {
      condition {
        days_since_noncurrent_time = 1
        matches_prefix             = ["uploads/", "sheet_cache/"]
      }
      action {
        type = "Delete"
      }
    }
  }

  dynamic "lifecycle_rule" {
    for_each = local.is_prod ? [1] : []
    content {
      condition {
        days_since_noncurrent_time = 30
        num_newer_versions         = 5
      }
      action {
        type = "Delete"
      }
    }
  }

  dynamic "lifecycle_rule" {
    for_each = local.is_prod ? [1] : []
    content {
      condition {
        age            = var.firestore_dr_retention_days
        matches_prefix = ["firestore_dr_exports/"]
      }
      action {
        type = "Delete"
      }
    }
  }

  labels = {
    app         = "cyelec-pipeline"
    environment = var.environment
    managed_by  = "terraform"
  }
}

# ----------------------------------------------------------------------
# 3. Least-Privilege Cloud Run Runtime Service Account
# ----------------------------------------------------------------------
resource "google_service_account" "runtime" {
  project      = var.project_id
  account_id   = "cyelec-${var.environment}-sa"
  display_name = "cyelec-pipeline ${var.environment} Cloud Run runtime SA"
}

# Firestore access strictly scoped to THIS environment's named database
# (staging public demo SA cannot read or write the cyelec-prod database)
resource "google_project_iam_member" "firestore_user" {
  project = var.project_id
  role    = "roles/datastore.user"
  member  = "serviceAccount:${google_service_account.runtime.email}"

  condition {
    title       = "firestore_db_${var.environment}_only"
    description = "Restrict Firestore access exclusively to ${google_firestore_database.workspace.name}"
    expression  = "resource.name == \"projects/${var.project_id}/databases/${google_firestore_database.workspace.name}\" || resource.name.startsWith(\"projects/${var.project_id}/databases/${google_firestore_database.workspace.name}/\")"
  }
}

# Scoped strictly to THIS environment's GCS bucket (staging SA cannot touch prod bucket)
resource "google_storage_bucket_iam_member" "blobs_admin" {
  bucket = google_storage_bucket.revision_blobs.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.runtime.email}"
}

# Allow Cloud Run runtime SA to call IAM Credentials signBlob on ITSELF to mint V4 GCS signed
# PUT URLs for >32 MiB architectural PDF/CAD brochures (keyless Workload Identity, zero key JSON)
resource "google_service_account_iam_member" "runtime_token_creator" {
  service_account_id = google_service_account.runtime.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:${google_service_account.runtime.email}"
}

# Keyless EU Vertex AI access (europe-west1) for Hybrid Neuro-Symbolic Plan-to-CAD reconstruction
resource "google_project_service" "vertex_ai" {
  count              = var.enable_agent_ingest ? 1 : 0
  project            = var.project_id
  service            = "aiplatform.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_iam_member" "vertex_ai_user" {
  count   = var.enable_agent_ingest ? 1 : 0
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.runtime.email}"
}

# Prod-only Secret Manager access for CYELEC_ADMIN_KEY (populated by bootstrap_wif.sh)
data "google_secret_manager_secret" "prod_admin_key" {
  count     = local.is_prod ? 1 : 0
  project   = var.project_id
  secret_id = local.admin_secret_id
}

resource "google_secret_manager_secret_iam_member" "prod_admin_key_accessor" {
  count     = local.is_prod ? 1 : 0
  project   = var.project_id
  secret_id = data.google_secret_manager_secret.prod_admin_key[0].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.runtime.email}"
}

# Optional Commercial GA Secret Manager bindings (Stripe API key, Stripe webhook secret, dedicated JWT key)
locals {
  optional_secret_bindings = local.is_prod ? merge(
    var.stripe_secret_id != "" ? { "STRIPE_SECRET_KEY" = var.stripe_secret_id } : {},
    var.stripe_webhook_secret_id != "" ? { "STRIPE_WEBHOOK_SECRET" = var.stripe_webhook_secret_id } : {},
    var.jwt_secret_id != "" ? { "CYELEC_JWT_SECRET" = var.jwt_secret_id } : {},
    var.pilot_invite_secret_id != "" ? { "CYELEC_PILOT_INVITE_CODE" = var.pilot_invite_secret_id } : {},
    var.resend_api_key_secret_id != "" ? { "CYELEC_RESEND_API_KEY" = var.resend_api_key_secret_id } : {},
    var.smtp_pass_secret_id != "" ? { "CYELEC_SMTP_PASS" = var.smtp_pass_secret_id } : {},
  ) : {}

  optional_plain_envs = merge(
    local.canonical_app_base_url != "" ? { "CYELEC_APP_BASE_URL" = local.canonical_app_base_url } : {},
    var.google_client_id != "" ? { "CYELEC_GOOGLE_CLIENT_ID" = var.google_client_id } : {},
    var.stripe_price_pilot != "" ? { "STRIPE_PRICE_PILOT" = var.stripe_price_pilot } : {},
    var.stripe_price_pro != "" ? { "STRIPE_PRICE_PRO" = var.stripe_price_pro } : {},
    var.stripe_price_enterprise != "" ? { "STRIPE_PRICE_ENTERPRISE" = var.stripe_price_enterprise } : {},
    var.email_provider != "" ? { "CYELEC_EMAIL_PROVIDER" = var.email_provider } : {},
    var.email_from != "" ? { "CYELEC_EMAIL_FROM" = var.email_from } : {},
    var.smtp_host != "" ? { "CYELEC_SMTP_HOST" = var.smtp_host } : {},
    var.smtp_port != "" ? { "CYELEC_SMTP_PORT" = var.smtp_port } : {},
    var.smtp_user != "" ? { "CYELEC_SMTP_USER" = var.smtp_user } : {},
    local.is_prod && var.pilot_invite_secret_id == "" && var.pilot_invite_code != "" ? { "CYELEC_PILOT_INVITE_CODE" = var.pilot_invite_code } : {},
  )
}

resource "google_secret_manager_secret_iam_member" "optional_secret_accessor" {
  for_each  = local.optional_secret_bindings
  project   = var.project_id
  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.runtime.email}"
}

# ----------------------------------------------------------------------
# 4. Cloud Run v2 Service (min_instances=0 default -> €0.00/mo idle; prod_min_instances=1 for Commercial GA)
# ----------------------------------------------------------------------
resource "google_cloud_run_v2_service" "api" {
  project  = var.project_id
  name     = local.service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account                  = google_service_account.runtime.email
    timeout                          = "120s"
    max_instance_request_concurrency = var.concurrency

    scaling {
      min_instance_count = local.is_prod ? var.prod_min_instances : 0
      max_instance_count = local.effective_max_instances
    }

    containers {
      image = var.image_uri

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = var.cpu_limit
          memory = var.memory_limit
        }
        cpu_idle          = true
        startup_cpu_boost = true
      }

      env {
        name  = "CYELEC_STORE_BACKEND"
        value = "firestore"
      }
      env {
        name  = "CYELEC_GCP_PROJECT"
        value = var.project_id
      }
      env {
        name  = "CYELEC_FIRESTORE_DATABASE"
        value = google_firestore_database.workspace.name
      }
      env {
        name  = "CYELEC_GCS_BUCKET"
        value = google_storage_bucket.revision_blobs.name
      }
      env {
        name  = "CYELEC_AUTH_REQUIRED"
        value = local.is_prod ? "1" : "0"
      }
      env {
        name  = "CYELEC_DISABLE_OPENAPI"
        value = local.is_prod ? "1" : "0"
      }
      env {
        name  = "CYELEC_DEMO_LOCK_TENANT_MUTATIONS"
        value = local.is_prod ? "0" : "1"
      }
      env {
        name  = "CYELEC_RATE_LIMIT_RPM"
        value = tostring(local.effective_rate_limit)
      }
      env {
        name  = "CYELEC_PDF_WORKERS"
        value = "1"
      }
      env {
        name  = "CYELEC_ENFORCE_QUOTAS"
        value = local.is_prod ? "1" : "0"
      }
      env {
        name  = "CYELEC_AGENT_INGEST"
        value = var.enable_agent_ingest ? var.agent_ingest_mode : "off"
      }
      env {
        name  = "CYELEC_AGENT_REQUIRE_AUTH"
        value = "1"
      }
      env {
        name  = "CYELEC_VERTEX_LOCATION"
        value = var.agent_vertex_location
      }
      env {
        name  = "CYELEC_AGENT_MODEL"
        value = var.agent_model
      }
      env {
        name  = "CYELEC_AGENT_ESCALATION_MODEL"
        value = var.agent_escalation_model
      }
      env {
        name  = "CYELEC_AGENT_DAILY_CAP_USD"
        value = tostring(local.is_prod ? var.agent_daily_cap_usd : var.agent_staging_daily_cap_usd)
      }
      env {
        name  = "CYELEC_AGENT_MAX_RPH"
        value = tostring(local.is_prod ? var.agent_max_rph_prod : var.agent_max_rph_staging)
      }

      dynamic "env" {
        for_each = local.optional_plain_envs
        content {
          name  = env.key
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.is_prod ? [1] : []
        content {
          name = "CYELEC_ADMIN_KEY"
          value_source {
            secret_key_ref {
              secret  = data.google_secret_manager_secret.prod_admin_key[0].secret_id
              version = "latest"
            }
          }
        }
      }

      dynamic "env" {
        for_each = local.optional_secret_bindings
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = env.value
              version = "latest"
            }
          }
        }
      }

      startup_probe {
        http_get {
          path = "/health"
          port = 8080
        }
        initial_delay_seconds = 0
        timeout_seconds       = 1
        period_seconds        = 1
        failure_threshold     = 60
      }

      liveness_probe {
        http_get {
          path = "/health"
          port = 8080
        }
        timeout_seconds   = 5
        period_seconds    = 30
        failure_threshold = 3
      }
    }
  }

  depends_on = [
    google_project_iam_member.firestore_user,
    google_storage_bucket_iam_member.blobs_admin,
    google_service_account_iam_member.runtime_token_creator,
    google_project_service.vertex_ai,
    google_project_iam_member.vertex_ai_user,
    google_secret_manager_secret_iam_member.prod_admin_key_accessor,
    google_secret_manager_secret_iam_member.optional_secret_accessor,
  ]
}

# Allow public HTTPS access to Workbench UI & API (prod /v1/* protected by CYELEC_AUTH_REQUIRED=1)
resource "google_cloud_run_v2_service_iam_member" "public_invoker" {
  project  = var.project_id
  location = google_cloud_run_v2_service.api.location
  name     = google_cloud_run_v2_service.api.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# ----------------------------------------------------------------------
# 5. Layer-2 Automated €10/mo Budget Gate (prod-managed, least-privilege)
#    Billing Budget -> Pub/Sub -> cyelec-budget-gate Cloud Run (OIDC auth)
#    mode='pause_ingress' (€10 hard cap) or 'alert_only' (Commercial GA)
# ----------------------------------------------------------------------
resource "google_pubsub_topic" "budget_gate" {
  count   = local.is_prod ? 1 : 0
  project = var.project_id
  name    = "cyelec-budget-gate"
}

resource "google_service_account" "budget_gate" {
  count        = local.is_prod ? 1 : 0
  project      = var.project_id
  account_id   = "cyelec-budget-gate-sa"
  display_name = "cyelec-pipeline €10 Budget Hard-Gate SA"
}

# Least-privilege: grant roles/run.developer strictly on cyelec-staging & cyelec-prod
# (eliminates project-wide roles/run.admin & deployer SA privilege escalation)
resource "google_cloud_run_v2_service_iam_member" "budget_gate_run_dev" {
  for_each = local.is_prod ? toset(["cyelec-staging", "cyelec-prod"]) : toset([])
  project  = var.project_id
  location = var.region
  name     = each.key
  role     = "roles/run.developer"
  member   = "serviceAccount:${google_service_account.budget_gate[0].email}"

  depends_on = [google_cloud_run_v2_service.api]
}

# Least-privilege: allow actAs ONLY on the staging & prod Cloud Run runtime SAs
# (cannot actAs cyelec-gh-deployer or any other project service account)
resource "google_service_account_iam_member" "budget_gate_sa_user" {
  for_each           = local.is_prod ? toset(["cyelec-staging-sa", "cyelec-prod-sa"]) : toset([])
  service_account_id = "projects/${var.project_id}/serviceAccounts/${each.key}@${var.project_id}.iam.gserviceaccount.com"
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.budget_gate[0].email}"

  depends_on = [google_service_account.runtime]
}

resource "google_service_account" "pubsub_invoker" {
  count        = local.is_prod ? 1 : 0
  project      = var.project_id
  account_id   = "cyelec-pubsub-invoker"
  display_name = "Pub/Sub OIDC Invoker for cyelec-budget-gate"
}

resource "google_service_account_iam_member" "pubsub_token_creator" {
  count              = local.is_prod ? 1 : 0
  service_account_id = google_service_account.pubsub_invoker[0].name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:service-${data.google_project.current.number}@gcp-sa-pubsub.iam.gserviceaccount.com"
}

resource "google_cloud_run_v2_service" "budget_gate" {
  count    = local.is_prod ? 1 : 0
  project  = var.project_id
  name     = "cyelec-budget-gate"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account                  = google_service_account.budget_gate[0].email
    timeout                          = "60s"
    max_instance_request_concurrency = 4

    scaling {
      min_instance_count = 0
      max_instance_count = 1
    }

    containers {
      image = var.image_uri
      args  = ["budget-gate", "--host", "0.0.0.0"]

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        cpu_idle = true
      }

      env {
        name  = "CYELEC_GCP_PROJECT"
        value = var.project_id
      }
      env {
        name  = "CYELEC_GCP_REGION"
        value = var.region
      }
      env {
        name  = "CYELEC_GATE_TARGET_SERVICES"
        value = "cyelec-staging,cyelec-prod"
      }
      env {
        name  = "CYELEC_BUDGET_GATE_RATIO"
        value = var.budget_gate_ratio
      }
      env {
        name  = "CYELEC_BUDGET_GATE_MODE"
        value = var.budget_gate_mode
      }
      env {
        name  = "CYELEC_EXPECTED_SUBSCRIPTION"
        value = "projects/${var.project_id}/subscriptions/cyelec-budget-gate-push"
      }

      startup_probe {
        http_get {
          path = "/health"
          port = 8080
        }
        initial_delay_seconds = 0
        timeout_seconds       = 1
        period_seconds        = 1
        failure_threshold     = 50
      }
    }
  }

  depends_on = [
    google_cloud_run_v2_service_iam_member.budget_gate_run_dev,
    google_service_account_iam_member.budget_gate_sa_user,
  ]
}

# Locked exclusively to Pub/Sub OIDC invoker SA (public internet gets HTTP 403)
resource "google_cloud_run_v2_service_iam_member" "budget_gate_invoker" {
  count    = local.is_prod ? 1 : 0
  project  = var.project_id
  location = google_cloud_run_v2_service.budget_gate[0].location
  name     = google_cloud_run_v2_service.budget_gate[0].name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.pubsub_invoker[0].email}"
}

resource "google_pubsub_subscription" "budget_gate_push" {
  count                = local.is_prod ? 1 : 0
  project              = var.project_id
  name                 = "cyelec-budget-gate-push"
  topic                = google_pubsub_topic.budget_gate[0].id
  ack_deadline_seconds = 30

  push_config {
    push_endpoint = "${google_cloud_run_v2_service.budget_gate[0].uri}/pubsub/budget"
    oidc_token {
      service_account_email = google_service_account.pubsub_invoker[0].email
    }
  }

  depends_on = [
    google_cloud_run_v2_service_iam_member.budget_gate_invoker,
    google_service_account_iam_member.pubsub_token_creator,
  ]
}

# ----------------------------------------------------------------------
# 6. Optional Commercial Custom Domain Mapping (prod only, var.custom_domain)
# ----------------------------------------------------------------------
resource "google_cloud_run_domain_mapping" "custom" {
  count    = local.is_prod && var.custom_domain != "" ? 1 : 0
  project  = var.project_id
  location = var.region
  name     = var.custom_domain

  metadata {
    namespace = var.project_id
  }

  spec {
    route_name = google_cloud_run_v2_service.api.name
  }
}

# ----------------------------------------------------------------------
# 7. Optional Cloud Monitoring HTTPS Uptime Check & Ops Alert Policy (prod only)
#    Enable via CYELEC_ALERT_EMAIL repo var (requires monitoring.googleapis.com
#    and roles/monitoring.editor on cyelec-gh-deployer from bootstrap_wif.sh)
# ----------------------------------------------------------------------
resource "google_monitoring_uptime_check_config" "prod_health" {
  count        = local.is_prod && (var.enable_monitoring || var.alert_email != "") ? 1 : 0
  project      = var.project_id
  display_name = "CyElec Prod /health HTTPS Uptime"
  timeout      = "10s"
  period       = "300s"

  http_check {
    path         = "/health"
    port         = 443
    use_ssl      = true
    validate_ssl = true
    accepted_response_status_codes {
      status_class = "STATUS_CLASS_2XX"
    }
  }

  monitored_resource {
    type = "uptime_url"
    labels = {
      project_id = var.project_id
      host       = trimprefix(google_cloud_run_v2_service.api.uri, "https://")
    }
  }

  content_matchers {
    content = "\"status\":\"ok\""
    matcher = "CONTAINS_STRING"
  }
}

resource "google_monitoring_notification_channel" "ops_email" {
  count        = local.is_prod && var.alert_email != "" ? 1 : 0
  project      = var.project_id
  display_name = "CyElec Production Ops Email"
  type         = "email"
  labels = {
    email_address = var.alert_email
  }
}

resource "google_monitoring_alert_policy" "prod_uptime" {
  count                 = local.is_prod && (var.enable_monitoring || var.alert_email != "") ? 1 : 0
  project               = var.project_id
  display_name          = "CyElec Prod Uptime Check Failed"
  combiner              = "OR"
  notification_channels = var.alert_email != "" ? [google_monitoring_notification_channel.ops_email[0].name] : []

  conditions {
    display_name = "Prod /health HTTPS check failing"
    condition_threshold {
      filter          = "metric.type=\"monitoring.googleapis.com/uptime_check/check_passed\" AND resource.type=\"uptime_url\" AND metric.labels.check_id=\"${google_monitoring_uptime_check_config.prod_health[0].uptime_check_id}\""
      duration        = "300s"
      comparison      = "COMPARISON_GT"
      threshold_value = 1

      aggregations {
        alignment_period     = "300s"
        per_series_aligner   = "ALIGN_NEXT_OLDER"
        cross_series_reducer = "REDUCE_COUNT_FALSE"
        group_by_fields      = ["resource.label.host"]
      }

      trigger {
        count = 1
      }
    }
  }
}

resource "google_monitoring_alert_policy" "prod_5xx" {
  count                 = local.is_prod && (var.enable_monitoring || var.alert_email != "") ? 1 : 0
  project               = var.project_id
  display_name          = "CyElec Prod Cloud Run 5xx Spike"
  combiner              = "OR"
  notification_channels = var.alert_email != "" ? [google_monitoring_notification_channel.ops_email[0].name] : []

  conditions {
    display_name = "Cloud Run HTTP 5xx responses > 5 over 5 min"
    condition_threshold {
      filter          = "metric.type=\"run.googleapis.com/request_count\" AND resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"${local.service_name}\" AND metric.labels.response_code_class=\"5xx\""
      duration        = "300s"
      comparison      = "COMPARISON_GT"
      threshold_value = 5

      aggregations {
        alignment_period     = "300s"
        per_series_aligner   = "ALIGN_SUM"
        cross_series_reducer = "REDUCE_SUM"
      }

      trigger {
        count = 1
      }
    }
  }
}

resource "google_monitoring_alert_policy" "prod_p95_latency" {
  count                 = local.is_prod && (var.enable_monitoring || var.alert_email != "") ? 1 : 0
  project               = var.project_id
  display_name          = "CyElec Prod Cloud Run p95 Latency > 15s"
  combiner              = "OR"
  notification_channels = var.alert_email != "" ? [google_monitoring_notification_channel.ops_email[0].name] : []

  conditions {
    display_name = "Cloud Run request latency p95 > 15000 ms for 5 min"
    condition_threshold {
      filter          = "metric.type=\"run.googleapis.com/request_latencies\" AND resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"${local.service_name}\""
      duration        = "300s"
      comparison      = "COMPARISON_GT"
      threshold_value = 15000

      aggregations {
        alignment_period     = "300s"
        per_series_aligner   = "ALIGN_PERCENTILE_95"
        cross_series_reducer = "REDUCE_MAX"
      }

      trigger {
        count = 1
      }
    }
  }
}

# ----------------------------------------------------------------------
# 8. Optional Declarative GCP Billing Budget (prod only, count=0 default)
#    Set CYELEC_BILLING_ACCOUNT_ID repo var to manage budget declaratively
#    via Terraform instead of deploy/gcp/create_budget_alert.sh.
#    Requires billingbudgets.googleapis.com & roles/billing.admin on the
#    billing account for cyelec-gh-prod-deployer.
# ----------------------------------------------------------------------
resource "google_billing_budget" "project_budget" {
  count           = local.is_prod && var.billing_account_id != "" ? 1 : 0
  billing_account = var.billing_account_id
  display_name    = substr("CyElec ${var.project_id} Hard Gate (${var.monthly_budget_eur} EUR)", 0, 60)

  budget_filter {
    projects        = ["projects/${data.google_project.current.number}"]
    calendar_period = "MONTH"
  }

  amount {
    specified_amount {
      currency_code = "EUR"
      units         = tostring(var.monthly_budget_eur)
    }
  }

  threshold_rules {
    threshold_percent = 0.5
  }
  threshold_rules {
    threshold_percent = 0.9
  }
  threshold_rules {
    threshold_percent = 1.0
  }

  all_updates_rule {
    pubsub_topic   = google_pubsub_topic.budget_gate[0].id
    schema_version = "1.0"
  }
}

# ----------------------------------------------------------------------
# 9. Optional Scheduled Weekly Managed Firestore DR Export (prod only)
#    Extends 7-day continuous Firestore PITR with 30-day offsite GCS
#    exports under gs://<prod-blobs>/firestore_dr_exports/.
#    Opt-in via CYELEC_ENABLE_FIRESTORE_DR_EXPORT=true (€0 idle when off).
# ----------------------------------------------------------------------
resource "google_project_service" "cloudscheduler" {
  count              = local.is_prod && var.enable_firestore_dr_export ? 1 : 0
  project            = var.project_id
  service            = "cloudscheduler.googleapis.com"
  disable_on_destroy = false
}

resource "google_service_account" "firestore_dr" {
  count        = local.is_prod && var.enable_firestore_dr_export ? 1 : 0
  project      = var.project_id
  account_id   = "cyelec-firestore-dr-sa"
  display_name = "cyelec-pipeline Weekly Firestore DR Export SA"
}

resource "google_project_iam_member" "firestore_dr_export_admin" {
  count   = local.is_prod && var.enable_firestore_dr_export ? 1 : 0
  project = var.project_id
  role    = "roles/datastore.importExportAdmin"
  member  = "serviceAccount:${google_service_account.firestore_dr[0].email}"
}

resource "google_storage_bucket_iam_member" "firestore_dr_gcs_admin" {
  count  = local.is_prod && var.enable_firestore_dr_export ? 1 : 0
  bucket = google_storage_bucket.revision_blobs.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.firestore_dr[0].email}"
}

# Grant Firestore's managed service agent write access to the DR export bucket
resource "google_storage_bucket_iam_member" "firestore_agent_dr_gcs_admin" {
  count  = local.is_prod && var.enable_firestore_dr_export ? 1 : 0
  bucket = google_storage_bucket.revision_blobs.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:service-${data.google_project.current.number}@gcp-sa-firestore.iam.gserviceaccount.com"
}

resource "google_cloud_scheduler_job" "firestore_dr_export" {
  count            = local.is_prod && var.enable_firestore_dr_export ? 1 : 0
  project          = var.project_id
  region           = var.region
  name             = "cyelec-prod-firestore-dr-export"
  description      = "Weekly managed Firestore Native export to EU GCS for offsite DR beyond 7-day PITR."
  schedule         = var.firestore_dr_export_schedule
  time_zone        = "UTC"
  attempt_deadline = "320s"

  retry_config {
    retry_count = 2
  }

  http_target {
    http_method = "POST"
    uri         = "https://firestore.googleapis.com/v1/projects/${var.project_id}/databases/${google_firestore_database.workspace.name}:exportDocuments"
    headers = {
      "Content-Type" = "application/json"
    }
    body = base64encode(jsonencode({
      outputUriPrefix = "gs://${google_storage_bucket.revision_blobs.name}/firestore_dr_exports"
    }))

    oauth_token {
      service_account_email = google_service_account.firestore_dr[0].email
      scope                 = "https://www.googleapis.com/auth/datastore"
    }
  }

  depends_on = [
    google_project_service.cloudscheduler,
    google_project_iam_member.firestore_dr_export_admin,
    google_storage_bucket_iam_member.firestore_dr_gcs_admin,
    google_storage_bucket_iam_member.firestore_agent_dr_gcs_admin,
  ]
}
