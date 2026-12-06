"""Mis datos del SII (lote 2B.5 y decisión B4 de Claudio del 30-11-2026).

- GET  /api/sii/datos         «Descargar mis datos del SII»: un JSON con todo lo que se guardó de la empresa activa
                               (documentos del Registro con su origen, registros de la base 2.0 y el resumen de la
                               conexión). Menor 12: se lee por páginas de números internos (keyset, de a
                               MAX_TAMANO_PAGINA filas) y no por períodos, así no hay que descubrir qué períodos existen
                               (viven dentro del sobre) ni se topa con el máximo de 60 de leer_periodos.
- POST /api/sii/datos/borrar  «Borrar mis datos del SII» con el alcance que elige la persona en cada solicitud:
                               `alcance="todo"` (opción A, la que se ofrece primero) o `"solo_sii"` (opción B). Sin valor
                               por omisión: si falta o es otro, 422. La empresa va explícita (`empresa`) y si en otra
                               pestaña se cambió de empresa, 409 (menor 3). El borrado lo hace app/miva/borrado.py.

Los textos y botones de la pantalla son propuestas pendientes de OK (VERSION-3/TEXTOS-ETAPA-2-PARA-APROBAR.md).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select

from .. import rut
from ..db import sesion
from ..miva import borrado, cuentas
from ..miva import sincronizar_sii as sync_sii
from ..miva.registros_sii import MAX_TAMANO_PAGINA
from ..modelos import Auditoria, Base, Documento, Usuario
from ..seguridad import detalle_auditoria, exigir_origen
from .miva import _empresa_pedida

router = APIRouter()
Escritura = [Depends(exigir_origen)]
EVENTO_DESCARGA = "datos_sii_descargados"  # empresa=<id>; solo claves globales del catálogo


def _modelos_por_tabla() -> dict[str, type]:
    return {m.class_.__tablename__: m.class_ for m in Base.registry.mappers}


def _paginas(s, Modelo, empresa_id: int):
    """Las filas de la empresa, abiertas, de a MAX_TAMANO_PAGINA por consulta (keyset por número interno). Cada
    página se suelta de la sesión al terminar: la memoria no crece con la cantidad de filas de la base."""
    ultimo = 0
    while True:
        filas = list(s.scalars(select(Modelo).where(Modelo.empresa_id == empresa_id, Modelo.id > ultimo)
                               .order_by(Modelo.id).limit(MAX_TAMANO_PAGINA)))
        if not filas:
            return
        for f in filas:
            yield f
            s.expunge(f)
        ultimo = filas[-1].id


def _iso(d):
    return d.replace(tzinfo=d.tzinfo or timezone.utc).isoformat() if d else None


def datos_de_empresa(s, empresa_id: int) -> dict:
    """Todo lo guardado del SII de una empresa, abierto. Solo para quien ya tiene permiso sobre la empresa."""
    documentos = []
    for d in _paginas(s, Documento, empresa_id):
        documentos.append({"origen": d.origen, **d.abrir()})
    modelos, registros, existentes = _modelos_por_tabla(), {}, borrado._existentes(s)
    for t in borrado.tablas_sii():
        if t.name not in existentes:  # entre la 0014 y la 0015/0016 (Codex E2-2B, hallazgo 7), como en la purga
            continue
        filas = []
        for f in _paginas(s, modelos[t.name], empresa_id):
            dato = f.abrir()
            if t.name == "empresas_autorizadas_sii":
                # como registros_sii.leer: solo las que trajo la propia clave de la empresa
                if dato.pop("lectura_propia", False) is not True:
                    continue
            filas.append(dato)
        registros[t.name] = filas
    est = sync_sii.estado_de(s, empresa_id)
    abierto = est.abrir()
    conexion = {"estado": est.estado, "ultimaActualizacion": _iso(est.ultima_ok),
                "mandatoAvisado": est.mandatario_avisado is not None, "estadoMandato": sync_sii.estado_mandato(est),
                "alertas": abierto.get("alertas"), "situacion": abierto.get("situacion")}
    return {"documentos": documentos, "registros_sii": registros, "conexion": conexion}


@router.get("/api/sii/datos")
def descargar_datos_sii(empresa: int | None = None, u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        e = _empresa_pedida(s, u, empresa)
        d = e.abrir()
        contenido = {"empresa": {"id": e.id, "nombre": d.get("nombre"), "rut": rut.formatear(d["rut"])},
                     "generado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     **datos_de_empresa(s, e.id)}
        s.add(Auditoria(evento=EVENTO_DESCARGA, actor="titular",
                        detalle=detalle_auditoria(EVENTO_DESCARGA, empresa=e.id)))
        empresa_id = e.id
    cuerpo = json.dumps(contenido, ensure_ascii=False, default=str, indent=1)
    return Response(cuerpo, media_type="application/json; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="mis-datos-sii-{empresa_id}.json"', "Cache-Control": "no-store"})


class BorrarDatosSii(BaseModel):
    empresa: int
    # B4: la persona elige en cada solicitud; sin valor por omisión (si falta o es otro, 422)
    alcance: Literal["todo", "solo_sii"]


@router.post("/api/sii/datos/borrar", dependencies=Escritura)
def borrar_datos_sii(d: BorrarDatosSii, u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        e = _empresa_pedida(s, u, d.empresa)
        try:
            filas = borrado.purgar_datos_sii(s, e.id, d.alcance)
        except ValueError as x:
            raise HTTPException(422, str(x)) from x
    return {"ok": True, "alcance": d.alcance, "filas": filas, "siiConectado": False}
