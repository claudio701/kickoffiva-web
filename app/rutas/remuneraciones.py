"""API de remuneraciones en Mi IVA (empresa activa de la persona). Mismas reglas que el resto de Mi IVA: sesión en
cookie HttpOnly, control de origen en cada escritura y todos los datos del trabajador cifrados.

El sistema no paga nada: genera el archivo de carga masiva que la persona sube y paga en previred.com.

Interruptor CARGAS_CLIENTE, grupo «remuneraciones» (encendido por omisión): toda ruta de este archivo que recibe del
cliente datos de sus trabajadores o sueldos (las que no son GET) lleva `exigir_carga("remuneraciones")`. Con el
grupo apagado responden 403 con el mensaje del grupo y no procesan nada; las lecturas y las descargas de lo ya
guardado (contrato, liquidaciones, libro, archivo de Previred) siguen funcionando.

Auditoría: el detalle pasa siempre por `detalle_auditoria` y solo lleva números internos, formato y conteos; nunca
el período ni la causal. Los documentos salen solo a quien tiene la sesión del dueño de la empresa, con `no-store`."""

from __future__ import annotations

import re
import unicodedata
from datetime import date

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from .. import rut, seguridad
from ..db import sesion
from ..miva import cierre, cuentas
from ..modelos import Auditoria, Trabajador, Usuario
from ..remuneraciones import contratos, documentos, finiquito, libro, liquidaciones, parametros, previred, servicio
from ..seguridad import detalle_auditoria, exigir_carga, exigir_origen
from .miva import _empresa_activa

GRUPO_CARGA = "remuneraciones"
router = APIRouter(prefix="/api/remuneraciones")
# Toda ruta que escribe o recibe datos a mano: origen propio y grupo «remuneraciones» encendido en CARGAS_CLIENTE
Escritura = [Depends(exigir_origen), Depends(exigir_carga(GRUPO_CARGA))]


def _auditar(s, evento: str, **claves) -> None:
    """Único lugar de este archivo que escribe en la auditoría: el detalle solo admite las claves del catálogo."""
    s.add(Auditoria(evento=evento, actor="titular", detalle=detalle_auditoria(evento, **claves)))


def _invalido(e: servicio.Invalido) -> JSONResponse:
    d = {"error": str(e), "campo": e.campo}
    if getattr(e, "trabajador_id", None):
        d["trabajador"] = e.trabajador_id
    return JSONResponse(d, status_code=422)


def _periodo(p: str) -> str:
    try:
        return cierre.normalizar_periodo(p)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


def _trabajador_json(t: Trabajador, f: dict) -> dict:
    return {"id": t.id, **f, "rut": rut.formatear(f["rut"]), "afp_nombre": previred.AFP[f["afp"]],
            "salud_nombre": previred.SALUD[f["salud"]]}


def _ingreso_minimo(s) -> int | None:
    ps = parametros.periodos(s)
    return int(parametros.obtener(s, ps[0])["ingreso_minimo"]) if ps else None


@router.get("/opciones")
def opciones(u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        periodos = parametros.periodos(s)
        ultimo = parametros.obtener(s, periodos[0]) if periodos else None
    # «pausa»: vacío con el grupo encendido; con el grupo apagado, el mensaje que la pantalla muestra en vez de
    # ofrecer los formularios (las rutas que escriben responden 403 con ese mismo mensaje)
    pausa = "" if GRUPO_CARGA in seguridad.cargas_encendidas() else seguridad.MENSAJES_CARGA[GRUPO_CARGA]
    return {"afp": previred.AFP, "salud": previred.SALUD, "ccaf": previred.CCAF, "mutual": previred.MUTUAL,
            "apv": previred.APV_INSTITUCION,
            "periodos": periodos, "ingresoMinimo": ultimo["ingreso_minimo"] if ultimo else None,
            "jornadaSemanal": ultimo["jornada_semanal"] if ultimo else None,
            "accidentesBase": ultimo["accidentes_base"] if ultimo else None, "pausa": pausa}


@router.get("/parametros")
def ver_parametros(periodo: str, u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        try:
            return parametros.obtener(s, _periodo(periodo))
        except parametros.ParametrosFaltantes as e:
            raise HTTPException(404, str(e)) from e


# ---------------------------------------------------------------- datos del empleador

class ConfigEmpleador(BaseModel):
    mutual: str = Field(max_length=2)
    tasa_mutual: float | None = Field(default=None, ge=0, le=10)
    sucursal_mutual: str = Field(default="0", max_length=3)
    ccaf: str = Field(max_length=2)


@router.get("/config")
def ver_config(u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        return servicio.config_empresa(s, _empresa_activa(s, u).id)


@router.put("/config", dependencies=Escritura)
def guardar_config(d: ConfigEmpleador, u: Usuario = Depends(cuentas.usuario_actual)):
    if d.mutual not in previred.MUTUAL:
        return JSONResponse({"error": "Elige tu mutual o «Sin mutual (ISL)».", "campo": "mutual"}, status_code=422)
    if d.ccaf not in previred.CCAF:
        return JSONResponse({"error": "Elige tu caja de compensación o «Sin caja».", "campo": "ccaf"}, status_code=422)
    if d.mutual != "00" and not d.tasa_mutual:
        return JSONResponse({"error": "Escribe la tasa total que te cobra la mutual (ej: 0,93).", "campo": "tasa_mutual"},
                            status_code=422)
    if not d.sucursal_mutual.isdigit():
        return JSONResponse({"error": "El código de sucursal son solo números (0 si no tienes).", "campo": "sucursal_mutual"},
                            status_code=422)
    datos = {"mutual": d.mutual, "tasa_mutual": d.tasa_mutual if d.mutual != "00" else None,
             "sucursal_mutual": d.sucursal_mutual, "ccaf": d.ccaf}
    with sesion() as s:
        servicio.guardar_config(s, _empresa_activa(s, u).id, datos)
    return datos


# ---------------------------------------------------------------- trabajadores

@router.get("/trabajadores")
def trabajadores(u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        e = _empresa_activa(s, u)
        filas = s.query(Trabajador).filter(Trabajador.empresa_id == e.id, Trabajador.activo.is_(True)).all()
        lista = [_trabajador_json(t, servicio.ficha(t)) for t in filas]
    return {"trabajadores": sorted(lista, key=lambda x: (x["apellido_paterno"], x["nombres"]))}


@router.post("/trabajadores", dependencies=Escritura)
def crear_trabajador(d: dict = Body(...), u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        e = _empresa_activa(s, u)
        try:
            f = servicio.validar_ficha(d, _ingreso_minimo(s))
            if s.query(Trabajador).filter(Trabajador.empresa_id == e.id, Trabajador.activo.is_(True)).count() >= 200:
                raise servicio.Invalido("rut", "Máximo 200 trabajadores por empresa.")
            t = servicio.guardar_trabajador(s, e.id, f)
        except servicio.Invalido as x:
            s.rollback()
            return _invalido(x)
        return JSONResponse(_trabajador_json(t, f), status_code=201)


def _propio(s, u: Usuario, trabajador_id: int, solo_activo: bool = True) -> tuple:
    """La empresa activa de la persona y el trabajador, solo si es de esa empresa. Si no, 404 (sin distinguir
    «no existe» de «es de otra empresa»)."""
    e = _empresa_activa(s, u)
    t = servicio.trabajador_de(s, e.id, trabajador_id, solo_activo=solo_activo)
    if t is None:
        raise HTTPException(404, "Trabajador no encontrado.")
    return e, t


@router.put("/trabajadores/{trabajador_id}", dependencies=Escritura)
def editar_trabajador(trabajador_id: int, d: dict = Body(...), u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        e, t = _propio(s, u, trabajador_id)
        try:
            f = servicio.validar_ficha(d, _ingreso_minimo(s))
            t = servicio.guardar_trabajador(s, e.id, f, t.id)
        except servicio.Invalido as x:
            s.rollback()
            return _invalido(x)
        return _trabajador_json(t, f)


@router.delete("/trabajadores/{trabajador_id}", dependencies=Escritura)
def baja_trabajador(trabajador_id: int, u: Usuario = Depends(cuentas.usuario_actual)):
    """Da de baja la ficha (deja de aparecer en los meses siguientes). Las liquidaciones pasadas se conservan."""
    with sesion() as s:
        _, t = _propio(s, u, trabajador_id)
        t.activo = False
    return {"ok": True}


# ---------------------------------------------------------------- mes

@router.get("/mes")
def ver_mes(periodo: str, u: Usuario = Depends(cuentas.usuario_actual)):
    periodo = _periodo(periodo)
    with sesion() as s:
        e = _empresa_activa(s, u)
        guardados = servicio.meses_guardados(s, e.id, periodo)
        anteriores = None  # el mes anterior se lee una sola vez, y solo si a alguien le falta el mes
        filas = []
        for t, f in servicio.vigentes(s, e.id, periodo):
            g = guardados.get(t.id)
            if g is None and anteriores is None:
                anteriores = servicio.meses_guardados(s, e.id, servicio._periodo_anterior(periodo))
            filas.append({"trabajador": _trabajador_json(t, f),
                          "mes": g["mes"] if g else servicio.mes_por_defecto(s, e.id, t.id, f, periodo, anteriores),
                          "liquidacion": g["liquidacion"] if g else None})
        try:
            p = parametros.obtener(s, periodo)
            par = {"uf": p["uf"], "utm": p["utm"], "fuente": p["fuente"]}
        except parametros.ParametrosFaltantes as x:
            par = {"error": str(x)}
        return {"periodo": periodo, "parametros": par, "filas": filas, "resumen": servicio.resumen(s, e.id, periodo)}


class Mes(BaseModel):
    items: list[dict] = Field(max_length=200)


@router.put("/mes", dependencies=Escritura)
def calcular_mes(periodo: str, d: Mes, u: Usuario = Depends(cuentas.usuario_actual)):
    periodo = _periodo(periodo)
    entradas = {}
    for it in d.items:
        try:
            entradas[int(it.get("trabajador_id"))] = it
        except (TypeError, ValueError):
            raise HTTPException(422, "Revisa los datos del formulario.") from None
    with sesion() as s:
        e = _empresa_activa(s, u)
        try:
            r = servicio.calcular_mes(s, e.id, periodo, entradas)
        except servicio.Invalido as x:
            s.rollback()
            return _invalido(x)
        except parametros.ParametrosFaltantes as x:
            s.rollback()
            raise HTTPException(422, str(x)) from x
    return r


# ---------------------------------------------------------------- documentos: contrato, liquidación y finiquito

def _empleador(e) -> dict:
    """Datos de la empresa (nombre, RUT, giro, comuna, domicilio, representante): copia del contenido de su sobre."""
    return e.abrir()


def _descarga(contenido: bytes, mime: str, nombre: str) -> Response:
    return Response(contenido, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{nombre}"',
                                                         "Cache-Control": "no-store"})


def _slug(f: dict) -> str:
    return re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFD", f"{f['nombres']} {f['apellido_paterno']}")
                  .encode("ascii", "ignore").decode().lower()).strip("-")


class Empleador(BaseModel):
    domicilio: str = Field(default="", max_length=150)
    representante_nombre: str = Field(default="", max_length=120)
    representante_rut: str = Field(default="", max_length=20)
    email: str = Field(default="", max_length=160)


@router.get("/empleador")
def ver_empleador(u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        d = _empleador(_empresa_activa(s, u))
    return {k: d.get(k, "") for k in ("domicilio", "representante_nombre", "representante_rut", "email")} | \
        {"representante_rut": rut.formatear(d["representante_rut"]) if d.get("representante_rut") else ""}


@router.put("/empleador", dependencies=Escritura)
def guardar_empleador(d: Empleador, u: Usuario = Depends(cuentas.usuario_actual)):
    """Domicilio y representante legal (art. 10 N° 2). Van dentro de los datos cifrados de la empresa."""
    limpio = {k: re.sub(r"\s+", " ", getattr(d, k)).strip() for k in ("domicilio", "representante_nombre", "email")}
    if limpio["representante_nombre"] and not re.fullmatch(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü' .-]{3,}", limpio["representante_nombre"]):
        return JSONResponse({"error": "Escribe el nombre del representante (solo letras).", "campo": "emp_representante_nombre"}, 422)
    if d.representante_rut.strip() and not rut.valido(d.representante_rut):
        return JSONResponse({"error": "Revisa el RUT del representante legal.", "campo": "emp_representante_rut"}, 422)
    if limpio["email"] and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]{2,}", limpio["email"]):
        return JSONResponse({"error": "Revisa el correo de la empresa.", "campo": "emp_email"}, 422)
    limpio["representante_rut"] = rut.normalizar(d.representante_rut) if d.representante_rut.strip() else ""
    with sesion() as s:
        e = _empresa_activa(s, u)
        # Cambia solo estas claves del sobre de la empresa. Si otro proceso cambió la fila entre leerla y guardarla,
        # el guardado lanza StaleDataError: no se captura (app/main.py responde 409) y nada se pisa.
        e.sellar(e.abrir() | limpio)
    return {"ok": True}


@router.get("/trabajadores/{trabajador_id}/contrato")
def contrato(trabajador_id: int, formato: str = "pdf", fecha: str = "", lugar: str = "",
             u: Usuario = Depends(cuentas.usuario_actual)):
    if formato not in ("pdf", "docx"):
        raise HTTPException(422, "Formato no disponible.")
    with sesion() as s:
        e, t = _propio(s, u, trabajador_id)
        f, emp = servicio.ficha(t), _empleador(e)
        try:
            fecha_c = date.fromisoformat(fecha).isoformat() if fecha else f["fecha_ingreso"]
        except ValueError:
            raise HTTPException(422, "Revisa la fecha del contrato.") from None
        try:
            bl = contratos.bloques(f, emp, fecha_c, lugar.strip()[:80] or emp.get("comuna") or "Santiago", _ingreso_minimo(s))
        except servicio.Invalido as x:
            return _invalido(x)
        _auditar(s, "contrato_generado", empresa=e.id, formato=formato)
    contenido, mime, ext = documentos.generar(bl, "Contrato de trabajo", formato)
    return _descarga(contenido, mime, f"contrato-{_slug(f)}.{ext}")


@router.get("/liquidacion/{trabajador_id}")
def liquidacion_pdf(trabajador_id: int, periodo: str, u: Usuario = Depends(cuentas.usuario_actual)):
    periodo = _periodo(periodo)
    with sesion() as s:
        e, t = _propio(s, u, trabajador_id, solo_activo=False)  # también la de quien ya fue dado de baja
        g = servicio.meses_guardados(s, e.id, periodo).get(t.id)
        if not g:
            raise HTTPException(422, "Todavía no calculas los sueldos de este mes. Ve al paso 2 y aprieta «Calcular sueldos».")
        f = servicio.ficha(t)
        d = liquidaciones.datos(f, g["liquidacion"], _empleador(e), periodo, parametros.obtener(s, periodo))
        _auditar(s, "liquidacion_generada", empresa=e.id)
    contenido, mime, _ = documentos.generar(liquidaciones.bloques(d), "Liquidación de sueldo", "pdf", compacto=True)
    return _descarga(contenido, mime, f"liquidacion-{_slug(f)}-{periodo}.pdf")


def _del_mes(s, u: Usuario, periodo: str):
    e = _empresa_activa(s, u)
    items = [(f, l) for _, f, l in servicio.liquidaciones(s, e.id, periodo)]
    if not items:
        raise HTTPException(422, "Todavía no calculas los sueldos de este mes. Ve al paso 2 y aprieta «Calcular sueldos».")
    return e, items


@router.get("/liquidaciones")
def liquidaciones_lote(periodo: str, u: Usuario = Depends(cuentas.usuario_actual)):
    """Todas las liquidaciones del mes en un PDF, una por hoja (para imprimir y hacer firmar)."""
    periodo = _periodo(periodo)
    with sesion() as s:
        e, items = _del_mes(s, u, periodo)
        bl = liquidaciones.lote(items, _empleador(e), periodo, parametros.obtener(s, periodo))
        _auditar(s, "liquidaciones_generadas", empresa=e.id, trabajadores=len(items))
    contenido, mime, _ = documentos.generar(bl, "Liquidaciones de sueldo", "pdf", compacto=True)
    return _descarga(contenido, mime, f"liquidaciones-{periodo}.pdf")


@router.get("/libro")
def libro_remuneraciones(periodo: str, formato: str = "pdf", u: Usuario = Depends(cuentas.usuario_actual)):
    if formato not in ("pdf", "csv"):
        raise HTTPException(422, "Formato no disponible.")
    periodo = _periodo(periodo)
    with sesion() as s:
        e, items = _del_mes(s, u, periodo)
        emp = _empleador(e)
        _auditar(s, "libro_remuneraciones", empresa=e.id, formato=formato)
    if formato == "csv":
        return _descarga(libro.planilla(items), "text/csv; charset=utf-8", f"libro-remuneraciones-{periodo}.csv")
    contenido, mime, _ = documentos.generar(libro.bloques(items, emp, periodo), "Libro de remuneraciones", "pdf",
                                            horizontal=True)
    return _descarga(contenido, mime, f"libro-remuneraciones-{periodo}.pdf")


def _finiquito(s, u: Usuario, trabajador_id: int, d: dict):
    e, t = _propio(s, u, trabajador_id)
    f = servicio.ficha(t)
    datos = finiquito.validar(d, f)
    anterior = servicio._periodo_anterior(datos["fecha_termino"][:7])
    disponibles = [p for p in parametros.periodos(s) if p <= anterior]
    if not disponibles:
        raise servicio.Invalido("f_fecha_termino", "Aún no hay indicadores previsionales para esa fecha.")
    # UF del último día del mes anterior al pago (art. 172); si ese mes aún no se publica, el último disponible
    return e, f, finiquito.calcular(f, datos, parametros.obtener(s, disponibles[0]))


@router.post("/trabajadores/{trabajador_id}/finiquito", dependencies=Escritura)
def calcular_finiquito(trabajador_id: int, d: dict = Body(...), u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        try:
            _, _, fin = _finiquito(s, u, trabajador_id, d)
        except servicio.Invalido as x:
            return _invalido(x)
    return fin.a_dict()


@router.post("/trabajadores/{trabajador_id}/finiquito/documento", dependencies=Escritura)
def documento_finiquito(trabajador_id: int, formato: str = "pdf", d: dict = Body(...),
                        u: Usuario = Depends(cuentas.usuario_actual)):
    if formato not in ("pdf", "docx"):
        raise HTTPException(422, "Formato no disponible.")
    with sesion() as s:
        try:
            e, f, fin = _finiquito(s, u, trabajador_id, d)
        except servicio.Invalido as x:
            return _invalido(x)
        emp = _empleador(e)
        _auditar(s, "finiquito_generado", empresa=e.id)  # sin la causal: describe al trabajador
    bl = finiquito.bloques(f, emp, fin, emp.get("comuna") or "Santiago", date.today().isoformat())
    contenido, mime, ext = documentos.generar(bl, "Finiquito", formato)
    return _descarga(contenido, mime, f"finiquito-{_slug(f)}.{ext}")


@router.get("/previred")
def archivo_previred(periodo: str, u: Usuario = Depends(cuentas.usuario_actual)):
    periodo = _periodo(periodo)
    with sesion() as s:
        e = _empresa_activa(s, u)
        items = [(f, l) for _, f, l in servicio.liquidaciones(s, e.id, periodo)]
        if not items:
            raise HTTPException(422, "Todavía no calculas los sueldos de este mes. Ve al paso 2 y aprieta «Calcular sueldos».")
        contenido = previred.archivo(items, periodo, servicio.config_empresa(s, e.id))
        rut_empresa = _empleador(e)["rut"]
        _auditar(s, "previred_generado", empresa=e.id, lineas=contenido.count(b"\r\n"))
    nombre = f"previred-{rut_empresa}-{periodo[5:]}{periodo[:4]}.txt"
    return Response(contenido, media_type="text/plain; charset=iso-8859-1", headers={
        "Content-Disposition": f'attachment; filename="{nombre}"', "Cache-Control": "no-store"})
