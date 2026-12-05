"""API de deudas prescritas (dentro de Mi IVA).

- /api/prescripcion/calcular y /certificado son gratis y sin cuenta: calculan o leen, no guardan nada.
- Los diagnósticos con datos personales exigen sesión y se guardan completos dentro del sobre de su fila
  (app/prescripcion/modelo.py); en claro quedan solo los vínculos y las marcas de tiempo.
- El sistema no presenta nada: entrega el diagnóstico y el borrador en PDF o Word para revisión del abogado.
- «El cliente no sube nada» (CARGAS_CLIENTE): el certificado va con el grupo «certificado» (apagado por omisión) y
  todo lo que el cliente escribe a mano sobre sus deudas, con el grupo «prescripcion» (encendido por omisión).
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from starlette.concurrency import run_in_threadpool

from .. import rut
from ..db import sesion
from ..miva import cuentas
from ..modelos import Auditoria, Usuario
from ..prescripcion import calculo, certificado, documentos, escritos, tramite
from ..prescripcion.modelo import CausaPrescripcion, DiagnosticoPrescripcion
from ..seguridad import LimiteMemoria, detalle_auditoria, exigir_carga, exigir_origen, ip_cliente

router = APIRouter()
Escritura = [Depends(exigir_origen)]
# Rutas que reciben del cliente datos de sus deudas escritos a mano (calcular, guardar el diagnóstico, responderle al
# abogado, avisar que presentó): con el grupo «prescripcion» apagado en CARGAS_CLIENTE responden 403 con el mensaje
# del grupo y no procesan nada. Leer, descargar y borrar lo propio no pasan por el interruptor.
Carga = [*Escritura, Depends(exigir_carga("prescripcion"))]
_limite = LimiteMemoria(maximo=60, ventana_seg=600)
MAX_CERTIFICADO = 5 * 1024 * 1024
MAX_DEUDAS = 40
MINIMO = date(1970, 1, 1)


def hoy() -> date:
    return datetime.now(ZoneInfo("America/Santiago")).date()


class PeriodoIn(BaseModel):
    desde: date
    hasta: date


class DeudaIn(BaseModel):
    # comunes
    monto: int = Field(default=0, ge=0, le=10**13)
    # tesorería
    periodo: str = Field(default="", max_length=20)
    tipoImpuesto: str = Field(default="", max_length=80)
    folio: str = Field(default="", max_length=30)
    fechaVencimiento: date | None = None
    sinDeclaracion: bool = False
    citacion: date | None = None
    notificacionGiro: date | None = None
    reconocimientos: list[date] = Field(default_factory=list, max_length=20)
    requerimientoJudicial: date | None = None
    suspensiones: list[PeriodoIn] = Field(default_factory=list, max_length=10)
    # JPL
    tipoMulta: str = Field(default="transito", max_length=12)
    rol: str = Field(default="", max_length=40)
    patente: str = Field(default="", max_length=10)
    fechaInfraccion: date | None = None
    fechaDenuncia: date | None = None
    fechaUltimaActuacion: date | None = None
    fechaSentenciaFirme: date | None = None
    fechaAnotacion: date | None = None
    fechaReinscripcion: date | None = None
    # consumo
    tipoTitulo: str = Field(default="ordinaria", max_length=20)
    acreedor: str = Field(default="", max_length=120)
    fechaExigibilidad: date | None = None
    fechaNotificacionDemanda: date | None = None
    demandaSinEfecto: bool = False
    # autopistas: peaje impago (fechaVencimiento de la boleta) o multa de JPL (campos de JPL)
    tipoAutopista: str = Field(default="peaje", max_length=12)  # peaje | multa_tag | multa_peaje
    concesionaria: str = Field(default="", max_length=80)
    cobranza: str = Field(default="", max_length=80)


class Calculo(BaseModel):
    categoria: str = Field(max_length=12)
    deudas: list[DeudaIn] = Field(min_length=1, max_length=MAX_DEUDAS)


class PersonaIn(BaseModel):
    nombre: str = Field(max_length=120)
    rut: str = Field(max_length=20)
    domicilio: str = Field(default="", max_length=160)
    comuna: str = Field(default="", max_length=60)
    correo: str = Field(default="", max_length=160)
    profesion: str = Field(default="", max_length=80)  # requisito de la demanda (CPC art. 254 N° 2)


class NuevoDiagnostico(Calculo):
    persona: PersonaIn
    destino: str = Field(default="", max_length=120)  # oficina de Tesorería, juzgado, tribunal, autopista o cobranza
    juzgado: str = Field(default="", max_length=120)  # autopistas: JPL de la multa o del juicio de cobro


def _limpio(t: str) -> str:
    return re.sub(r"\s+", " ", t or "").strip()


def _fechas_validas(n: int, fechas: dict[str, date | None], h: date) -> None:
    for nombre, f in fechas.items():
        if f and (f > h or f < MINIMO):
            raise HTTPException(422, f"Deuda {n}: revisa la fecha de {nombre} (no puede ser futura ni anterior a 1970).")


def _a_calculo(categoria: str, d: DeudaIn, n: int, h: date):
    susp = [calculo.Periodo(p.desde, p.hasta) for p in d.suspensiones]
    if any(p.hasta < p.desde for p in susp):
        raise HTTPException(422, f"Deuda {n}: una suspensión termina antes de empezar.")
    _fechas_validas(n, {f"reconocimiento {i + 1}": f for i, f in enumerate(d.reconocimientos)}, h)
    if categoria == calculo.TESORERIA:
        if not d.fechaVencimiento:
            raise HTTPException(422, f"Deuda {n}: falta la fecha de vencimiento.")
        if not _limpio(d.periodo):
            raise HTTPException(422, f"Deuda {n}: falta el período.")
        _fechas_validas(n, {"vencimiento": d.fechaVencimiento, "citación": d.citacion, "notificación del giro": d.notificacionGiro,
                            "requerimiento judicial": d.requerimientoJudicial}, h)
        return calculo.DeudaFiscal(
            periodo=_limpio(d.periodo), tipo_impuesto=_limpio(d.tipoImpuesto) or "Impuesto", folio=_limpio(d.folio),
            fecha_vencimiento=d.fechaVencimiento, monto=d.monto, sin_declaracion=d.sinDeclaracion, citacion=d.citacion,
            notificacion_giro=d.notificacionGiro, reconocimientos=list(d.reconocimientos),
            requerimiento_judicial=d.requerimientoJudicial, suspensiones=susp)
    if categoria == calculo.JPL:
        if not d.fechaInfraccion:
            raise HTTPException(422, f"Multa {n}: falta la fecha de la infracción.")
        if d.tipoMulta not in calculo.TIPOS_MULTA:
            raise HTTPException(422, f"Multa {n}: elige el tipo de multa de la lista.")
        _fechas_validas(n, {"infracción": d.fechaInfraccion, "denuncia": d.fechaDenuncia, "última actuación": d.fechaUltimaActuacion,
                            "sentencia": d.fechaSentenciaFirme, "anotación": d.fechaAnotacion, "reinscripción": d.fechaReinscripcion}, h)
        for nombre, f in {"denuncia": d.fechaDenuncia, "sentencia": d.fechaSentenciaFirme, "anotación": d.fechaAnotacion}.items():
            if f and f < d.fechaInfraccion:
                raise HTTPException(422, f"Multa {n}: la fecha de {nombre} no puede ser anterior a la infracción.")
        return calculo.MultaJPL(
            tipo=d.tipoMulta, fecha_infraccion=d.fechaInfraccion, rol=_limpio(d.rol), patente=_limpio(d.patente).upper(),
            fecha_denuncia=d.fechaDenuncia, fecha_ultima_actuacion=d.fechaUltimaActuacion,
            fecha_sentencia_firme=d.fechaSentenciaFirme, fecha_anotacion=d.fechaAnotacion,
            fecha_reinscripcion=d.fechaReinscripcion)
    if categoria == calculo.CONSUMO:
        if not d.fechaExigibilidad:
            raise HTTPException(422, f"Deuda {n}: falta la fecha en que dejaste de pagar (exigibilidad).")
        if d.tipoTitulo not in calculo.TITULOS:
            raise HTTPException(422, f"Deuda {n}: elige el tipo de documento de la lista.")
        _fechas_validas(n, {"exigibilidad": d.fechaExigibilidad, "notificación de la demanda": d.fechaNotificacionDemanda}, h)
        return calculo.DeudaConsumo(
            tipo_titulo=d.tipoTitulo, fecha_exigibilidad=d.fechaExigibilidad, acreedor=_limpio(d.acreedor), monto=d.monto,
            reconocimientos=list(d.reconocimientos), fecha_notificacion_demanda=d.fechaNotificacionDemanda,
            demanda_sin_efecto=d.demandaSinEfecto, suspensiones=susp)
    if categoria == calculo.AUTOPISTA:
        if d.tipoAutopista in ("multa_tag", "multa_peaje"):
            d2 = d.model_copy(update={"tipoMulta": "tag" if d.tipoAutopista == "multa_tag" else "peaje"})
            return _a_calculo(calculo.JPL, d2, n, h)
        if d.tipoAutopista != "peaje":
            raise HTTPException(422, f"Deuda {n}: elige si es un peaje impago o una multa.")
        if not d.fechaVencimiento:
            raise HTTPException(422, f"Deuda {n}: falta la fecha de vencimiento de la boleta de peaje.")
        _fechas_validas(n, {"vencimiento": d.fechaVencimiento, "notificación de la demanda": d.fechaNotificacionDemanda}, h)
        return calculo.DeudaPeaje(
            fecha_vencimiento=d.fechaVencimiento, concesionaria=_limpio(d.concesionaria), cobranza=_limpio(d.cobranza),
            monto=d.monto, reconocimientos=list(d.reconocimientos), fecha_notificacion_demanda=d.fechaNotificacionDemanda,
            demanda_sin_efecto=d.demandaSinEfecto, suspensiones=susp)
    raise HTTPException(422, "Elige qué tipo de deuda quieres revisar.")


CATEGORIAS = {calculo.TESORERIA, calculo.JPL, calculo.CONSUMO, calculo.AUTOPISTA}


def _calcular_uno(x, h: date) -> calculo.Resultado:
    if isinstance(x, calculo.DeudaFiscal):
        return calculo.calcular_tesoreria(x, h)
    if isinstance(x, calculo.MultaJPL):
        return calculo.calcular_jpl(x, h)
    if isinstance(x, calculo.DeudaPeaje):
        return calculo.calcular_peaje(x, h)
    return calculo.calcular_consumo(x, h)


def calcular(categoria: str, deudas: list[DeudaIn], h: date) -> list[calculo.Resultado]:
    if categoria not in CATEGORIAS:
        raise HTTPException(422, "Elige qué tipo de deuda quieres revisar.")
    return [_calcular_uno(_a_calculo(categoria, d, i, h), h) for i, d in enumerate(deudas, 1)]


def _documentos(rs: list[calculo.Resultado]) -> list[dict]:
    """Escritos disponibles. En autopistas puede haber varios: carta, reclamo Sernac, excepción y multas al JPL."""
    peajes = [r for r in rs if r.categoria == calculo.AUTOPISTA and r.prescrita]
    docs = []
    if peajes:
        docs += [{"id": "carta", "nombre": escritos.DOCUMENTOS_AUTOPISTA["carta"]},
                 {"id": "sernac", "nombre": escritos.DOCUMENTOS_AUTOPISTA["sernac"]}]
        if any(r.via == "excepcion" for r in peajes):
            docs.insert(0, {"id": "excepcion", "nombre": escritos.DOCUMENTOS_AUTOPISTA["excepcion"]})
    if any(r.categoria == calculo.JPL and r.prescrita for r in rs):
        docs.append({"id": "multas", "nombre": escritos.DOCUMENTOS_AUTOPISTA["multas"]})
    return docs


def _resumen(rs: list[calculo.Resultado], categoria: str = "") -> dict:
    return {"total": len(rs), "prescritas": sum(r.prescrita for r in rs),
            "puedeEscrito": any(r.prescrita or r.estado == "parcial" for r in rs),
            "documentos": _documentos(rs) if categoria == calculo.AUTOPISTA else []}


@router.post("/api/prescripcion/calcular", dependencies=Carga)
def calcular_gratis(d: Calculo, request: Request):
    _limite.revisar(ip_cliente(request))
    h = hoy()
    rs = calcular(d.categoria, d.deudas, h)
    return {"hoy": h.isoformat(), "resultados": [r.json() for r in rs], **_resumen(rs, d.categoria)}


# Subida del certificado de la Tesorería: apagada salvo que CARGAS_CLIENTE nombre «certificado». El filtro previo la
# rechaza antes de recibir el archivo; esta dependencia es la segunda barrera.
@router.post("/api/prescripcion/certificado", dependencies=[*Escritura, Depends(exigir_carga("certificado"))])
async def leer_certificado(request: Request, archivo: UploadFile = File(...)):
    _limite.revisar(ip_cliente(request))
    contenido = await archivo.read(MAX_CERTIFICADO + 1)
    if len(contenido) > MAX_CERTIFICADO:
        raise HTTPException(413, "El archivo pesa más de 5 MB.")
    # fuera del bucle de eventos: leer el archivo es trabajo de CPU y no debe dejar al proceso sin atender a nadie
    filas = await run_in_threadpool(certificado.leer, contenido)
    if not filas:
        raise HTTPException(422, "No pudimos leer deudas en ese archivo (puede ser una imagen escaneada). Ingrésalas a mano: "
                                 "período, tipo de impuesto y fecha de vencimiento de cada una.")
    return {"deudas": filas}


def _persona(p: PersonaIn) -> escritos.Persona:
    nombre = _limpio(p.nombre)
    if len(nombre) < 3 or re.search(r"\d", nombre) or not re.search(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü]", nombre):
        raise HTTPException(422, "Escribe tu nombre completo (solo letras).")
    if not rut.valido(p.rut):
        raise HTTPException(422, "Revisa tu RUT.")
    correo = _limpio(p.correo).lower()
    if correo and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]{2,}", correo):
        raise HTTPException(422, "Revisa tu correo.")
    return escritos.Persona(nombre=nombre, rut=rut.formatear(rut.normalizar(p.rut)), domicilio=_limpio(p.domicilio),
                            comuna=_limpio(p.comuna), correo=correo, profesion=_limpio(p.profesion))


def _propio(s, u: Usuario, diagnostico_id: int) -> DiagnosticoPrescripcion:
    x = s.get(DiagnosticoPrescripcion, diagnostico_id)
    if x is None or x.usuario_id != u.id:
        raise HTTPException(404, "Diagnóstico no encontrado.")
    return x


def _cargar(x: DiagnosticoPrescripcion) -> tuple[NuevoDiagnostico, list[calculo.Resultado], date]:
    # el sobre trae además «total» y «prescritas» (los conteos al crearlo): el modelo ignora las claves que no conoce
    d = NuevoDiagnostico.model_validate(x.abrir())
    h = hoy()  # se recalcula siempre con la fecha de hoy
    return d, calcular(d.categoria, d.deudas, h), h


def _causa_cliente(c: CausaPrescripcion) -> dict:
    """Lo que el cliente ve de su caso: estado en palabras simples, lo que le pide el abogado y el historial."""
    d = tramite.datos(c)
    obs = d.get("observaciones", [])
    return {"id": c.id, "nombre": tramite.nombre(c), "estado": c.estado, "estadoTexto": tramite.ESTADOS[c.estado],
            "presentada": c.presentada.isoformat() if c.presentada else None, "ingreso": d.get("ingreso", ""),
            "pide": obs[-1]["texto"] if c.estado == "observada" and obs else "",
            # Tesorería: aprobada por el abogado, la presenta el cliente en línea con su propia clave
            "presentaTu": tramite.presenta_cliente(c) and c.estado == "aprobada",
            "tramiteUrl": tramite.TRAMITE_TGR if tramite.presenta_cliente(c) else "",
            # presentada a Tesorería: hasta cuándo tiene para responder (silencio = rechazo, CT art. 197 bis)
            "esperaHasta": c.plazo.isoformat() if tramite.presenta_cliente(c) and c.estado == "presentada" and c.plazo else None,
            "historial": [{"fecha": e["fecha"], "evento": e["evento"]} for e in (c.historial or [])]}


def _causas(s, diagnostico_id: int) -> list[dict]:
    return [_causa_cliente(c) for c in s.scalars(select(CausaPrescripcion).where(
        CausaPrescripcion.diagnostico_id == diagnostico_id).order_by(CausaPrescripcion.id))]


def _json_diagnostico(x: DiagnosticoPrescripcion, d: NuevoDiagnostico, rs: list[calculo.Resultado], h: date,
                      causas: list[dict] | None = None) -> dict:
    return {"id": x.id, "categoria": x.categoria, "creado": x.creado.isoformat(), "hoy": h.isoformat(),
            "persona": d.persona.model_dump(), "destino": d.destino, "juzgado": d.juzgado, "deudas": [z.model_dump(mode="json") for z in d.deudas],
            "resultados": [r.json() for r in rs], "causas": causas or [], **_resumen(rs, d.categoria)}


@router.post("/api/prescripcion/diagnosticos", dependencies=Carga)
def crear_diagnostico(d: NuevoDiagnostico, u: Usuario = Depends(cuentas.usuario_actual)):
    persona = _persona(d.persona)
    h = hoy()
    rs = calcular(d.categoria, d.deudas, h)
    d.persona = PersonaIn(**persona.__dict__)
    d.destino, d.juzgado = _limpio(d.destino), _limpio(d.juzgado)
    with tramite.avisos_diferidos() as avisos:
        with sesion() as s:
            cuenta = len(list(s.scalars(select(DiagnosticoPrescripcion.id).where(DiagnosticoPrescripcion.usuario_id == u.id))))
            if cuenta >= 50:
                raise HTTPException(422, "Máximo 50 diagnósticos por cuenta. Borra alguno antiguo.")
            # todo va dentro del sobre: lo que envió la persona más los conteos al crearlo
            x = DiagnosticoPrescripcion(usuario_id=u.id)
            x.sellar({**d.model_dump(mode="json"), "total": len(rs), "prescritas": sum(r.prescrita for r in rs)})
            s.add(x)
            s.flush()
            s.add(Auditoria(evento="prescripcion_diagnostico", actor="titular",
                            detalle=detalle_auditoria("prescripcion_diagnostico", id=x.id)))
            # si algo prescribió, el caso pasa solo a la bandeja del abogado de Kickoff
            nuevas = tramite.crear_causas(s, x, d.categoria, d.deudas, rs, h)
            if nuevas:
                tramite.avisar_cliente(x, "Recibimos tu caso de prescripción",
                                       "Tu caso ya está en manos del abogado de Kickoff. Lo revisa, prepara el escrito y te avisamos "
                                       "por correo en cada paso: " + " · ".join(tramite.nombre(c) for c in nuevas) + ".")
            datos = _json_diagnostico(x, d, rs, h, [_causa_cliente(c) for c in nuevas])
    avisos.enviar()  # el diagnóstico y sus causas ya quedaron guardados
    return JSONResponse(datos, status_code=201)


@router.get("/api/prescripcion/diagnosticos")
def mis_diagnosticos(u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        filas = s.scalars(select(DiagnosticoPrescripcion).where(DiagnosticoPrescripcion.usuario_id == u.id)
                          .order_by(DiagnosticoPrescripcion.id.desc()))
        return {"diagnosticos": [{"id": x.id, "categoria": x.categoria, "creado": x.creado.isoformat(), "total": x.total,
                                  "prescritas": x.prescritas, "causas": _causas(s, x.id)} for x in filas]}


@router.get("/api/prescripcion/diagnosticos/{diagnostico_id}")
def ver_diagnostico(diagnostico_id: int, u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        x = _propio(s, u, diagnostico_id)
        d, rs, h = _cargar(x)
        return _json_diagnostico(x, d, rs, h, _causas(s, x.id))


class Respuesta(BaseModel):
    texto: str = Field(min_length=1, max_length=1000)


@router.post("/api/prescripcion/causas/{causa_id}/responder", dependencies=Carga)
def responder(causa_id: int, d: Respuesta, u: Usuario = Depends(cuentas.usuario_actual)):
    """El cliente contesta lo que le pidió el abogado; la causa vuelve a la bandeja de revisión."""
    texto = " ".join(d.texto.split())
    if len(texto) < 3:
        raise HTTPException(422, "Escribe tu respuesta para el abogado.")
    h = hoy()
    with sesion() as s:
        c = s.get(CausaPrescripcion, causa_id)
        if c is None or c.usuario_id != u.id:
            raise HTTPException(404, "Caso no encontrado.")
        if c.estado != "observada":
            raise HTTPException(422, "El abogado no te está pidiendo nada en este caso.")
        datos = tramite.datos(c)
        datos["respuestas"] = [*datos.get("respuestas", []), {"fecha": h.isoformat(), "texto": texto}]
        tramite.guardar_datos(c, datos)
        c.estado = "por_revisar"
        c.plazo, c.plazo_motivo = h + timedelta(days=2), "El cliente respondió: revisar"
        c.historial = [*(c.historial or []), {"fecha": h.isoformat(), "evento": "El cliente respondió lo que pidió el abogado", "actor": "cliente"}]
        return _causa_cliente(c)


@router.delete("/api/prescripcion/diagnosticos/{diagnostico_id}", dependencies=Escritura)
def borrar_diagnostico(diagnostico_id: int, u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        x = _propio(s, u, diagnostico_id)
        s.execute(delete(CausaPrescripcion).where(CausaPrescripcion.diagnostico_id == x.id))
        s.delete(x)
    return {"ok": True}


TIPOS = {"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


@router.get("/api/prescripcion/diagnosticos/{diagnostico_id}/escrito.{formato}")
def escrito(diagnostico_id: int, formato: str, via: str = "", u: Usuario = Depends(cuentas.usuario_actual)):
    """via=judicial pide la demanda contra el Fisco (cuando Tesorería rechaza la solicitud administrativa).
    En autopistas, via elige el documento: carta | sernac | excepcion | multas."""
    if formato not in TIPOS:
        raise HTTPException(404, "Formato no disponible.")
    with sesion() as s:
        x = _propio(s, u, diagnostico_id)
        d, rs, h = _cargar(x)
    persona = escritos.Persona(**d.persona.model_dump())
    try:
        if d.categoria == calculo.AUTOPISTA:
            if via and via not in escritos.DOCUMENTOS_AUTOPISTA:
                raise HTTPException(404, "Documento no disponible.")
            titulo, bloques = escritos.autopista(persona, rs, d.destino, d.juzgado, h, via)
        elif via == "judicial" and d.categoria == calculo.TESORERIA:
            titulo, bloques = "Demanda de prescripción contra el Fisco", escritos.judicial_tesoreria(persona, rs, d.destino, h)
        else:
            titulo, bloques = escritos.armar(d.categoria, persona, rs, d.destino, h)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    contenido = documentos.pdf(bloques, titulo) if formato == "pdf" else documentos.docx(bloques, titulo)
    nombre = re.sub(r"[^a-z0-9]+", "-", titulo.lower().translate(str.maketrans("áéíóúñ", "aeioun"))).strip("-")
    return Response(contenido, media_type=TIPOS[formato], headers={
        "Content-Disposition": f'attachment; filename="{nombre}-{h.isoformat()}.{formato}"', "Cache-Control": "no-store"})


def _causa_propia(s, u: Usuario, causa_id: int) -> tuple[CausaPrescripcion, DiagnosticoPrescripcion]:
    c = s.get(CausaPrescripcion, causa_id)
    if c is None or c.usuario_id != u.id:
        raise HTTPException(404, "Caso no encontrado.")
    return c, s.get(DiagnosticoPrescripcion, c.diagnostico_id)


def _escrito_causa(c: CausaPrescripcion, x: DiagnosticoPrescripcion, h: date):
    if c.estado not in ("aprobada", "presentada", "acogida", "rechazada"):
        raise HTTPException(422, "El escrito estará disponible cuando el abogado lo apruebe.")
    d, rs, _ = _cargar(x)
    try:
        return tramite.escrito_de(c, x, rs, h)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/api/prescripcion/causas/{causa_id}/texto")
def texto_para_copiar(causa_id: int, u: Usuario = Depends(cuentas.usuario_actual)):
    """El texto de la solicitud aprobada, para pegarlo en el formulario de la Tesorería."""
    h = hoy()
    with sesion() as s:
        c, x = _causa_propia(s, u, causa_id)
        _, bloques = _escrito_causa(c, x, h)
    return {"texto": tramite.texto_plano(bloques), "tramiteUrl": tramite.TRAMITE_TGR if tramite.presenta_cliente(c) else ""}


@router.get("/api/prescripcion/causas/{causa_id}/escrito.{formato}")
def escrito_causa(causa_id: int, formato: str, u: Usuario = Depends(cuentas.usuario_actual)):
    if formato not in TIPOS:
        raise HTTPException(404, "Formato no disponible.")
    h = hoy()
    with sesion() as s:
        c, x = _causa_propia(s, u, causa_id)
        titulo, bloques = _escrito_causa(c, x, h)
    # versión final, la que el cliente adjunta en la Tesorería: sin aviso de borrador ni notas internas
    contenido = documentos.pdf(bloques, titulo, final=True) if formato == "pdf" else documentos.docx(bloques, titulo, final=True)
    return Response(contenido, media_type=TIPOS[formato], headers={
        "Content-Disposition": f'attachment; filename="solicitud-prescripcion-{h.isoformat()}.{formato}"', "Cache-Control": "no-store"})


class PresentadaPorMi(BaseModel):
    fecha: date
    numero: str = Field(default="", max_length=40)


@router.post("/api/prescripcion/causas/{causa_id}/presentada", dependencies=Carga)
def ya_la_presente(causa_id: int, d: PresentadaPorMi, u: Usuario = Depends(cuentas.usuario_actual)):
    """El cliente avisa que presentó en línea su solicitud a la Tesorería: empieza a correr el plazo de 120 días."""
    h = hoy()
    if d.fecha < h - timedelta(days=60):
        raise HTTPException(422, "Revisa la fecha: debe ser la del día en que enviaste la solicitud.")
    with tramite.avisos_diferidos() as avisos:
        with sesion() as s:
            c, x = _causa_propia(s, u, causa_id)
            if not tramite.presenta_cliente(c):
                raise HTTPException(422, "Este escrito lo presenta el abogado de Kickoff.")
            try:
                tramite.presentar(c, x, d.fecha, d.numero, h, actor="cliente")
            except tramite.TransicionInvalida as e:
                raise HTTPException(422, str(e)) from e
            causa = _causa_cliente(c)
    avisos.enviar()  # la presentación ya quedó guardada (si la causa cambió entretanto: 409 y ningún correo)
    return causa