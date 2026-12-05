# Paso 4: LLAVE_DATOS y LLAVE_HMAC (32 bytes al azar, envueltas por KMS «datos») y RESEND_API_KEY en Secret Manager.
# Nunca imprime una llave; los archivos temporales se borran al terminar.
# ==============================================================================================================
# OBSOLETO desde el 21-11-2026 (cifrado total). No lo ejecutes: usa deploy/GOOGLE-CLOUD.md, 2.4 (secretos con número de versión) y GUIA-ENDURECER-HOY.md, paso 4 (PROXY_SECRETO).
# Por qué:
#   Lee el archivo .env del PC para crear RESEND_API_KEY: la regla vigente es no abrir archivos de credenciales;
#   los secretos los crea o pega el dueño en la consola. LLAVE_DATOS, LLAVE_HMAC y RESEND_API_KEY ya existen en
#   producción y no se cambian mientras haya datos (cambiarlos exige recifrar).
# Se conserva como registro de cómo se montó producción. Si lo ejecutas, solo muestra este aviso.
# ==============================================================================================================
Write-Host 'OBSOLETO: este guion ya no se usa. Sigue deploy/GOOGLE-CLOUD.md. No se hizo nada.' -ForegroundColor Yellow
return
$ErrorActionPreference = 'Continue'
$P = 'kickoffiva-prod'; $R = 'southamerica-west1'
$SA = "kickoffiva-app@$P.iam.gserviceaccount.com"
function g { & gcloud @args 2>&1 | Where-Object { $_ -notmatch 'NativeCommandError|CategoryInfo|FullyQualified|En C:|^\s*\+|gcloud.ps1' } }
$tmp = Join-Path $env:TEMP ("kio-" + [guid]::NewGuid().ToString('N')); New-Item -ItemType Directory $tmp | Out-Null
try {
  foreach ($nombre in 'LLAVE_DATOS', 'LLAVE_HMAC') {
    $existe = (g secrets list --project=$P --filter="name ~ /$nombre$" --format='value(name)') -join ' '
    if ("$existe" -match $nombre) { "$nombre ya existía (no se cambia)"; continue }
    $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    [IO.File]::WriteAllBytes("$tmp\llave.bin", $b)
    g kms encrypt --key=datos --keyring=kickoffiva --location=$R --project=$P --plaintext-file="$tmp\llave.bin" --ciphertext-file="$tmp\envuelta.bin" | Out-Null
    [IO.File]::WriteAllText("$tmp\envuelta.b64", [Convert]::ToBase64String([IO.File]::ReadAllBytes("$tmp\envuelta.bin")))
    g secrets create $nombre --data-file="$tmp\envuelta.b64" --replication-policy=user-managed --locations=$R --project=$P | Out-Null
    # comprobación: desenvuelve a 32 bytes
    g secrets versions access 1 --secret=$nombre --project=$P --out-file="$tmp\leida.b64" | Out-Null
    [IO.File]::WriteAllBytes("$tmp\leida.bin", [Convert]::FromBase64String([IO.File]::ReadAllText("$tmp\leida.b64")))
    g kms decrypt --key=datos --keyring=kickoffiva --location=$R --project=$P --ciphertext-file="$tmp\leida.bin" --plaintext-file="$tmp\comprobada.bin" | Out-Null
    "$nombre creada; desenvuelve a $((Get-Item "$tmp\comprobada.bin").Length) bytes"
    Remove-Item "$tmp\*" -Force
  }
  $existe = (g secrets list --project=$P --filter='name ~ /RESEND_API_KEY$' --format='value(name)') -join ' '
  if ("$existe" -notmatch 'RESEND_API_KEY') {
    $env_ = Get-Content 'C:\Users\claud\Documents\agente-litigante-cl\marketing\kickoffiva\kickoffiva-gcp\.env' -Raw
    $clave = [regex]::Match($env_, '(?m)^RESEND_API_KEY=(\S+)').Groups[1].Value
    [IO.File]::WriteAllText("$tmp\r.txt", $clave)
    g secrets create RESEND_API_KEY --data-file="$tmp\r.txt" --replication-policy=user-managed --locations=$R --project=$P | Out-Null
    'RESEND_API_KEY creada'
  }
  foreach ($s in 'LLAVE_DATOS', 'LLAVE_HMAC', 'RESEND_API_KEY') {
    g secrets add-iam-policy-binding $s --member=serviceAccount:$SA --role=roles/secretmanager.secretAccessor --project=$P | Out-Null
  }
  'permisos de lectura de secretos para la app: ok'
} finally { Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue }
