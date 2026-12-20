output "api_url" {
  description = "Public URL of the API; build the web app with NEXT_PUBLIC_API_URL set to this."
  value       = google_cloud_run_v2_service.api.uri
}

output "erp_url" {
  description = "Mock ERP URL (bearer-token protected)."
  value       = google_cloud_run_v2_service.erp.uri
}

output "image_repository" {
  description = "Push the backend image here: docker push <repository>/api:<tag>"
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "seed_job" {
  description = "Run after the first deploy: gcloud run jobs execute <name> --region <region> --wait"
  value       = google_cloud_run_v2_job.this["seed"].name
}
