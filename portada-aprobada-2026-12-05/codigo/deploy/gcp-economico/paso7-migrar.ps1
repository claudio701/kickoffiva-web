# Paso 7: migraciones con el rol migrador y verificación de la base con la cuenta de la app.
# ==============================================================================================================
# OBSOLETO desde el 21-11-2026 (cifrado total). No lo ejecutes: usa deploy/GOOGLE-CLOUD.md, 5.4 a 5.7 (el corte).
# Por qué:
#   Corre «python -m app.admin migrar», que sube hasta la 0015: con datos antiguos la 0015 se niega y, como todo
#   va en una transacción, la base vuelve a la 0007 (EJECUTADO en local). Además monta RESEND_API_KEY:latest, no
#   pasa SII_DB_ROL, no pone la web en mantención y no conoce el trabajo kickoffiva-cifrar. La parte 5 de la guía
#   migra con «python -m alembic upgrade 0014» dentro de la ventana de mantención.
# Se conserva como registro de cómo se montó producción. Si lo ejecutas, solo muestra este aviso.
# ==============================================================================================================
param([string]$Tag = 'v2')
Write-Host 'OBSOLETO: este guion ya no se usa. Sigue deploy/GOOGLE-CLOUD.md. No se hizo nada.' -ForegroundColor Yellow
return
$ErrorActionPreference = 'Continue'
$P = 'kickoffiva-prod'; $R = 'southamerica-west1'
$SA = "kickoffiva-app@$P.iam.gserviceaccount.com"; $SA_MIG = "kickoffiva-migrador@$P.iam.gserviceaccount.com"
$IMAGEN = "$R-docker.pkg.dev/$P/kickoffiva/web:$Tag"
$ENVF = (Resolve-Path "$PSScriptRoot\..\env-produccion.yaml").Path
$SECRETOS = 'LLAVE_DATOS=LLAVE_DATOS:1,LLAVE_HMAC=LLAVE_HMAC:1,RESEND_API_KEY=RESEND_API_KEY:latest'
function g { & gcloud @args 2>&1 | Where-Object { $_ -notmatch 'NativeCommandError|CategoryInfo|FullyQualified|En C:|^\s*\+|gcloud.ps1' } }
function logs($job) {
  Start-Sleep -Seconds 20
  g logging read "resource.type=`"cloud_run_job`" AND resource.labels.job_name=`"$job`"" --project=$P --freshness=20m --limit=80 --format='value(textPayload)' | Where-Object { $_ } | Select-Object -First 40
}
$red = @('--network=default', '--subnet=default', '--vpc-egress=private-ranges-only')
# Configuración del migrador: la de producción con su propio usuario de base (gcloud no deja mezclar archivo y cambios)
$ENV_MIG = Join-Path $env:TEMP 'kickoffiva-env-migrador.yaml'
$y = [IO.File]::ReadAllText($ENVF) -replace '(?m)^CLOUD_SQL_USUARIO:.*$', "CLOUD_SQL_USUARIO: kickoffiva-migrador@$P.iam"
$y += "`nAPP_DB_ROL: kickoffiva-app@$P.iam`nDB_TIMEOUT_CONSULTA_MS: `"0`"`n"
[IO.File]::WriteAllText($ENV_MIG, $y, (New-Object Text.UTF8Encoding $false))

$existe = (g run jobs list --region=$R --project=$P --format='value(metadata.name)') -join ' '
if ("$existe" -match 'kickoffiva-migrar') {
  g run jobs update kickoffiva-migrar --region=$R --project=$P --image=$IMAGEN | Out-Null
} else {
  g run jobs create kickoffiva-migrar --image=$IMAGEN --region=$R --project=$P --service-account=$SA_MIG @red `
    --max-retries=0 --task-timeout=10m --env-vars-file=$ENV_MIG `
    --command=python --args="-m,app.admin,migrar" | Select-String 'ERROR'
}
'== migraciones'
g run jobs execute kickoffiva-migrar --region=$R --project=$P --wait | Select-Object -Last 1
logs 'kickoffiva-migrar'

$existe = (g run jobs list --region=$R --project=$P --format='value(metadata.name)') -join ' '
if ("$existe" -match 'kickoffiva-verificar') {
  g run jobs update kickoffiva-verificar --region=$R --project=$P --image=$IMAGEN | Out-Null
} else {
  g run jobs create kickoffiva-verificar --image=$IMAGEN --region=$R --project=$P --service-account=$SA @red `
    --max-retries=0 --env-vars-file=$ENVF --set-secrets=$SECRETOS --command=python --args="-m,app.admin,verificar-base" | Select-String 'ERROR'
}
'== verificación con la cuenta de la app'
g run jobs execute kickoffiva-verificar --region=$R --project=$P --wait | Select-Object -Last 1
logs 'kickoffiva-verificar'
