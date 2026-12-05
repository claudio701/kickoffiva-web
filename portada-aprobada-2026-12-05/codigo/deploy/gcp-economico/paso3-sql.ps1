# Paso 3 (versión económica): Cloud SQL PostgreSQL 16 en Santiago, una zona, sin IP pública, disco cifrado con
# nuestra llave (CMEK), respaldos diarios y recuperación al segundo (7 días). Se puede agrandar después (tier y HA).
# ==============================================================================================================
# OBSOLETO desde el 21-11-2026 (cifrado total). No lo ejecutes: usa deploy/GOOGLE-CLOUD.md, 4.5 (clon para el ensayo) y 0 (estado de producción).
# Por qué:
#   La instancia kickoffiva-sql ya existe. Este guion queda como registro de su configuración real: una zona,
#   db-g1-small, 14 copias diarias, 7 días de recuperación a un momento dado, disco con llave propia.
# Se conserva como registro de cómo se montó producción. Si lo ejecutas, solo muestra este aviso.
# ==============================================================================================================
Write-Host 'OBSOLETO: este guion ya no se usa. Sigue deploy/GOOGLE-CLOUD.md. No se hizo nada.' -ForegroundColor Yellow
return
$ErrorActionPreference = 'Continue'
$P = 'kickoffiva-prod'; $R = 'southamerica-west1'; $I = 'kickoffiva-sql'
$LL = "projects/$P/locations/$R/keyRings/kickoffiva"
function g { & gcloud @args 2>&1 | Where-Object { $_ -notmatch 'NativeCommandError|CategoryInfo|FullyQualified|En C:|^\s*\+|gcloud.ps1' } }

g compute addresses create google-managed-services --global --purpose=VPC_PEERING --prefix-length=20 --network=default --project=$P
g services vpc-peerings connect --service=servicenetworking.googleapis.com --ranges=google-managed-services --network=default --project=$P
'red privada: ok'
g sql instances create $I --project=$P --database-version=POSTGRES_16 --region=$R --edition=ENTERPRISE `
  --tier=db-g1-small --storage-type=SSD --storage-size=10 --storage-auto-increase --availability-type=ZONAL `
  --disk-encryption-key="$LL/cryptoKeys/disco-sql" --network=default --no-assign-ip `
  --ssl-mode=TRUSTED_CLIENT_CERTIFICATE_REQUIRED --backup-start-time=06:00 --backup-location=$R `
  --enable-point-in-time-recovery --retained-backups-count=14 --retained-transaction-log-days=7 `
  --deletion-protection --maintenance-window-day=SUN --maintenance-window-hour=5 `
  '--database-flags=^:^cloudsql.iam_authentication=on:cloudsql.enable_pgaudit=on:pgaudit.log=ddl,role:log_connections=on:log_disconnections=on'
g sql databases create kickoffiva --instance=$I --project=$P
g sql users create "kickoffiva-app@$P.iam" --instance=$I --type=cloud_iam_service_account --project=$P
g sql users create "kickoffiva-migrador@$P.iam" --instance=$I --type=cloud_iam_service_account --project=$P
g sql instances describe $I --project=$P --format='value(state,settings.tier,settings.availabilityType)'
'FIN paso 3'
