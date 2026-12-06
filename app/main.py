"""Aplicación web de KickoffIVA (FastAPI): sitio público, Mi IVA, prescripción y el asistente Kiko.

    uvicorn app.main:app --port 8080
"""

from __future__ import annotations

import json
import logging
import sys

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm.exc import StaleDataError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.gzip import GZipMiddleware

from . import cifrado
from .config import RAIZ, config
from .db import sesion

MENSAJE_CONFLICTO = "Estos datos cambiaron mientras los editabas. Recarga la página e inténtalo de nuevo."

# Bibliotecas de conexión HTTP: en nivel informativo anotan la dirección completa de cada llamada (el RUT de la
# empresa va en la dirección del proveedor del SII). httpx2 y httpcore2 son las que usa el SDK de Anthropic 2.x.
REGISTRADORES_HTTP = ("httpx", "httpcore", "httpx2", "httpcore2")


class _FormatoCloudLogging(logging.Formatter):
    """Logs en JSON de una línea: Cloud Logging los entiende con su severidad."""

    def format(self, r: logging.LogRecord) -> str:
        d = {"severity": r.levelname, "message": r.getMessage(), "logger": r.name}
        if r.exc_info:
            d["stack_trace"] = self.formatException(r.exc_info)
        elif r.exc_text:  # error de base de datos ya resumido sin valores (app.db.proteger_registros)
            d["stack_trace"] = r.exc_text
        return json.dumps(d, ensure_ascii=False)


def _configurar_logs() -> None:
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(_FormatoCloudLogging() if config.produccion else
                   logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[h], force=True)
    for nombre in REGISTRADORES_HTTP:
        logging.getLogger(nombre).setLevel(logging.WARNING)
    if config.produccion:
        # El registro de acceso anota la IP del visitante y la dirección completa (enlaces con token). El servidor
        # arranca con --no-access-log (Dockerfile); esto lo deja apagado aunque alguien arranque con otro comando.
        logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


_configurar_logs()
# Sin configuración segura, sin llaves buenas o con llaves que no son las de esta base, el proceso termina aquí,
# antes de atender nada
for _aviso in config.validar():
    logging.getLogger("kickoffiva").error("Configuración: %s", _aviso)
with sesion() as _s:
    cifrado.autoprueba(_s)

from .rutas import abogado, datos_sii, firmas, kiko, miva, paginas, prescripcion, remuneraciones, revision  # noqa: E402
from .seguridad import CabecerasSeguridad, FiltroPrevio, LimiteCuerpo, SoloPorProxy, tope_cuerpo  # noqa: E402

app = FastAPI(title="KickoffIVA", docs_url=None, redoc_url=None, openapi_url=None)
# El último que se agrega es el más externo: las cabeceras de seguridad van también en los 413, 403 y 503.
# Orden de paso: cabeceras, compresión, paso obligado por el proxy, filtro previo (mantención y cargas apagadas) y
# tope de tamaño. Los tres últimos rechazan sin leer el cuerpo; el filtro previo va antes del tope para que una
# carga apagada reciba su mensaje (403) aunque el archivo pase del tope.
app.add_middleware(LimiteCuerpo, maximo=tope_cuerpo)
app.add_middleware(FiltroPrevio)
app.add_middleware(SoloPorProxy)
app.add_middleware(GZipMiddleware, minimum_size=800)
app.add_middleware(CabecerasSeguridad)


class _Estaticos(StaticFiles):
    async def get_response(self, path, scope):
        r = await super().get_response(path, scope)
        if r.status_code == 200:
            r.headers["Cache-Control"] = "public, max-age=86400"
        return r


app.mount("/static", _Estaticos(directory=RAIZ / "static"), name="static")
app.include_router(paginas.router)
app.include_router(firmas.router)
app.include_router(kiko.router)
app.include_router(miva.router)
app.include_router(datos_sii.router)
app.include_router(remuneraciones.router)
app.include_router(prescripcion.router)
app.include_router(abogado.router)
app.include_router(revision.router)


@app.get("/salud")
def salud():
    return {"ok": True}


@app.exception_handler(StarletteHTTPException)
async def _http(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404 and not request.url.path.startswith(("/api/", "/webhook/")):
        return paginas.no_encontrado(request)
    return JSONResponse({"error": exc.detail if isinstance(exc.detail, str) else "Error"}, status_code=exc.status_code)


@app.exception_handler(StaleDataError)
async def _conflicto(request: Request, exc: StaleDataError):
    # Otro proceso cambió la fila entre que se leyó y se guardó (control de versión de los sobres): nada se pisa
    return JSONResponse({"error": MENSAJE_CONFLICTO}, status_code=409)


@app.exception_handler(RequestValidationError)
async def _validacion(request: Request, exc: RequestValidationError):
    return JSONResponse({"error": "Revisa los datos del formulario."}, status_code=422)


@app.exception_handler(Exception)
async def _interno(request: Request, exc: Exception):
    logging.getLogger("kickoffiva").exception("Error no controlado en %s", request.url.path)
    return JSONResponse({"error": "Error interno. Intenta de nuevo en unos minutos."}, status_code=500)
