# Paso 5: Artifact Registry en Santiago y construcción de la imagen con Cloud Build (cuenta propia).
# Al día con el cifrado total (21-11-2026); es lo mismo que deploy/GOOGLE-CLOUD.md, 4.3. Uso:  .\paso5-imagen.ps1 -Tag v9
# - La etiqueta es obligatoria y no puede existir ya: en el registro hay v1 a v8 y con etiquetas que se pueden
#   reescribir, construir otra vez «v1» habría reemplazado una imagen ya desplegada (antes era el valor por omisión).
# - deploy/cloudbuild.yaml tiene que traer la prueba de humo con llaves de prueba: con el arranque nuevo (la app abre
#   la base y prueba sus llaves al importar) la prueba antigua falla y la construcción termina en error.
# - Construir no publica nada: la imagen queda en el registro hasta que la guía la publique.
param([Parameter(Mandatory = $true)][string]$Tag)
$ErrorActionPreference = 'Continue'
$P = 'kickoffiva-prod'; $R = 'southamerica-west1'
$SA_BUILD = "kickoffiva-build@$P.iam.gserviceaccount.com"
$IMAGEN = "$R-docker.pkg.dev/$P/kickoffiva/web"
function g { & gcloud @args 2>&1 | Where-Object { $_ -notmatch 'NativeCommandError|CategoryInfo|FullyQualified|En C:|^\s*\+|gcloud.ps1' } }
Set-Location (Resolve-Path "$PSScriptRoot\..\..")
if (-not (Select-String -Path 'deploy\cloudbuild.yaml' -Pattern 'LLAVE_DATOS' -Quiet)) {
  'deploy/cloudbuild.yaml no trae la prueba de humo con llaves de prueba (deploy/GOOGLE-CLOUD.md, 4.3). No se construyó nada.'
  return
}
$existentes = g artifacts docker tags list $IMAGEN --project=$P --format='value(tag)'
if ($existentes | Where-Object { $_ -match ('(^|/)' + [regex]::Escape($Tag) + '$') }) {
  "La etiqueta $Tag ya existe en el registro: elige otra (por ejemplo la siguiente a la más alta). No se construyó nada."
  return
}

g artifacts repositories create kickoffiva --repository-format=docker --location=$R --project=$P
g artifacts repositories add-iam-policy-binding kickoffiva --location=$R --member=serviceAccount:$SA_BUILD --role=roles/artifactregistry.writer --project=$P | Out-Null
foreach ($rol in 'roles/logging.logWriter', 'roles/storage.objectViewer') {
  g projects add-iam-policy-binding $P --member=serviceAccount:$SA_BUILD --role=$rol --condition=None --quiet | Out-Null }
"construyendo $IMAGEN`:$Tag ..."
$salida = g builds submit --project=$P --region=$R --config=deploy/cloudbuild.yaml `
  --service-account="projects/$P/serviceAccounts/$SA_BUILD" --substitutions="_IMAGEN=$IMAGEN,_TAG=$Tag" .
$salida | Select-Object -Last 15
if ("$salida" -match 'INVALID_ARGUMENT.*region|not supported|is not available') {
  'Cloud Build no disponible en Santiago: construyo en us-central1 (la imagen queda en Santiago)'
  g builds submit --project=$P --region=us-central1 --config=deploy/cloudbuild.yaml `
    --service-account="projects/$P/serviceAccounts/$SA_BUILD" --substitutions="_IMAGEN=$IMAGEN,_TAG=$Tag" . | Select-Object -Last 15
}
g artifacts docker images list $IMAGEN --include-tags --project=$P --format='value(tags)'
'FIN paso 5'
