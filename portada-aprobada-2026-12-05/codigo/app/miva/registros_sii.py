"""Base de datos 2.0: limpia lo que entrega el conector del SII y lo guarda, cifrado, en las tablas nuevas.

Lo llama solo el trabajo del SII (app/miva/sincronizar_sii.py), dentro de la transacción que ya tiene tomada la
empresa (bloqueo de fila). Nada de esto escribe en el SII ni lo pide la persona: el cliente no sube nada.

Reglas:
- Ante la duda, no se guarda: un valor con forma rara se descarta (queda None), un registro sin lo mínimo se salta.
  Los textos van sin HTML, en una línea y cortos; los montos solo si son enteros; las fechas solo si se entienden.
- Todo va dentro del sobre de su fila (app/sobre.py). En claro, solo la huella para encontrar la fila.
- Volver a guardar lo mismo no vuelve a cifrar nada (se compara antes de sellar): la pasada diaria no cambia filas.
- Nada de lo que se registra (logs) trae contenido: ni RUT, ni folios, ni montos, ni textos del SII.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select

from .. import sobre
from ..modelos import Documento
from . import carga, rcv
from .modelo_registros_sii import (ESTADOS_F29, ESTADOS_FUERA_DEL_REGISTRO, AnotacionSii, ContribuyenteSii,
                                   CumplimientoSii, DeclaracionF29, DocumentoRcvEstado, EmpresaAutorizadaSii, GiroSii,
                                   ResumenRcv)

log = logging.getLogger("kickoffiva.sii")

# Tope de registros por lectura (un proveedor que manda miles no llena la base): el mismo de la carga del libro. Una lista
# más larga llega CORTADA y deja de ser una foto del SII: ver `_cortada`.
MAX_LISTA = rcv.MAX_FILAS
ESTADO_DE_VISTA = {"REGISTRO": "registro", "PENDIENTE": "pendiente", "NO_INCLUIR": "no_incluir",
                   "RECLAMADO": "reclamado"}


# ---------------------------------------------------------------- valores sueltos

def texto(v, largo: int = 200) -> str | None:
    if v is None or isinstance(v, (dict, list, bool)):
        return None
    t = re.sub(r"<[^>]*>", " ", str(v))
    t = re.sub(r"[\x00-\x1f\x7f]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:largo] or None


def entero(v) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str) and re.fullmatch(r"\s*-?\d{1,15}\s*", v):
        return int(v)
    return None


def fecha(v) -> date | None:
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    t = texto(v, 40)
    if not t:
        return None
    for formato in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(t[:10], formato).date()
        except ValueError:
            continue
    return None


# Justo después de la fecha («T» o espacios), hh:mm[:ss][.fracción] y, pegado o con espacios, «Z» o ±hh[[:]mm]. Anclada a la
# fecha: en «2026-10-05-03:00» (fecha sin hora con offset) el «03:00» es el offset, no una hora.
_HORA = re.compile(r"[T\s]*(\d{1,2}):(\d{2})(?::(\d{2}))?(?:[.,]\d+)?\s*(?:(Z)|([+-])(\d{2})(?::?(\d{2}))?)?(?![\w:])", re.I)


def fecha_hora(v) -> str | None:
    """«dd/mm/aaaa hh:mm:ss» o ISO -> «AAAA-MM-DD HH:MM:SS» (o solo la fecha si no trae hora).

    Todas las horas guardadas son de Chile continental (America/Santiago), que es la que entrega el SII: una hora sin
    zona se toma como hora de Chile, y una con «Z» u otro offset («2026-10-05T14:03:09Z», «…-05:00») se convierte a esa
    hora antes de guardarla (puede cambiar el día). Así nunca se mezclan horas UTC con horas de Chile: el plazo de 8
    días del acuse de recibo (Ley 19.983) se cuenta desde la recepción. Un offset que no se entiende (+25:00) deja solo
    la fecha: la hora no se guarda."""
    t = texto(v, 40)
    d = fecha(t)
    if d is None:
        return None
    m = _HORA.match(t[10:])
    if not m:
        return d.isoformat()
    h, mi, se = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    if h > 23 or mi > 59 or se > 59:
        return d.isoformat()
    if not (m.group(4) or m.group(5)):  # sin zona: ya es hora de Chile
        return f"{d.isoformat()} {h:02d}:{mi:02d}:{se:02d}"
    if m.group(4):
        zona = timezone.utc
    else:
        oh, om = int(m.group(6)), int(m.group(7) or 0)
        if oh > 14 or om > 59:
            return d.isoformat()
        zona = timezone((1 if m.group(5) == "+" else -1) * timedelta(hours=oh, minutes=om))
    chile = datetime(d.year, d.month, d.day, h, mi, se, tzinfo=zona).astimezone(ZoneInfo("America/Santiago"))
    return f"{chile:%Y-%m-%d %H:%M:%S}"


def periodo(v) -> str | None:
    m = re.fullmatch(r"(\d{4})-?(\d{2})", texto(v, 10) or "")
    return f"{m.group(1)}-{m.group(2)}" if m and 1 <= int(m.group(2)) <= 12 else None


def rut(numero, dv=None) -> str | None:
    """Une RUT y dígito del SII (detRutDoc + detDvDoc) como lo deja el lector del RCV: «76086428-5»."""
    if dv is None and isinstance(numero, str) and "-" in numero:
        numero, dv = numero.rsplit("-", 1)
    n = entero(re.sub(r"[.\s]", "", str(numero))) if numero is not None else None
    d = (texto(dv, 1) or "").upper()
    if n is None or n <= 0 or not re.fullmatch(r"[0-9K]", d):
        return None
    return f"{n}-{d}"


def booleano(v) -> bool | None:
    if isinstance(v, bool):
        return v
    t = (texto(v, 10) or "").lower()
    if t in ("s", "si", "sí", "true", "a", "1"):  # detAnulado viene como «A» cuando está anulado
        return True
    if t in ("n", "no", "false", "0"):
        return False
    return None


def _lista(v) -> list:
    return [x for x in v[:MAX_LISTA] if isinstance(x, dict)] if isinstance(v, list) else []


def _cortada(v, nombre: str) -> bool:
    """True si la lista trae más de MAX_LISTA elementos: `_lista` deja solo los primeros y lo que quedó fuera no se
    puede dar por «ya no viene». Quien reemplaza un conjunto («foto») no borra nada con una lista cortada. El aviso
    nombra la lectura y el tope, nunca un dato."""
    if not isinstance(v, list) or len(v) <= MAX_LISTA:
        return False
    log.warning("Lista del SII cortada en %s filas (%s): se guardan las que caben y no se borra lo que quedó fuera",
                MAX_LISTA, nombre)
    return True


def _sin_vacios(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}


# ---------------------------------------------------------------- documentos del RCV

def campos_2_0(d: dict) -> dict:
    """Los campos 2.0 de un documento del RCV (nombres del SII -> nombres del sobre), ya limpios."""
    otros = []
    tipo_imp, tasa = entero(d.get("detTpoImp")), texto(d.get("detTasaImp"), 12)
    if tipo_imp is not None:
        otros.append(_sin_vacios({"tipo": tipo_imp, "tasa": tasa}))
    return {
        "tipo_transaccion": entero(d.get("detTipoTransaccion")),
        "fecha_recepcion": fecha_hora(d.get("detFecRecepcion")),
        "fecha_acuse": fecha_hora(d.get("detFecAcuse")),
        "fecha_reclamo": fecha_hora(d.get("detFecReclamado")),
        "iva_no_recuperable": entero(d.get("detMntIVANoRec")),
        "codigo_iva_no_recuperable": entero(d.get("detMntCodNoRec")),
        "iva_uso_comun": entero(d.get("detIVAUsoComun")),
        "neto_activo_fijo": entero(d.get("detMntActFijo")),
        "iva_activo_fijo": entero(d.get("detMntIVAActFijo")),
        # PENDIENTE DE CONFIRMAR CON EL PROVEEDOR: nombre del total de otros impuestos (la pantalla del SII lo muestra
        # como «Total Otros Impuestos»; el modelo de la página no trae un nombre único)
        "otros_impuestos": entero(d.get("detMntOtrosImp")),
        "otros_impuestos_detalle": otros or None,
        "impuesto_sin_credito": entero(d.get("detMntSinCredito")),
        "iva_retenido_total": entero(d.get("detIVARetTotal")),
        "iva_retenido_parcial": entero(d.get("detIVARetParcial")),
        "iva_no_retenido": entero(d.get("detIVANoRetenido")),
        "iva_propio": entero(d.get("detIVAPropio")),
        "iva_terceros": entero(d.get("detIVATerceros")),
        "iva_fuera_plazo": entero(d.get("detIVAFueraPlazo")),
        "tipo_doc_referencia": entero(d.get("detTipoDocRef")),
        "folio_doc_referencia": texto(d.get("detFolioDocRef"), 20),
        "anulado": booleano(d.get("detAnulado")),
        "evento_receptor": texto(d.get("detEventoReceptor"), 10),
        "evento_receptor_leyenda": texto(d.get("detEventoReceptorLeyenda"), 120),
    }


CAMPOS_DOCUMENTO_2_0 = ("estado_rcv", *campos_2_0({}).keys())


def _clave_doc(tipo, folio, rut_) -> tuple:
    return carga._clave(tipo, str(folio) if folio is not None else "", rut_ or "")


def _cambiar(fila, cambios: dict) -> bool:
    """Sella solo si algo cambió (si no, la fila queda intacta: mismo sobre, misma versión)."""
    actual = fila.abrir()
    if all(actual.get(k) == v for k, v in sobre._normalizar(cambios).items()):
        return False
    fila.sellar(actual | cambios)
    return True


def completar_registro(s, empresa_id: int, periodo_: str, libro: str, detalle: list[dict]) -> int:
    """Agrega los campos 2.0 a los documentos del Registro ya cargados (tabla `documentos`), buscándolos por tipo,
    folio y RUT. No crea ni borra documentos: eso lo hace la carga del libro. Devuelve cuántos cambiaron."""
    _cortada(detalle, "detalle del Registro")  # no borra nada: los que no caben quedan sin completar, con aviso
    por_clave = {}
    for d in _lista(detalle):
        tipo, folio = entero(d.get("detTipoDoc")), texto(d.get("detNroDoc"), 20)
        if tipo is None or not folio:
            continue
        por_clave[_clave_doc(tipo, folio, rut(d.get("detRutDoc"), d.get("detDvDoc")))] = d
    if not por_clave:
        return 0
    cambiados = 0
    for doc in s.scalars(select(Documento).where(Documento.empresa_id == empresa_id,
                                                 Documento.particion_hash == carga.huella_particion(empresa_id, periodo_, libro))):
        if doc.periodo != periodo_ or doc.libro != libro:
            continue
        d = por_clave.get(_clave_doc(doc.tipo_dte, doc.folio, doc.rut))
        if d is None:
            continue
        # Solo lo que el SII trajo con valor: un campo vacío (o con forma rara, que queda en None) no se escribe. Con las
        # ~20 claves nulas el sobre del documento pasaba de 732 a 1.415 caracteres (el relleno salta de 512 a 1024 bytes)
        # y el cierre transfiere ese sobre por cada documento. Tampoco borra: lo que ya estaba guardado queda.
        cambios = {"estado_rcv": "registro", **_sin_vacios(campos_2_0(d))}
        if not doc.razon_social and texto(d.get("detRznSoc")):
            cambios["razon_social"] = texto(d.get("detRznSoc"))
        cambiados += _cambiar(doc, cambios)
    return cambiados


def huella_estado(empresa_id: int, periodo_: str, libro: str, estado: str) -> str:
    return sobre.huella("rcv_documentos_estado.particion", empresa_id, periodo_, libro, estado)


def guardar_fuera_del_registro(s, empresa_id: int, periodo_: str, libro: str, estado: str, detalle: list[dict]) -> int:
    """Actualiza los documentos de una vista sin borrar los ausentes de una lectura incierta.

    Una foto con más de MAX_LISTA documentos no se guarda y la vista queda como estaba (revisión de Codex de lo
    integrado, hallazgo 10): cortarla en el tope borraría documentos que siguen en esa vista en el SII."""
    if isinstance(detalle, list) and len(detalle) > MAX_LISTA:
        log.warning("Vista fuera del Registro con más de %s documentos: no se reemplaza la guardada", MAX_LISTA)
        return 0
    particion = huella_estado(empresa_id, periodo_, libro, estado)
    anteriores = {}
    for fila in s.scalars(select(DocumentoRcvEstado).where(DocumentoRcvEstado.empresa_id == empresa_id,
                                                           DocumentoRcvEstado.particion_hash == particion)):
        if (fila.periodo, fila.libro, fila.estado) == (periodo_, libro, estado):
            anteriores[_clave_doc(fila.tipo_dte, fila.folio, fila.rut)] = fila
    vistos = set()
    for d in _lista(detalle):
        tipo, folio = entero(d.get("detTipoDoc")), texto(d.get("detNroDoc"), 20)
        if tipo is None or not folio:
            continue
        r = rut(d.get("detRutDoc"), d.get("detDvDoc"))
        clave = _clave_doc(tipo, folio, r)
        if clave in vistos:
            continue
        vistos.add(clave)
        datos = {"periodo": periodo_, "libro": libro, "estado": estado, "tipo_dte": tipo, "folio": folio,
                 "fecha": fecha(d.get("detFchDoc")), "rut": r, "razon_social": texto(d.get("detRznSoc")),
                 "exento": entero(d.get("detMntExe")) or 0, "neto": entero(d.get("detMntNeto")) or 0,
                 "iva": entero(d.get("detMntIVA")) or 0, "total": entero(d.get("detMntTotal")) or 0,
                 **campos_2_0(d)}
        fila = anteriores.pop(clave, None)
        if fila is None:
            fila = DocumentoRcvEstado(empresa_id=empresa_id, particion_hash=particion)
            fila.sellar(datos)
            s.add(fila)
        else:
            cambios = {k: v for k, v in datos.items() if v is not None}
            for campo, origen in (("exento", "detMntExe"), ("neto", "detMntNeto"),
                                  ("iva", "detMntIVA"), ("total", "detMntTotal")):
                if entero(d.get(origen)) is None:
                    cambios.pop(campo, None)
            _cambiar(fila, cambios)
    s.flush()
    return len(vistos)


# ---------------------------------------------------------------- resumen y observados

def _fila_resumen(f: dict, libro: str) -> dict | None:
    tipo = entero(f.get("rsmnTipoDocInteger"))
    if tipo is None:
        return None
    return {"tipo_dte": tipo, "documentos": entero(f.get("rsmnTotDoc")) or 0, "exento": entero(f.get("rsmnMntExe")) or 0,
            "neto": entero(f.get("rsmnMntNeto")) or 0, "iva": entero(f.get("rsmnMntIVA")) or 0,
            "iva_uso_comun": entero(f.get("rsmnIVAUsoComun")) or 0,
            "iva_no_recuperable": entero(f.get("rsmnMntIVANoRec")) or 0, "total": entero(f.get("rsmnMntTotal")) or 0,
            "con_detalle": f.get("rsmnLink") is True}


def _documento_observado(d: dict) -> dict | None:
    tipo, folio = entero(d.get("detTipoDoc")), texto(d.get("detNroDoc"), 20)
    if tipo is None or not folio:
        return None
    return _sin_vacios({"tipo_dte": tipo, "tipo_transaccion": entero(d.get("detTipoTransaccion")),
                        "rut": rut(d.get("detRutDoc"), d.get("detDvDoc")), "razon_social": texto(d.get("detRznSoc")),
                        "folio": folio, "fecha": (fecha(d.get("detFchDoc")) or None) and fecha(d.get("detFchDoc")).isoformat(),
                        "fecha_recepcion": fecha_hora(d.get("detFecRecepcion")),
                        "fecha_acuse": fecha_hora(d.get("detFecAcuse")), "exento": entero(d.get("detMntExe")),
                        "neto": entero(d.get("detMntNeto")), "iva": entero(d.get("detMntIVA")),
                        "otros_impuestos": entero(d.get("detMntOtrosImp")),
                        "iva_no_recuperable": entero(d.get("detMntIVANoRec")), "total": entero(d.get("detMntTotal"))})


def factor_texto(v) -> str | None:
    from .conector_sii import factor_proporcionalidad

    f = factor_proporcionalidad(v) if v is not None else None
    return None if f is None else f"{f:.4f}"


def huella_periodo(tabla: str, empresa_id: int, periodo_: str) -> str:
    return sobre.huella(f"{tabla}.periodo", empresa_id, periodo_)


def observados_validos(observados: list | None, anteriores: list | None = None) -> list | None:
    """Una foto vacía, incompleta o ilegible no sustituye la anterior."""
    if not isinstance(observados, list) or not observados or len(observados) > MAX_LISTA:
        return None
    if any(not isinstance(d, dict) or _documento_observado(d) is None for d in observados):
        return None
    nuevos = [_documento_observado(d) for d in observados]
    for anterior in anteriores or []:
        if not isinstance(anterior, dict):
            return None
        clave = tuple(anterior.get(k) for k in ("tipo_dte", "folio", "rut"))
        if all(clave):
            actual = next((nuevo for nuevo in nuevos
                           if tuple(nuevo.get(k) for k in ("tipo_dte", "folio", "rut")) == clave), None)
            if actual is None or any(k not in actual for k in anterior):
                return None
        elif anterior not in nuevos:
            return None
    return observados


def guardar_resumen(s, empresa_id: int, periodo_: str, resumen: dict | None, observados: list | None) -> bool:
    """Una fila por período. `resumen` o `observados` en None = no llegaron esta vez: se conserva lo anterior."""
    observados_recibidos = observados
    observados = observados_validos(observados)
    cortada = _cortada(observados_recibidos, "observados")  # el aviso sale una sola vez
    if resumen is None and observados is None and not cortada:
        return False
    h = huella_periodo("rcv_resumenes", empresa_id, periodo_)
    fila = s.scalar(select(ResumenRcv).where(ResumenRcv.empresa_id == empresa_id, ResumenRcv.periodo_hash == h))
    datos = fila.abrir() if fila is not None else {"periodo": periodo_}
    if resumen is not None and isinstance(resumen, dict):
        for libro in ("compras", "ventas"):
            vistas = resumen.get(libro) if isinstance(resumen.get(libro), dict) else {}
            guardadas = dict(datos.get(libro) or {})
            for clave, vista in vistas.items():
                if clave not in ESTADO_DE_VISTA or not isinstance(vista, list) or not vista or len(vista) > MAX_LISTA:
                    continue
                campos = ("rsmnTipoDocInteger", "rsmnTotDoc", "rsmnMntExe", "rsmnMntNeto", "rsmnMntIVA", "rsmnMntTotal")
                opcionales = ("rsmnIVAUsoComun", "rsmnMntIVANoRec")
                if any(not isinstance(f, dict) or any(entero(f.get(c)) is None for c in campos)
                       or entero(f.get("rsmnTipoDocInteger")) <= 0 or entero(f.get("rsmnTotDoc")) < 0
                       or type(f.get("rsmnLink")) is not bool
                       or any(c in f and entero(f[c]) is None for c in opcionales) for f in vista):
                    continue
                nuevas = [_fila_resumen(f, libro) for f in vista]
                tipos = [f["tipo_dte"] for f in nuevas]
                estado = ESTADO_DE_VISTA[clave]
                previas = guardadas.get(estado) or []
                if len(tipos) != len(set(tipos)) or any(f.get("tipo_dte") not in tipos for f in previas):
                    continue
                por_tipo = {f["tipo_dte"]: f for f in nuevas}
                if any(entero(f.get("documentos")) is None
                       or por_tipo[f["tipo_dte"]]["documentos"] < entero(f["documentos"]) for f in previas):
                    continue
                guardadas[estado] = nuevas
            datos[libro] = guardadas
        factor = factor_texto(resumen.get("dcvFctProp"))
        if factor is not None:
            datos["factor_proporcionalidad"] = factor
        actualizacion = fecha_hora(resumen.get("fecha_actualizacion") or resumen.get("dcvFecActualizacion"))
        if actualizacion is not None:
            datos["fecha_actualizacion"] = actualizacion
    validos = observados_validos(observados_recibidos, datos.get("observados"))
    if validos is None and "observados" not in datos and cortada:
        validos = observados_recibidos  # cortada y sin ninguna guardada: se guardan los que caben (lote 3B)
    if validos is not None:
        datos["observados"] = [x for x in (_documento_observado(d) for d in _lista(validos)) if x]
    if fila is None:
        fila = ResumenRcv(empresa_id=empresa_id, periodo_hash=h)
        fila.sellar(datos)
        s.add(fila)
        return True
    return _cambiar(fila, datos)


# ---------------------------------------------------------------- F29

def _estado_f29(v) -> tuple[str | None, int | None]:
    n = entero(v)
    if n is not None:
        codigo = next((k for k, x in ESTADOS_F29.items() if x == n), None)
        return (codigo, n) if codigo else (None, None)
    t = (texto(v, 300) or "").lower()
    for clave, codigo in (("sin observaciones", "sin_observaciones"), ("con observaciones", "con_observaciones"),
                          ("sin procesar", "sin_procesar"), ("debes presentar", "debe_declarar"),
                          ("sin declaraci", "sin_declaracion")):
        if clave in t:
            return codigo, ESTADOS_F29[codigo]
    if t.replace(" ", "_") in ESTADOS_F29:
        return t.replace(" ", "_"), ESTADOS_F29[t.replace(" ", "_")]
    return None, None


def normalizar_f29(x: dict) -> dict | None:
    p = periodo(x.get("periodo"))
    codigo, numero = _estado_f29(x.get("estado"))
    if not codigo:
        # El detalle de la declaración trae su propio estado (`estado_detalle`; en la documentación del proveedor es
        # «Vigente», que no es uno de los 5 de la Consulta Integral). Solo se usa si el del mes no se reconoce.
        codigo, numero = _estado_f29(x.get("estado_detalle"))
    if not p or not codigo:
        return None
    return {"periodo": p, "estado": codigo, "estado_numero": numero, "varias_vigentes": x.get("varias_vigentes") is True,
            "folio": texto(x.get("folio"), 20), "vigencia": texto(x.get("vigencia"), 40), "pago": texto(x.get("pago"), 40),
            "monto_observado": entero(x.get("monto_observado")), "notificacion": texto(x.get("notificacion"), 80),
            "declaraciones_vigentes": entero(x.get("declaraciones_vigentes")), "intentos": entero(x.get("intentos")),
            "observaciones": [_sin_vacios({"observacion": texto(o.get("observacion"), 80),
                                           "descripcion": texto(o.get("descripcion"), 300),
                                           "discrepancia": texto(o.get("discrepancia"), 80),
                                           "orientacion": texto(o.get("orientacion"), 500)})
                              for o in _lista(x.get("observaciones"))][:50],
            "eventos": [_sin_vacios({"fecha": fecha_hora(e.get("fecha")), "descripcion": texto(e.get("descripcion")),
                                     "detalle": texto(e.get("detalle"), 300)}) for e in _lista(x.get("eventos"))][:100]}


def guardar_f29(s, empresa_id: int, lista: list | None) -> int:
    if lista is None:
        return 0
    n = 0
    for x in _lista(lista):
        datos = normalizar_f29(x)
        if datos is None:
            continue
        h = huella_periodo("f29_declaraciones", empresa_id, datos["periodo"])
        fila = s.scalar(select(DeclaracionF29).where(DeclaracionF29.empresa_id == empresa_id,
                                                     DeclaracionF29.periodo_hash == h))
        if fila is None:
            fila = DeclaracionF29(empresa_id=empresa_id, periodo_hash=h)
            fila.sellar(datos)
            s.add(fila)
            s.flush()
        else:
            anteriores = fila.abrir()
            cambios = {k: v for k, v in datos.items() if v is not None and k not in ("eventos", "observaciones")}
            if type(x.get("varias_vigentes")) is not bool:
                cambios.pop("varias_vigentes", None)
            otro_folio = datos.get("folio") and anteriores.get("folio") and datos["folio"] != anteriores["folio"]
            if otro_folio:
                cambios.pop("folio", None)
            for campo in ("eventos", "observaciones"):
                anteriores_lista = list(anteriores.get(campo) or [])
                recibidos = [] if otro_folio and campo == "eventos" else datos[campo]
                for dato in recibidos:
                    if dato and dato not in anteriores_lista:
                        anteriores_lista.append(dato)
                cambios[campo] = anteriores_lista
            _cambiar(fila, cambios)
        n += 1
    return n


# ---------------------------------------------------------------- giros, anotaciones, cumplimiento

def normalizar_giro(x: dict) -> dict | None:
    folio = texto(x.get("folio"), 30)
    if not folio:
        return None
    return {"periodo": periodo(x.get("periodo")), "folio": folio, "formulario": texto(x.get("formulario"), 10),
            "formulario_asociado": texto(x.get("formulario_asociado"), 10), "fecha_emision": fecha(x.get("fecha_emision")),
            "fecha_vencimiento": fecha(x.get("fecha_vencimiento")), "estado": texto(x.get("estado"), 40),
            "moneda": texto(x.get("moneda"), 20), "saldo": entero(x.get("saldo"))}


def guardar_giros(s, empresa_id: int, lista: list | None) -> int:
    """Se agregan y actualizan por folio. Un giro que deja de venir NO se borra: el SII busca por año o período y
    una respuesta parcial no prueba que el giro ya no exista (se conserva su último estado conocido)."""
    if lista is None:
        return 0
    n = 0
    for x in _lista(lista):
        datos = normalizar_giro(x)
        if datos is None:
            continue
        h = sobre.huella("giros_sii.folio", empresa_id, datos["folio"])
        fila = s.scalar(select(GiroSii).where(GiroSii.empresa_id == empresa_id, GiroSii.folio_hash == h))
        if fila is None:
            fila = GiroSii(empresa_id=empresa_id, folio_hash=h)
            fila.sellar(datos)
            s.add(fila)
            s.flush()
        else:
            _cambiar(fila, {k: v for k, v in datos.items() if v is not None})
        n += 1
    return n


def _foto(s, Modelo, columna: str, empresa_id: int, filas: list[tuple[str, dict]],
          conservar_ausentes: bool = False) -> int:
    """Reemplaza el conjunto: actualiza por huella, agrega lo nuevo y borra lo que ya no viene. Con
    `conservar_ausentes=True` (lista sin prueba de completitud) agrega y actualiza, pero no borra nada."""
    anteriores = {getattr(f, columna): f for f in s.scalars(select(Modelo).where(Modelo.empresa_id == empresa_id))}
    vistos = set()
    for h, datos in filas:
        if h in vistos:
            continue
        vistos.add(h)
        fila = anteriores.pop(h, None)
        if fila is None:
            fila = Modelo(empresa_id=empresa_id, **{columna: h})
            fila.sellar(datos)
            s.add(fila)
        else:
            if conservar_ausentes:
                anterior = fila.abrir()
                if anterior.get("lectura_propia") is True:
                    datos = {k: (v if v else anterior.get(k, v)) for k, v in datos.items()}
            _cambiar(fila, datos)
    if not conservar_ausentes:
        for fila in anteriores.values():
            s.delete(fila)
    s.flush()
    return len(vistos)


def _actualizar_sin_purgar(s, Modelo, columna: str, empresa_id: int, filas: list[tuple[str, dict]]) -> int:
    """Una lista sin prueba de completitud no permite borrar las filas que no llegaron."""
    vistos = set()
    for h, datos in filas:
        if h in vistos:
            continue
        vistos.add(h)
        fila = s.scalar(select(Modelo).where(Modelo.empresa_id == empresa_id, getattr(Modelo, columna) == h))
        if fila is None:
            fila = Modelo(empresa_id=empresa_id, **{columna: h})
            fila.sellar(datos)
            s.add(fila)
        else:
            _cambiar(fila, {k: v for k, v in datos.items() if v is not None})
    s.flush()
    return len(vistos)


def normalizar_anotacion(x: dict) -> dict | None:
    nombre = texto(x.get("anotacion"), 200)
    if not nombre:
        return None
    return {"anotacion": nombre, "cantidad": entero(x.get("cantidad")), "fecha_activacion": fecha(x.get("fecha_activacion")),
            "descripcion": texto(x.get("descripcion"), 1000), "accion_requerida": texto(x.get("accion_requerida"), 500)}


def guardar_anotaciones(s, empresa_id: int, lista: list | None) -> int:
    if not isinstance(lista, list) or not lista or len(lista) > MAX_LISTA:
        _cortada(lista, "anotaciones")  # aviso del 3B si vino cortada: no se guarda ni se borra nada
        return 0
    filas = []
    for x in _lista(lista):
        d = normalizar_anotacion(x)
        if d:
            clave = sobre.huella("anotaciones_sii.clave", empresa_id, d["anotacion"],
                                 d["fecha_activacion"].isoformat() if d["fecha_activacion"] else "")
            filas.append((clave, d))
    return _actualizar_sin_purgar(s, AnotacionSii, "clave_hash", empresa_id, filas)


def normalizar_cumplimiento(x: dict) -> dict | None:
    req = texto(x.get("requisito"), 300)
    if not req:
        return None
    return {"requisito": req, "estado": texto(x.get("estado"), 60), "periodo": texto(x.get("periodo"), 20)}


def guardar_cumplimiento(s, empresa_id: int, lista: list | None) -> int:
    if not isinstance(lista, list) or not lista or len(lista) > MAX_LISTA:
        _cortada(lista, "cumplimiento")  # aviso del 3B si vino cortada: no se guarda ni se borra nada
        return 0
    filas = []
    for x in _lista(lista):
        d = normalizar_cumplimiento(x)
        if d:
            filas.append((sobre.huella("cumplimiento_sii.clave", empresa_id, d["requisito"], d["periodo"] or ""), d))
    return _actualizar_sin_purgar(s, CumplimientoSii, "clave_hash", empresa_id, filas)


# ---------------------------------------------------------------- contribuyente y empresas autorizadas

def normalizar_contribuyente(x: dict) -> dict | None:
    if not isinstance(x, dict):
        return None
    actividades = [_sin_vacios({"codigo": texto(a.get("codigo"), 10), "descripcion": texto(a.get("descripcion")),
                                "categoria": texto(a.get("categoria"), 20), "afecta_iva": booleano(a.get("afecta_iva")),
                                "desde": (fecha(a.get("desde")) or None) and fecha(a.get("desde")).isoformat()})
                   for a in _lista(x.get("actividades"))]
    sucursales = [_sin_vacios({"codigo": texto(a.get("codigo"), 20), "tipo": texto(a.get("tipo"), 60),
                               "direccion": texto(a.get("direccion"), 300),
                               "desde": (fecha(a.get("desde")) or None) and fecha(a.get("desde")).isoformat()})
                  for a in _lista(x.get("sucursales"))]
    caracteristicas = [_sin_vacios({"descripcion": texto(a.get("descripcion")),
                                    "desde": (fecha(a.get("desde")) or None) and fecha(a.get("desde")).isoformat()})
                       for a in _lista(x.get("caracteristicas"))]
    datos = {"razon_social": texto(x.get("razon_social")), "regimen": texto(x.get("regimen")),
             "categoria_tributaria": texto(x.get("categoria_tributaria"), 60),
             "fecha_constitucion": fecha(x.get("fecha_constitucion")), "inicio_actividades": fecha(x.get("inicio_actividades")),
             "actividades": [a for a in actividades if a.get("codigo")][:100],
             "sucursales": [a for a in sucursales if a][:200], "caracteristicas": [a for a in caracteristicas if a][:50]}
    if not any(v for v in datos.values()):
        return None
    return datos


def guardar_contribuyente(s, empresa_id: int, x: dict | None) -> bool:
    if x is None:
        return False
    datos = normalizar_contribuyente(x)
    if datos is None:
        return False
    fila = s.scalar(select(ContribuyenteSii).where(ContribuyenteSii.empresa_id == empresa_id))
    if fila is None:
        fila = ContribuyenteSii(empresa_id=empresa_id)
        fila.sellar(datos)
        s.add(fila)
        return True
    anteriores = fila.abrir()
    cambios = {k: v for k, v in datos.items() if v is not None and k not in ("actividades", "sucursales", "caracteristicas")}
    for nombre, clave in (("actividades", "codigo"), ("sucursales", "codigo"), ("caracteristicas", "descripcion")):
        lista = list(anteriores.get(nombre) or [])
        por_clave = {d.get(clave): i for i, d in enumerate(lista) if isinstance(d, dict) and d.get(clave)}
        for nuevo in datos[nombre]:
            identidad = nuevo.get(clave)
            if identidad and identidad in por_clave:
                indice = por_clave[identidad]
                lista[indice] = {**lista[indice], **nuevo}
            elif nuevo not in lista:
                if identidad:
                    por_clave[identidad] = len(lista)
                lista.append(nuevo)
        cambios[nombre] = lista
    return _cambiar(fila, cambios)


def normalizar_autorizada(x: dict) -> dict | None:
    r = rut(x.get("usrEmpRut"), x.get("usrEmpDv")) or rut(x.get("usrEmpRutDv"))
    if not r:
        return None
    priv = x.get("usrPrivilegios")
    privilegios = [texto(p, 40) for p in (priv if isinstance(priv, list) else [priv]) if texto(p, 40)][:20]
    return {"rut": r, "razon_social": texto(x.get("razonSocONombreEmp")), "privilegios": privilegios,
            "desautorizado_usuario": fecha(x.get("usrFechaDesautorizacion")),
            "desautorizada_empresa": fecha(x.get("empFechaDesautorizacion"))}


def guardar_autorizadas(s, empresa_id: int, lista: list | None, propia: bool) -> int:
    """Solo con la clave del propio contribuyente. Con cualquier otra vía (el Mandatario Digital de Kickoff) la
    lista traería empresas de OTROS clientes: solo se purgan las filas sin procedencia acreditada."""
    if not propia:
        sanear_autorizadas(s, empresa_id)
        return 0
    if not isinstance(lista, list) or not lista or len(lista) > MAX_LISTA:
        _cortada(lista, "empresas autorizadas")  # aviso del 3B si vino cortada: no se guarda ni se borra nada
        return 0
    filas = []
    for x in lista:
        if not isinstance(x, dict):
            return 0
        d = normalizar_autorizada(x)
        if not d:
            return 0
        d["lectura_propia"] = True
        filas.append((sobre.huella("empresas_autorizadas_sii.rut", empresa_id, d["rut"]), d))
    return _foto(s, EmpresaAutorizadaSii, "rut_hash", empresa_id, filas, conservar_ausentes=True)


def sanear_autorizadas(s, empresa_id: int | None = None) -> int:
    """Elimina filas históricas, incluso de empresas desconectadas. Respeta una revalidación concurrente."""
    tabla = EmpresaAutorizadaSii
    borradas = 0
    consulta = select(tabla).order_by(tabla.id)
    if empresa_id is not None:
        consulta = consulta.where(tabla.empresa_id == empresa_id)
    for fila in s.scalars(consulta.execution_options(yield_per=200)):
        if fila.abrir().get("lectura_propia") is not True:
            r = s.execute(delete(tabla).where(tabla.id == fila.id, tabla.version == fila.version)
                          .execution_options(synchronize_session=False))
            borradas += r.rowcount
    return borradas


# ---------------------------------------------------------------- lectura (para pantallas y soporte)

def leer(s, empresa_id: int) -> dict:
    """Todo lo guardado de una empresa, abierto (solo para quien ya tiene permiso sobre la empresa)."""
    def todas(Modelo):
        return [f.abrir() for f in s.scalars(select(Modelo).where(Modelo.empresa_id == empresa_id).order_by(Modelo.id))]

    contribuyente = s.scalar(select(ContribuyenteSii).where(ContribuyenteSii.empresa_id == empresa_id))
    autorizadas = [d for d in todas(EmpresaAutorizadaSii) if d.pop("lectura_propia", False) is True]
    return {"fuera_del_registro": todas(DocumentoRcvEstado), "resumenes": todas(ResumenRcv), "f29": todas(DeclaracionF29),
            "giros": todas(GiroSii), "anotaciones": todas(AnotacionSii), "cumplimiento": todas(CumplimientoSii),
            "contribuyente": contribuyente.abrir() if contribuyente else None,
            "empresas_autorizadas": autorizadas}


# Modelos que se encuentran por período y la tabla con la que se calcula su huella (huella_periodo).
_TABLA_DE_PERIODO = {ResumenRcv: "rcv_resumenes", DeclaracionF29: "f29_declaraciones"}
MAX_PERIODOS = 60  # un IN con más huellas que 5 años de meses no es una pantalla: se rechaza en vez de cortar en silencio
TAMANO_PAGINA = 50
MAX_TAMANO_PAGINA = 200


def _huellas_de_periodos(empresa_id: int, modelo, periodos: list[str], libro: str, estado: str | None):
    """(nombre de la columna de huella, huellas de esos períodos) para el modelo pedido."""
    if modelo is DocumentoRcvEstado:
        if libro not in ("compras", "ventas"):
            raise ValueError("leer_periodos: libro compras o ventas.")
        if estado is not None and estado not in ESTADOS_FUERA_DEL_REGISTRO:
            raise ValueError("leer_periodos: estado pendiente, no_incluir o reclamado (el Registro vive en `documentos`).")
        estados = (estado,) if estado else ESTADOS_FUERA_DEL_REGISTRO
        return "particion_hash", [huella_estado(empresa_id, p, libro, e) for p in periodos for e in estados]
    tabla = _TABLA_DE_PERIODO.get(modelo)
    if tabla is None:
        raise ValueError("leer_periodos: ese modelo no se busca por período.")
    return "periodo_hash", [huella_periodo(tabla, empresa_id, p) for p in periodos]


def leer_periodos(s, empresa_id: int, modelo, periodos: list, pagina: int = 1, tamano: int = TAMANO_PAGINA, *,
                  libro: str = "compras", estado: str | None = None) -> dict:
    """Lo guardado de una empresa en varios períodos a la vez, paginado, con UNA consulta de conteo y UNA de la página
    (un IN de huellas: la cantidad de períodos no multiplica las consultas). Sirve para ResumenRcv, DeclaracionF29 y
    DocumentoRcvEstado; en este último, `estado` (pendiente, no_incluir o reclamado) elige la vista y, si falta, trae las
    tres; `libro` es «compras» salvo que se pida otro.

    `periodos`: los que no se entienden («2026-13», «ayer») o se repiten se descartan; más de MAX_PERIODOS se rechaza.
    `pagina` parte en 1 y `tamano` va entre 1 y MAX_TAMANO_PAGINA (se ajustan, no fallan): lo que se aplicó vuelve en la
    respuesta. El orden es el de inserción (el período vive dentro del sobre, no se puede ordenar por él en SQL).
    Devuelve {filas: [sobre abierto], total, pagina, tamano, paginas}. Solo para quien ya tiene permiso sobre la empresa."""
    pagina = max(1, pagina if isinstance(pagina, int) else 1)
    tamano = min(MAX_TAMANO_PAGINA, max(1, tamano if isinstance(tamano, int) else TAMANO_PAGINA))
    limpios = list(dict.fromkeys(p for p in (periodo(x) for x in periodos) if p))
    if len(limpios) > MAX_PERIODOS:
        raise ValueError(f"leer_periodos: más de {MAX_PERIODOS} períodos.")
    columna, huellas = _huellas_de_periodos(empresa_id, modelo, limpios, libro, estado)
    if not huellas:
        return {"filas": [], "total": 0, "pagina": pagina, "tamano": tamano, "paginas": 0}
    donde = (modelo.empresa_id == empresa_id, getattr(modelo, columna).in_(huellas))
    total = s.scalar(select(func.count()).select_from(modelo).where(*donde)) or 0
    desde = (pagina - 1) * tamano
    # Una página más allá del final no se consulta: ahorra la segunda consulta y evita un OFFSET enorme (la página viene de
    # la URL; un número gigante no cabe en el entero de la base de datos y terminaría en un error 500).
    filas = [] if desde >= total else s.scalars(
        select(modelo).where(*donde).order_by(modelo.id).limit(tamano).offset(desde))
    return {"filas": [f.abrir() for f in filas], "total": total, "pagina": pagina, "tamano": tamano,
            "paginas": -(-total // tamano)}
