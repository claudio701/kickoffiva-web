# Paso 2: llaves KMS (datos, claves-sii, disco-sql) y permisos mínimos. Se puede repetir sin daño.
# ==============================================================================================================
# OBSOLETO desde el 21-11-2026 (cifrado total). No lo ejecutes: usa deploy/GOOGLE-CLOUD.md, 3.6 (revisión de permisos, solo lectura) y 2.3 (matriz de llaves).
# Por qué:
#   Las llaves datos, claves-sii y disco-sql y sus permisos ya existen en kickoffiva-prod: repetirlo vuelve a
#   agregar permisos sin mostrar qué cambió. La matriz vigente (cifrado total) agrega claves-sii-rsa y la cuenta
#   kickoffiva-sii, que este guion no conoce. Lo que tiene hoy cada cuenta se revisa en solo lectura.
# Se conserva como registro de cómo se montó producción. Si lo ejecutas, solo muestra este aviso.
# ==============================================================================================================
Write-Host 'OBSOLETO: este guion ya no se usa. Sigue deploy/GOOGLE-CLOUD.md. No se hizo nada.' -ForegroundColor Yellow
return
$ErrorActionPreference = 'Continue'
$P = 'kickoffiva-prod'; $R = 'southamerica-west1'
$SA = "kickoffiva-app@$P.iam.gserviceaccount.com"; $SA_MIG = "kickoffiva-migrador@$P.iam.gserviceaccount.com"
function g { & gcloud @args 2>&1 | Where-Object { $_ -notmatch 'NativeCommandError|CategoryInfo|FullyQualified|En C:|^\s*\+|gcloud.ps1' } }

foreach ($c in $SA, $SA_MIG) { foreach ($rol in 'roles/cloudsql.client', 'roles/cloudsql.instanceUser') {
  g projects add-iam-policy-binding $P --member=serviceAccount:$c --role=$rol --condition=None --quiet | Out-Null } }
'permisos de Cloud SQL: ok'

g kms keyrings create kickoffiva --location=$R --project=$P
$en90 = (Get-Date).ToUniversalTime().AddDays(90).ToString('yyyy-MM-ddTHH:mm:ssZ')
$en365 = (Get-Date).ToUniversalTime().AddDays(365).ToString('yyyy-MM-ddTHH:mm:ssZ')
g kms keys create datos --keyring=kickoffiva --location=$R --purpose=encryption --rotation-period=90d --next-rotation-time=$en90 --project=$P
$hsm = g kms keys create claves-sii --keyring=kickoffiva --location=$R --purpose=encryption --protection-level=hsm --rotation-period=90d --next-rotation-time=$en90 --project=$P
if ("$hsm" -match 'not supported|NOT_FOUND|INVALID_ARGUMENT|FAILED_PRECONDITION') {
  'HSM no disponible en Santiago: claves-sii en software'
  g kms keys create claves-sii --keyring=kickoffiva --location=$R --purpose=encryption --protection-level=software --rotation-period=90d --next-rotation-time=$en90 --project=$P
}
g kms keys create disco-sql --keyring=kickoffiva --location=$R --purpose=encryption --rotation-period=365d --next-rotation-time=$en365 --project=$P

g kms keys add-iam-policy-binding datos --keyring=kickoffiva --location=$R --member=serviceAccount:$SA --role=roles/cloudkms.cryptoKeyDecrypter --project=$P | Out-Null
g kms keys add-iam-policy-binding claves-sii --keyring=kickoffiva --location=$R --member=serviceAccount:$SA --role=roles/cloudkms.cryptoKeyEncrypter --project=$P | Out-Null
g beta services identity create --service=sqladmin.googleapis.com --project=$P | Out-Null
$num = (g projects describe $P --format='value(projectNumber)') | Select-Object -Last 1
$SA_SQL = "service-$num@gcp-sa-cloud-sql.iam.gserviceaccount.com"
g kms keys add-iam-policy-binding disco-sql --keyring=kickoffiva --location=$R --member=serviceAccount:$SA_SQL --role=roles/cloudkms.cryptoKeyEncrypterDecrypter --project=$P | Out-Null
'llaves:'
g kms keys list --keyring=kickoffiva --location=$R --project=$P --format='table(name.basename(),primary.protectionLevel)'
