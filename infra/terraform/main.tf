locals {
  image = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}/api:${var.api_image_tag}"
  # Which identity reads which secret. Only the worker can write to the ERP; only the seed job can change
  # the schema; the API never sees either.
  secret_readers = {
    "database-url"       = ["api", "worker", "seed"]
    "database-owner-url" = ["seed"]
    "jwt-secret"         = ["api"]
    "erp-read-token"     = ["api", "worker", "erp"]
    "erp-write-token"    = ["worker", "erp"]
    "anthropic-api-key"  = ["worker"]
  }
  secret_grants = merge([
    for secret, readers in local.secret_readers : { for r in readers : "${secret}/${r}" => { secret = secret, reader = r } }
  ]...)
  common_env = {
    ENVIRONMENT = "production"
    LLM_MODE    = var.llm_mode
    ERP_URL     = google_cloud_run_v2_service.erp.uri
    # No mail server in the hosted demo: email drafts stay in the outbox and on the invoice page.
    SMTP_HOST         = ""
    SLACK_WEBHOOK_URL = "${google_cloud_run_v2_service.erp.uri}/slack/webhook"
  }
}

resource "google_project_service" "apis" {
  for_each           = toset(["run.googleapis.com", "artifactregistry.googleapis.com", "secretmanager.googleapis.com", "cloudscheduler.googleapis.com"])
  service            = each.value
  disable_on_destroy = false
}

resource "google_artifact_registry_repository" "images" {
  repository_id = var.name
  format        = "DOCKER"
  location      = var.region
  description   = "Procure-to-pay container images"
  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"
    most_recent_versions { keep_count = 10 }
  }
  depends_on = [google_project_service.apis]
}

# --- identities and secrets ----------------------------------------------------------------------
resource "google_service_account" "this" {
  for_each     = toset(["api", "worker", "erp", "seed", "scheduler"])
  account_id   = "${var.name}-${each.value}"
  display_name = "P2P ${each.value}"
}

resource "google_secret_manager_secret" "this" {
  for_each  = local.secret_readers
  secret_id = "${var.name}-${each.key}"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_iam_member" "reads" {
  for_each  = local.secret_grants
  secret_id = google_secret_manager_secret.this[each.value.secret].id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.this[each.value.reader].email}"
}

resource "random_password" "generated" {
  for_each = toset(["jwt-secret", "erp-read-token", "erp-write-token"])
  length   = 48
  special  = false
}

resource "google_secret_manager_secret_version" "generated" {
  for_each    = random_password.generated
  secret      = google_secret_manager_secret.this[each.key].id
  secret_data = each.value.result
}

resource "google_secret_manager_secret_version" "database_url" {
  secret      = google_secret_manager_secret.this["database-url"].id
  secret_data = var.database_url
}

resource "google_secret_manager_secret_version" "database_owner_url" {
  secret      = google_secret_manager_secret.this["database-owner-url"].id
  secret_data = var.database_owner_url
}

# The Anthropic key is added out of band (never through Terraform variables), and only for live mode:
#   printf %s "$KEY" | gcloud secrets versions add p2p-anthropic-api-key --data-file=-

# --- mock ERP: only holders of its tokens can read it; only the worker can write -----------------------
resource "google_cloud_run_v2_service" "erp" {
  name                = "${var.name}-erp"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false
  template {
    service_account = google_service_account.this["erp"].email
    # One instance: the mock ERP keeps its ledger in memory (a stand-in for a real ERP's API).
    scaling {
      min_instance_count = 0
      max_instance_count = 1
    }
    containers {
      image   = local.image
      command = ["mock-erp"]
      ports { container_port = 9401 }
      resources {
        limits   = { cpu = "1", memory = "512Mi" }
        cpu_idle = true
      }
      env {
        name  = "HOST"
        value = "0.0.0.0"
      }
      env {
        name  = "ERP_WORLD"
        value = "/app/data/world/erp.json"
      }
      dynamic "env" {
        for_each = { ERP_READ_TOKEN = "erp-read-token", ERP_WRITE_TOKEN = "erp-write-token" }
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.this[env.value].secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }
  depends_on = [google_secret_manager_secret_iam_member.reads, google_secret_manager_secret_version.generated]
}

# --- API service ---------------------------------------------------------------------------------
resource "google_cloud_run_v2_service" "api" {
  name                = "${var.name}-api"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false
  template {
    service_account = google_service_account.this["api"].email
    scaling {
      min_instance_count = 0
      max_instance_count = var.max_instances
    }
    containers {
      image = local.image
      ports { container_port = 8000 }
      resources {
        limits            = { cpu = "1", memory = "1Gi" }
        cpu_idle          = true
        startup_cpu_boost = true
      }
      dynamic "env" {
        for_each = merge(local.common_env, {
          CORS_ORIGINS    = jsonencode([var.web_origin])
          UPLOADS_ENABLED = tostring(var.uploads_enabled)
        })
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = { DATABASE_URL = "database-url", JWT_SECRET = "jwt-secret", ERP_READ_TOKEN = "erp-read-token" }
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.this[env.value].secret_id
              version = "latest"
            }
          }
        }
      }
      startup_probe {
        http_get { path = "/health" }
        period_seconds    = 3
        failure_threshold = 40
      }
      liveness_probe {
        tcp_socket { port = 8000 }
      }
    }
  }
  depends_on = [google_secret_manager_secret_iam_member.reads, google_secret_manager_secret_version.generated, google_secret_manager_secret_version.database_url]
}

# Public demo: anyone can reach the API. Every data route still needs a persona token, and every
# payment-affecting decision still needs a person with the right role.
resource "google_cloud_run_v2_service_iam_member" "public" {
  name     = google_cloud_run_v2_service.api.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# The backend authenticates to the ERP with the ERP's own bearer tokens (generated above, held only by the
# identities that need them), not Google ID tokens, so Cloud Run lets requests through and the ERP checks
# the token. A real ERP integration would sit behind private networking.
resource "google_cloud_run_v2_service_iam_member" "erp_invokers" {
  name     = google_cloud_run_v2_service.erp.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# --- jobs: seed (migrations + inbox) and the worker, drained on a schedule ----------------------------
resource "google_cloud_run_v2_job" "this" {
  for_each = {
    seed   = { command = ["/app/backend/docker/migrate-and-seed.sh"], secrets = { DATABASE_OWNER_URL = "database-owner-url", DATABASE_URL = "database-url" } }
    worker = { command = ["p2p-worker", "--once"], secrets = { DATABASE_URL = "database-url", ERP_READ_TOKEN = "erp-read-token", ERP_WRITE_TOKEN = "erp-write-token" } }
  }
  name                = "${var.name}-${each.key}"
  location            = var.region
  deletion_protection = false
  template {
    template {
      service_account = google_service_account.this[each.key].email
      max_retries     = 1
      timeout         = "900s"
      containers {
        image   = local.image
        command = each.value.command
        resources {
          limits = { cpu = "1", memory = "1Gi" }
        }
        dynamic "env" {
          for_each = local.common_env
          content {
            name  = env.key
            value = env.value
          }
        }
        dynamic "env" {
          for_each = merge(each.value.secrets, each.key == "worker" && var.llm_mode == "live" ? { ANTHROPIC_API_KEY = "anthropic-api-key" } : {})
          content {
            name = env.key
            value_source {
              secret_key_ref {
                secret  = google_secret_manager_secret.this[env.value].secret_id
                version = "latest"
              }
            }
          }
        }
      }
    }
  }
  depends_on = [google_secret_manager_secret_iam_member.reads, google_secret_manager_secret_version.database_owner_url, google_secret_manager_secret_version.database_url]
}

resource "google_cloud_run_v2_job_iam_member" "scheduler_runs_worker" {
  name     = google_cloud_run_v2_job.this["worker"].name
  location = var.region
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.this["scheduler"].email}"
}

resource "google_cloud_scheduler_job" "worker" {
  name      = "${var.name}-worker"
  region    = var.region
  schedule  = var.worker_schedule
  time_zone = "Etc/UTC"
  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/projects/${var.project_id}/locations/${var.region}/jobs/${google_cloud_run_v2_job.this["worker"].name}:run"
    oauth_token {
      service_account_email = google_service_account.this["scheduler"].email
    }
  }
  depends_on = [google_project_service.apis, google_cloud_run_v2_job_iam_member.scheduler_runs_worker]
}
