"""Registro de supresiones (lote 2C.1) y su reaplicación después de restaurar un respaldo.

Por qué existe: un respaldo guarda lo que había el día que se tomó. Si después alguien borra su cuenta, una empresa o
sus datos del SII y más tarde hay que restaurar ese respaldo, lo borrado vuelve. Cada supresión deja por eso una
entrada en el registro de Google Cloud (fuera de la base, que es justo lo que se restaura), y la orden
`python -m app.admin rehacer-supresiones` las vuelve a aplicar sobre la base restaurada.

Decisión del coordinador (revisión de Codex, menor 8): log estructurado y reconciliación manual documentada, sin acuse
durable con reintentos. El procedimiento está en deploy/GOOGLE-CLOUD.md (7.2) y en docs/SEGURIDAD.md (sección 11).

Uso desde quien borra (lote 2B, app/miva/borrado.py y las rutas), ANTES de borrar y en la MISMA sesión:

    from app import supresiones
    supresiones.registrar_supresion(s, alcance=supresiones.ALCANCE_EMPRESA, actor="titular", empresa_id=e.id)
    ...borrar...                                                       # la entrada sale al confirmar la transacción

y para que la reaplicación sepa borrar cada alcance, en el módulo de borrado:

    @supresiones.aplicador(supresiones.ALCANCE_EMPRESA)
    def _rehacer_empresa(s, filas):                                    # filas = [Empresa] ya comprobada por su huella
        borrar_empresa(s, filas[0].id)

Qué lleva cada entrada (una línea JSON en la salida estándar; Cloud Run la guarda como jsonPayload): el evento fijo
«supresion», un id al azar, la hora UTC, el alcance, el actor, los números internos de cuenta y empresa, y por cada
fila afectada su tabla, su número interno y una huella HMAC (LLAVE_HMAC) de tabla, número y sello. Ningún dato: ni
RUT, ni correo, ni nombre, ni las huellas que la base usa para buscar. El sello es al azar y no cambia nunca
(app/sobre.py), así que la huella dice si la fila de la base restaurada es la misma que se borró y no otra que tomó
su número.

La entrada se escribe solo si la transacción se confirma (evento after_commit de SQLAlchemy). Si la escritura falla
después de confirmar, el borrado queda hecho y la entrada no: lo dice un error en el registro («supresión sin
entrada») y se reconcilia a mano (docs/SEGURIDAD.md, sección 11).
"""

from __future__ import annotations

import hmac
import importlib
import json
import logging
import os
import re
import sys
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Iterable

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

log = logging.getLogger("kickoffiva.supresiones")

# ---------------------------------------------------------------- nombres fijos

EVENTO_LOG = "supresion"  # jsonPayload.evento de cada entrada en Cloud Logging (filtro del depósito de registros)
VERSION_ENTRADA = 2  # 2: hora de confirmación y firma de la entrada completa (revisión de Codex de la Etapa 2)
CONTEXTO_HUELLA = "supresion"  # contexto de Cifrador.indice_partes: no se cruza con ninguna huella de la base
CONTEXTO_FIRMA = "supresion_entrada"  # HMAC de la entrada completa (Codex E2, hallazgo 8)
_CAMPOS_FIRMADOS = ("evento", "version", "id", "registrada", "alcance", "actor", "usuario_id", "empresa_id",
                    "objetivos")

ALCANCE_CUENTA = "cuenta"  # la cuenta completa (usuario, sus empresas y todo lo de ellas)
ALCANCE_EMPRESA = "empresa"  # una empresa y todo lo de ella
# «Borrar mis datos del SII» de una empresa que sigue existiendo (B4, decisión de Claudio del 30-11: el cliente elige)
ALCANCE_DATOS_SII_TODO = "datos_sii_todo"  # alcance="todo": origen='sii' y además los campos 2.0 del resto
ALCANCE_DATOS_SII_SOLO = "datos_sii_solo_sii"  # alcance="solo_sii": solo los documentos con origen='sii'
ALCANCES_DATOS_SII = {"todo": ALCANCE_DATOS_SII_TODO, "solo_sii": ALCANCE_DATOS_SII_SOLO}  # alcance de la API → aquí
ALCANCE_FIRMA = "firma"  # una firma de la petición y el contacto de su casilla «revisar_caso» (admin borrar-firma)
# Quitar la clave guardada o el aviso del mandato (Mi IVA, borrado.desconectar_sii). No borra datos, pero al restaurar
# una copia anterior volvería una clave o una autorización retirada (Codex E2, hallazgo 9 y 2B-2)
ALCANCE_SII_CLAVE = "sii_clave"
ALCANCE_SII_MANDATO = "sii_mandato"
ALCANCES_DESCONEXION = {"clave": ALCANCE_SII_CLAVE, "mandato": ALCANCE_SII_MANDATO}  # `quitado` → aquí
ALCANCES = frozenset({ALCANCE_CUENTA, ALCANCE_EMPRESA, ALCANCE_DATOS_SII_TODO, ALCANCE_DATOS_SII_SOLO, ALCANCE_FIRMA,
                      ALCANCE_SII_CLAVE, ALCANCE_SII_MANDATO})
_DE_EMPRESA = (ALCANCE_EMPRESA, ALCANCE_DATOS_SII_TODO, ALCANCE_DATOS_SII_SOLO, ALCANCE_SII_CLAVE, ALCANCE_SII_MANDATO)
TABLAS_FIRMA = frozenset({"firmas", "contactos"})  # lo único que puede borrar una entrada «firma» (Codex E2, hallazgo 8)
# s.info[ID_EN_CURSO]: el id de la entrada que `rehacer` está aplicando, para el aplicador que deja su marca en la
# base (datos del SII: Codex E2, hallazgo 7)
ID_EN_CURSO = "kickoffiva_supresion_en_curso"

# Eventos de auditoría que escribe la reaplicación (tabla `auditoria`, catálogo de app/seguridad.py). Solo usan
# claves que el catálogo ya admite: estado, empresa, usuario, filas.
EVENTO_REHECHA = "supresion_rehecha"  # una entrada vuelta a aplicar: estado=<alcance>, empresa, usuario, filas
EVENTO_REHACER = "rehacer_supresiones"  # resumen de la orden: filas=<entradas aplicadas>, estado=ok|revisar

_PENDIENTES = "kickoffiva_supresiones_pendientes"  # clave en Session.info
_ACTOR = re.compile(r"[A-Za-z0-9_.:/#@-]{1,80}")
_HUELLA = re.compile(r"[0-9a-f]{64}")
_ID_ENTRADA = re.compile(r"[0-9a-f]{32}")
_ID_FILA = re.compile(r"[A-Za-z0-9_-]{1,40}")


# ---------------------------------------------------------------- actor de una ejecución (lote 2C.4, menor 10)

def actor_ejecucion(por_defecto: str = "consola") -> str:
    """Quién hace algo, para la auditoría: la identidad de la ejecución, nunca el usuario del computador.

    - Trabajo de Cloud Run: el nombre de la ejecución (`CLOUD_RUN_EXECUTION`, p. ej. «kickoffiva-cifrar-x7k2p»), que
      lleva el del trabajo y en los registros de auditoría de Cloud Run (método RunJob) lleva a la persona o cuenta
      que la lanzó y con qué argumentos. Con varias tareas, «/t<índice>». Sin ejecución, el nombre del trabajo.
    - Servicio de Cloud Run: «<revisión>» (`K_REVISION`) o el servicio.
    - Fuera de Google Cloud: `por_defecto` («consola» en las órdenes de admin).

    Va aquí por ahora; otro lote la lleva a app/seguridad.py y la usan también sincronizar_sii y prescripción."""
    ejecucion = os.environ.get("CLOUD_RUN_EXECUTION", "").strip()
    trabajo = os.environ.get("CLOUD_RUN_JOB", "").strip()
    if ejecucion or trabajo:
        actor = ejecucion or trabajo
        tareas = os.environ.get("CLOUD_RUN_TASK_COUNT", "").strip()
        if ejecucion and tareas.isdigit() and int(tareas) > 1:
            actor += f"/t{os.environ.get('CLOUD_RUN_TASK_INDEX', '0').strip() or '0'}"
        return actor[:80]
    servicio = os.environ.get("K_REVISION", "").strip() or os.environ.get("K_SERVICE", "").strip()
    return (servicio or por_defecto)[:80]


# ---------------------------------------------------------------- registrar

def _modelos() -> dict[str, type]:
    from . import modelos  # noqa: F401 - deja completo sobre.REGISTRO
    from . import sobre
    from .miva import modelo_registros_sii  # noqa: F401
    from .prescripcion import modelo  # noqa: F401

    return {m.__tablename__: m for m in sobre.REGISTRO}


def huella_fila(tabla: str, fila_id, sello: str) -> str:
    """HMAC (LLAVE_HMAC) de tabla, número interno y sello de una fila: identifica esa fila y no otra, sin llevar
    ningún dato ni ninguna huella de búsqueda de la base."""
    from .cifrado import cifrador

    return cifrador().indice_partes(CONTEXTO_HUELLA, tabla, fila_id, sello)


def _objetivo(fila) -> dict:
    estado = inspect(fila)
    if estado.identity is None or estado.deleted or estado.was_deleted:
        raise ValueError("registrar_supresion va ANTES de borrar, sobre filas ya guardadas: esta no está en la base.")
    if not getattr(fila, "sello", None):
        raise ValueError(f"{type(fila).__name__}: solo se registran filas con sobre (llevan sello).")
    fila_id = estado.identity[0]
    return {"tabla": fila.__tablename__, "id": fila_id, "huella": huella_fila(fila.__tablename__, fila_id, fila.sello)}


def registrar_supresion(s: Session, *, alcance: str, actor: str, usuario_id: int | None = None,
                        empresa_id: int | None = None, filas: Iterable[object] = ()) -> str:
    """Anota una supresión. Se llama ANTES de borrar, en la misma sesión que borra; la entrada sale al registro solo
    si esa transacción se confirma (si se deshace, no queda nada). Devuelve el id de la entrada.

    - ALCANCE_CUENTA: `usuario_id` (la fila de la cuenta tiene que existir todavía).
    - ALCANCE_EMPRESA, ALCANCE_DATOS_SII_TODO y ALCANCE_DATOS_SII_SOLO (ALCANCES_DATOS_SII[<alcance de la API>]):
      `empresa_id` (la fila de la empresa tiene que existir); `usuario_id` es
      opcional y, si viene, tiene que ser el dueño.
    - ALCANCE_FIRMA: `filas`, las filas con sobre que se borran (la firma y los contactos de su casilla).
    `actor`: «titular» si lo pide la persona en la web; en una orden de admin, actor_ejecucion().
    Lanza ValueError si falta algo o si la fila ya se borró."""
    from .modelos import Empresa, Usuario

    if alcance not in ALCANCES:
        raise ValueError(f"Alcance de supresión desconocido: {alcance!r}.")
    if not isinstance(actor, str) or _ACTOR.fullmatch(actor) is None:
        raise ValueError("Actor de supresión inválido: hasta 80 letras, números o _.:/#@-")
    filas = list(filas)
    for nombre, valor in (("usuario_id", usuario_id), ("empresa_id", empresa_id)):
        if valor is not None and (not isinstance(valor, int) or isinstance(valor, bool) or valor <= 0):
            raise ValueError(f"{nombre} tiene que ser un número interno positivo.")
    if alcance == ALCANCE_CUENTA:
        if usuario_id is None or empresa_id is not None or filas:
            raise ValueError("Una supresión de cuenta lleva solo usuario_id.")
        u = s.get(Usuario, usuario_id)
        if u is None:
            raise ValueError("registrar_supresion va ANTES de borrar: no existe esa cuenta.")
        objetivos = [_objetivo(u)]
    elif alcance in _DE_EMPRESA:
        if empresa_id is None or filas:
            raise ValueError(f"Una supresión de {alcance} lleva empresa_id (y opcionalmente usuario_id).")
        e = s.get(Empresa, empresa_id)
        if e is None:
            raise ValueError("registrar_supresion va ANTES de borrar: no existe esa empresa.")
        if usuario_id is not None and e.usuario_id != usuario_id:
            raise ValueError("Esa empresa no es de esa cuenta.")
        usuario_id = e.usuario_id
        objetivos = [_objetivo(e)]
    else:
        if usuario_id is not None or empresa_id is not None or not filas:
            raise ValueError("Una supresión de firma lleva solo las filas que se borran.")
        objetivos = [_objetivo(f) for f in filas]
    # `registrada` y `firma` se ponen al confirmar (`_emitir`)
    entrada = {
        "evento": EVENTO_LOG, "version": VERSION_ENTRADA, "id": uuid.uuid4().hex,
        "alcance": alcance, "actor": actor, "usuario_id": usuario_id, "empresa_id": empresa_id,
        "objetivos": objetivos,
    }
    # Codex E2, hallazgo 10: cada pendiente queda asociado a la transacción (o punto de guardado) en que se registró
    transaccion = s.get_nested_transaction() or s.get_transaction()
    s.info.setdefault(_PENDIENTES, []).append((entrada, transaccion))
    return entrada["id"]


def firmar_entrada(entrada: dict) -> str:
    """HMAC (LLAVE_HMAC) de la entrada completa: alcance, hora, dueño y objetivos. Cambiar cualquiera de ellos en el
    registro exportado la deja inválida (Codex E2, hallazgo 8)."""
    from .cifrado import cifrador

    campos = {k: entrada.get(k) for k in _CAMPOS_FIRMADOS}
    return cifrador().indice_partes(CONTEXTO_FIRMA, json.dumps(campos, sort_keys=True, separators=(",", ":")))


def _escribir(entrada: dict) -> None:
    linea = {"severity": "NOTICE", "message": f"supresion {entrada['alcance']}", **entrada}
    sys.stdout.write(json.dumps(linea, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _desciende(t, ancestro) -> bool:
    while t is not None:
        if t is ancestro:
            return True
        t = t.parent
    return False


@event.listens_for(Session, "after_commit")
def _emitir(s: Session) -> None:
    """Solo al confirmar la transacción raíz: liberar un punto de guardado también dispara este evento, y su
    transacción exterior todavía se puede deshacer (Codex E2, hallazgo 10). La hora es la de la confirmación, no la
    de la llamada: así una copia tomada mientras el borrado seguía abierto no la clasifica como «anterior» (hallazgo
    6)."""
    if s.in_nested_transaction():
        return
    for entrada, _ in s.info.pop(_PENDIENTES, []):
        try:
            entrada["registrada"] = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
            entrada["firma"] = firmar_entrada(entrada)
            _escribir(entrada)
        except Exception:  # noqa: BLE001 - el borrado ya está confirmado: se avisa para reconciliar a mano
            log.error("supresión sin entrada en el registro: %s (alcance %s); reconciliar a mano",
                      entrada["id"], entrada["alcance"])


@event.listens_for(Session, "after_soft_rollback")
def _descartar(s: Session, anterior) -> None:
    """Se deshizo `anterior` (la raíz o un punto de guardado): se descarta solo lo registrado en ella o en sus puntos
    de guardado; lo registrado afuera sigue pendiente (Codex E2, hallazgo 10)."""
    pendientes = s.info.get(_PENDIENTES)
    if pendientes:
        quedan = [(e, t) for e, t in pendientes if not _desciende(t, anterior)]
        if quedan:
            s.info[_PENDIENTES] = quedan
        else:
            s.info.pop(_PENDIENTES, None)


# ---------------------------------------------------------------- reaplicar después de restaurar

Aplicador = Callable[[Session, list], None]
_APLICADORES: dict[str, Aplicador] = {}
MODULOS_APLICADORES = ("app.miva.borrado",)  # lote 2B: registra cuenta, empresa y los dos datos_sii


def aplicador(alcance: str):
    """Decorador: la función que vuelve a borrar un alcance. Recibe la sesión y las filas presentes y ya
    comprobadas por su huella (la cuenta, la empresa, o las filas de la firma). Corre dentro de la transacción de
    esa entrada; no confirma ni deshace."""
    if alcance not in ALCANCES:
        raise ValueError(f"Alcance de supresión desconocido: {alcance!r}.")

    def registrar(fn: Aplicador) -> Aplicador:
        _APLICADORES[alcance] = fn
        return fn

    return registrar


@aplicador(ALCANCE_FIRMA)
def _borrar_filas(s: Session, filas: list) -> None:
    for f in filas:
        s.delete(f)


def cargar_aplicadores() -> dict[str, Aplicador]:
    """Importa los módulos que registran aplicadores (los que existan) y devuelve el registro."""
    for nombre in MODULOS_APLICADORES:
        try:
            importlib.import_module(nombre)
        except ModuleNotFoundError as x:
            if x.name != nombre:
                raise
    return dict(_APLICADORES)


class EntradaInvalida(ValueError):
    pass


def fecha_utc(texto) -> datetime:
    if not isinstance(texto, str):
        raise EntradaInvalida("fecha")
    try:
        f = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except ValueError:
        raise EntradaInvalida("fecha") from None
    if f.tzinfo is None:
        raise EntradaInvalida("fecha sin zona")
    return f.astimezone(timezone.utc)


def _tipo_id(Modelo) -> type:
    try:
        return Modelo.__table__.c.id.type.python_type
    except (AttributeError, NotImplementedError):
        return int


def _validar_objetivos(alcance: str, objetivos, usuario_id, empresa_id) -> list[dict]:
    """La forma de los objetivos y su relación con el alcance (Codex E2, hallazgos 8 y 11): tipos antes de consultar
    catálogos, el tipo de id de cada tabla, la fila principal igual a `usuario_id`/`empresa_id`, y «firma» solo sobre
    firmas y contactos."""
    if not isinstance(objetivos, list) or not objetivos:
        raise EntradaInvalida("objetivos")
    tablas = _modelos()
    limpios = []
    for o in objetivos:
        if not isinstance(o, dict) or not isinstance(o.get("tabla"), str) or o["tabla"] not in tablas:
            raise EntradaInvalida("tabla")
        fid, tipo = o.get("id"), _tipo_id(tablas[o["tabla"]])
        if isinstance(fid, bool) or not (tipo is int and isinstance(fid, int) and fid > 0
                                          or tipo is str and isinstance(fid, str) and _ID_FILA.fullmatch(fid)):
            raise EntradaInvalida("id de fila")
        if not isinstance(o.get("huella"), str) or _HUELLA.fullmatch(o["huella"]) is None:
            raise EntradaInvalida("huella")
        limpios.append({"tabla": o["tabla"], "id": fid, "huella": o["huella"]})
    principal = {ALCANCE_CUENTA: ("usuarios", usuario_id), **{a: ("empresas", empresa_id) for a in _DE_EMPRESA}}
    if alcance in principal:
        tabla, numero = principal[alcance]
        if len(limpios) != 1 or limpios[0]["tabla"] != tabla or limpios[0]["id"] != numero:
            raise EntradaInvalida("objetivos del alcance")
    elif usuario_id is not None or empresa_id is not None or any(o["tabla"] not in TABLAS_FIRMA for o in limpios):
        raise EntradaInvalida("objetivos del alcance")
    return limpios


def validar_entrada(e) -> dict:
    """Comprueba la forma exacta de una entrada (la que escribe registrar_supresion) y su firma. Devuelve una copia
    limpia con `registrada` como datetime UTC. Lanza EntradaInvalida, nunca otro error (Codex E2, hallazgo 11)."""
    if not isinstance(e, dict) or e.get("evento") != EVENTO_LOG:
        raise EntradaInvalida("evento")
    if e.get("version") != VERSION_ENTRADA:
        raise EntradaInvalida("version")
    if not isinstance(e.get("id"), str) or _ID_ENTRADA.fullmatch(e["id"]) is None:
        raise EntradaInvalida("id")
    if not isinstance(e.get("alcance"), str) or e["alcance"] not in ALCANCES:
        raise EntradaInvalida("alcance")
    if not isinstance(e.get("actor"), str) or _ACTOR.fullmatch(e["actor"]) is None:
        raise EntradaInvalida("actor")
    for clave in ("usuario_id", "empresa_id"):
        v = e.get(clave)
        if v is not None and (not isinstance(v, int) or isinstance(v, bool) or v <= 0):
            raise EntradaInvalida(clave)
    limpios = _validar_objetivos(e["alcance"], e.get("objetivos"), e.get("usuario_id"), e.get("empresa_id"))
    registrada = fecha_utc(e.get("registrada"))
    firma = e.get("firma")
    if not isinstance(firma, str) or _HUELLA.fullmatch(firma) is None:
        raise EntradaInvalida("firma")
    if not hmac.compare_digest(firmar_entrada(e), firma):
        raise EntradaInvalida("firma")
    return {**{k: e[k] for k in ("id", "alcance", "actor")}, "usuario_id": e.get("usuario_id"),
            "empresa_id": e.get("empresa_id"), "registrada": registrada, "objetivos": limpios}


def leer_entradas(texto: str) -> tuple[list[dict], int]:
    """Lee lo exportado del registro: una lista JSON (como la entrega `gcloud logging read --format=json`, con cada
    entrada en `jsonPayload`), un objeto suelto, o una entrada JSON por línea. Ignora lo que no es «supresion».
    Devuelve (entradas válidas sin repetir, cuántas entradas «supresion» venían mal formadas)."""
    texto = texto.strip()
    if not texto:
        return [], 0
    try:
        crudo = json.loads(texto)
        elementos = crudo if isinstance(crudo, list) else [crudo]
    except json.JSONDecodeError:
        elementos = []
        for linea in texto.splitlines():
            if linea.strip():
                try:
                    elementos.append(json.loads(linea))
                except json.JSONDecodeError:
                    elementos.append({"evento": EVENTO_LOG, "_ilegible": True})
    vistas: dict[str, dict] = {}
    malas = 0
    for el in elementos:
        carga = el.get("jsonPayload", el) if isinstance(el, dict) else el
        if not isinstance(carga, dict) or carga.get("evento") != EVENTO_LOG:
            continue
        try:
            entrada = validar_entrada(carga)
        except EntradaInvalida:
            malas += 1
            continue
        vistas.setdefault(entrada["id"], entrada)
    return sorted(vistas.values(), key=lambda x: (x["registrada"], x["id"])), malas


@dataclass
class ResultadoRehacer:
    aplicadas: list[str] = field(default_factory=list)  # ids de entrada
    ya_borradas: list[str] = field(default_factory=list)
    anteriores: list[str] = field(default_factory=list)  # registradas antes de `desde`: ya están en la copia
    no_coinciden: list[str] = field(default_factory=list)  # «<entrada>: <tabla>:<id>»: huella distinta, revisar
    sin_aplicador: list[str] = field(default_factory=list)  # «<entrada> (<alcance>)»
    invalidas: int = 0
    simulado: bool = False

    @property
    def ok(self) -> bool:
        return not (self.no_coinciden or self.sin_aplicador or self.invalidas)

    def lineas(self) -> list[str]:
        verbo = "se aplicarían" if self.simulado else "aplicadas"
        r = [f"rehacer-supresiones{' (simulación: no se cambió nada)' if self.simulado else ''}:",
             f"  {verbo}: {len(self.aplicadas)}", f"  ya borradas en esta base: {len(self.ya_borradas)}",
             f"  anteriores a la copia (se saltan): {len(self.anteriores)}"]
        for etiqueta, lista in (("NO COINCIDE la huella (no se tocó; revisar a mano)", self.no_coinciden),
                                ("SIN APLICADOR para su alcance (no se tocó)", self.sin_aplicador)):
            if lista:
                r.append(f"  {etiqueta}: " + ", ".join(lista))
        if self.invalidas:
            r.append(f"  entradas mal formadas en el archivo: {self.invalidas}")
        r.append("rehacer-supresiones: " + ("terminó bien." if self.ok else "REVISAR lo de arriba."))
        return r


def rehacer(entradas: list[dict], desde: datetime, *, simular: bool = False, invalidas: int = 0,
            actor: str | None = None) -> ResultadoRehacer:
    """Vuelve a aplicar sobre la base (recién restaurada) las supresiones registradas desde `desde` (la hora de la
    copia restaurada). Cada entrada va en su propia transacción. Una fila que ya no está cuenta como borrada; una
    fila cuya huella no calza (otra fila con ese número) detiene esa entrada sin tocar nada. Se puede repetir."""
    from .db import sesion
    from .modelos import Auditoria
    from .seguridad import detalle_auditoria

    if desde.tzinfo is None:
        raise ValueError("`desde` lleva zona horaria (UTC).")
    actor = actor or actor_ejecucion()
    aplicadores = cargar_aplicadores()
    tablas = _modelos()
    r = ResultadoRehacer(invalidas=invalidas, simulado=simular)
    for e in entradas:
        if e["registrada"] < desde:
            r.anteriores.append(e["id"])
            continue
        with sesion() as s:
            presentes, distintas = [], []
            for o in e["objetivos"]:
                Modelo = tablas[o["tabla"]]
                fila = s.get(Modelo, o["id"], with_for_update=not simular)
                if fila is None:
                    continue
                if (huella_fila(o["tabla"], o["id"], fila.sello) != o["huella"]
                        or e["alcance"] in _DE_EMPRESA and e["usuario_id"] is not None
                        and fila.usuario_id != e["usuario_id"]):  # la empresa sigue siendo de esa cuenta (hallazgo 8)
                    distintas.append(f"{o['tabla']}:{o['id']}")
                else:
                    presentes.append(fila)
            if distintas:
                r.no_coinciden.append(f"{e['id']}: " + ", ".join(distintas))
                continue
            if not presentes:
                r.ya_borradas.append(e["id"])
                continue
            fn = aplicadores.get(e["alcance"])
            if fn is None:
                r.sin_aplicador.append(f"{e['id']} ({e['alcance']})")
                continue
            if simular:
                r.aplicadas.append(e["id"])
                s.rollback()
                continue
            s.info[ID_EN_CURSO] = e["id"]
            try:
                hecho = fn(s, presentes)
            finally:
                s.info.pop(ID_EN_CURSO, None)
            if hecho is False:  # la base ya tiene la marca de esta supresión (Codex E2, hallazgo 7): nada que rehacer
                r.ya_borradas.append(e["id"])
                continue
            r.aplicadas.append(e["id"])
            claves = {"estado": e["alcance"], "filas": len(presentes)}
            claves |= {k: e[c] for k, c in (("empresa", "empresa_id"), ("usuario", "usuario_id")) if e[c] is not None}
            s.add(Auditoria(evento=EVENTO_REHECHA, actor=actor[:80], detalle=detalle_auditoria(EVENTO_REHECHA, **claves)))
    if not simular:
        with sesion() as s:
            s.add(Auditoria(evento=EVENTO_REHACER, actor=actor[:80], detalle=detalle_auditoria(
                EVENTO_REHACER, filas=len(r.aplicadas), estado="ok" if r.ok else "revisar")))
    return r
