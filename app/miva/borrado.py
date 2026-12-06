"""Módulo único de borrado (lote 2B, menor 5 de la revisión de la Etapa 2): la cuenta, una empresa y los datos del SII
de una empresa. Lo usan las rutas (app/rutas/miva.py y app/rutas/datos_sii.py) y la reaplicación de supresiones
después de restaurar una copia (app/supresiones.py: los aplicadores de abajo).

Reglas comunes:
- Todo corre dentro de la transacción de quien llama; aquí no se confirma ni se deshace nada.
- Primero la fila de estado del SII (`sincronizar_sii.invalidar_pasada_en_vuelo`: bloqueo de fila y revisión nueva,
  revisión B2), después lo demás: el mismo orden que el trabajo del SII, y una pasada que esté bajando datos con las
  credenciales en memoria ya no puede escribir lo que se borra aquí.
- La supresión se registra (`supresiones.registrar_supresion`) ANTES del primer DELETE, en la misma sesión: la entrada
  sale al registro solo si la transacción se confirma.
- Las tablas no se escriben a mano (revisión B3): salen de `Base.metadata`. Toda tabla con columna `empresa_id` cae en
  una de las clases de abajo; la prueba guardia (tests/test_e2_2B.py) falla si aparece una que no está clasificada.
- Solo se tocan las tablas que existen: entre el corte de cifrado (0014) y la 0015/0016 la web corre sin las de la
  base 2.0 y el DELETE fallaba (lote 1D.1).
"""

from __future__ import annotations

from sqlalchemy import Table, delete, inspect, select
from sqlalchemy.orm import Session

from .. import contabilidad, sobre, supresiones
from ..modelos import Auditoria, Base, CodigoAcceso, Documento, Empresa, SesionUsuario, Usuario
from ..seguridad import (EVENTO_DATOS_SII_PURGADOS, EVENTO_EMPRESA_BORRADA, EVENTO_SII_DESCONECTADO,
                         EVENTO_SUPRESION_REGISTRADA, detalle_auditoria)
from . import modelo_registros_sii, verificacion_sms
from . import sincronizar_sii as sync
from .modelo_sii import SincronizacionSii
from .registros_sii import CAMPOS_DOCUMENTO_2_0

# Para que Base.metadata tenga todas las tablas (prescripción no la importa nadie más de este lado)
from ..prescripcion import modelo as _modelo_prescripcion  # noqa: F401,E402

_LOTE = 500

# Clasificación de las tablas con `empresa_id` para «Borrar mis datos del SII» (la empresa sigue existiendo):
# - las de la base 2.0 (todo lo definido en app/miva/modelo_registros_sii.py) son datos del SII y se vacían enteras;
# - `documentos` se trata aparte (por `origen` y, con alcance «todo», vaciando los campos 2.0 del resto);
# - `asientos` se rehacen desde los documentos que quedan; `sincronizaciones_sii` se reinicia (su sobre trae avisos,
#   situación y huellas del SII);
# - las demás son de la persona (plan de cuentas, remuneraciones) y no se tocan.
TABLAS_SII_TRATO_PROPIO = frozenset({"documentos", "asientos", "sincronizaciones_sii"})
TABLAS_NO_SII = frozenset({"cuentas", "remu_empresas", "trabajadores", "remuneraciones_mes"})
# Tablas con `usuario_id` además de `empresas`: se borran con la cuenta (la FK también las borra en cascada)
TABLAS_DE_CUENTA = frozenset({"sesiones", "diagnosticos_prescripcion", "causas_prescripcion", "empresas"})


# ---------------------------------------------------------------- inventario (B3)

def _ordenadas() -> list[Table]:
    """Todas las tablas, de las hijas a las madres (al revés del orden de creación): borrar en este orden no choca con
    ninguna FK aunque la base no las tenga en cascada."""
    return list(reversed(Base.metadata.sorted_tables))


def tablas_de_empresa() -> list[Table]:
    """Las tablas con columna `empresa_id`, en orden de borrado."""
    return [t for t in _ordenadas() if "empresa_id" in t.c]


def tablas_de_cuenta() -> list[Table]:
    """Las tablas con columna `usuario_id` (sin `usuarios`), en orden de borrado."""
    return [t for t in _ordenadas() if "usuario_id" in t.c]


def tablas_sii() -> list[Table]:
    """Las tablas de la base 2.0 (datos del SII que se vacían enteros en «Borrar mis datos del SII»)."""
    nombres = {m.class_.__tablename__ for m in Base.registry.mappers
               if m.class_.__module__ == modelo_registros_sii.__name__}
    return [t for t in tablas_de_empresa() if t.name in nombres]


def sin_clasificar() -> set[str]:
    """Tablas con `empresa_id` o `usuario_id` que el borrado no sabe tratar (la prueba guardia exige que no haya)."""
    sii = {t.name for t in tablas_sii()}
    de_empresa = {t.name for t in tablas_de_empresa()} - sii - TABLAS_SII_TRATO_PROPIO - TABLAS_NO_SII
    de_cuenta = {t.name for t in tablas_de_cuenta()} - TABLAS_DE_CUENTA
    return de_empresa | de_cuenta


def _existentes(s: Session) -> set[str]:
    return set(inspect(s.connection()).get_table_names())


def _auditar_supresion(s: Session, tipo: str, tabla: str, fila, actor: str) -> None:
    s.add(Auditoria(evento=EVENTO_SUPRESION_REGISTRADA, actor=actor[:80], detalle=detalle_auditoria(
        EVENTO_SUPRESION_REGISTRADA, tipo=tipo, huella=supresiones.huella_fila(tabla, fila.id, fila.sello))))


# ---------------------------------------------------------------- empresa

def _borrar_filas_de_empresas(s: Session, ids: list[int]) -> int:
    """Borra todo lo que cuelga de esas empresas (no las empresas). Devuelve cuántas filas se borraron."""
    existentes, total = _existentes(s), 0
    for t in tablas_de_empresa():
        if t.name in existentes:
            total += s.execute(delete(t).where(t.c.empresa_id.in_(ids))).rowcount or 0
    return total


def borrar_empresa(s: Session, empresa_id: int, *, actor: str = "titular", registrar: bool = True) -> int:
    """Borra una empresa y todo lo de ella (documentos, asientos, plan de cuentas, remuneraciones, datos del SII y su
    fila de estado). Si era la empresa activa de su cuenta, pasa a serlo otra (la más antigua) o ninguna.
    `registrar=False` solo desde la reaplicación (la supresión ya está registrada). Devuelve las filas borradas."""
    sync.invalidar_pasada_en_vuelo(s, empresa_id)  # bloqueo de la fila de estado primero (B2)
    e = s.get(Empresa, empresa_id)
    if e is None:
        raise ValueError("No existe esa empresa.")
    usuario_id = e.usuario_id
    if registrar:
        supresiones.registrar_supresion(s, alcance=supresiones.ALCANCE_EMPRESA, actor=actor, empresa_id=empresa_id)
        _auditar_supresion(s, "empresa", "empresas", e, actor)
    filas = _borrar_filas_de_empresas(s, [empresa_id])
    s.execute(delete(Empresa).where(Empresa.id == empresa_id))
    s.expunge(e)
    u = s.get(Usuario, usuario_id)
    if u is not None and u.empresa_activa_id == empresa_id:
        u.empresa_activa_id = s.scalar(select(Empresa.id).where(Empresa.usuario_id == usuario_id)
                                       .order_by(Empresa.id).limit(1))
    s.add(Auditoria(evento=EVENTO_EMPRESA_BORRADA, actor=actor[:80], detalle=detalle_auditoria(
        EVENTO_EMPRESA_BORRADA, empresa=empresa_id, usuario=usuario_id, filas=filas + 1)))
    return filas + 1


# ---------------------------------------------------------------- cuenta

def borrar_cuenta(s: Session, usuario_id: int, *, actor: str = "titular", registrar: bool = True) -> int:
    """Derecho de supresión de la cuenta: la cuenta, sus empresas y todo lo de ellas, sus causas y diagnósticos de
    prescripción, sus sesiones y sus códigos de acceso y de SMS. Los consentimientos quedan (son la prueba de lo que
    aceptó, con huellas). Devuelve cuántas empresas tenía."""
    verificacion_sms.bloquear_cambios_de_cuenta(s, usuario_id)
    u = s.get(Usuario, usuario_id)
    if u is None:
        raise ValueError("No existe esa cuenta.")
    ids = list(s.scalars(select(Empresa.id).where(Empresa.usuario_id == usuario_id).order_by(Empresa.id)))
    # filas de estado del SII primero, en orden de número (mismo orden que el trabajo y que «borrar empresa»)
    for eid in ids:
        sync.invalidar_pasada_en_vuelo(s, eid)
    if registrar:
        supresiones.registrar_supresion(s, alcance=supresiones.ALCANCE_CUENTA, actor=actor, usuario_id=usuario_id)
        _auditar_supresion(s, "cuenta", "usuarios", u, actor)
    for huella in (u.telefono_hash, u.email_hash):  # códigos pedidos para su celular o para su correo
        if huella:
            s.execute(delete(CodigoAcceso).where(CodigoAcceso.telefono_hash == huella))
    verificacion_sms.borrar_de_cuenta(s, u)  # códigos SMS para guardar la clave del SII
    if ids:
        _borrar_filas_de_empresas(s, ids)
    existentes = _existentes(s)
    for t in tablas_de_cuenta():  # causas y diagnósticos de prescripción, sesiones, empresas
        if t.name in existentes:
            s.execute(delete(t).where(t.c.usuario_id == usuario_id))
    s.execute(delete(Usuario).where(Usuario.id == usuario_id))
    s.expunge(u)
    s.add(Auditoria(evento="eliminar_cuenta", actor=actor[:80],
                    detalle=detalle_auditoria("eliminar_cuenta", empresas=len(ids))))
    return len(ids)


# ---------------------------------------------------------------- desconectar (2B.2)

def _refrescar_credenciales(s: Session, e: Empresa) -> None:
    """Codex E2-2B, hallazgo 1: la ruta pudo cargar la empresa antes de tomar la fila de estado. Si entretanto otra
    petición guardó una clave (guardar_clave toma la misma fila antes de cambiar la empresa), la sesión todavía la ve
    en None y asignarle None no escribe nada: la clave sobrevivía a la purga o a la desconexión. Bajo el bloqueo se
    vuelve a leer la fila de la empresa desde la base."""
    s.refresh(e)


def desconectar_sii(s: Session, e: Empresa, quitado: str, *, actor: str = "titular",
                    registrar: bool = True) -> tuple[SincronizacionSii, bool]:
    """Quita la clave guardada (`quitado="clave"`) o el aviso del mandato (`"mandato"`) de la empresa `e` (ya
    comprobada como de la cuenta). No borra datos: eso es «Borrar mis datos del SII».

    Decisiones (menor 4 de la revisión):
    - Quitar la clave retira la verificación del mandato que dio esa clave (`mandato_fuente` «clave» o sin fuente, filas
      antiguas): sin la clave ya no hay evidencia de que la cuenta sea de la empresa, y el trabajo no usa el
      mandatario. La que dio soporte (`admin verificar-mandato`) no depende de la clave y queda.
    - Quitar el mandato retira toda verificación, también la de soporte: si la persona vuelve a avisar, se verifica de
      nuevo.
    - `mandato_bloqueado` no se toca: es una decisión de soporte (`verificar-mandato --quitar`) que la persona no
      puede deshacer desde Mi IVA.
    La retirada se registra como supresión (Codex E2, hallazgo 9 y 2B-2): si se restaura una copia anterior,
    `rehacer-supresiones` la vuelve a aplicar (sin tocar los documentos) antes de habilitar el trabajo del SII.
    `registrar=False` solo desde esa reaplicación.
    Devuelve (fila de estado, si se retiró una verificación)."""
    if quitado not in ("clave", "mandato"):
        raise ValueError("quitado: clave o mandato.")
    est = sync.invalidar_pasada_en_vuelo(s, e.id)  # B2: antes de cambiar la empresa (mismo orden que el trabajo)
    _refrescar_credenciales(s, e)
    id_supresion = s.info.get(supresiones.ID_EN_CURSO)
    if registrar:
        id_supresion = supresiones.registrar_supresion(s, alcance=supresiones.ALCANCES_DESCONEXION[quitado],
                                                       actor=actor, empresa_id=e.id)
    tenia = est.mandatario_verificado is not None or est.verificado is True or est.titularidad is True
    if quitado == "clave":
        e.sii_rut_cifrado = e.sii_clave_cifrada = None
        retirar = tenia and est.mandato_fuente != "soporte"
        sigue = est.mandatario_avisado is not None
    else:
        est.mandatario_avisado = None
        retirar = tenia
        sigue = e.sii_clave_cifrada is not None
    if retirar:
        sync.quitar_verificacion_mandato(est)
    if not sigue:
        est.estado, est.mensaje_codigo, est.solicitada = "sin_conectar", None, None
    elif quitado == "clave":
        # queda el mandato: el mensaje dice lo mismo que hará el trabajo (avisar_mandatario) y vuelve a la cola
        est.estado = "pendiente"
        est.mensaje_codigo = "pendiente" if sync.mandato_verificado(est) else "por_verificar"
        est.solicitada = sync.ahora()
    _marcar_supresion(est, id_supresion)
    s.add(Auditoria(evento=EVENTO_SII_DESCONECTADO, actor=actor[:80], detalle=detalle_auditoria(
        EVENTO_SII_DESCONECTADO, empresa=e.id, quitado=quitado, verificacion_retirada=retirar)))
    return est, retirar


# ---------------------------------------------------------------- datos del SII de una empresa

def _documentos_sii(s: Session, empresa_id: int) -> tuple[list[int], set[tuple[str, str]]]:
    """Números y particiones (período, libro) de los documentos con origen «sii». El período y el libro van dentro
    del sobre: se abren sin instancias, como en contabilidad.asientos_desde_documentos."""
    ids, particiones = [], set()
    for doc_id, sello, valor in s.execute(select(Documento.id, Documento.sello, Documento.datos_cifrados).where(
            Documento.empresa_id == empresa_id, Documento.origen == "sii").order_by(Documento.id)):
        d = sobre.abrir_suelto(Documento, empresa_id, sello, valor)
        ids.append(doc_id)
        if d.get("periodo") and d.get("libro"):
            particiones.add((d["periodo"], d["libro"]))
    return ids, particiones


def _vaciar_campos_2_0(s: Session, empresa_id: int) -> tuple[int, set[tuple[str, str]]]:
    """Alcance «todo»: quita del sobre de los documentos que quedan (subidos por la persona o traspasados) los campos
    que solo trae el SII (registros_sii.CAMPOS_DOCUMENTO_2_0). Va por páginas de números para no cargar todo."""
    cambiados, particiones, ultimo = 0, set(), 0
    while True:
        docs = list(s.scalars(select(Documento).where(Documento.empresa_id == empresa_id, Documento.id > ultimo)
                              .order_by(Documento.id).limit(_LOTE)))
        if not docs:
            return cambiados, particiones
        for doc in docs:
            d = doc.abrir()
            con_valor = [k for k in CAMPOS_DOCUMENTO_2_0 if d.get(k) is not None]
            if con_valor:
                # sellar exige nombrar lo que se vacía (no borra campos en silencio): van con None
                doc.sellar({k: v for k, v in d.items() if k not in CAMPOS_DOCUMENTO_2_0} | dict.fromkeys(con_valor))
                cambiados += 1
                if d.get("periodo") and d.get("libro"):
                    particiones.add((d["periodo"], d["libro"]))
        ultimo = docs[-1].id
        s.flush()


def _reiniciar_estado(s: Session, e: Empresa, est: SincronizacionSii) -> None:
    """Desconecta la empresa del SII y deja la fila de estado como nueva: sin clave, sin aviso de mandato, sin
    verificación, sin huellas de lo bajado (si se vuelve a conectar, se baja todo de nuevo) y sin los avisos y la
    situación tributaria que trajo el SII. `mandato_bloqueado` (decisión de soporte) y `cargas_manuales` (lo que
    subió la persona) quedan."""
    e.sii_rut_cifrado = e.sii_clave_cifrada = None
    est.mandatario_avisado = None
    sync.quitar_verificacion_mandato(est)
    est.estado, est.mensaje_codigo, est.via, est.ultima_ok, est.intentos_fallidos = "sin_conectar", None, None, None, 0
    est.documentos, est.huellas, est.alertas, est.situacion, est.clave_rechazada = 0, {}, None, None, None
    est.lectura, est.relecturas, est.limites_libro, est.sin_respuesta, est.revisada = None, {}, {}, {}, None


def purgar_datos_sii(s: Session, empresa_id: int, alcance: str, *, actor: str = "titular",
                     registrar: bool = True) -> int:
    """«Borrar mis datos del SII» (decisión de Claudio del 30-11, B4: el cliente elige). `alcance` es el de la API:
    - "todo" (opción A): borra los documentos con origen «sii» y además vacía los campos 2.0 de los demás;
    - "solo_sii" (opción B): borra solo los documentos con origen «sii»; los demás quedan tal cual.
    En las dos: vacía las tablas de la base 2.0, desconecta la empresa del SII (si no, la pasada siguiente lo vuelve a
    traer), rehace los asientos de las particiones tocadas y deja el evento EVENTO_DATOS_SII_PURGADOS. La empresa,
    su plan de cuentas y sus remuneraciones quedan. Devuelve las filas borradas o cambiadas."""
    if alcance not in supresiones.ALCANCES_DATOS_SII:
        raise ValueError("Alcance de «Borrar mis datos del SII»: todo o solo_sii.")
    est = sync.invalidar_pasada_en_vuelo(s, empresa_id)  # B2: antes de borrar nada
    e = s.get(Empresa, empresa_id)
    if e is None:
        raise ValueError("No existe esa empresa.")
    _refrescar_credenciales(s, e)
    id_supresion = s.info.get(supresiones.ID_EN_CURSO)  # al rehacer: la entrada que se aplica
    if registrar:
        id_supresion = supresiones.registrar_supresion(s, alcance=supresiones.ALCANCES_DATOS_SII[alcance],
                                                       actor=actor, empresa_id=empresa_id)
        _auditar_supresion(s, "datos_sii", "empresas", e, actor)
    existentes, filas = _existentes(s), 0
    for t in tablas_sii():
        if t.name in existentes:
            filas += s.execute(delete(t).where(t.c.empresa_id == empresa_id)).rowcount or 0
    ids, particiones = _documentos_sii(s, empresa_id)
    for i in range(0, len(ids), _LOTE):
        parte = ids[i:i + _LOTE]
        # los asientos también cuentan en `filas` (Codex E2-2B, hallazgo 10)
        filas += s.execute(delete(contabilidad.Asiento).where(contabilidad.Asiento.empresa_id == empresa_id,
                                                              contabilidad.Asiento.documento_id.in_(parte))
                           .execution_options(synchronize_session=False)).rowcount or 0
        filas += s.execute(delete(Documento).where(Documento.id.in_(parte))
                           .execution_options(synchronize_session=False)).rowcount or 0
    if alcance == "todo":
        cambiados, otras = _vaciar_campos_2_0(s, empresa_id)
        filas += cambiados
        particiones |= otras
    for periodo, libro in sorted(particiones):
        contabilidad.asientos_desde_documentos(s, empresa_id, periodo, libro)
    _reiniciar_estado(s, e, est)
    _marcar_supresion(est, id_supresion)
    s.add(Auditoria(evento=EVENTO_DATOS_SII_PURGADOS, actor=actor[:80], detalle=detalle_auditoria(
        EVENTO_DATOS_SII_PURGADOS, empresa=empresa_id, filas=filas,
        estado=supresiones.ALCANCES_DATOS_SII[alcance])))
    return filas


# ---------------------------------------------------------------- marca de lo aplicado (Codex E2, hallazgos 7 y 9)
# La empresa sigue existiendo después de una purga o una desconexión, así que la huella de su fila no dice si la copia
# restaurada ya tiene esa supresión. Por eso cada una deja su id en la fila de estado, en la misma transacción: viaja
# con la base en los respaldos, y al rehacer (o al repetir la orden) una supresión ya marcada no se vuelve a aplicar
# sobre lo que se cargó o se conectó después.
MAX_MARCAS = 100


def _marcar_supresion(est: SincronizacionSii, id_supresion: str | None) -> None:
    if id_supresion:
        est.supresiones = [*(x for x in (est.supresiones or []) if x != id_supresion), id_supresion][-MAX_MARCAS:]


def _ya_aplicada(s: Session, empresa_id: int) -> bool:
    id_supresion = s.info.get(supresiones.ID_EN_CURSO)
    return bool(id_supresion) and id_supresion in (sync.estado_de(s, empresa_id).supresiones or [])


# ---------------------------------------------------------------- reaplicación después de restaurar (2B.6)
# `rehacer` ya comprobó por la huella que la fila es la misma que se borró; aquí no se vuelve a registrar.

@supresiones.aplicador(supresiones.ALCANCE_CUENTA)
def _rehacer_cuenta(s: Session, filas: list) -> None:
    borrar_cuenta(s, filas[0].id, actor=supresiones.actor_ejecucion(), registrar=False)


@supresiones.aplicador(supresiones.ALCANCE_EMPRESA)
def _rehacer_empresa(s: Session, filas: list) -> None:
    borrar_empresa(s, filas[0].id, actor=supresiones.actor_ejecucion(), registrar=False)


@supresiones.aplicador(supresiones.ALCANCE_DATOS_SII_TODO)
def _rehacer_datos_sii_todo(s: Session, filas: list) -> bool:
    if _ya_aplicada(s, filas[0].id):
        return False
    purgar_datos_sii(s, filas[0].id, "todo", actor=supresiones.actor_ejecucion(), registrar=False)
    return True


@supresiones.aplicador(supresiones.ALCANCE_DATOS_SII_SOLO)
def _rehacer_datos_sii_solo(s: Session, filas: list) -> bool:
    if _ya_aplicada(s, filas[0].id):
        return False
    purgar_datos_sii(s, filas[0].id, "solo_sii", actor=supresiones.actor_ejecucion(), registrar=False)
    return True


@supresiones.aplicador(supresiones.ALCANCE_SII_CLAVE)
def _rehacer_quitar_clave(s: Session, filas: list) -> bool:
    if _ya_aplicada(s, filas[0].id):
        return False
    desconectar_sii(s, filas[0], "clave", actor=supresiones.actor_ejecucion(), registrar=False)
    return True


@supresiones.aplicador(supresiones.ALCANCE_SII_MANDATO)
def _rehacer_quitar_mandato(s: Session, filas: list) -> bool:
    if _ya_aplicada(s, filas[0].id):
        return False
    desconectar_sii(s, filas[0], "mandato", actor=supresiones.actor_ejecucion(), registrar=False)
    return True
