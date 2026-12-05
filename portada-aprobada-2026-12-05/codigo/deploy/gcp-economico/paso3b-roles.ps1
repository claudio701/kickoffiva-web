# Paso 3.1: aplica deploy/sql/roles.sql como "postgres" con una tarea de Cloud Run de un solo uso (la base no tiene
# IP pública). Al terminar borra la tarea y deja a "postgres" con una clave aleatoria que no se guarda en ningún lado
# (si alguna vez hace falta, el dueño del proyecto la cambia con gcloud sql users set-password).
# ==============================================================================================================
# OBSOLETO desde el 21-11-2026 (cifrado total). No lo ejecutes: usa deploy/GOOGLE-CLOUD.md, 2.2 (permisos de cada cuenta en la base).
# Por qué:
#   roles.sql ya está aplicado en producción. Repetirlo CAMBIA la clave de postgres de producción y usa la imagen
#   v2. Los permisos por tabla los dan las migraciones (0014 incluida). Para la versión 3 se usa su encargo.
# Se conserva como registro de cómo se montó producción. Si lo ejecutas, solo muestra este aviso.
# ==============================================================================================================
Write-Host 'OBSOLETO: este guion ya no se usa. Sigue deploy/GOOGLE-CLOUD.md. No se hizo nada.' -ForegroundColor Yellow
return
$ErrorActionPreference = 'Continue'
$P = 'kickoffiva-prod'; $R = 'southamerica-west1'; $I = 'kickoffiva-sql'
$SA_MIG = "kickoffiva-migrador@$P.iam.gserviceaccount.com"
$IMAGEN = "$R-docker.pkg.dev/$P/kickoffiva/web:v2"
function g { & gcloud @args 2>&1 | Where-Object { $_ -notmatch 'NativeCommandError|CategoryInfo|FullyQualified|En C:|^\s*\+|gcloud.ps1' } }
function clave { $b = New-Object byte[] 33; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); ([Convert]::ToBase64String($b)) -replace '[+/=]', 'x' }

$sql = [IO.File]::ReadAllText((Resolve-Path "$PSScriptRoot\..\sql\roles.sql"))
$codigo = @'
import os
from google.cloud.sql.connector import Connector, IPTypes
c = Connector()
conn = c.connect(os.environ["INSTANCIA"], "pg8000", user="postgres", password=os.environ["PGPW"], db="kickoffiva", ip_type=IPTypes.PRIVATE)
conn.autocommit = True
cur = conn.cursor()
import base64
lineas = [l for l in base64.b64decode(os.environ["ROLES_SQL_B64"]).decode().splitlines() if not l.strip().startswith("--")]
for s in [x.strip() for x in "\n".join(lineas).split(";") if x.strip()]:
    try:
        cur.execute(s)
        filas = cur.fetchall() if cur.description else []
        print("OK:", s.splitlines()[0][:90], filas if filas else "")
    except Exception as e:
        print("AVISO:", s.splitlines()[0][:90], "->", str(e)[:160])
conn.close(); c.close()
'@
$b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($codigo))
$sqlb64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($sql))

$pw = clave
g sql users set-password postgres --instance=$I --project=$P --password=$pw | Out-Null
$envs = "INSTANCIA=$P`:$R`:$I,PGPW=$pw,CODIGO=$b64,ROLES_SQL_B64=$sqlb64"
g run jobs delete kickoffiva-roles --region=$R --project=$P --quiet | Out-Null
g run jobs create kickoffiva-roles --image=$IMAGEN --region=$R --project=$P --service-account=$SA_MIG `
  --network=default --subnet=default --vpc-egress=private-ranges-only --max-retries=0 --task-timeout=5m `
  --set-env-vars=$envs --command=python `
  --args="-c,exec(__import__('base64').b64decode(__import__('os').environ['CODIGO']))" | Out-Null
g run jobs execute kickoffiva-roles --region=$R --project=$P --wait | Select-Object -Last 2
Start-Sleep -Seconds 15
g logging read "resource.type=`"cloud_run_job`" AND resource.labels.job_name=`"kickoffiva-roles`"" --project=$P --freshness=15m --limit=40 --format='value(textPayload)' |
  Where-Object { $_ -match '^(OK|AVISO)' } | Sort-Object -Unique
g run jobs delete kickoffiva-roles --region=$R --project=$P --quiet | Out-Null
g sql users set-password postgres --instance=$I --project=$P --password=(clave) | Out-Null
'tarea borrada y clave de postgres cambiada por una aleatoria'
