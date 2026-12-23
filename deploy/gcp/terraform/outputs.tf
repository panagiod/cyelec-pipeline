output "service_url" {
  description = "Live HTTPS URL of the deployed Cloud Run service."
  value       = google_cloud_run_v2_service.api.uri
}

output "firestore_database" {
  description = "Named Firestore Native database in europe-west1."
  value       = google_firestore_database.workspace.name
}

output "gcs_bucket" {
  description = "EU GCS bucket storing gzipped revision JSON snapshots."
  value       = google_storage_bucket.revision_blobs.name
}

output "service_account_email" {
  description = "Least-privilege Cloud Run runtime service account."
  value       = google_service_account.runtime.email
}

output "budget_gate_pubsub_topic" {
  description = "Pub/Sub topic ID wired to the €10/mo Cloud Run ingress hard gate (prod state)."
  value       = local.is_prod ? google_pubsub_topic.budget_gate[0].id : ""
}

output "firestore_pitr_enabled" {
  description = "Whether 7-day continuous Firestore PITR is enabled on this environment."
  value       = local.is_prod && var.enable_pitr
}

output "custom_domain" {
  description = "Mapped custom domain for cyelec-prod (empty until var.custom_domain is set)."
  value       = local.is_prod ? var.custom_domain : ""
}

output "billing_budget_name" {
  description = "Terraform-managed GCP Billing Budget resource name (empty until var.billing_account_id is set on prod)."
  value       = local.is_prod && var.billing_account_id != "" ? google_billing_budget.project_budget[0].name : ""
}

output "firestore_dr_export_job" {
  description = "Cloud Scheduler job ID triggering weekly Firestore DR exports to GCS (empty until var.enable_firestore_dr_export=true on prod)."
  value       = local.is_prod && var.enable_firestore_dr_export ? google_cloud_scheduler_job.firestore_dr_export[0].id : ""
}

