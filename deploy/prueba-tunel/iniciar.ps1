# Ambiente de prueba en https://prueba.kickoffiva.cl: el sistema completo corre en este computador y Cloudflare
# lo publica con un túnel (sin abrir puertos). Funciona solo mientras el computador esté prendido.
# Uso:  powershell -ExecutionPolicy Bypass -File deploy\prueba-tunel\iniciar.ps1
$ErrorActionPreference = 'Stop'
$raiz = Resolve-Path "$PSScriptRoot\..\.."
Set-Location $raiz

# Mismo código y base de desarrollo, con la dirección pública de prueba
$env:SITIO = 'https://prueba.kickoffiva.cl'
$env:ORIGENES = 'https://prueba.kickoffiva.cl'
$env:IP_CLIENTE_CABECERA = 'cf-connecting-ip'
$env:REMITENTE_FIRMAS = 'Ambiente de prueba KickoffIVA <firmas@kickoffiva.cl>'

$servidor = Start-Process -PassThru -WindowStyle Minimized -FilePath "$raiz\.venv\Scripts\python.exe" `
  -ArgumentList '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8090', '--proxy-headers', '--forwarded-allow-ips', '127.0.0.1'
Write-Host "Servidor de prueba iniciado (PID $($servidor.Id)) en http://127.0.0.1:8090"

$cf = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
if (-not $cf) { $cf = "${env:ProgramFiles(x86)}\cloudflared\cloudflared.exe" }
& $cf tunnel --config "$PSScriptRoot\config.yml" run kickoffiva-prueba
