# KickoffIVA en Python (Google Cloud)

Sitio www.kickoffiva.cl rehecho en Python, con la petición «No más abusos» y Kiko en la misma aplicación.

- **FastAPI + plantillas Jinja**: el HTML sale completo del servidor (rápido, indexable, sin parches).
- **PostgreSQL en Cloud SQL** (Santiago), conexión por IP privada y autenticación IAM, sin contraseñas.
- **Datos personales cifrados** con AES-256-GCM; llaves envueltas por Cloud KMS; búsquedas por HMAC.
- **Consentimientos con prueba** (texto exacto, versión, fecha), en tablas que no se pueden modificar ni borrar.

## Estructura

| Carpeta | Qué hay |
|---|---|
| `app/` | aplicación: configuración, base de datos, cifrado, seguridad, rutas, tareas de administración |
| `app/rutas/paginas.py` | portada, `/firma`, servicios, privacidad, términos, sitemap, robots |
| `app/rutas/firmas.py` | API de la petición voluntaria (firmar y confirmar por correo; el número de firmas no se publica) |
| `app/rutas/kiko.py` | webhook de WhatsApp y chat del sitio |
| `kiko/` | el agente Kiko (Claude), con conversaciones cifradas en la base |
| `templates/`, `static/` | HTML, CSS y JavaScript del sitio |
| `migrations/` | esquema de la base (Alembic) |
| `deploy/GOOGLE-CLOUD.md` | guía paso a paso para publicar |
| `docs/API-MI-IVA-EN-VIVO.md` | contrato de la API de Mi IVA publicada, para rehacerla en Python |

## Correr en el PC

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env
.venv\Scripts\python -m app.admin generar-llaves      # pegar el resultado en .env
.venv\Scripts\python -m app.admin migrar
.venv\Scripts\python -m uvicorn app.main:app --port 8080
```

En desarrollo los correos no se envían: el enlace de confirmación aparece en la consola.

## Pruebas

```powershell
.venv\Scripts\python -m pytest -q
```

## Tareas de administración

`python -m app.admin` con `exportar-firmas`, `limpiar`, `recifrar`, `buscar-firma`, `borrar-firma`. Ver `app/admin.py`.
