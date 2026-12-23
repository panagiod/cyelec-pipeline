variable "project_id" {
  description = "Google Cloud Project ID hosting cyelec-pipeline."
  type        = string
}

variable "region" {
  description = "EU Google Cloud region (default: europe-west1 Belgium, Tier-1 lowest EU pricing)."
  type        = string
  default     = "europe-west1"
}

variable "environment" {
  description = "Target deployment environment: 'staging' (open demo) or 'prod' (strict auth)."
  type        = string
  default     = "staging"

  validation {
    condition     = contains(["staging", "prod"], var.environment)
    error_message = "environment must be either 'staging' or 'prod'."
  }
}

variable "image_uri" {
  description = "Immutable Artifact Registry container image URI (SHA-pinned)."
  type        = string
}

variable "max_instances" {
  description = "Optional Cloud Run max replicas override (defaults: staging=2, prod=4; min is always 0)."
  type        = number
  default     = null
}

variable "rate_limit_rpm" {
  description = "Optional per-client solves/min rate limit (defaults: staging=30, prod=120)."
  type        = number
  default     = null
}

variable "budget_gate_ratio" {
  description = "Spend ratio (e.g. 0.90 = €9 on €10 budget) at which the hard gate pauses public ingress."
  type        = string
  default     = "0.90"
}

variable "cpu_limit" {
  description = "vCPU limit per Cloud Run instance (2 vCPU recommended for DXF + HiGHS MILP)."
  type        = string
  default     = "2"
}

variable "memory_limit" {
  description = "Memory limit per Cloud Run instance."
  type        = string
  default     = "2Gi"
}

variable "concurrency" {
  description = "Max concurrent requests per Cloud Run instance (kept low to avoid Python GIL contention)."
  type        = number
  default     = 4
}

variable "prod_min_instances" {
  description = "Minimum warm Cloud Run instances for prod (0 = €0 idle Pilot cap; set 1 for zero-cold-start Commercial GA)."
  type        = number
  default     = 0
}

variable "budget_gate_mode" {
  description = "Budget gate behavior at threshold: 'pause_ingress' (€10 hard cap) or 'alert_only' (Commercial GA)."
  type        = string
  default     = "pause_ingress"

  validation {
    condition     = contains(["pause_ingress", "alert_only"], var.budget_gate_mode)
    error_message = "budget_gate_mode must be 'pause_ingress' or 'alert_only'."
  }
}

variable "enable_pitr" {
  description = "Enable 7-day continuous Firestore Point-in-Time Recovery (PITR) on prod database."
  type        = bool
  default     = true
}

variable "enable_monitoring" {
  description = "Enable Cloud Monitoring HTTPS uptime check on prod /health (requires monitoring.googleapis.com)."
  type        = bool
  default     = false
}

variable "alert_email" {
  description = "Optional ops email address for Cloud Monitoring uptime & error alerts on prod."
  type        = string
  default     = ""
}

variable "custom_domain" {
  description = "Optional verified custom domain (e.g. app.cyelec.cy) mapped to cyelec-prod."
  type        = string
  default     = ""
}

variable "google_client_id" {
  description = "Optional Google OAuth 2.0 Client ID for firm Google OIDC SSO (CYELEC_GOOGLE_CLIENT_ID)."
  type        = string
  default     = ""
}

variable "stripe_secret_id" {
  description = "Optional Secret Manager secret ID containing STRIPE_SECRET_KEY (prod only)."
  type        = string
  default     = ""
}

variable "stripe_webhook_secret_id" {
  description = "Optional Secret Manager secret ID containing STRIPE_WEBHOOK_SECRET (prod only)."
  type        = string
  default     = ""
}

variable "stripe_price_pilot" {
  description = "Optional Stripe Price ID for the Cyprus Solo Pilot tier (STRIPE_PRICE_PILOT)."
  type        = string
  default     = ""
}

variable "stripe_price_pro" {
  description = "Optional Stripe Price ID for the Cyprus MEP Firm Pro tier (STRIPE_PRICE_PRO)."
  type        = string
  default     = ""
}

variable "stripe_price_enterprise" {
  description = "Optional Stripe Price ID for the Enterprise Multi-Office tier (STRIPE_PRICE_ENTERPRISE)."
  type        = string
  default     = ""
}

variable "jwt_secret_id" {
  description = "Optional dedicated Secret Manager secret ID for CYELEC_JWT_SECRET (falls back to HMAC derivation from CYELEC_ADMIN_KEY)."
  type        = string
  default     = ""
}

variable "pilot_invite_secret_id" {
  description = "Recommended: Secret Manager secret ID for prod CYELEC_PILOT_INVITE_CODE (takes precedence over plaintext pilot_invite_code)."
  type        = string
  default     = ""
}

variable "pilot_invite_code" {
  description = "Legacy fallback: plaintext closed-pilot registration invite code on prod (prefer pilot_invite_secret_id)."
  type        = string
  default     = ""
  sensitive   = true
}

variable "enable_agent_ingest" {
  description = "Enable keyless EU Vertex AI IAM (roles/aiplatform.user in var.region) for Hybrid Neuro-Symbolic architectural plan reconstruction (€0 idle)."
  type        = bool
  default     = true
}

variable "agent_ingest_mode" {
  description = "Runtime CYELEC_AGENT_INGEST mode when enable_agent_ingest=true ('off', 'opt_in', 'auto', or 'force')."
  type        = string
  default     = "auto"

  validation {
    condition     = contains(["off", "opt_in", "auto", "force"], var.agent_ingest_mode)
    error_message = "agent_ingest_mode must be one of: off, opt_in, auto, force."
  }
}

variable "app_base_url" {
  description = "Canonical public HTTPS base URL for this environment (sets CYELEC_APP_BASE_URL and locks GCS CORS origin)."
  type        = string
  default     = ""
}

variable "agent_vertex_location" {
  description = "EU Vertex AI endpoint location for Gemini models ('eu' multi-region provides GDPR EU data residency and ML processing)."
  type        = string
  default     = "eu"
}

variable "agent_model" {
  description = "Primary EU Vertex AI Gemini model for Stage 1-3 plan reconstruction (verified EU GA)."
  type        = string
  default     = "gemini-2.5-flash-lite"
}

variable "agent_escalation_model" {
  description = "Escalation EU Vertex AI Gemini model used once if wall ink alignment < 85% (verified EU GA)."
  type        = string
  default     = "gemini-2.5-flash"
}

variable "agent_daily_cap_usd" {
  description = "Hard Firestore-persisted daily UTC spend cap (USD) for Production agentic plan reconstruction."
  type        = number
  default     = 1.5
}

variable "agent_staging_daily_cap_usd" {
  description = "Hard Firestore-persisted daily UTC spend cap (USD) for public Staging agentic plan reconstruction."
  type        = number
  default     = 0.5
}

variable "agent_max_rph_prod" {
  description = "Maximum AI plan reconstructions per hour per authenticated tenant on Production."
  type        = number
  default     = 15
}

variable "agent_max_rph_staging" {
  description = "Maximum AI plan reconstructions per hour per IP on public Staging."
  type        = number
  default     = 5
}

variable "email_provider" {
  description = "Optional transactional email provider ('resend', 'smtp', or empty for disabled)."
  type        = string
  default     = ""
}

variable "email_from" {
  description = "Optional transactional email sender address (CYELEC_EMAIL_FROM)."
  type        = string
  default     = ""
}

variable "resend_api_key_secret_id" {
  description = "Optional Secret Manager secret ID containing CYELEC_RESEND_API_KEY (prod only)."
  type        = string
  default     = ""
}

variable "smtp_host" {
  description = "Optional SMTP server hostname (CYELEC_SMTP_HOST)."
  type        = string
  default     = ""
}

variable "smtp_port" {
  description = "Optional SMTP port (CYELEC_SMTP_PORT, e.g. '587')."
  type        = string
  default     = ""
}

variable "smtp_user" {
  description = "Optional SMTP username (CYELEC_SMTP_USER)."
  type        = string
  default     = ""
}

variable "smtp_pass_secret_id" {
  description = "Optional Secret Manager secret ID containing CYELEC_SMTP_PASS (prod only)."
  type        = string
  default     = ""
}

variable "billing_account_id" {
  description = "Optional GCP Cloud Billing Account ID (e.g. 012345-6789AB-CDEF01). When non-empty on prod, Terraform declaratively manages google_billing_budget wired to the budget_gate Pub/Sub topic."
  type        = string
  default     = ""
}

variable "monthly_budget_eur" {
  description = "Monthly project billing budget threshold in EUR for Terraform-managed google_billing_budget (default: 10 EUR)."
  type        = number
  default     = 10

  validation {
    condition     = var.monthly_budget_eur >= 1 && var.monthly_budget_eur <= 100000
    error_message = "monthly_budget_eur must be between 1 and 100000."
  }
}

variable "enable_firestore_dr_export" {
  description = "Enable scheduled Cloud Scheduler weekly managed Firestore DR exports to the prod EU GCS bucket (off by default -> €0 idle)."
  type        = bool
  default     = false
}

variable "firestore_dr_export_schedule" {
  description = "Cron schedule (UTC) for weekly Firestore DR export job (default: Sunday 03:00 UTC)."
  type        = string
  default     = "0 3 * * 0"
}

variable "firestore_dr_retention_days" {
  description = "GCS lifecycle retention in days for firestore_dr_exports/ backups on prod (default: 30 days)."
  type        = number
  default     = 30

  validation {
    condition     = var.firestore_dr_retention_days >= 7 && var.firestore_dr_retention_days <= 365
    error_message = "firestore_dr_retention_days must be between 7 and 365."
  }
}
