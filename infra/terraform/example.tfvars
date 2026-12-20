project_id = "your-gcp-project"
region     = "us-central1"
web_origin = "https://p2p.vercel.app"
# database_url and database_owner_url are sensitive: pass them as TF_VAR_database_url and
# TF_VAR_database_owner_url instead of writing them here. Create the roles first with infra/db/init-roles.sh.
