# Imagen para Cloud Run. Sin root, sin herramientas de compilación en la imagen final.
# Todas las dependencias (reportlab, python-docx/lxml, pillow, psycopg, pg8000, grpc de KMS) traen ruedas
# precompiladas para Linux y Python 3.13: no hace falta gcc. Versiones fijas en requirements.txt.
# La versión de Python es la misma con que pasan las pruebas (3.13). Para fijar también el sistema base, cambiar
# la etiqueta por su digest: python:3.13-slim@sha256:...
FROM python:3.13-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && pip check

COPY app ./app
COPY kiko ./kiko
COPY prompts ./prompts
COPY templates ./templates
COPY static ./static
COPY migrations ./migrations
COPY alembic.ini .

RUN useradd --uid 10001 --no-create-home kickoff && chown -R kickoff /app
USER kickoff

ENV ENTORNO=produccion PORT=8080
EXPOSE 8080
# 2 workers por instancia; Cloud Run escala instancias según tráfico. Cloud Run da 10 s entre SIGTERM y el cierre.
# --no-access-log: el registro de acceso anotaría la IP del visitante y la dirección completa de cada solicitud
# (parámetros y enlaces con token). Cloud Run ya lleva su propio registro de solicitudes.
CMD exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 2 --proxy-headers --forwarded-allow-ips="*" \
    --no-server-header --no-access-log --timeout-graceful-shutdown 8
