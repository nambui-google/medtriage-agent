# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

# Least-privilege service account and Secret Manager / DLP / Model Armor IAM
# for MedTriage Agent Runtime.
#
# Model Armor Floor Settings guidance:
# Configure Prompt Injection & Jailbreak detection at "Block High" (not "Medium")
# in Google Cloud Model Armor Floor Settings to avoid false positives on short
# conversational greetings.

resource "google_service_account" "medtriage_runtime" {
  project      = var.project_id
  account_id   = "medtriage-runtime"
  display_name = "MedTriage Least-Privilege Runtime Service Account"
  description  = "Scoped runtime identity for MedTriage logging, tracing, DLP, Model Armor, and Secret Manager."

  depends_on = [google_project_service.services]
}

locals {
  medtriage_least_privilege_roles = toset([
    "roles/logging.logWriter",
    "roles/cloudtrace.agent",
    "roles/secretmanager.secretAccessor",
    "roles/dlp.user",
    "roles/modelarmor.user",
  ])
}

resource "google_project_iam_member" "medtriage_runtime_roles" {
  for_each = local.medtriage_least_privilege_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.medtriage_runtime.email}"

  depends_on = [google_project_service.services]
}

resource "google_project_iam_member" "agent_identity_security_roles" {
  for_each = toset([
    "roles/secretmanager.secretAccessor",
    "roles/dlp.user",
    "roles/modelarmor.user",
  ])

  project = var.project_id
  role    = each.value
  member  = "principal://${google_vertex_ai_reasoning_engine.app.spec[0].effective_identity}"

  depends_on = [google_project_service.services]
}

# Managed Secret Manager container (populate secret version out-of-band via
# `gcloud secrets versions add`; never commit secret payloads to Terraform).
resource "google_secret_manager_secret" "medtriage_payer_token" {
  project   = var.project_id
  secret_id = "medtriage-payer-webhook-token"

  replication {
    auto {}
  }

  labels = {
    app         = "medtriage-agent"
    environment = "synthetic-demo"
  }

  depends_on = [google_project_service.services]
}
