# MVP: local state (like staging). Before prod apply, migrate to OCI Object Storage:
# terraform { backend "s3" { ... endpoint = https://<namespace>.compat.objectstorage.ap-hyderabad-1.oraclecloud.com ... } }
terraform {
  backend "local" {
    path = "terraform.tfstate"
  }
}