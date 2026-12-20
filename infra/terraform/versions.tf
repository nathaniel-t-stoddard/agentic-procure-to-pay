terraform {
  required_version = ">= 1.6"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.0, < 8.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
  # Use a remote backend with encryption for anything shared: state holds the generated JWT secret and ERP tokens.
  # backend "gcs" { bucket = "YOUR_STATE_BUCKET", prefix = "p2p" }
}

provider "google" {
  project = var.project_id
  region  = var.region
}
