"""Bandeja del abogado de Kickoff: revisa, aprueba y presenta las causas de prescripción.

Acceso: el abogado entra a Mi IVA con su cuenta; su correo debe estar en ABOGADOS_KICKOFF (separados por coma) y
Kickoff debe haberle dado el rol con `python -m app.admin abogado CORREO` después de que creó su cuenta.
Cada acción queda en la auditoría (sin datos personales). Nada se presenta solo: el abogado presenta con su firma
y registra aquí la fecha y el número de ingreso; las cartas a autopistas y cobranzas sí puede enviarlas desde aquí.
"""

from __future__ import annotations

import re
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import correo
from ..db import sesion
from ..miva import cuentas
from ..modelos import Auditoria, Usuario
from ..prescripcion import calculo, documentos, tramite
from ..prescripcion.modelo import CausaPrescripcion, DiagnosticoPrescripcion
from ..seguridad import detalle_auditoria, exigir_origen
from . import prescripcion as rp
from .miva import _usuario_json
from .paginas import plantillas

router = APIRouter()
Escritura = [Depends(exigir_origen)]
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")


def abogado_actual(u: Usuario = Depends(cuentas.usuario_actual)) -> Usuario:
    """Dos llaves: el rol lo asigna Kickoff a mano (`python -m app.admin abogado CORREO`) y el correo sigue en la
    lista (sacarlo de ABOGADOS_KICKOFF revoca el acceso). El correo solo no basta: nadie verifica al registrarse que
    sea de quien lo escribe, así que cualquiera podría registrarse con el correo de un abogado que aún no tiene cuenta."""
    if u.rol != "abogado" or _usuario_json(u)["email"].lower() not in tramite.abogados():
        raise HTTPException(403, "Esta bandeja es sólo para los abogados de Kickoff.")
    return u


@router.get("/abogado")
def pagina(request: Request):
    r = plantillas.TemplateResponse(request, "abogado.html", {})
    r.headers["Cache-Control"] = "no-store"
    r.headers["X-Robots-Tag"] = "noindex, nofollow"
    return r


def _auditar(s, evento: str, c: CausaPrescripcion) -> None:
    evento = f"abogado_{evento}"[:40]
    # solo el número interno de la causa y su estado (máquina de estados): nada del sobre
    s.add(Auditoria(evento=evento, actor="abogado", detalle=detalle_auditoria(evento, causa=c.id, estado=c.estado)))


def _causa(s, causa_id: int) -> tuple[CausaPrescripcion, DiagnosticoPrescripcion]:
    c = s.get(CausaPrescripcion, causa_id)
    if c is None:
        raise HTTPException(404, "Causa no encontrada.")
    return c, s.get(DiagnosticoPrescripcion, c.diagnostico_id)


def _resumen(c: CausaPrescripcion, x: DiagnosticoPrescripcion, h: date) -> dict:
    p = tramite.persona_de(x)
    return {"id": c.id, "nombre": tramite.nombre(c), "categoria": c.categoria, "estado": c.estado,
            "estadoTexto": tramite.ESTADOS[c.estado], "cliente": p["nombre"], "rut": p["rut"],
            "plazo": c.plazo.isoformat() if c.plazo else None, "plazoMotivo": c.plazo_motivo, "urgente": c.urgente,
            "vencido": bool(c.plazo and c.plazo < h), "diasEnCola": (h - c.creada.date()).days,
            "pautaOk": sum(p["ok"] for p in c.pauta), "pautaTotal": len(c.pauta)}


def _orden(c: CausaPrescripcion) -> tuple:
    return (not c.urgente, c.plazo or date.max, c.id)


@router.get("/api/abogado/yo")
def yo(u: Usuario = Depends(abogado_actual)):
    return {"abogado": True, "nombre": _usuario_json(u)["nombre"]}


@router.get("/api/abogado/causas")
def bandeja(filtro: str = "abiertas", _: Usuario = Depends(abogado_actual)):
    h = tramite.hoy()
    with sesion() as s:
        # en SQL solo se filtra por el estado (columna en claro); la urgencia y el plazo van dentro del sobre y se
        # ordenan en Python, sobre las causas ya filtradas
        q = select(CausaPrescripcion)
        if filtro == "abiertas":
            q = q.where(CausaPrescripcion.estado.in_(tramite.ABIERTOS))
        elif filtro in tramite.ESTADOS:
            q = q.where(CausaPrescripcion.estado == filtro)
        causas = sorted(s.scalars(q), key=_orden)
        filas = [_resumen(c, s.get(DiagnosticoPrescripcion, c.diagnostico_id), h) for c in causas]
        todas = list(s.scalars(select(CausaPrescripcion.estado)))
    conteo = {e: todas.count(e) for e in tramite.ESTADOS}
    return {"hoy": h.isoformat(), "causas": filas, "conteo": conteo,
            "urgentes": sum(f["urgente"] for f in filas), "vencidas": sum(f["vencido"] for f in filas)}


@router.get("/api/abogado/causas/{causa_id}")
def ficha(causa_id: int, _: Usuario = Depends(abogado_actual)):
    return _ficha(causa_id)


def _ficha(causa_id: int) -> dict:
    h = tramite.hoy()
    with sesion() as s:
        c, x = _causa(s, causa_id)
        d = rp.NuevoDiagnostico.model_validate(x.abrir())
        rs = rp.calcular(d.categoria, d.deudas, h)
        datos = tramite.datos(c)
        return {**_resumen(c, x, h), "documento": c.documento, "persona": d.persona.model_dump(), "destino": d.destino,
                "juzgado": d.juzgado, "resultados": [r.json() for r in rs], "pauta": c.pauta,
                "historial": c.historial or [], "observaciones": datos.get("observaciones", []),
                "respuestas": datos.get("respuestas", []), "ingreso": datos.get("ingreso", ""),
                "correoDestino": datos.get("correo_destino", ""),
                "presentada": c.presentada.isoformat() if c.presentada else None,
                "puedeEnviarCarta": c.categoria == calculo.AUTOPISTA and c.documento == "carta"}


def _accion(causa_id: int, nombre: str, fn) -> dict:
    """Aplica una transición, la audita y devuelve la ficha actualizada. Los correos de la transición salen
    después de confirmarla: si el cliente (u otro abogado) cambió la causa entre leerla y guardarla, la respuesta
    es 409, no se guarda nada y no sale ningún correo."""
    h = tramite.hoy()
    with tramite.avisos_diferidos() as avisos:
        with sesion() as s:
            c, x = _causa(s, causa_id)
            try:
                fn(s, c, x, h)
            except tramite.TransicionInvalida as e:
                raise HTTPException(422, str(e)) from e
            _auditar(s, nombre, c)
    avisos.enviar()
    return _ficha(causa_id)


class Pauta(BaseModel):
    item: str = Field(max_length=40)
    ok: bool


@router.put("/api/abogado/causas/{causa_id}/pauta", dependencies=Escritura)
def pauta(causa_id: int, d: Pauta, _: Usuario = Depends(abogado_actual)):
    return _accion(causa_id, "pauta", lambda s, c, x, h: tramite.marcar_pauta(c, d.item, d.ok))


@router.post("/api/abogado/causas/{causa_id}/aprobar", dependencies=Escritura)
def aprobar(causa_id: int, _: Usuario = Depends(abogado_actual)):
    return _accion(causa_id, "aprobar", lambda s, c, x, h: tramite.aprobar(c, x, h))


class Observacion(BaseModel):
    texto: str = Field(min_length=1, max_length=600)


@router.post("/api/abogado/causas/{causa_id}/observar", dependencies=Escritura)
def observar(causa_id: int, d: Observacion, _: Usuario = Depends(abogado_actual)):
    return _accion(causa_id, "observar", lambda s, c, x, h: tramite.observar(c, x, d.texto, h))


class Presentacion(BaseModel):
    fecha: date
    ingreso: str = Field(default="", max_length=80)


@router.post("/api/abogado/causas/{causa_id}/presentar", dependencies=Escritura)
def presentar(causa_id: int, d: Presentacion, _: Usuario = Depends(abogado_actual)):
    return _accion(causa_id, "presentar", lambda s, c, x, h: tramite.presentar(c, x, d.fecha, d.ingreso, h))


class Resultado(BaseModel):
    acogida: bool


@router.post("/api/abogado/causas/{causa_id}/resultado", dependencies=Escritura)
def resultado(causa_id: int, d: Resultado, _: Usuario = Depends(abogado_actual)):
    return _accion(causa_id, "resultado", lambda s, c, x, h: tramite.resultado(s, c, x, d.acogida, h))


@router.post("/api/abogado/causas/{causa_id}/cerrar", dependencies=Escritura)
def cerrar(causa_id: int, _: Usuario = Depends(abogado_actual)):
    return _accion(causa_id, "cerrar", lambda s, c, x, h: tramite.cerrar(c, h))


class Envio(BaseModel):
    correo: str = Field(max_length=160)


@router.post("/api/abogado/causas/{causa_id}/enviar-carta", dependencies=Escritura)
def enviar_carta(causa_id: int, d: Envio, _: Usuario = Depends(abogado_actual)):
    """Envía por correo la carta aprobada a la autopista o a la cobranza y la deja presentada con la fecha de hoy."""
    para = d.correo.strip().lower()
    if not EMAIL_RE.match(para):
        raise HTTPException(422, "Revisa el correo de la autopista o la empresa de cobranza.")

    def enviar(s, c, x, h):
        if c.categoria != calculo.AUTOPISTA or c.documento != "carta":
            raise tramite.TransicionInvalida("Sólo las cartas a autopistas o cobranzas se envían desde aquí.")
        if c.estado != "aprobada":
            raise tramite.TransicionInvalida("Primero hay que aprobar la carta.")
        rs = _resultados(x, h)
        titulo, bloques = tramite.escrito_de(c, x, rs, h)
        p = tramite.persona_de(x)
        datos = tramite.datos(c)
        datos["correo_destino"] = para
        tramite.guardar_datos(c, datos)
        tramite.presentar(c, x, h, "enviada por correo", h)
        # Se guarda antes de enviar: si alguien cambió la causa entretanto, el conflicto (409) salta aquí y la carta
        # no sale. Si el correo falla, la transacción se deshace y la causa sigue aprobada.
        s.flush()
        try:
            # el asunto no lleva el RUT: el correo pasa por un proveedor externo; el RUT va en el cuerpo de la carta
            correo.enviar(para, f"Oposición de prescripción · {p['nombre']}", tramite.texto_plano(bloques))
        except correo.CorreoNoEnviado as e:
            raise HTTPException(502, "No se pudo enviar el correo. Intenta de nuevo o envíala tú y márcala como presentada.") from e

    return _accion(causa_id, "enviar_carta", enviar)


def _resultados(x: DiagnosticoPrescripcion, h: date) -> list[calculo.Resultado]:
    d = rp.NuevoDiagnostico.model_validate(x.abrir())
    return rp.calcular(d.categoria, d.deudas, h)


@router.get("/api/abogado/causas/{causa_id}/escrito.{formato}")
def escrito(causa_id: int, formato: str, _: Usuario = Depends(abogado_actual)):
    if formato not in rp.TIPOS:
        raise HTTPException(404, "Formato no disponible.")
    h = tramite.hoy()
    with sesion() as s:
        c, x = _causa(s, causa_id)
        try:
            titulo, bloques = tramite.escrito_de(c, x, _resultados(x, h), h)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        _auditar(s, "descargar", c)
    contenido = documentos.pdf(bloques, titulo) if formato == "pdf" else documentos.docx(bloques, titulo)
    return Response(contenido, media_type=rp.TIPOS[formato], headers={
        "Content-Disposition": f'attachment; filename="causa-{causa_id}-{h.isoformat()}.{formato}"', "Cache-Control": "no-store"})
