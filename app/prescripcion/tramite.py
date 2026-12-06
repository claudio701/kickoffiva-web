"""Tramitación de las deudas prescritas: la bandeja del abogado de Kickoff.

Todo queda automatizado menos lo que la ley reserva a una persona: el abogado revisa la pauta, aprueba y presenta.
- Al guardar un diagnóstico con deudas prescritas se crea una causa por cada escrito que corresponde.
- Cada causa trae su pauta (lo que el abogado debe verificar) y su plazo: legal cuando lo hay, o de seguimiento.
- Al cambiar de estado se avisa al cliente por correo; el abogado recibe un resumen diario.
- Seguimientos automáticos: si Tesorería rechaza, se abre la demanda contra el Fisco; si la autopista o la cobranza no
  responde la carta en 15 días, se abre el reclamo ante el Sernac.

Plazos legales usados (biblioteca local):
- Oposición en el cobro de Tesorería: 10 días hábiles desde el requerimiento (CT art. 176), sin sábados, domingos ni
  festivos (CT art. 10).
- Oposición en el juicio ejecutivo civil: 8 días desde el requerimiento (CPC art. 459). Se cuentan corridos, la
  lectura más corta: el abogado confirma el cómputo exacto con la fecha real del requerimiento.

Todo lo de una causa que describe a la persona o a su deuda va dentro de su sobre (app/prescripcion/modelo.py). El
abogado, el cliente y la tarea diaria escriben ese mismo sobre: si la causa cambió entre leerla y guardarla, guardar
lanza StaleDataError y no pisa nada (la web responde 409; la tarea diaria vuelve a leer y reintenta una vez). Por
eso los correos de un cambio salen después de confirmarlo (avisos_diferidos).

Tarea diaria (Cloud Scheduler -> Cloud Run Job):
    python -m app.prescripcion.tramite diario
"""

from __future__ import annotations

import contextvars
import logging
import os
import sys
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm.exc import StaleDataError

from .. import correo
from . import calculo, escritos
from .modelo import CausaPrescripcion, DiagnosticoPrescripcion

log = logging.getLogger("kickoffiva.prescripcion")

ESTADOS = {
    "por_revisar": "En revisión del abogado",
    "observada": "El abogado necesita algo de ti",
    "aprobada": "Aprobada: lista para presentar",
    "presentada": "Presentada",
    "acogida": "Acogida: ¡prescripción declarada!",
    "rechazada": "Rechazada",
    "cerrada": "Cerrada",
}
ABIERTOS = ("por_revisar", "observada", "aprobada", "presentada")
SEGUIMIENTO_DIAS = 30
ESPERA_CARTA_DIAS = 15
SILENCIO_TGR_DIAS = 120  # CT art. 197 bis inc. 4: sin resolución notificada en 120 días, se entiende rechazada

NOMBRE_DOC = {
    (calculo.TESORERIA, ""): "Solicitud de prescripción a Tesorería",
    (calculo.TESORERIA, "excepcion"): "Excepción de prescripción ante Tesorería",
    (calculo.TESORERIA, "judicial"): "Demanda de prescripción contra el Fisco",
    (calculo.JPL, ""): "Solicitud de prescripción al Juzgado de Policía Local",
    (calculo.CONSUMO, ""): "Demanda de prescripción extintiva",
    (calculo.CONSUMO, "excepcion"): "Excepción de prescripción en el juicio ejecutivo",
    **{(calculo.AUTOPISTA, k): v for k, v in escritos.DOCUMENTOS_AUTOPISTA.items()},
}


def hoy() -> date:
    return datetime.now(ZoneInfo("America/Santiago")).date()


# Quién recibe cada causa nueva, por tipo de deuda. Las de Tesorería van a Tomás Benavente (revisa, firma y presenta)
# y a Javier Vargas (litiga). Se cambia sin tocar el código con RESPONSABLES_<TIPO>, p. ej. RESPONSABLES_TESORERIA.
RESPONSABLES = {
    calculo.TESORERIA: ["tbenavente@kickoff.cl", "jvargas@kickoff.cl"],
}


def _lista(valor: str) -> list[str]:
    return [x.strip().lower() for x in valor.split(",") if x.strip()]


def responsables(categoria: str) -> list[str]:
    """A quién se avisa de una causa nueva: los responsables del tipo de deuda o, si no hay, todos los abogados."""
    propios = _lista(os.environ.get(f"RESPONSABLES_{categoria.upper()}", "")) or RESPONSABLES.get(categoria, [])
    return propios or _lista(os.environ.get("ABOGADOS_KICKOFF", ""))


def abogados() -> list[str]:
    """Correos con acceso a la bandeja: ABOGADOS_KICKOFF (separados por coma) más los responsables de cada tipo."""
    todos = _lista(os.environ.get("ABOGADOS_KICKOFF", ""))
    for cat in (calculo.TESORERIA, calculo.JPL, calculo.CONSUMO, calculo.AUTOPISTA):
        todos += [x for x in responsables(cat) if x not in todos]
    return todos


# ---------------------------------------------------------------- correos después de confirmar

class Avisos:
    """Correos de una transacción. Mientras se aplica el cambio solo se anotan, con el destinatario y el texto ya
    armados; salen con enviar(), cuando la transacción ya se confirmó. Si guardar falla (por ejemplo, otro proceso
    cambió la causa y la web responde 409) no sale ninguno: nadie recibe el aviso de un cambio que no quedó."""

    def __init__(self) -> None:
        self._pendientes: list = []

    def __len__(self) -> int:
        return len(self._pendientes)

    def anotar(self, envio) -> None:
        self._pendientes.append(envio)

    def enviar(self) -> None:
        """Envía lo anotado, en orden. El cambio ya está guardado: un correo que falla se registra (sin su
        contenido) y no detiene a los demás ni deshace nada."""
        pendientes, self._pendientes = self._pendientes, []
        for envio in pendientes:
            try:
                envio()
            except Exception as e:
                log.error("Un aviso de prescripción no salió (%s)", type(e).__name__)


_avisos: contextvars.ContextVar[Avisos | None] = contextvars.ContextVar("avisos_prescripcion", default=None)


@contextmanager
def avisos_diferidos():
    """Dentro del bloque, a_abogados() y avisar_cliente() anotan el correo en vez de enviarlo:

        with tramite.avisos_diferidos() as avisos:
            with sesion() as s:
                ...            # leer la causa y aplicar la transición
        avisos.enviar()        # la transacción ya se confirmó

    Fuera de un bloque así los avisos salen al momento."""
    buzon = Avisos()
    ficha = _avisos.set(buzon)
    try:
        yield buzon
    finally:
        _avisos.reset(ficha)


def _despachar(envio) -> None:
    buzon = _avisos.get()
    if buzon is None:
        envio()
    else:
        buzon.anotar(envio)


def a_abogados(categoria: str, asunto: str, texto: str) -> None:
    """Correo a los responsables del tipo de deuda. En desarrollo no sale (el .env local puede tener la llave de Resend):
    sólo en producción o con AVISAR_ABOGADOS=1."""
    from ..config import config

    destinatarios = responsables(categoria)
    if not (config.produccion or os.environ.get("AVISAR_ABOGADOS") == "1"):
        log.info("[desarrollo] aviso a los abogados NO enviado (%d destinatarios)", len(destinatarios))
        return

    def envio() -> None:
        for a in destinatarios:
            try:
                correo.enviar(a, asunto, texto)
            except correo.CorreoNoEnviado:
                log.warning("No se pudo enviar un aviso al abogado")

    _despachar(envio)


def avisar_abogados(c: "CausaPrescripcion") -> None:
    """Correo inmediato al responsable cuando entra una causa. Sin datos del cliente: el detalle se ve en la bandeja."""
    a_abogados(c.categoria, f"{'URGENTE · ' if c.urgente else ''}Nueva causa N° {c.id} · {nombre(c)}",
               f"Entró la causa N° {c.id}: {nombre(c)}.\n"
               f"{'URGENTE · ' if c.urgente else ''}Plazo: {calculo.fmt(c.plazo)} · {c.plazo_motivo}\n\n"
               "Revísala en la bandeja: https://www.kickoffiva.cl/abogado")

def sumar_habiles(d: date, n: int) -> date:
    while n:
        d += timedelta(days=1)
        if calculo.es_habil(d):
            n -= 1
    return d


# ---------------------------------------------------------------- pauta de revisión

_COMUNES = [
    ("identidad", "Nombre y RUT del cliente coinciden con su cédula de identidad."),
    ("fechas", "Cada fecha del cálculo está verificada contra el documento original."),
    ("sin_interrupcion", "Le pregunté al cliente: no hubo pagos, convenios ni demandas que no haya informado."),
]
_PAUTA = {
    (calculo.TESORERIA, ""): [("certificado", "Certificado de deuda de la TGR con menos de 30 días."),
                              ("sin_convenio", "En tgr.cl no hay convenio de pago vigente por estas deudas."),
                              ("sin_cobranza", "Tesorería no ha iniciado cobranza administrativa ni judicial (requisito del CT art. 197 bis).")],
    (calculo.TESORERIA, "excepcion"): [("plazo", "La oposición se presenta dentro de 10 días hábiles desde el requerimiento (CT art. 176)."),
                                       ("requerimiento", "Tengo la copia del requerimiento de pago con su fecha.")],
    (calculo.TESORERIA, "judicial"): [("rechazo", "Tengo la resolución de Tesorería que rechazó la solicitud."),
                                      ("patrocinio", "Escrito con patrocinio y poder, listo para firmar con firma electrónica."),
                                      ("datos", "Completé los datos marcados [●]: profesión u oficio del cliente y representación del Fisco.")],
    (calculo.JPL, ""): [("registro_civil", "Certificado de multas impagas del Registro Civil con la fecha de anotación."),
                        ("juzgado", "Juzgado y rol de cada multa correctos.")],
    (calculo.CONSUMO, ""): [("cuantia", "Definí el procedimiento por la cuantía: entre 10 y 500 UTM es menor cuantía (CPC art. 698)."),
                            ("titulo", "Tengo el contrato o pagaré y la fecha de la primera cuota impaga."),
                            ("ojv", "Revisé en la Oficina Judicial Virtual que no haya demandas por esta deuda.")],
    (calculo.CONSUMO, "excepcion"): [("plazo", "La oposición se presenta dentro del plazo del CPC art. 459 desde el requerimiento."),
                                     ("rol", "Tengo el rol de la causa y la fecha del requerimiento.")],
    (calculo.AUTOPISTA, "carta"): [("boletas", "Revisé las boletas y su vencimiento."),
                                   ("destinatario", "Tengo el correo o la dirección de la autopista o la cobranza.")],
    (calculo.AUTOPISTA, "sernac"): [("sin_respuesta", "La carta se envió y no hubo respuesta o siguieron cobrando."),
                                    ("adjuntos", "El cliente tiene la carta enviada y los mensajes de cobranza para adjuntar.")],
    (calculo.AUTOPISTA, "excepcion"): [("comparendo", "Conozco la fecha del comparendo en el Juzgado de Policía Local."),
                                       ("boletas", "Tengo las boletas cobradas en la demanda.")],
    (calculo.AUTOPISTA, "multas"): [("registro_civil", "Certificado de multas impagas del Registro Civil con la fecha de anotación."),
                                    ("juzgado", "Juzgado correcto para cada multa.")],
}


def pauta(categoria: str, documento: str) -> list[dict]:
    items = _COMUNES + _PAUTA.get((categoria, documento), []) + [("escrito", "Leí el escrito completo y está listo para firmar.")]
    return [{"id": i, "texto": t, "ok": False} for i, t in items]


# ---------------------------------------------------------------- creación automática

def documentos_de(categoria: str, rs: list[calculo.Resultado]) -> list[str]:
    """Qué escritos corresponden a un diagnóstico. Sólo las deudas prescritas generan causas."""
    prescritas = [r for r in rs if r.prescrita or r.estado == "parcial"]
    if not prescritas:
        return []
    if categoria == calculo.AUTOPISTA:
        peajes = [r for r in prescritas if r.categoria == calculo.AUTOPISTA]
        docs = []
        if any(r.via == "excepcion" for r in peajes):
            docs.append("excepcion")
        if any(r.via != "excepcion" for r in peajes):
            docs.append("carta")
        if any(r.categoria == calculo.JPL for r in prescritas):
            docs.append("multas")
        return docs
    if categoria == calculo.TESORERIA:
        # las deudas ya cobradas judicialmente van en la excepción; el resto, juntas en una sola solicitud (CT art. 197 bis)
        docs = ["excepcion"] if any(r.via == "excepcion" for r in prescritas) else []
        return docs + ([""] if any(r.via != "excepcion" for r in prescritas) else [])
    if categoria == calculo.CONSUMO and any(r.via == "excepcion" for r in prescritas):
        return ["excepcion"]
    return [""]


def _plazo_inicial(categoria: str, documento: str, deudas: list, h: date) -> tuple[date | None, str, bool]:
    if documento == "excepcion" and categoria == calculo.TESORERIA:
        reqs = [d.requerimientoJudicial for d in deudas if d.requerimientoJudicial]
        if reqs:
            return sumar_habiles(max(reqs), 10), "Vence el plazo para oponerse ante Tesorería (CT art. 176)", True
    if documento == "excepcion" and categoria == calculo.CONSUMO:
        notifs = [d.fechaNotificacionDemanda for d in deudas if d.fechaNotificacionDemanda]
        if notifs:
            return max(notifs) + timedelta(days=8), "Plazo para oponerse en el juicio ejecutivo (CPC art. 459): confirmar", True
    if documento == "excepcion":
        return h + timedelta(days=2), "Hay un juicio de cobro: revisar la fecha del comparendo", True
    return h + timedelta(days=5), "Revisión inicial del abogado", False


def _evento(c: CausaPrescripcion, evento: str, actor: str, h: date) -> None:
    c.historial = [*(c.historial or []), {"fecha": h.isoformat(), "evento": evento, "actor": actor}]


def crear_causas(s, x: DiagnosticoPrescripcion, categoria: str, deudas: list, rs: list[calculo.Resultado], h: date) -> list[CausaPrescripcion]:
    nuevas = []
    for doc in documentos_de(categoria, rs):
        plazo, motivo, urgente = _plazo_inicial(categoria, doc, deudas, h)
        c = CausaPrescripcion(diagnostico_id=x.id, usuario_id=x.usuario_id, categoria=categoria, documento=doc,
                              estado="por_revisar", plazo=plazo, plazo_motivo=motivo, urgente=urgente,
                              pauta=pauta(categoria, doc), historial=[])
        _evento(c, "Causa creada automáticamente desde el diagnóstico", "sistema", h)
        s.add(c)
        nuevas.append(c)
    s.flush()
    for c in nuevas:
        avisar_abogados(c)
    return nuevas


def nombre(c: CausaPrescripcion) -> str:
    return NOMBRE_DOC.get((c.categoria, c.documento), "Escrito de prescripción")


# ---------------------------------------------------------------- datos del sobre y avisos

# Claves del sobre de la causa que no son campos declarados (los declarados se leen y asignan como c.plazo, c.pauta…)
CLAVES_DATOS = ("observaciones", "respuestas", "ingreso", "correo_destino")


def datos(c: CausaPrescripcion) -> dict:
    """Solo esas cuatro claves del sobre (una copia: cambiarla no cambia la causa hasta guardar_datos)."""
    abierto = c.abrir()
    return {k: abierto[k] for k in CLAVES_DATOS if k in abierto}


def guardar_datos(c: CausaPrescripcion, d: dict) -> None:
    """Actualiza esas cuatro claves y deja el resto del sobre como está."""
    ajenas = sorted(set(d) - set(CLAVES_DATOS))
    if ajenas:
        raise ValueError("guardar_datos solo admite " + ", ".join(CLAVES_DATOS) + "; llegó: " + ", ".join(ajenas)
                         + ". Los demás campos de la causa se asignan como atributos.")
    c.sellar(c.abrir() | d)


def persona_de(x: DiagnosticoPrescripcion) -> dict:
    return x.abrir()["persona"]


def avisar_cliente(x: DiagnosticoPrescripcion, asunto: str, texto: str) -> bool:
    """Correo al cliente; False si no dejó correo. El destinatario y el texto se leen aquí (con la causa a la
    vista) y el envío sale al momento o, dentro de avisos_diferidos(), después de confirmar."""
    p = persona_de(x)
    para = p.get("correo")
    if not para:
        return False
    cuerpo = (f"Hola, {p['nombre'].split(' ')[0]}:\n\n{texto}\n\nPuedes ver tu caso en "
              "https://www.kickoffiva.cl/mi-iva#prescripcion\n\nEquipo KickoffIVA · Consultora Kickoff")
    diagnostico_id = x.id

    def envio() -> None:
        try:
            correo.enviar(para, asunto, cuerpo)
        except correo.CorreoNoEnviado:
            log.warning("No se pudo avisar al cliente de la causa del diagnóstico %s", diagnostico_id)

    _despachar(envio)
    return True


# ---------------------------------------------------------------- transiciones (las llama el panel del abogado)

class TransicionInvalida(Exception):
    pass


def marcar_pauta(c: CausaPrescripcion, item: str, ok: bool) -> None:
    if c.estado not in ("por_revisar", "observada"):
        raise TransicionInvalida("La pauta sólo se marca mientras la causa está en revisión.")
    if not any(p["id"] == item for p in c.pauta):
        raise TransicionInvalida("Ese punto no está en la pauta.")
    c.pauta = [{**p, "ok": ok} if p["id"] == item else p for p in c.pauta]


def aprobar(c: CausaPrescripcion, x: DiagnosticoPrescripcion, h: date) -> None:
    if c.estado not in ("por_revisar", "observada"):
        raise TransicionInvalida("Sólo se aprueba una causa en revisión.")
    faltan = [p["texto"] for p in c.pauta if not p["ok"]]
    if faltan:
        raise TransicionInvalida("Falta revisar: " + " · ".join(faltan))
    c.estado = "aprobada"
    if presenta_cliente(c):
        c.plazo, c.plazo_motivo = h + timedelta(days=7), "El cliente debe presentarla en línea en la TGR"
    elif not c.urgente:
        c.plazo, c.plazo_motivo = h + timedelta(days=3), "Presentar el escrito aprobado"
    _evento(c, "Aprobada por el abogado", "abogado", h)
    if presenta_cliente(c):
        avisar_cliente(x, "Tu solicitud está aprobada: preséntala en línea",
                       f"El abogado de Kickoff aprobó tu «{nombre(c)}». El último paso lo haces tú, gratis y en 5 minutos, "
                       "porque la Tesorería exige entrar con tu Clave Única o clave tributaria (nosotros nunca te la pedimos):\n\n"
                       f"1. Entra a {TRAMITE_TGR} y presiona «Ingresar al Trámite».\n"
                       "2. Entra con tu Clave Única o tu clave tributaria.\n"
                       "3. Copia el texto de tu solicitud desde Mi IVA, pégalo y adjunta el PDF.\n"
                       "4. Vuelve a Mi IVA y presiona «Ya la presenté».\n\n"
                       "Si la Tesorería te escribe pidiendo antecedentes, reenvíanos ese correo.")
    else:
        avisar_cliente(x, "Tu caso fue aprobado por el abogado",
                       f"El abogado de Kickoff revisó tu caso y aprobó el escrito «{nombre(c)}». Ahora lo presentamos y te avisamos.")


def observar(c: CausaPrescripcion, x: DiagnosticoPrescripcion, texto: str, h: date) -> None:
    if c.estado not in ("por_revisar", "observada", "aprobada"):
        raise TransicionInvalida("Esta causa ya no está en revisión.")
    texto = " ".join(texto.split())[:600]
    if len(texto) < 5:
        raise TransicionInvalida("Escribe qué necesitas del cliente.")
    d = datos(c)
    d["observaciones"] = [*d.get("observaciones", []), {"fecha": h.isoformat(), "texto": texto}]
    guardar_datos(c, d)
    c.estado = "observada"
    c.pauta = [{**p, "ok": False} if p["id"] == "escrito" else p for p in c.pauta]
    _evento(c, "El abogado pidió antecedentes al cliente", "abogado", h)
    avisar_cliente(x, "El abogado necesita algo para tu caso", f"Para seguir con «{nombre(c)}», el abogado te pide:\n\n{texto}\n\n"
                                                              "Respóndenos a este correo con lo solicitado.")


# La solicitud administrativa a Tesorería (CT art. 197 bis) se presenta en línea entrando con la Clave Única o la clave
# tributaria del propio deudor (verificado en la ficha oficial de la TGR el 08-11-2026). KickoffIVA no guarda ni usa
# claves ajenas: la presenta el cliente, guiado paso a paso, y el abogado sigue el plazo de 120 días.
TRAMITE_TGR = "https://tgr.gob.cl/solicitar-prescripcion-administrativa/"


def presenta_cliente(c: CausaPrescripcion) -> bool:
    return c.categoria == calculo.TESORERIA and c.documento == ""


def presentar(c: CausaPrescripcion, x: DiagnosticoPrescripcion, fecha: date, ingreso: str, h: date,
              actor: str = "abogado") -> None:
    if c.estado != "aprobada":
        raise TransicionInvalida("Primero hay que aprobar la causa.")
    if fecha > h:
        raise TransicionInvalida("La fecha de presentación no puede ser futura.")
    d = datos(c)
    d["ingreso"] = " ".join(ingreso.split())[:80]
    guardar_datos(c, d)
    c.estado, c.presentada, c.urgente = "presentada", fecha, False
    if c.documento == "carta":
        c.plazo, c.plazo_motivo = fecha + timedelta(days=ESPERA_CARTA_DIAS), "Si no responden, se abre el reclamo ante el Sernac"
    elif c.categoria == calculo.TESORERIA and c.documento == "":
        c.plazo = fecha + timedelta(days=SILENCIO_TGR_DIAS)
        c.plazo_motivo = "Si Tesorería no notifica su resolución, se entiende rechazada (CT art. 197 bis): pasa a demanda"
    else:
        c.plazo, c.plazo_motivo = fecha + timedelta(days=SEGUIMIENTO_DIAS), "Revisar si hay respuesta o resolución"
    if actor == "cliente":
        _evento(c, f"El cliente la presentó en línea el {calculo.fmt(fecha)}", "cliente", h)
        avisar_cliente(x, "Registramos tu solicitud", f"Anotamos que presentaste «{nombre(c)}» el {calculo.fmt(fecha)}"
                       + (f" (N° {d['ingreso']})" if d["ingreso"] else "") + ". La Tesorería tiene 120 días para responder; "
                       "el abogado de Kickoff sigue el plazo y te avisamos.")
        a_abogados(c.categoria, f"Causa N° {c.id}: el cliente presentó la solicitud en la TGR",
                   f"El {calculo.fmt(fecha)} el cliente presentó «{nombre(c)}» en línea. Plazo de respuesta: "
                   f"{calculo.fmt(c.plazo)}.\n\nBandeja: https://www.kickoffiva.cl/abogado")
        return
    _evento(c, f"Presentada el {calculo.fmt(fecha)}", "abogado", h)
    avisar_cliente(x, "Presentamos tu escrito", f"El {calculo.fmt(fecha)} presentamos «{nombre(c)}»"
                   + (f" (ingreso {d['ingreso']})" if d["ingreso"] else "") + ". Te avisamos apenas haya respuesta.")


def resultado(s, c: CausaPrescripcion, x: DiagnosticoPrescripcion, acogida: bool, h: date) -> CausaPrescripcion | None:
    """Registra la respuesta. Si Tesorería rechaza la solicitud, abre sola la demanda contra el Fisco."""
    if c.estado != "presentada":
        raise TransicionInvalida("Sólo se registra el resultado de una causa presentada.")
    c.estado, c.plazo, c.plazo_motivo, c.urgente = ("acogida" if acogida else "rechazada"), None, "", False
    _evento(c, "Acogida" if acogida else "Rechazada", "abogado", h)
    siguiente, ya_abierto = None, False
    if not acogida and c.categoria == calculo.TESORERIA and c.documento == "":
        siguiente = _abrir(s, c, "judicial", h, "Tesorería rechazó: preparar la demanda contra el Fisco")
    if not acogida and c.categoria == calculo.AUTOPISTA and c.documento == "carta":
        # Si la tarea diaria ya abrió el reclamo (15 días sin respuesta a la carta), no se abre otro: un solo reclamo
        # ante el Sernac por carta. Las dos escrituras cambian esta misma causa, así que si corren a la vez una de las
        # dos choca (StaleDataError) y no guarda nada.
        ya_abierto = _hay_sernac(s, c.diagnostico_id)
        if not ya_abierto:
            siguiente = _abrir(s, c, "sernac", h, "La cobranza insiste: presentar el reclamo ante el Sernac")
    if acogida:
        avisar_cliente(x, "¡Tu deuda quedó prescrita!", f"Buenas noticias: acogieron «{nombre(c)}». Guarda este correo como respaldo.")
    else:
        avisar_cliente(x, "Hubo una respuesta en tu caso", f"No acogieron «{nombre(c)}»."
                       + (" Ya preparamos el siguiente paso y el abogado lo revisa." if siguiente or ya_abierto
                          else " El abogado te contactará."))
    return siguiente


def _abrir(s, previa: CausaPrescripcion, documento: str, h: date, motivo: str) -> CausaPrescripcion:
    c = CausaPrescripcion(diagnostico_id=previa.diagnostico_id, usuario_id=previa.usuario_id, categoria=previa.categoria,
                          documento=documento, estado="por_revisar", plazo=h + timedelta(days=5), plazo_motivo=motivo,
                          urgente=False, pauta=pauta(previa.categoria, documento), historial=[])
    _evento(c, f"Abierta automáticamente después de la causa N° {previa.id}", "sistema", h)
    s.add(c)
    s.flush()
    avisar_abogados(c)
    return c


def cerrar(c: CausaPrescripcion, h: date) -> None:
    if c.estado == "cerrada":
        raise TransicionInvalida("La causa ya está cerrada.")
    c.estado, c.plazo, c.plazo_motivo, c.urgente = "cerrada", None, "", False
    _evento(c, "Cerrada por el abogado", "abogado", h)


def escrito_de(c: CausaPrescripcion, x: DiagnosticoPrescripcion, resultados: list[calculo.Resultado], h: date):
    """El escrito de la causa, armado con los datos del diagnóstico recalculados hoy."""
    d = x.abrir()
    p = escritos.Persona(**d["persona"])
    destino, juzgado = d.get("destino", ""), d.get("juzgado", "")
    if c.categoria == calculo.AUTOPISTA:
        return escritos.autopista(p, resultados, destino, juzgado, h, c.documento)
    if c.categoria == calculo.TESORERIA and c.documento == "judicial":
        return NOMBRE_DOC[(c.categoria, "judicial")], escritos.judicial_tesoreria(p, resultados, destino, h)
    if c.categoria == calculo.TESORERIA:
        # cada causa lleva sólo sus deudas: la excepción, las cobradas en juicio; la solicitud, las demás
        propias = [r for r in resultados if (r.via == "excepcion") == (c.documento == "excepcion")]
        return escritos.armar(c.categoria, p, propias, destino, h)
    return escritos.armar(c.categoria, p, resultados, destino, h)


def texto_plano(bloques) -> str:
    return "\n\n".join(t for tipo, t in bloques if tipo not in ("aviso", "interno"))


# ---------------------------------------------------------------- tarea diaria

class SeguimientoIncompleto(Exception):
    """La tarea diaria terminó de recorrer las causas y de avisar, pero alguna quedó sin seguimiento (cambió dos
    veces mientras se procesaba, o falló). No se perdió nada: la próxima corrida la retoma. Lleva el resumen de lo
    hecho y los números internos de las causas pendientes; el mensaje no trae contenido."""

    def __init__(self, resumen: dict, causas: list[int]):
        super().__init__(f"{len(causas)} causas quedaron sin seguimiento")
        self.resumen, self.causas = resumen, causas


def _hay_sernac(s, diagnostico_id: int) -> bool:
    """¿El diagnóstico ya tiene su reclamo ante el Sernac? El tipo de escrito va dentro del sobre: se cargan las
    causas del diagnóstico por su vínculo (en claro) y se compara en Python."""
    hermanas = s.scalars(select(CausaPrescripcion).where(CausaPrescripcion.diagnostico_id == diagnostico_id))
    return any(x.documento == "sernac" for x in hermanas)


def _seguir(causa_id: int, h: date) -> str:
    """Seguimiento automático de UNA causa en su propia transacción: la lee, aplica lo que corresponde y confirma.
    Los correos salen después de confirmar. Devuelve «sernac», «silencio» o «» (nada que hacer). Si otro proceso
    cambió la causa entretanto, lanza StaleDataError sin haber guardado ni enviado nada."""
    from ..db import sesion

    hecho = ""
    with avisos_diferidos() as avisos:
        with sesion() as s:
            c = s.get(CausaPrescripcion, causa_id)
            if c is None or c.estado != "presentada" or not c.presentada:
                return ""
            if (c.categoria == calculo.AUTOPISTA and c.documento == "carta"
                    and h >= c.presentada + timedelta(days=ESPERA_CARTA_DIAS)):
                # la carta sigue «presentada» después de abrir el reclamo: lo que impide abrir otro al día
                # siguiente es que el diagnóstico ya tiene uno
                if not _hay_sernac(s, c.diagnostico_id):
                    _evento(c, "Sin respuesta en 15 días: se abrió el reclamo ante el Sernac", "sistema", h)
                    _abrir(s, c, "sernac", h, "Pasaron 15 días sin respuesta a la carta: reclamo ante el Sernac")
                    hecho = "sernac"
            elif (c.categoria == calculo.TESORERIA and c.documento == ""
                    and h >= c.presentada + timedelta(days=SILENCIO_TGR_DIAS)):
                # silencio de Tesorería: a los 120 días sin resolución notificada, la solicitud se entiende rechazada
                x = s.get(DiagnosticoPrescripcion, c.diagnostico_id)
                _evento(c, "Pasaron 120 días sin resolución de Tesorería: rechazo por silencio (CT art. 197 bis)", "sistema", h)
                resultado(s, c, x, False, h)
                hecho = "silencio"
    avisos.enviar()  # la transacción ya se confirmó
    return hecho


def diario(h: date) -> dict:
    """Seguimientos automáticos y resumen para el abogado. Devuelve los conteos (sin datos personales).

    Abre sus propias transacciones, una por causa: leer la causa, aplicar, confirmar y recién entonces enviar sus
    correos. Así no pisa lo que el abogado o el cliente escriban mientras corre. Si una causa cambió entre leerla y
    guardarla (StaleDataError), se vuelve a leer y se reintenta una vez. Una causa que no se pudo procesar no
    detiene a las demás: al final se lanza SeguimientoIncompleto con el resumen y sus números internos."""
    from ..db import sesion

    with sesion() as s:  # solo los números internos: cada causa se vuelve a leer en su transacción
        candidatas = list(s.scalars(select(CausaPrescripcion.id).where(CausaPrescripcion.estado == "presentada")
                                    .order_by(CausaPrescripcion.id)))
    sernac = rechazos = 0
    sin_seguimiento: list[int] = []
    for causa_id in candidatas:
        for intento in (1, 2):
            try:
                hecho = _seguir(causa_id, h)
            except StaleDataError:
                if intento == 1:
                    continue  # nada se guardó ni se envió: se vuelve a leer la causa
                log.warning("Causa %s: cambió dos veces durante el seguimiento; queda para la próxima corrida", causa_id)
                sin_seguimiento.append(causa_id)
            except Exception as e:  # sin el mensaje del error: puede traer contenido
                log.error("Causa %s: el seguimiento falló (%s); las demás siguen", causa_id, type(e).__name__)
                sin_seguimiento.append(causa_id)
            else:
                sernac += hecho == "sernac"
                rechazos += hecho == "silencio"
            break

    with sesion() as s:  # solo lectura: nada de lo que se lee aquí se modifica
        abiertas = list(s.scalars(select(CausaPrescripcion).where(CausaPrescripcion.estado.in_(ABIERTOS))))
        vencen = sorted((c for c in abiertas if c.plazo and c.plazo <= h + timedelta(days=3)), key=lambda c: (c.plazo, c.id))
        resumen = {"abiertas": len(abiertas), "por_revisar": sum(c.estado == "por_revisar" for c in abiertas),
                   "aprobadas_sin_presentar": sum(c.estado == "aprobada" for c in abiertas),
                   "vencen_en_3_dias": len(vencen), "urgentes": sum(c.urgente for c in abiertas), "sernac_abiertos": sernac,
                   "silencios_tgr": rechazos}
        lineas = [f"Causa N° {c.id} · {nombre(c)} · {ESTADOS[c.estado]} · plazo {calculo.fmt(c.plazo)}: {c.plazo_motivo}"
                  for c in vencen]
    if resumen["abiertas"]:
        texto = (f"Resumen del {calculo.fmt(h)}\n\nAbiertas: {resumen['abiertas']} · por revisar: {resumen['por_revisar']} · "
                 f"aprobadas sin presentar: {resumen['aprobadas_sin_presentar']} · urgentes: {resumen['urgentes']}\n\n"
                 + ("Vencen en 3 días o menos:\n" + "\n".join(lineas) if lineas else "Nada vence en los próximos 3 días.")
                 + "\n\nBandeja: https://www.kickoffiva.cl/abogado")
        for a in abogados():
            try:
                correo.enviar(a, f"KickoffIVA · {resumen['por_revisar']} causas por revisar", texto)
            except correo.CorreoNoEnviado:
                log.warning("No se pudo enviar el resumen diario al abogado")
    if sin_seguimiento:
        raise SeguimientoIncompleto(resumen, sin_seguimiento)
    return resumen


# Bibliotecas de conexión HTTP: en nivel informativo anotan la dirección completa de cada llamada
REGISTRADORES_HTTP = ("httpx", "httpcore", "httpx2", "httpcore2")


def main(argv: list[str] | None = None) -> None:
    argv = argv if argv is not None else sys.argv[1:]
    if argv[:1] != ["diario"]:
        sys.exit("Uso: python -m app.prescripcion.tramite diario")
    from .. import cifrado
    from ..config import config
    from ..db import sesion
    from ..modelos import Auditoria
    from ..seguridad import detalle_auditoria

    # Sin configuración segura, sin llaves buenas o con llaves que no son las de esta base, el trabajo termina
    # aquí, antes de leer ninguna causa
    config.validar_trabajo()
    for registrador in REGISTRADORES_HTTP:
        logging.getLogger(registrador).setLevel(logging.WARNING)
    with sesion() as s:
        cifrado.autoprueba(s)
    try:
        r, pendientes = diario(hoy()), []
    except SeguimientoIncompleto as e:
        r, pendientes = e.resumen, e.causas
    with sesion() as s:
        s.add(Auditoria(evento="prescripcion_diario", actor=os.environ.get("CLOUD_RUN_JOB", "local")[:80],
                        detalle=detalle_auditoria("prescripcion_diario", **r)))
    print(r)
    if pendientes:  # el trabajo termina con error para que se vea; la próxima corrida retoma esas causas
        sys.exit(f"Quedaron {len(pendientes)} causas sin seguimiento (números internos: "
                 + ", ".join(str(n) for n in pendientes) + "). Se retoman en la próxima corrida.")


if __name__ == "__main__":
    main()
