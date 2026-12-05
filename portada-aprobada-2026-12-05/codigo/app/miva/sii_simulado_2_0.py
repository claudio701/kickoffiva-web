"""Datos inventados y coherentes para el conector SIMULADO del SII (base de datos 2.0).

Todo sale de un azar con semilla fija (RUT de la empresa + lo pedido): la misma consulta da siempre la misma
respuesta, así las pruebas y la sincronización repetida no cambian nada. Los documentos del Registro salen del mismo
CSV que entrega `ConectorSimulado.descargar` (mismo tipo, folio, RUT y montos), así el detalle calza con el libro.
Los nombres de campo son los del SII donde se conocen (sección 2 de RECORRIDO-SII-2026-11-21.md: detFecAcuse,
detMntIVANoRec…); donde el SII no tiene un nombre de datos conocido (F29, giros, Mi SII) se usan los títulos de
las columnas de la pantalla. Ningún dato corresponde a una persona o empresa real: razones sociales «Simulado».
"""

from __future__ import annotations

import hashlib
import random
from datetime import date, timedelta

ESTADOS_DETALLE = ("REGISTRO", "PENDIENTE", "NO_INCLUIR", "RECLAMADO")


def azar(*partes) -> random.Random:
    return random.Random(int(hashlib.sha256("|".join(map(str, partes)).encode()).hexdigest()[:16], 16))


def _dv(numero: int) -> str:
    s, m = 0, 2
    for d in reversed(str(numero)):
        s += int(d) * m
        m = 2 if m == 7 else m + 1
    r = 11 - s % 11
    return "0" if r == 11 else "K" if r == 10 else str(r)


def rut_inventado(r: random.Random) -> tuple[int, str]:
    n = r.randint(60_000_000, 79_999_999)
    return n, _dv(n)


def _dmy(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def _fin_de_mes(periodo: str) -> date:
    a, m = map(int, periodo.split("-"))
    return (date(a + (m == 12), m % 12 + 1, 1) - timedelta(days=1))


def detalle_desde_lineas(rut_empresa: str, periodo: str, libro: str, lineas) -> list[dict]:
    """Documentos del Registro con los campos del SII, a partir de las líneas del CSV (app/miva/rcv.Linea)."""
    docs = []
    for i, l in enumerate(lineas):
        if l.folio == "TOTAL MES":
            continue
        r = azar(rut_empresa, periodo, libro, l.tipo_dte, l.folio)
        num, _, dv = (l.rut or "").partition("-")
        fecha = l.fecha or _fin_de_mes(periodo)
        recepcion = fecha + timedelta(days=r.randint(0, 2))
        d = {"detTipoDoc": l.tipo_dte, "detRutDoc": int(num) if num.isdigit() else None, "detDvDoc": dv or None,
             "detRznSoc": l.razon_social, "detNroDoc": int(l.folio) if l.folio.isdigit() else l.folio,
             "detFchDoc": _dmy(fecha), "detFecRecepcion": f"{_dmy(recepcion)} {r.randint(8, 19):02d}:{r.randint(0, 59):02d}:00",
             "detMntExe": abs(l.exento), "detMntNeto": abs(l.neto), "detMntIVA": abs(l.iva), "detMntTotal": abs(l.total),
             "detTipoTransaccion": 1, "detAnulado": None, "detMntOtrosImp": 0,
             "detMntIVANoRec": 0, "detMntCodNoRec": None, "detIVAUsoComun": 0, "detMntSinCredito": 0,
             "detMntActFijo": 0, "detMntIVAActFijo": 0, "detIVARetTotal": 0, "detIVARetParcial": 0,
             "detIVANoRetenido": 0, "detIVAPropio": 0, "detIVATerceros": 0, "detIVAFueraPlazo": 0,
             "detTipoDocRef": None, "detFolioDocRef": None, "detFecReclamado": None,
             "detEventoReceptor": None, "detEventoReceptorLeyenda": None}
        if libro == "compras":
            d["detFecAcuse"] = f"{_dmy(recepcion + timedelta(days=1))} 10:00:00"
            d["detEventoReceptor"], d["detEventoReceptorLeyenda"] = "ACD", "Acepta Contenido del Documento"
            if i == 0 and abs(l.neto) > 0:  # una compra del mes es de activo fijo (subconjunto del neto y del IVA)
                d["detMntActFijo"], d["detMntIVAActFijo"] = abs(l.neto), abs(l.iva)
        else:
            d["detFecAcuse"] = None
        if l.tipo_dte in (56, 61):  # notas: se refieren a una factura
            d["detTipoDocRef"], d["detFolioDocRef"] = 33, str(r.randint(1, 9999))
        docs.append(d)
    return docs


def detalle_fuera_del_registro(rut_empresa: str, periodo: str, estado: str) -> list[dict]:
    """0 a 2 compras inventadas en la vista PENDIENTE, NO_INCLUIR o RECLAMADO."""
    r = azar(rut_empresa, periodo, "compras", estado)
    docs = []
    for k in range(r.randint(0, 2)):
        num, dv = rut_inventado(r)
        neto = r.randint(10, 900) * 1000
        iva = round(neto * 0.19)
        fecha = _fin_de_mes(periodo) - timedelta(days=r.randint(0, 20))
        d = {"detTipoDoc": 33, "detRutDoc": num, "detDvDoc": dv, "detRznSoc": f"Proveedor Simulado {k + 1} SpA",
             "detNroDoc": r.randint(1000, 99999), "detFchDoc": _dmy(fecha),
             "detFecRecepcion": f"{_dmy(fecha + timedelta(days=1))} 09:30:00", "detFecAcuse": None,
             "detFecReclamado": None, "detMntExe": 0, "detMntNeto": neto, "detMntIVA": iva, "detMntTotal": neto + iva,
             "detTipoTransaccion": 1, "detMntIVANoRec": 0, "detIVAUsoComun": 0, "detAnulado": None,
             "detEventoReceptor": None, "detEventoReceptorLeyenda": None}
        if estado == "RECLAMADO":
            d["detFecReclamado"] = f"{_dmy(fecha + timedelta(days=3))} 12:00:00"
            d["detEventoReceptor"], d["detEventoReceptorLeyenda"] = "RCD", "Reclamo al Contenido del Documento"
        elif estado == "NO_INCLUIR":
            d["detFecAcuse"] = f"{_dmy(fecha + timedelta(days=2))} 11:00:00"
            d["detTipoTransaccion"] = 6  # compra que no corresponde al giro
            d["detMntIVANoRec"], d["detMntCodNoRec"], d["detMntIVA"] = iva, 2, 0
        docs.append(d)
    return docs


def resumen_desde_detalles(detalles: dict) -> dict:
    """Resumen por tipo de documento (nombres rsmn* de getResumen) armado desde los detalles de cada vista, así
    calza siempre con los documentos. `detalles[(libro, estado)] = [doc]`."""
    salida: dict = {"dcvFctProp": " 1,0000", "compras": {}, "ventas": {}}
    for (libro, estado), docs in detalles.items():
        por_tipo: dict[int, dict] = {}
        for d in docs:
            t = por_tipo.setdefault(d["detTipoDoc"], {"rsmnTipoDocInteger": d["detTipoDoc"], "rsmnTotDoc": 0,
                                                      "rsmnMntExe": 0, "rsmnMntNeto": 0, "rsmnMntIVA": 0,
                                                      "rsmnIVAUsoComun": 0, "rsmnMntIVANoRec": 0, "rsmnMntTotal": 0,
                                                      "rsmnLink": True})
            t["rsmnTotDoc"] += 1
            for a, b in (("rsmnMntExe", "detMntExe"), ("rsmnMntNeto", "detMntNeto"), ("rsmnMntIVA", "detMntIVA"),
                         ("rsmnIVAUsoComun", "detIVAUsoComun"), ("rsmnMntIVANoRec", "detMntIVANoRec"),
                         ("rsmnMntTotal", "detMntTotal")):
                t[a] += int(d.get(b) or 0)
        salida[libro][estado] = sorted(por_tipo.values(), key=lambda x: x["rsmnTipoDocInteger"])
    return salida


TEXTOS_F29 = {
    1: "Declaración sin observaciones.",
    2: "Declaración con observaciones, respecto a la información en las bases del SII y la proporcionada por ti y/o terceros.",
    3: "Declaración sin procesar por el SII.",
    4: "De acuerdo a la información en las bases del SII, debes presentar tu declaración de IVA (F29).",
    5: "Periodo sin declaración, haz clic para ingresar al formulario.",
}


def f29(rut_empresa: str, periodos: list[str]) -> list[dict]:
    salida = []
    for p in periodos:
        r = azar(rut_empresa, "f29", p)
        n = r.choices([1, 2, 3, 4, 5], weights=[6, 2, 1, 1, 1])[0]
        x = {"periodo": p, "estado": TEXTOS_F29[n], "varias_vigentes": False}
        if n in (1, 2, 3):
            fin = _fin_de_mes(p)
            x.update({"folio": str(r.randint(10**9, 10**10 - 1)), "vigencia": "Vigente", "pago": "Pagado",
                      "monto_observado": 0, "notificacion": "Sin notificación", "declaraciones_vigentes": 1,
                      "intentos": 1, "eventos": [{"fecha": (fin + timedelta(days=20)).isoformat(),
                                                  "descripcion": "Recepción de la declaración", "detalle": "Internet"}]})
        if n == 2:
            monto = r.randint(1, 500) * 1000
            x["monto_observado"] = monto
            x["observaciones"] = [{"observacion": "Simulada 01", "descripcion": "Diferencia simulada entre el IVA "
                                   "declarado y el registro de compras y ventas", "discrepancia": "1",
                                   "orientacion": "Revisar el registro de compras del período (texto simulado)"}]
            x["eventos"].append({"fecha": (_fin_de_mes(p) + timedelta(days=40)).isoformat(),
                                 "descripcion": "Cruce de IVA mensual", "detalle": "Con observaciones"})
        salida.append(x)
    return salida


def giros(rut_empresa: str, hoy: date | None = None) -> list[dict]:
    r = azar(rut_empresa, "giros")
    hoy = hoy or date(2026, 11, 1)
    salida = []
    for k in range(r.randint(0, 2)):
        emision = hoy - timedelta(days=r.randint(30, 400))
        pagado = r.random() < 0.4
        salida.append({"periodo": f"{emision:%Y-%m}", "folio": str(r.randint(10**8, 10**9 - 1)),
                       "formulario": "21", "formulario_asociado": "29", "fecha_emision": emision.isoformat(),
                       "fecha_vencimiento": (emision + timedelta(days=30)).isoformat(),
                       "estado": "Pagado" if pagado else "Pendiente", "moneda": "Pesos",
                       "saldo": 0 if pagado else r.randint(20, 900) * 1000})
    return salida


def anotaciones(rut_empresa: str) -> list[dict]:
    r = azar(rut_empresa, "anotaciones")
    if r.random() < 0.5:
        return []
    return [{"anotacion": "Anotación simulada por F29 no declarado", "cantidad": r.randint(1, 3),
             "fecha_activacion": (date(2026, 1, 1) + timedelta(days=r.randint(0, 300))).isoformat(),
             "descripcion": "Texto simulado: restringe el timbraje de documentos mientras esté vigente",
             "accion_requerida": "Texto simulado: presentar las declaraciones pendientes"}]


REQUISITOS = ("No tener atrasos en la declaración de IVA o Renta",
              "No tener denuncias o querellas por delito tributario",
              "No tener antecedentes o documentos tributarios por justificar",
              "Requisito simulado adicional")


def cumplimiento(rut_empresa: str) -> list[dict]:
    r = azar(rut_empresa, "cumplimiento")
    return [{"requisito": q, "estado": "Cumple" if r.random() < 0.8 else "No cumple", "periodo": "2026-2"}
            for q in REQUISITOS]


def contribuyente(rut_empresa: str) -> dict:
    r = azar(rut_empresa, "contribuyente")
    inicio = date(2015, 1, 1) + timedelta(days=r.randint(0, 3000))
    return {"razon_social": "Empresa Simulada SpA", "regimen": "Régimen Pro Pyme General (14D)",
            "categoria_tributaria": "Primera categoría", "fecha_constitucion": (inicio - timedelta(days=10)).isoformat(),
            "inicio_actividades": inicio.isoformat(),
            "actividades": [{"codigo": "479100", "descripcion": "Actividad simulada de venta al por menor",
                             "categoria": "1", "afecta_iva": True, "desde": inicio.isoformat()}],
            "sucursales": [{"codigo": str(r.randint(10**6, 10**7)), "tipo": "Casa matriz",
                            "direccion": "Dirección simulada 123, Comuna Simulada", "desde": inicio.isoformat()}],
            "caracteristicas": [{"descripcion": "Contabilidad simplificada (simulada)", "desde": inicio.isoformat()}]}


def empresas_autorizadas(rut_empresa: str) -> list[dict]:
    """La propia empresa más, a veces, otra inventada (nombres de getDcvEmpresasAutorizadas)."""
    num, _, dv = rut_empresa.partition("-")
    salida = [{"usrEmpRut": int(num) if num.isdigit() else num, "usrEmpDv": dv, "usrPrivilegios": ["CONSULTA"],
               "usrFechaDesautorizacion": None, "empFechaDesautorizacion": None,
               "razonSocONombreEmp": "Empresa Simulada SpA"}]
    r = azar(rut_empresa, "autorizadas")
    if r.random() < 0.5:
        n, d = rut_inventado(r)
        salida.append({"usrEmpRut": n, "usrEmpDv": d, "usrPrivilegios": ["CONSULTA"], "usrFechaDesautorizacion": None,
                       "empFechaDesautorizacion": None, "razonSocONombreEmp": "Otra Empresa Simulada Ltda"})
    return salida
