# Production Terraform (`ap-hyderabad-1`)

**Module:** [`../../modules/prod_fleet`](../../modules/prod_fleet)  
**Spec:** [`../../../../../spec/plans/OCI_PROD_TERRAFORM.md`](../../../../../spec/plans/OCI_PROD_TERRAFORM.md)

```powershell
cd infra\oci\scripts
. .\Set-OciConfig.ps1
cd ..\terraform\environments\production
copy terraform.tfvars.example terraform.tfvars
terraform init
terraform plan
# terraform apply

**Logs (every run):** from repo root after `Set-OciConfig.ps1`:

```powershell
.\infra\oci\scripts\Invoke-ProdTerraform.ps1 -Action plan -PlanFile phase-a.tfplan
.\infra\oci\scripts\Invoke-ProdTerraform.ps1 -Action apply -PlanFile phase-a.tfplan
```

Logs → `logs/terraform-<action>-<timestamp>.log` (gitignored). Also attach snippets to `spec/plans/PROD_BUILD_INCIDENTS.md` on failure.
```

Record outputs in [`OCI_COMPUTE_FLEET.md`](../../../../../spec/plans/OCI_COMPUTE_FLEET.md) inventory and punch-list **P0-FD** evidence.