variable "project_id" {
  description = "GCP project to deploy into."
  type        = string
}

variable "region" {
  description = "Region for Cloud Run and Artifact Registry."
  type        = string
  default     = "us-central1"
}

variable "name" {
  description = "Prefix for every resource."
  type        = string
  default     = "p2p"
}

variable "api_image_tag" {
  description = "Tag of the backend image pushed to the Artifact Registry repository this module creates."
  type        = string
  default     = "latest"
}

variable "web_origin" {
  description = "Public origin of the web app (for example the Vercel URL), allowed by the API's CORS policy."
  type        = string
}

variable "database_url" {
  description = "URL for the p2p_app role: postgresql+asyncpg://p2p_app:pass@host/p2p?ssl=require. The API and worker connect with this."
  type        = string
  sensitive   = true
}

variable "database_owner_url" {
  description = "URL for the p2p_owner role, used by the seed job only (migrations): postgresql+asyncpg://p2p_owner:pass@host/p2p?ssl=require"
  type        = string
  sensitive   = true
}

variable "llm_mode" {
  description = "replay (recorded Claude runs, no API calls) or live."
  type        = string
  default     = "replay"
  validation {
    condition     = contains(["replay", "live"], var.llm_mode)
    error_message = "llm_mode must be replay or live."
  }
}

variable "uploads_enabled" {
  description = "Accept invoice uploads in the hosted demo."
  type        = bool
  default     = false
}

variable "worker_schedule" {
  description = "Cron schedule for the worker job that drains the queue and the outbox."
  type        = string
  default     = "* * * * *"
}

variable "max_instances" {
  description = "Upper bound on API instances (cost guardrail)."
  type        = number
  default     = 3
}
