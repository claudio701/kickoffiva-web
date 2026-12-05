# Comandos SOLO LECTURA para el PC (PowerShell). Registros de los ultimos 14 dias (07-11-2026 a 21-11-2026).
# No despliegan, no cambian variables ni secretos, no envian formularios. No copiar datos personales al informe.

# ---------- 0. Ubicar proyecto, servicio y fuente ----------
gcloud auth list
gcloud projects list --format="table(projectId,name)"
$P = 'kickoffiva-prod'          # confirmar con la lista anterior (la guia admite otro ID)
$R = 'southamerica-west1'
$DESDE = '2026-11-07T00:00:00Z'
gcloud run services list --project=$P --region=$R --format="table(metadata.name,status.url,status.latestReadyRevisionName)"
gcloud run revisions list --service=kickoffiva-web --project=$P --region=$R --format="table(metadata.name,metadata.creationTimestamp,status.conditions[0].status,spec.containers[0].image)"
gcloud run services describe kickoffiva-web --project=$P --region=$R --format="yaml(spec.template.spec.containers[0].image,spec.template.metadata.annotations,status.traffic)"
$CF = "$env:USERPROFILE\Documents\agente-litigante-cl\marketing\kickoffiva\kickoffiva-gcp\deploy\cloudflare-estatico"   # confirmar en el PC
Get-ChildItem $CF
Get-Content "$CF\wrangler.jsonc"      # leer name, routes, assets, observability; NO copiar valores secretos si los hubiera
Get-ChildItem -Path "$env:USERPROFILE\Documents","$env:USERPROFILE\Downloads" -Recurse -Include 'TRASPASO-2026-11-13.md','kickoffiva-gcp_2026-11-17.zip' -ErrorAction SilentlyContinue | Select-Object FullName,LastWriteTime

# ---------- 1. Cloud Run: registro de solicitudes (lo escribe Cloud Run, trae httpRequest) ----------
$SVC = 'resource.type="cloud_run_revision" AND resource.labels.service_name="kickoffiva-web"'
$REQ = "$SVC AND logName=""projects/$P/logs/run.googleapis.com%2Frequests"" AND timestamp>=""$DESDE"""
# 5xx por codigo, por ruta y por dia
gcloud logging read "$REQ AND httpRequest.status>=500" --project=$P --limit=5000 --format="value(httpRequest.status)" | Group-Object | Select-Object Count,Name
gcloud logging read "$REQ AND httpRequest.status>=500" --project=$P --limit=5000 --format="value(httpRequest.requestUrl)" | ForEach-Object { ([uri]$_).AbsolutePath } | Group-Object | Sort-Object Count -Descending | Select-Object -First 30 Count,Name
gcloud logging read "$REQ AND httpRequest.status>=500" --project=$P --limit=5000 --format="value(timestamp)" | ForEach-Object { $_.Substring(0,10) } | Group-Object | Sort-Object Name | Select-Object Name,Count
# 4xx por ruta (403 = falta X-Kio-Proxy / origen; 413 = cuerpo grande; 429 = limite; 422 = validacion)
gcloud logging read "$REQ AND httpRequest.status>=400 AND httpRequest.status<500" --project=$P --limit=10000 --format="value(httpRequest.status,httpRequest.requestUrl)" | ForEach-Object { $s,$u = $_ -split "`t"; "$s " + ([uri]$u).AbsolutePath } | Group-Object | Sort-Object Count -Descending | Select-Object -First 30 Count,Name
# Trafico que venia de /2 (dos variantes: el Worker conserva el prefijo /2 o lo quita; en ese caso queda la pagina de origen en referer)
gcloud logging read "$REQ AND (httpRequest.requestUrl:""/2/api/"" OR httpRequest.referer:""/2/"")" --project=$P --limit=5000 --format="value(httpRequest.status,httpRequest.requestMethod,httpRequest.requestUrl)" | ForEach-Object { $s,$m,$u = $_ -split "`t"; "$s $m " + ([uri]$u).AbsolutePath } | Group-Object | Sort-Object Count -Descending | Select-Object -First 40 Count,Name
# Rutas sensibles para las reglas del dueno (solo cuentas, sin cuerpo)
foreach ($ruta in '/api/firmas','/api/revision','/api/auth/','/api/empresa','/api/rcv','/api/sii/','/api/chat','/api/cuenta/eliminar','/firma/confirmar') {
  $n = (gcloud logging read "$REQ AND httpRequest.requestUrl:""$ruta""" --project=$P --limit=10000 --format="value(httpRequest.status)" | Group-Object | ForEach-Object { "$($_.Name)x$($_.Count)" }) -join ' '
  "$ruta : $n"
}
# Latencias altas (>5 s) y timeouts (timeout del servicio = 60 s)
gcloud logging read "$REQ AND httpRequest.latency>""5s""" --project=$P --limit=500 --format="table(timestamp,httpRequest.status,httpRequest.latency,httpRequest.requestUrl)"

# ---------- 2. Cloud Run: lo que escribe la aplicacion (JSON de una linea: severity, message, logger, stack_trace) ----------
$APP = "$SVC AND timestamp>=""$DESDE"" AND (logName=""projects/$P/logs/run.googleapis.com%2Fstdout"" OR logName=""projects/$P/logs/run.googleapis.com%2Fstderr"")"
gcloud logging read "$APP AND severity>=WARNING" --project=$P --limit=2000 --format="value(jsonPayload.logger)" | Group-Object | Sort-Object Count -Descending | Select-Object Count,Name
gcloud logging read "$APP AND severity>=ERROR" --project=$P --limit=500 --format="table(timestamp,severity,jsonPayload.logger,jsonPayload.message)"
gcloud logging read "$APP AND jsonPayload.message:""Error no controlado""" --project=$P --limit=500 --format="value(jsonPayload.message)" | Group-Object | Sort-Object Count -Descending | Select-Object Count,Name
gcloud logging read "$APP AND (jsonPayload.message:""Configuración"" OR textPayload:""Configuración"")" --project=$P --limit=100 --format="table(timestamp,severity,jsonPayload.message,textPayload)"
gcloud logging read "$APP AND jsonPayload.logger=(""kickoffiva.firmas"" OR ""kickoffiva.correo"")" --project=$P --limit=500 --format="table(timestamp,severity,jsonPayload.message)"
gcloud logging read "$APP AND jsonPayload.logger=(""kiko.agente"" OR ""kiko.whatsapp"" OR ""kiko.registro"" OR ""kickoffiva.kiko"")" --project=$P --limit=500 --format="table(timestamp,severity,jsonPayload.message)"
gcloud logging read "$APP AND jsonPayload.logger=(""kickoffiva.sii"" OR ""kickoffiva.acceso"" OR ""kickoffiva.clasificador"" OR ""kickoffiva.prescripcion"" OR ""kickoffiva.paginas"")" --project=$P --limit=500 --format="table(timestamp,severity,jsonPayload.logger,jsonPayload.message)"
# Linea de acceso de uvicorn (texto plano: 'INFO:     IP:puerto - "GET /ruta HTTP/1.1" 500 ...') y arranques/caidas
gcloud logging read "$APP AND textPayload:""HTTP/1.1\"" 5""" --project=$P --limit=500 --format="table(timestamp,textPayload)"
gcloud logging read "$APP AND (textPayload:""Started server process"" OR textPayload:""Shutting down"" OR textPayload:""Traceback"")" --project=$P --limit=200 --format="table(timestamp,severity,textPayload)"
gcloud logging read "$SVC AND timestamp>=""$DESDE"" AND logName=""projects/$P/logs/run.googleapis.com%2Fvarlog%2Fsystem""" --project=$P --limit=200 --format="table(timestamp,severity,textPayload)"

# ---------- 3. Quien desplego que y cuando (auditoria) ----------
gcloud logging read "protoPayload.serviceName=""run.googleapis.com"" AND timestamp>=""$DESDE"" AND logName=""projects/$P/logs/cloudaudit.googleapis.com%2Factivity""" --project=$P --limit=200 --format="table(timestamp,protoPayload.methodName,protoPayload.resourceName,protoPayload.status.code)"
gcloud logging read "resource.type=""cloud_run_job"" AND timestamp>=""$DESDE"" AND severity>=WARNING" --project=$P --limit=200 --format="table(timestamp,resource.labels.job_name,severity,jsonPayload.message,textPayload)"
# Solo si existe balanceador (version completa de la guia; en la economica no hay):
gcloud logging read "resource.type=""http_load_balancer"" AND timestamp>=""$DESDE"" AND httpRequest.status>=403" --project=$P --limit=2000 --format="value(httpRequest.status,jsonPayload.enforcedSecurityPolicy.name)" | Group-Object | Select-Object Count,Name

# ---------- 4. Cloudflare, Worker kickoffiva-nuevo (desde $CF) ----------
Set-Location $CF
npx wrangler@4 whoami
npx wrangler@4 deployments status
npx wrangler@4 deployments list
npx wrangler@4 versions list
# Registros en vivo (wrangler tail NO trae historia): 3 minutos y Ctrl+C
npx wrangler@4 tail kickoffiva-nuevo --format pretty --status error
npx wrangler@4 tail kickoffiva-nuevo --format json --search "/2/"
# Historia de 14 dias: solo por la API GraphQL de analitica (token con permiso de solo lectura "Account Analytics:Read"/"Zone Analytics:Read",
# guardado por el dueno en $env:CF_TOKEN; no imprimirlo). Pedir el ID de cuenta y de zona con:
#   curl.exe -s -H "Authorization: Bearer $env:CF_TOKEN" "https://api.cloudflare.com/client/v4/zones?name=kickoffiva.cl"
# Invocaciones y errores del Worker por dia y estado:
$q = '{"query":"query($a:String!,$d:Time!,$h:Time!){viewer{accounts(filter:{accountTag:$a}){workersInvocationsAdaptive(limit:1000,filter:{scriptName:\"kickoffiva-nuevo\",datetime_geq:$d,datetime_leq:$h}){sum{requests errors subrequests}dimensions{date status}}}}}","variables":{"a":"<ACCOUNT_ID>","d":"2026-11-07T00:00:00Z","h":"2026-11-21T23:59:59Z"}}'
curl.exe -s -X POST https://api.cloudflare.com/client/v4/graphql -H "Authorization: Bearer $env:CF_TOKEN" -H "Content-Type: application/json" --data $q
# Solicitudes a /2 por estado (repetir por dia si el plan limita el rango):
$q2 = '{"query":"query($z:String!,$d:Time!,$h:Time!){viewer{zones(filter:{zoneTag:$z}){httpRequestsAdaptiveGroups(limit:1000,filter:{datetime_geq:$d,datetime_lt:$h,clientRequestPath_like:\"/2/%\"}){count dimensions{edgeResponseStatus clientRequestPath}}}}}","variables":{"z":"<ZONE_ID>","d":"2026-11-20T00:00:00Z","h":"2026-11-21T00:00:00Z"}}'
curl.exe -s -X POST https://api.cloudflare.com/client/v4/graphql -H "Authorization: Bearer $env:CF_TOKEN" -H "Content-Type: application/json" --data $q2
# Si wrangler.jsonc trae "observability": {"enabled": true}, ver tambien el panel Workers y Pages > kickoffiva-nuevo > Logs (retencion corta segun plan).
