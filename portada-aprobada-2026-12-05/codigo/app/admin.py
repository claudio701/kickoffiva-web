"""Tareas de administración. En Google Cloud se ejecutan como Cloud Run Jobs (ver deploy/GOOGLE-CLOUD.md).

    python -m app.admin generar-llaves          llaves nuevas para desarrollo (base64)
    python -m app.admin migrar                  aplica las migraciones de Alembic
    python -m app.admin verificar-base          revisa permisos, triggers, restricciones de formato y migraciones (como
                                                la cuenta de la app)
    python -m app.admin exportar-firmas ARCHIVO CSV para presentar la petición: nombre, región y día de confirmación
                                                (día de Chile) de cada firma confirmada; sin RUT ni correo
    python -m app.admin limpiar                 borra lo que venció según la política de privacidad
    python -m app.admin recifrar                vuelve a sellar con la llave activa lo sellado con llaves anteriores y
                                                rehace la fila testigo de las llaves
    python -m app.admin feedback-chat [--motivos]
                                                totales del «me sirvió / no me sirvió» del chat; los últimos motivos
                                                solo con --motivos y en una terminal
    python -m app.admin buscar-firma RUT [--datos]
                                                dice si un RUT firmó (para solicitudes de acceso o supresión); el nombre
                                                y el correo solo con --datos y en una terminal
    python -m app.admin borrar-firma RUT        borra la firma de un RUT y el contacto que nació de su casilla
                                                «revisar_caso» (derecho de supresión)
    python -m app.admin cifrado-total ejecutar|verificar|limpiar|revertir
                                                traspaso de los datos existentes al formato de sobres (app/cifrado_total.py)
    python -m app.admin compactar [--solo-analizar]
                                                reescribe las tablas tocadas por el traspaso (VACUUM FULL + ANALYZE) para
                                                que no queden restos de lo vaciado; se corre con la cuenta del migrador
    python -m app.admin parametros-remu [ARCHIVO.json]
                                                carga o reemplaza los indicadores previsionales del mes
                                                (UF, UTM, topes, tasas AFP/SIS/cesantía, asignación familiar);
                                                sin archivo usa app/remuneraciones/parametros_previred.json
    python -m app.admin abogado CORREO [--quitar]   rol de abogado para una cuenta ya creada (confirmar antes que
                                                es de esa persona: el registro no verifica el correo)
    python -m app.admin verificar-mandato [ID] [--quitar]
                                                sin ID: empresas que avisaron el mandato y falta verificar; con ID:
                                                Kickoff confirmó que la cuenta es de esa empresa (habilita el mandatario)
    python -m app.admin levantar-mandatario [N] sin N: cortes vigentes de la vía del mandatario (el SII rechazó su
                                                clave); con N: levanta ese corte y los demás de la misma clave
                                                (revisar antes la clave)
    python -m app.admin respaldar               exporta la base a RESPALDOS_BUCKET, espera a que Cloud SQL termine y
                                                sale con error si la exportación falla
    python -m app.admin rehacer-supresiones --archivo X.json --desde AAAA-MM-DDTHH:MM:SSZ [--simular]
                                                después de restaurar una copia: vuelve a aplicar las supresiones
                                                registradas desde la hora de esa copia (app/supresiones.py)

Llaves: «migrar», «respaldar», «parametros-remu», «compactar», «generar-llaves» y «limpiar» corren sin llaves de
cifrado (son las órdenes del migrador y de las tareas programadas que no leen datos). Todas las demás exigen las
llaves y, antes de hacer nada, comprueban contra la fila testigo que sean las de esta base.
"""

from __future__ import annotations

import argparse
import csv
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, update
from sqlalchemy import inspect as inspeccionar
from sqlalchemy.orm.exc import StaleDataError

from . import cifrado, sobre
from . import rut as rutmod
from .cifrado import cifrador, generar_llave_b64
from .config import RAIZ, config
from .db import sesion
from .modelos import (Auditoria, Contacto, Conversacion, Empresa, Firma, LlaveTestigo, MensajeProcesado,
                      SesionUsuario, Trabajador, Usuario)
from .seguridad import detalle_auditoria
from .supresiones import ALCANCE_FIRMA, actor_ejecucion, registrar_supresion

RETENCION_FIRMA_PENDIENTE = timedelta(days=30)
RETENCION_CONVERSACION = timedelta(days=90)
RETENCION_MENSAJES_PROCESADOS = timedelta(days=7)
LOTE_RECIFRAR = 500
ULTIMOS_VOTOS = 200  # votos recientes entre los que se buscan los que traen motivo
# Órdenes que corren sin llaves de cifrado (cuenta del migrador, o tareas que no leen datos): no las exigen ni
# llaman a la autoprueba. Todas las demás sí.
SIN_LLAVES = frozenset({"migrar", "respaldar", "parametros-remu", "compactar", "generar-llaves", "limpiar",
                         "limpiar-identity"})


def _actor() -> str:
    """La identidad de la ejecución (supresiones.actor_ejecucion: la ejecución del trabajo de Cloud Run, que en los
    registros de auditoría de Cloud Run lleva a quien la lanzó) o la palabra fija «consola» fuera de Google Cloud;
    nunca el usuario del computador."""
    return actor_ejecucion("consola")


def _auditar(s, evento: str, **claves) -> None:
    """Evento de auditoría. El detalle pasa por el validador único: solo claves del catálogo."""
    s.add(Auditoria(evento=evento, actor=_actor()[:80], detalle=detalle_auditoria(evento, **claves)))


def _una_vez_mas(operacion):
    """Una orden que cambia un sobre puede chocar con otro proceso que cambió la misma fila (StaleDataError). Se
    vuelve a leer la fila y se reintenta una vez; si choca de nuevo, el error sigue."""
    try:
        return operacion()
    except StaleDataError:
        return operacion()


def migrar() -> None:
    from alembic import command
    from alembic.config import Config as AlembicConfig

    cfg = AlembicConfig(str(RAIZ / "alembic.ini"))
    cfg.set_main_option("script_location", str(RAIZ / "migrations"))
    command.upgrade(cfg, "head")
    print("Migraciones aplicadas.")


FORMATO_V2 = r"^v2\.[0-9a-f]{8}\.[A-Za-z0-9_-]{38,}$"
FORMATO_SELLO = r"^[A-Za-z0-9_-]{22}$"
FORMATO_HUELLA = r"^[0-9a-f]{64}$"


def _revisar_cifrado_total(s, falla) -> list[tuple[str, bool | None, str]]:
    """PostgreSQL: disparadores, restricciones de formato, columnas antiguas y valores fuera de formato. Se adapta a
    la fase: entre la 0014 y la 0015 todavía existen lineas_asiento, su disparador y las columnas antiguas."""
    from sqlalchemy import text

    from .cifrado_total import ESPECIFICACIONES, estadisticas_con_restos

    r: list[tuple[str, bool | None, str]] = []
    insp = inspeccionar(s.connection())
    tablas = set(insp.get_table_names())
    contraida = "lineas_asiento" not in tablas
    triggers = set(s.scalars(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")))
    esperados = {"auditoria_solo_agregar", "consentimientos_solo_agregar", "auditoria_sin_truncate",
                 "consentimientos_sin_truncate"} | (set() if contraida else {"lineas_cuadradas"})
    faltan = sorted(esperados - triggers)
    r.append(("triggers", not faltan, ", ".join(sorted(triggers)) + (f" (faltan: {', '.join(faltan)})" if faltan else "")))
    r.append(("auditoría no se vacía", falla("TRUNCATE auditoria"), "trigger sin_truncate"))

    if "llaves_testigo" not in tablas:
        r.append(("cifrado total", False, "falta la migración 0014: no hay sellos ni sobres"))
        return r
    restricciones = set(s.scalars(text(
        "SELECT conname FROM pg_constraint WHERE contype = 'c' AND convalidated "
        "AND connamespace = current_schema()::regnamespace")))
    esperadas, antiguas, fuera = set(), [], []
    for esp in ESPECIFICACIONES:
        t, col = esp.tabla, esp.sobre
        esperadas.add(f"ck_{t}_sello")
        esperadas |= {f"ck_{t}_{h}" for h in esp.huellas}
        if contraida or not esp.contexto:  # las que ya venían cifradas admiten v1 hasta la 0015
            esperadas.add(f"ck_{t}_{col}_v2")
        columnas = {c["name"] for c in insp.get_columns(t)}
        antiguas += [f"{t}.{c}" for c in (*esp.antiguas, *([esp.resguardo] if esp.resguardo else [])) if c in columnas]
        condiciones = [f"sello IS NULL OR sello !~ '{FORMATO_SELLO}'", f"{col} IS NULL OR {col} !~ '{FORMATO_V2}'"]
        condiciones += [f"{h} IS NULL OR {h} !~ '{FORMATO_HUELLA}'" for h in esp.huellas]
        n = s.scalar(text(f"SELECT count(*) FROM {t} WHERE " + " OR ".join(f"({c})" for c in condiciones)))
        if n:
            fuera.append(f"{t}={n}")
    faltan = sorted(esperadas - restricciones)
    r.append(("restricciones de formato", not faltan,
              f"{len(esperadas) - len(faltan)} de {len(esperadas)}" + (f" (faltan: {', '.join(faltan)})" if faltan else "")))
    r.append(("valores fuera de formato", not fuera,
              ", ".join(fuera) if fuera else "0 en sellos, sobres y huellas nuevas de las 15 tablas"))
    if contraida:
        r.append(("columnas antiguas eliminadas", not antiguas, ", ".join(antiguas) if antiguas else "ninguna queda"))
    else:
        r.append(("columnas antiguas eliminadas", None,
                  f"base entre la 0014 y la 0015: quedan {len(antiguas)} columnas antiguas hasta la 0015"))
    restos = estadisticas_con_restos(s.connection(), {t: _Columnas(insp, t) for t in tablas})
    restos.pop("lineas_asiento", None)  # de una tabla vacía no se pueden rehacer: se van con la 0015
    r.append(("estadísticas sin valores antiguos", not restos,
              ", ".join(f"{k}: {v} columnas" for k, v in restos.items()) + " (corre «compactar» con la cuenta del migrador)"
              if restos else "sin restos"))
    return r


def modelos_base_2_0() -> list[type]:
    """Los modelos con sobre que no traspasó el cifrado total (las tablas de la base 2.0: las 8 de la 0016 y
    notificaciones_sii de la 0017). Salen de sobre.REGISTRO menos cifrado_total.ESPECIFICACIONES: una tabla con sobre
    nueva entra sola en verificar-base."""
    from .cifrado_total import ESPECIFICACIONES
    from .miva import modelo_registros_sii  # noqa: F401 - deja completo sobre.REGISTRO

    traspasadas = {esp.tabla for esp in ESPECIFICACIONES}
    return [m for m in sobre.REGISTRO if m.__tablename__ not in traspasadas]


def _huellas_de(modelo) -> list[str]:
    """Columnas de huella HMAC del modelo (las «*_hash» de 64 caracteres hexadecimales)."""
    return [c.key for c in modelo.__table__.columns if c.key.endswith("_hash")]


def _fuera_de_formato(s, modelo, pg: bool) -> int:
    """Filas con sello, sobre v2 o huellas fuera de formato. En PostgreSQL lo cuenta la base; en SQLite (sin
    expresiones regulares) se revisa fila por fila."""
    import re

    from sqlalchemy import text

    t, col, huellas = modelo.__tablename__, modelo.__sobre__, _huellas_de(modelo)
    if pg:
        condiciones = [f"sello IS NULL OR sello !~ '{FORMATO_SELLO}'", f"{col} IS NULL OR {col} !~ '{FORMATO_V2}'"]
        condiciones += [f"{h} IS NULL OR {h} !~ '{FORMATO_HUELLA}'" for h in huellas]
        return s.scalar(text(f"SELECT count(*) FROM {t} WHERE " + " OR ".join(f"({c})" for c in condiciones)))
    formatos = [("sello", re.compile(FORMATO_SELLO)), (col, re.compile(FORMATO_V2))]
    formatos += [(h, re.compile(FORMATO_HUELLA)) for h in huellas]
    columnas = [modelo.__table__.c[c] for c, _ in formatos]
    n = 0
    for fila in s.execute(select(*columnas)).yield_per(1000):
        if any(not isinstance(v, str) or f.search(v) is None for v, (_, f) in zip(fila, formatos)):
            n += 1
    return n


def _revisar_base_2_0(s, pg: bool) -> list[tuple[str, bool | None, str]]:
    """Las tablas de la base 2.0 (lote 2C.3): restricciones de formato (solo PostgreSQL) y valores fuera de formato
    (los dos motores). Solo las tablas que existen: entre la 0015 y la 0016 todavía no están."""
    from sqlalchemy import text

    existentes = set(inspeccionar(s.connection()).get_table_names())
    modelos = [m for m in modelos_base_2_0() if m.__tablename__ in existentes]
    if not modelos:
        return [("base 2.0", None, "sin tablas de la 0016 en esta base")]
    r: list[tuple[str, bool | None, str]] = []
    if pg:
        restricciones = set(s.scalars(text(
            "SELECT conname FROM pg_constraint WHERE contype = 'c' AND convalidated "
            "AND connamespace = current_schema()::regnamespace")))
        esperadas = set()
        for m in modelos:
            t = m.__tablename__
            esperadas |= {f"ck_{t}_sello", f"ck_{t}_{m.__sobre__}_v2"} | {f"ck_{t}_{h}" for h in _huellas_de(m)}
        faltan = sorted(esperadas - restricciones)
        r.append(("base 2.0: restricciones de formato", not faltan,
                  f"{len(esperadas) - len(faltan)} de {len(esperadas)}" + (f" (faltan: {', '.join(faltan)})" if faltan else "")))
    fuera = [f"{m.__tablename__}={n}" for m in modelos if (n := _fuera_de_formato(s, m, pg))]
    r.append(("base 2.0: valores fuera de formato", not fuera,
              ", ".join(fuera) if fuera else f"0 en sellos, sobres y huellas de las {len(modelos)} tablas"))
    return r


class _Columnas:
    """Lo mínimo de una tabla reflejada que usa estadisticas_con_restos: `x in tabla.c`."""

    def __init__(self, insp, tabla: str):
        self.c = {c["name"] for c in insp.get_columns(tabla)}


def sentencia_falla(s, sql: str) -> bool:
    """¿La base rechaza `sql`? Lo prueba en un punto de guardado que SIEMPRE se deshace, también cuando la sentencia
    funciona (revisión de Codex de la Etapa 2, hallazgo preexistente): antes, si faltaba la protección, el punto de
    guardado se liberaba y la transacción exterior confirmaba, p. ej., `DELETE FROM auditoria` o `TRUNCATE auditoria`.
    True si la sentencia falló (lo esperado: falta de permiso o trigger)."""
    from sqlalchemy import text

    punto = s.begin_nested()
    try:
        s.execute(text(sql))
    except Exception:  # noqa: BLE001 - se espera un error de permisos o del trigger
        if punto.is_active:
            punto.rollback()
        return True
    punto.rollback()  # funcionó: lo que hizo no puede quedar
    return False


def verificar_base() -> list[tuple[str, bool | None, str]]:
    """Revisa, con el usuario con que corre (en Cloud Run: la cuenta de la app), que la base quedó como debe:
    migraciones al día, sin permiso de DDL, auditoría solo-agregar, restricciones de formato de sellos, sobres y
    huellas, ningún valor fuera de formato y cuántas filas hay.
    Devuelve (revisión, ok, detalle); ok=None = no aplica (por ejemplo, en SQLite)."""
    from alembic.config import Config as AlembicConfig
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from sqlalchemy import func, text

    from .db import motor

    cfg = AlembicConfig(str(RAIZ / "alembic.ini"))
    cfg.set_main_option("script_location", str(RAIZ / "migrations"))
    cabeza = ScriptDirectory.from_config(cfg).get_current_head()
    r: list[tuple[str, bool | None, str]] = []
    try:
        with motor().connect() as con:
            actual = MigrationContext.configure(con).get_current_revision()
        r.append(("migraciones al día", actual == cabeza, f"base {actual}, código {cabeza}"))
    except Exception:  # noqa: BLE001 - la app no tiene permiso sobre alembic_version (es del migrador)
        actual = None
        r.append(("migraciones al día", None, f"esta cuenta no lee alembic_version; el código va en {cabeza}"))
    pg = motor().dialect.name == "postgresql"
    with sesion() as s:
        _auditar(s, "verificar_base", revision=actual)
        s.flush()
        if pg:
            def falla(sql: str) -> bool:
                return sentencia_falla(s, sql)

            usuario = s.scalar(text("SELECT current_user"))
            r.append(("sin permiso de DDL", falla("CREATE TABLE _prueba_ddl (id integer)"), usuario))
            r.append(("auditoría no se modifica", falla("UPDATE auditoria SET actor = actor"), "trigger solo_agregar"))
            r.append(("auditoría no se borra", falla("DELETE FROM auditoria"), "trigger solo_agregar"))
            r.append(("indicadores solo lectura", falla("UPDATE parametros_mensuales SET fuente = fuente"), ""))
            r += _revisar_cifrado_total(s, falla)
            r.append(("límite por consulta", True, s.scalar(text("SHOW statement_timeout"))))
        else:
            r.append(("permisos y triggers", None,
                      f"permisos, triggers y restricciones de formato no aplican en {motor().dialect.name}: solo PostgreSQL"))
        r += _revisar_base_2_0(s, pg)
        from .prescripcion.modelo import DiagnosticoPrescripcion
        conteo = {m.__tablename__: s.scalar(select(func.count()).select_from(m))
                  for m in (Firma, Usuario, Empresa, Trabajador, DiagnosticoPrescripcion)}
        conteo["firmas_confirmadas"] = s.scalar(select(func.count()).select_from(Firma).where(Firma.confirmada.is_not(None)))
        r.append(("filas", True, ", ".join(f"{k}={v}" for k, v in conteo.items())))
    return r


def _imprimir_verificacion() -> None:
    resultados = verificar_base()
    for nombre, ok, detalle in resultados:
        print(f"[{'OK' if ok else 'n/a' if ok is None else 'FALLA'}] {nombre}: {detalle}")
    if any(ok is False for _, ok, _ in resultados):
        sys.exit(1)


def exportar_firmas(archivo: str) -> None:
    """Listado para presentar la petición: nombre, región y día de confirmación de cada firma confirmada.

    Sin RUT ni correo: el texto de adhesión que aceptó cada persona (consentimientos.TEXTOS, «adhesion_peticion»)
    autoriza a incluir solo su nombre y su región entre los adherentes. El día es el de Chile en que confirmó
    (`confirmada_dia`), no la fecha UTC del instante: quien confirma a las 21:30 de Chile confirmó ese día, no el
    siguiente."""
    from zoneinfo import ZoneInfo

    def dia_de_chile(firma: Firma) -> str:
        if firma.confirmada_dia is not None:
            return firma.confirmada_dia.isoformat()
        # fila antigua sin el día guardado: el instante (UTC) llevado a la hora de Chile
        instante = firma.confirmada if firma.confirmada.tzinfo else firma.confirmada.replace(tzinfo=timezone.utc)
        return instante.astimezone(ZoneInfo("America/Santiago")).date().isoformat()

    n = 0
    with sesion() as s, open(archivo, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["nombre", "region", "fecha_confirmacion"])
        for firma in s.scalars(select(Firma).where(Firma.confirmada.is_not(None)).order_by(Firma.id)):
            d = firma.abrir()
            fila = [d["nombre"], d.get("region") or "", dia_de_chile(firma)]
            # neutraliza fórmulas de planilla (= + - @)
            w.writerow(["'" + x if x[:1] in "=+-@\t\r" else x for x in fila])
            n += 1
        _auditar(s, "exportar_firmas", filas=n)
    print(f"{n} firmas exportadas a {archivo}. El RUT y el correo no se exportan.")


def limpiar() -> None:
    ahora = datetime.now(timezone.utc)
    with sesion() as s:
        a = s.execute(delete(Firma).where(Firma.confirmada.is_(None), Firma.creada < ahora - RETENCION_FIRMA_PENDIENTE)).rowcount
        b = s.execute(delete(Conversacion).where(Conversacion.actualizada < ahora - RETENCION_CONVERSACION)).rowcount
        c = s.execute(delete(MensajeProcesado).where(MensajeProcesado.creado < ahora - RETENCION_MENSAJES_PROCESADOS)).rowcount
        d = s.execute(delete(SesionUsuario).where(SesionUsuario.vence < ahora)).rowcount
        from .miva.acceso_celular import limpiar_vencidos
        e = limpiar_vencidos(s)  # códigos de acceso (por WhatsApp o por correo) de hace más de un día
        _auditar(s, "limpiar", firmas_pendientes=a, conversaciones=b, mensajes_procesados=c, sesiones=d, codigos_acceso=e)
    print(f"Borradas: {a} firmas sin confirmar, {b} conversaciones, {c} ids de mensajes, {d} sesiones vencidas, "
          f"{e} códigos de acceso.")


def columnas_cifradas() -> list[tuple]:
    """Toda columna de sobre sellada con la llave de datos: (modelo, columna). Sale de sobre.REGISTRO, así que no
    se puede olvidar ninguna. (empresas.sii_* no va aquí: la cifra KMS con la llave claves-sii, que no rota con
    LLAVE_DATOS.)"""
    return [(m, m.__sobre__) for m in sobre.REGISTRO]


def _recifrar_lote(modelo, ultimo, lote: int) -> tuple[int, int, object]:
    """Un lote de un modelo, en su propia transacción. Devuelve (filas leídas, sobres vueltos a sellar, última
    llave primaria)."""
    c = cifrador()
    pk = inspeccionar(modelo).primary_key[0]
    columna = getattr(modelo, modelo.__sobre__)
    hechos = 0
    with sesion() as s:
        consulta = select(modelo).order_by(pk).limit(lote)
        if ultimo is not None:
            consulta = consulta.where(pk > ultimo)
        if modelo.__sin_version__:
            # Conversación: lleva su propio control (update condicionado a versión y sello). El sobre se arma suelto y
            # solo entra si nadie cambió la fila entretanto; si la cambiaron, ya quedó sellada con la llave activa.
            filas = s.execute(consulta.with_only_columns(pk, modelo.sello, modelo.version, columna)).all()
            for llave, sello, version, valor in filas:
                if not c.necesita_recifrar(valor):
                    continue
                nuevo = sobre.sellar_suelto(modelo, None, sello, sobre.abrir_suelto(modelo, None, sello, valor))
                hechos += s.execute(update(modelo).where(pk == llave, modelo.sello == sello, modelo.version == version)
                                    .values({modelo.__sobre__: nuevo})
                                    .execution_options(synchronize_session=False)).rowcount
            return len(filas), hechos, filas[-1][0] if filas else ultimo
        filas = list(s.scalars(consulta))
        for fila in filas:
            if c.necesita_recifrar(getattr(fila, modelo.__sobre__)):
                fila.sellar(fila.abrir())  # se abre con la llave anterior y al guardar se sella con la activa
                hechos += 1
        return len(filas), hechos, getattr(filas[-1], pk.key) if filas else ultimo


def recifrar(lote: int = LOTE_RECIFRAR) -> dict:
    """Vuelve a sellar con la llave de datos activa todo sobre sellado con una llave anterior, por lotes sobre la
    llave primaria de cada modelo (una transacción por lote), y rehace la fila testigo con las llaves cargadas: sin
    eso, al quitar la llave anterior ningún proceso volvería a arrancar. Devuelve los conteos."""
    from sqlalchemy import func

    c = cifrador()
    total = 0
    for modelo in sobre.REGISTRO:
        ultimo = None
        while True:
            leidas, hechos, ultimo = _una_vez_mas(lambda: _recifrar_lote(modelo, ultimo, lote))
            total += hechos
            if leidas < lote:
                break
    with sesion() as s:
        testigos = list(s.scalars(select(LlaveTestigo).order_by(LlaveTestigo.id)))
        for fila in testigos:
            nuevo = cifrado.testigo_nuevo()
            fila.sello, fila.sobre, fila.huella = nuevo["sello"], nuevo["sobre"], nuevo["huella"]
        quedan = sum(s.scalar(select(func.count()).select_from(m)
                              .where(getattr(m, m.__sobre__).not_like(f"v2.{c.id_activa}.%"))) for m in sobre.REGISTRO)
        _auditar(s, "recifrar", filas=total, llave=c.id_activa)
    print(f"{total} sobres vueltos a sellar con la llave {c.id_activa}. Quedan {quedan} con otra llave.")
    print(f"Fila testigo de las llaves: {'rehecha' if testigos else 'no existe (la crea «cifrado-total ejecutar»)'}.")
    return {"filas": total, "quedan": quedan, "testigos": len(testigos), "llave": c.id_activa}


def compactar(solo_analizar: bool = False) -> bool:
    """Reescribe las tablas que tocó el traspaso para que en sus archivos no queden restos de lo vaciado: en
    PostgreSQL vaciar o eliminar una columna no borra sus datos del disco hasta que la tabla se reescribe, y las
    estadísticas del planificador guardan valores de muestra hasta el siguiente ANALYZE. Con `solo_analizar` solo
    rehace las estadísticas (rápido y sin bloquear). Se corre con la cuenta dueña de las tablas (la del migrador),
    sin llaves y fuera de transacción. VACUUM FULL toma cada tabla en exclusiva mientras la reescribe."""
    from sqlalchemy import text

    from .cifrado_total import TABLAS_TOCADAS, estadisticas_con_restos
    from .db import motor

    m = motor()
    if m.dialect.name != "postgresql":
        print(f"compactar: no aplica en {m.dialect.name} (solo PostgreSQL).")
        return True
    orden = "ANALYZE" if solo_analizar else "VACUUM (FULL, ANALYZE)"
    pendientes = []
    with m.connect() as con:
        # VACUUM no corre dentro de una transacción. Con el controlador pg8000 la comprobación de la conexión al
        # sacarla del grupo (pool_pre_ping) deja una transacción abierta, y pasar a AUTOCOMMIT no la cierra: se
        # cierra aquí a mano antes de cambiar de modo.
        con.connection.rollback()
        con = con.execution_options(isolation_level="AUTOCOMMIT")
        insp = inspeccionar(con)
        tablas = [t for t in TABLAS_TOCADAS if t in set(insp.get_table_names())]
        ajenas = [t for t in tablas if not con.execute(text(
            "SELECT pg_has_role(current_user, tableowner, 'USAGE') FROM pg_tables "
            "WHERE schemaname = current_schema() AND tablename = :t"), {"t": t}).scalar()]
        if ajenas:
            # PostgreSQL no da error a quien no es dueño: avisa y se salta la tabla. Aquí se dice claro.
            print("compactar se corre con la cuenta dueña de las tablas (la del migrador). Esta cuenta no es dueña de: "
                  + ", ".join(ajenas) + ". No se hizo nada.")
            return False
        con.exec_driver_sql("SET statement_timeout = 0")  # reescribir una tabla grande pasa del límite por consulta
        for t in tablas:
            t0 = time.perf_counter()
            try:
                con.exec_driver_sql(f'{orden} "{t}"')
                print(f"  {t}: {time.perf_counter() - t0:.2f} s")
            except Exception as x:  # noqa: BLE001 - tabla en uso (límite de espera por bloqueo) u otro error de la base
                pendientes.append(t)
                print(f"  {t}: NO SE PUDO ({type(x).__name__}); vuelve a intentar sin tráfico")
        restos = estadisticas_con_restos(con, {t: _Columnas(insp, t) for t in tablas})
    with sesion() as s:
        _auditar(s, "compactar", estado=("solo_analizar" if solo_analizar else "completo") if not pendientes else "incompleto")
    print(f"compactar: {orden} en {len(tablas) - len(pendientes)} de {len(tablas)} tablas.")
    if "lineas_asiento" in restos:
        print("  lineas_asiento está vacía y PostgreSQL no rehace las estadísticas de una tabla vacía: sus valores de "
              "muestra siguen en el catálogo hasta que la migración 0015 elimine la tabla.")
    otros = {k: v for k, v in restos.items() if k != "lineas_asiento"}
    if otros:
        print("  Quedan estadísticas con valores antiguos en: " + ", ".join(f"{k} ({v} columnas)" for k, v in otros.items()))
    return not pendientes and not otros


ESPERA_RESPALDO_S = 3300  # 55 min: el trabajo kickoffiva-respaldar corre con --task-timeout=3600 (B.9.2)
INTERVALO_RESPALDO_S = 10
FALLAS_SEGUIDAS_RESPALDO = 3  # consultas seguidas del estado de la operación que pueden fallar antes de rendirse


class RespaldoFallido(Exception):
    """La exportación no terminó bien. El mensaje lleva el nombre de la operación y los códigos de error de Cloud SQL
    (sin el texto de los errores)."""


class _ClienteSqlAdmin:
    """API de administración de Cloud SQL con la cuenta del trabajo (en el trabajo kickoffiva-respaldar, la del
    migrador con el rol kickoffivaExportarSql). Renueva el permiso de acceso cuando vence."""

    BASE = "https://sqladmin.googleapis.com/v1"

    def __init__(self):
        import google.auth

        self._cred, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])

    def _cabeceras(self) -> dict:
        import google.auth.transport.requests

        if not self._cred.valid:
            self._cred.refresh(google.auth.transport.requests.Request())
        return {"Authorization": f"Bearer {self._cred.token}"}

    def exportar(self, proyecto: str, instancia: str, cuerpo: dict) -> dict:
        import httpx

        r = httpx.post(f"{self.BASE}/projects/{proyecto}/instances/{instancia}/export", headers=self._cabeceras(),
                       json=cuerpo, timeout=30)
        r.raise_for_status()
        return r.json()

    def operacion(self, proyecto: str, nombre: str) -> dict:
        import httpx

        r = httpx.get(f"{self.BASE}/projects/{proyecto}/operations/{nombre}", headers=self._cabeceras(), timeout=30)
        r.raise_for_status()
        return r.json()


def _codigos_error(op: dict) -> str:
    errores = (op.get("error") or {}).get("errors") or []
    codigos = sorted({str(e.get("code") or "sin_codigo") for e in errores if isinstance(e, dict)})
    return ", ".join(codigos) or "sin_codigo"


def respaldar(cliente=None, dormir=time.sleep, reloj=time.monotonic, espera_s: float | None = None) -> str:
    """Exporta la base a gs://RESPALDOS_BUCKET/kickoffiva-AAAA-MM-DD-HHMM.sql.gz (bucket con retención bloqueada) y
    ESPERA a que la operación de Cloud SQL termine (la API solo la inicia). Si la operación termina con error, no
    termina dentro de la espera (RESPALDO_ESPERA_S, por omisión 55 min) o no se puede consultar su estado, lanza
    RespaldoFallido y la orden sale con código 1. Deja en la auditoría «respaldar» con el destino y el estado.

    La hora del nombre se toma ANTES de pedir la exportación: sirve como `--desde` de rehacer-supresiones al restaurar
    esa copia (lo registrado desde esa hora puede no estar en la copia). Devuelve el destino."""
    bucket = os.environ["RESPALDOS_BUCKET"]
    proyecto, _, instancia = os.environ["CLOUD_SQL_INSTANCIA"].split(":")
    espera_s = float(os.environ.get("RESPALDO_ESPERA_S", ESPERA_RESPALDO_S)) if espera_s is None else espera_s
    cliente = cliente or _ClienteSqlAdmin()
    inicio = datetime.now(timezone.utc)
    uri = f"gs://{bucket}/kickoffiva-{inicio:%Y-%m-%d-%H%M}.sql.gz"

    def anotar(estado: str) -> None:
        with sesion() as s:
            _auditar(s, "respaldar", uri=uri, estado=estado)

    try:
        op = cliente.exportar(proyecto, instancia, {"exportContext": {
            "fileType": "SQL", "uri": uri, "databases": [os.environ.get("CLOUD_SQL_BASE", "kickoffiva")],
            "offload": True}})
    except Exception as x:  # noqa: BLE001 - Codex E2, hallazgo 14: el pedido inicial también queda en la auditoría
        codigo = getattr(getattr(x, "response", None), "status_code", None)
        if isinstance(codigo, int) and 400 <= codigo < 500:  # rechazo confirmado (permisos, pedido inválido)
            anotar("falla")
            raise RespaldoFallido(f"Cloud SQL rechazó la exportación (HTTP {codigo}).") from None
        anotar("sin_estado")  # tiempo agotado, corte o 5xx: Cloud SQL pudo haberla aceptado
        raise RespaldoFallido(f"no se supo si Cloud SQL aceptó la exportación ({type(x).__name__}); revisa con "
                              f"«gcloud sql operations list» si hay una exportación a {uri}.") from None
    nombre = op.get("name") if isinstance(op, dict) else None
    if not nombre:
        anotar("falla")
        raise RespaldoFallido("Cloud SQL no devolvió la operación de la exportación.")
    print(f"Exportación iniciada: {uri} (operación {nombre}); esperando a que termine…", flush=True)
    limite, fallas = reloj() + espera_s, 0
    while op.get("status") != "DONE":
        if reloj() >= limite:
            anotar("sin_terminar")
            raise RespaldoFallido(f"la operación {nombre} sigue en curso después de {int(espera_s)} s; revisa con "
                                  f"«gcloud sql operations describe {nombre}» antes de dar el respaldo por hecho.")
        dormir(INTERVALO_RESPALDO_S)
        try:
            op, fallas = cliente.operacion(proyecto, nombre), 0
        except Exception as x:  # noqa: BLE001 - un corte de red no da por fallida la exportación
            fallas += 1
            if fallas >= FALLAS_SEGUIDAS_RESPALDO:
                anotar("sin_estado")
                raise RespaldoFallido(f"no se pudo consultar la operación {nombre} ({type(x).__name__}, "
                                      f"{fallas} veces seguidas).") from None
    if op.get("error"):
        anotar("falla")
        raise RespaldoFallido(f"la operación {nombre} terminó con error: {_codigos_error(op)}.")
    anotar("ok")
    print(f"Respaldo terminado: {uri} (hora de la copia para rehacer-supresiones: "
          f"{inicio:%Y-%m-%dT%H:%M:%SZ}).")
    return uri


def _firma_por_rut(s, raw: str) -> Firma | None:
    if not rutmod.valido(raw):
        sys.exit("RUT inválido")
    return s.scalar(select(Firma).where(Firma.rut_hash == cifrador().indice(rutmod.normalizar(raw), "rut")))


def buscar_firma(raw: str, datos: bool = False) -> None:
    """Dice si el RUT firmó, sin datos personales. El nombre, el correo y la región salen solo si se pide con
    `datos` y la salida es una terminal: en un trabajo de Cloud Run la salida va al registro."""
    with sesion() as s:
        f = _firma_por_rut(s, raw)
        _auditar(s, "buscar_firma", encontrada=f is not None)
        if f is None:
            print("Ese RUT no ha firmado.")
            return
        print(f"Firmó: creada {f.creada:%d-%m-%Y} · "
              f"{'confirmada ' + f.confirmada.strftime('%d-%m-%Y') if f.confirmada else 'sin confirmar'}")
        if datos and sys.stdout.isatty():
            d = f.abrir()
            print(f"  {d['nombre']} · {d['email']} · {d.get('region') or ''}")
        elif datos:
            print("  (nombre y correo solo se muestran en una terminal, no en la salida de un trabajo)")


ORIGEN_FIRMA = "firma"  # el mismo valor que app/rutas/firmas.py ORIGEN


def _contactos_de_firma(s, rut_n: str) -> list[Contacto]:
    """Los contactos que creó la casilla «revisar_caso» al confirmar la firma de ese RUT (origen «firma»). Contacto
    no tiene huella del RUT: se abren los sobres. Un sobre que no abre se salta y no se registra su contenido. Una
    revisión gratis pedida por /revision-gratis o por Kiko es otra solicitud y no se toca."""
    hallados = []
    for c in s.scalars(select(Contacto).where(Contacto.tipo == "lead", Contacto.canal == "web")):
        try:
            d = c.abrir()
        except Exception:  # noqa: BLE001
            continue
        r = d.get("rut")
        if (d.get("origen") == ORIGEN_FIRMA and isinstance(r, str) and rutmod.valido(r)
                and rutmod.normalizar(r) == rut_n):
            hallados.append(c)
    return hallados


def borrar_firma(raw: str) -> None:
    """Derecho de supresión: borra la firma de ese RUT y, en la misma transacción, el contacto que nació de su casilla
    «revisar_caso» (que guarda nombre, RUT, correo y la constancia de que firmó). Busca el contacto aunque la firma ya
    no exista (firmas borradas antes de que esta orden borrara también el contacto). Imprime solo los códigos LEA-."""
    def borrar():
        with sesion() as s:
            f = _firma_por_rut(s, raw)  # ya valida el RUT
            contactos = _contactos_de_firma(s, rutmod.normalizar(raw))
            if f is None and not contactos:
                return None
            ids = [c.id for c in contactos]
            # el registro de supresiones (fuera de la base) permite volver a borrarla si se restaura una copia
            registrar_supresion(s, alcance=ALCANCE_FIRMA, actor=_actor(), filas=[*([f] if f is not None else []),
                                                                                *contactos])
            for c in contactos:
                s.delete(c)
            if f is not None:
                s.delete(f)
            _auditar(s, "borrar_firma", id=f.id if f is not None else 0, contactos=len(ids))
            return f is not None, ids

    r = _una_vez_mas(borrar)
    if r is None:
        print("Ese RUT no ha firmado.")
        return
    hubo_firma, ids = r
    print("Firma borrada." if hubo_firma else "Ese RUT no tenía firma.")
    if ids:
        print("También se borró el contacto de la revisión pedida al firmar: " + ", ".join(ids)
              + ". Si el equipo ya lo estaba atendiendo, que lo cierre.")


def parametros_remu(archivo: str | None) -> None:
    from .remuneraciones import parametros

    with sesion() as s:
        cargados = parametros.cargar_archivo(s, archivo) if archivo else parametros.cargar_archivo(s)
        _auditar(s, "parametros_remu", periodos=cargados)
    print("Indicadores cargados: " + ", ".join(cargados))


def resumen_feedback(ultimos: int = 10) -> dict:
    """Resumen del «me sirvió / no me sirvió» del chat: totales y los últimos motivos. El motivo va dentro del sobre
    de cada voto y todo voto lleva sobre, con o sin motivo: para encontrarlos se abren los últimos 200 votos y se
    dejan los que traen motivo (no se puede filtrar en la consulta)."""
    from sqlalchemy import func

    from .modelos import FeedbackChat

    with sesion() as s:
        util = s.scalar(select(func.count()).select_from(FeedbackChat).where(FeedbackChat.util.is_(True))) or 0
        no_util = s.scalar(select(func.count()).select_from(FeedbackChat).where(FeedbackChat.util.is_(False))) or 0
        filas = []
        for f in s.scalars(select(FeedbackChat).order_by(FeedbackChat.id.desc()).limit(ULTIMOS_VOTOS)):
            if len(filas) >= ultimos:
                break
            try:
                motivo = f.motivo
            except Exception:  # noqa: BLE001 - un sobre que no abre no corta el resumen (ni se registra su contenido)
                continue
            if motivo:
                # día en UTC en los dos motores (PostgreSQL entrega la hora en la zona de la sesión; SQLite, sin zona)
                creado = f.creado.astimezone(timezone.utc) if f.creado.tzinfo else f.creado
                filas.append({"fecha": creado.date().isoformat(), "util": f.util, "motivo": motivo})
        _auditar(s, "feedback_chat", util=util, no_util=no_util)
    total = util + no_util
    return {"util": util, "no_util": no_util, "total": total,
            "porcentaje_util": round(100 * util / total, 1) if total else None, "ultimos_motivos": filas}


def _imprimir_feedback(motivos: bool = False) -> None:
    """Imprime solo los totales. Los motivos (lo que escribió cada persona) salen únicamente si se piden con
    `motivos` y la salida es una terminal: en un trabajo de Cloud Run la salida va al registro."""
    r = resumen_feedback()
    pct = f"{r['porcentaje_util']} %" if r["porcentaje_util"] is not None else "sin votos"
    print(f"Feedback del chat: {r['util']} me sirvió, {r['no_util']} no me sirvió ({pct} útil, {r['total']} votos).")
    if motivos and sys.stdout.isatty():
        for m in r["ultimos_motivos"]:
            print(f"  {m['fecha']} {'+' if m['util'] else '-'} {m['motivo']}")
    elif motivos:
        print("  (los motivos solo se muestran en una terminal, no en la salida de un trabajo)")


class CorreoSinVerificar(Exception):
    """La cuenta con ese correo nunca demostró que el correo es suyo (ingreso con código al correo)."""


def rol_abogado(correo: str, quitar: bool = False) -> bool:
    """Da (o quita) el rol de abogado a la cuenta YA CREADA con ese correo. Antes de darlo, confirma con la persona
    (en persona o por un canal conocido) que esa cuenta es suya: el registro no verifica el correo. El rol vive
    dentro del sobre de la cuenta: si otro proceso cambió la cuenta entretanto, se vuelve a leer y se reintenta."""
    email_hash = cifrador().indice(correo.strip().lower(), "email")

    def cambiar() -> bool:
        with sesion() as s:
            u = s.scalar(select(Usuario).where(Usuario.email_hash == email_hash))
            if u is None:
                return False
            if not quitar and not u.email_verificado:
                raise CorreoSinVerificar()
            u.rol = None if quitar else "abogado"
            _auditar(s, "rol_abogado_quitado" if quitar else "rol_abogado_asignado", usuario=u.id)
        return True

    return _una_vez_mas(cambiar)


def verificar_mandato(empresa_id: int, quitar: bool = False) -> bool:
    """Marca que Kickoff confirmó que la cuenta dueña de la empresa es de verdad el contribuyente (o su
    representante), para que el Job pueda usar la clave del Mandatario Digital con ella. Escribe la columna en claro
    (sirve para buscar) y la marca `verificado` de adentro del sobre, que es la única en que confía el Job."""
    from .miva import sincronizar_sii as sync

    def cambiar() -> bool:
        with sesion() as s:
            if s.get(Empresa, empresa_id) is None:
                return False
            sync._serializar_por_rut(s, empresa_id)  # antes de la fila, como el trabajo (Codex E2, hallazgo 1)
            est = sync.estado_de(s, empresa_id, para_escribir=True)  # cambia el sobre: lee la fila para escribir
            t = datetime.now(timezone.utc)
            est.mandatario_verificado = None if quitar else t
            est.verificado = not quitar
            est.titularidad = not quitar
            est.mandato_bloqueado = quitar
            est.mandato_fuente = None if quitar else "soporte"
            est.mandato_confirmado = None
            est.revision_mandato = (est.revision_mandato or 0) + 1
            # el inicio de la cadena (12 meses) se sella al otorgar, con la revisión nueva: no se toma después de la
            # columna en claro (Codex E2, hallazgo 4)
            est.mandato_desde = None if quitar else {"t": t.isoformat(), "rev": est.revision_mandato}
            if not quitar and est.mandatario_avisado:
                est.solicitada = datetime.now(timezone.utc)  # la toma la pasada de pendientes
            _auditar(s, "mandato_desverificado" if quitar else "mandato_verificado", empresa=empresa_id)
        return True

    return _una_vez_mas(cambiar)


def celulares_del_paso_sii() -> dict[str, list[int]]:
    """Codex E2, hallazgo 12. SOLO LECTURA: no cambia nada (la retirada queda para cuando Claudio la apruebe).

    Antes del lote 2D, confirmar el SMS del paso de la clave del SII dejaba `telefono_verificado` y, si faltaba, la
    huella de ingreso `telefono_hash`: ese celular quedaba como forma de entrar. La única otra vía que deja esas dos
    marcas es crear la cuenta con el celular (sin contraseña y sin correo verificado: una cuenta así no puede verificar
    su correo después, rutas/miva.verificar_codigo_correo). Por eso, entre las cuentas con las dos marcas:
    - «retirar»: tiene contraseña o correo verificado y hay un `sms_clave_sii_verificado` suyo en la auditoría: el
      celular solo pudo venir del paso del SII;
    - «revisar»: lo mismo pero sin ese evento (no debería haber): procedencia ambigua, se revisa a mano y se pide una
      vinculación explícita;
    las nacidas con el celular no se listan. Devuelve números internos, nunca el celular."""
    from .miva import cuentas

    with sesion() as s:
        con_paso = set(s.scalars(select(Auditoria.detalle["usuario"].as_integer()).where(
            Auditoria.evento == "sms_clave_sii_verificado")))
        r: dict[str, list[int]] = {"retirar": [], "revisar": []}
        for u in s.scalars(select(Usuario).where(Usuario.telefono_hash.is_not(None)).order_by(Usuario.id)):
            try:
                if not u.telefono_verificado or not (cuentas.tiene_password(u) or u.email_verificado):
                    continue
            except Exception:  # noqa: BLE001 - un sobre que no abre se revisa a mano; no se registra su contenido
                r["revisar"].append(u.id)
                continue
            r["retirar" if u.id in con_paso else "revisar"].append(u.id)
        _auditar(s, "celulares_paso_sii", filas=len(r["retirar"]) + len(r["revisar"]))
    return r


def marcas_mandatario() -> list[tuple[int, datetime]]:
    """Cortes vigentes de la vía del Mandatario Digital (lote 1A.3): (número del evento de auditoría, fecha). Los deja
    el trabajo del SII cuando el SII rechaza la clave del mandatario de Kickoff; mientras haya uno con la huella de la
    clave actual, el trabajo no la usa."""
    from .miva import sincronizar_sii as sync

    with sesion() as s:
        vigentes = sync.marcas_vigentes(s)
        if not vigentes:
            return []
        fechas = dict(s.execute(select(Auditoria.id, Auditoria.creado).where(Auditoria.id.in_(list(vigentes)))).all())
    # en UTC en los dos motores (PostgreSQL entrega la hora en la zona de la sesión; SQLite, sin zona)
    return [(i, fechas[i].astimezone(timezone.utc) if fechas[i].tzinfo else fechas[i]) for i in sorted(vigentes)]


def levantar_mandatario(evento_id: int) -> list[int]:
    """Levanta un corte de la vía del mandatario: agrega el evento «sii_mandatario_levantado» con el número del corte
    (la auditoría solo admite agregar). Antes, revisar por qué el SII rechazó la clave: si la clave sigue mala, el
    primer ingreso del trabajo la vuelve a cortar. Cambiar la clave en Secret Manager no necesita esta orden (la marca
    va por la huella de la credencial).

    Levanta junto con él los demás cortes vigentes de la misma clave (misma huella). Dos procesos que partieron antes
    del primer corte (la pasada diaria y la de pendientes, o dos tareas) dejan cada uno el suyo: levantando uno solo, el
    otro seguiría cortando la vía (revisión de 1A, hallazgo 3). Devuelve los números levantados; vacía si ese número no
    es un corte vigente."""
    from .miva import sincronizar_sii as sync

    with sesion() as s:
        vigentes = sync.marcas_vigentes(s)
        if evento_id not in vigentes:
            return []
        levantados = sorted(i for i, huella in vigentes.items() if huella == vigentes[evento_id])
        for i in levantados:
            _auditar(s, sync.EVENTO_MANDATARIO_LEVANTADO, id=i)
    return levantados


def mandatos_por_verificar() -> list[int]:
    """Empresas que dijeron haber autorizado al mandatario y que Kickoff aún no verifica."""
    from .miva.modelo_sii import SincronizacionSii

    with sesion() as s:
        from .miva.sincronizar_sii import mandato_verificado
        filas = s.scalars(select(SincronizacionSii).where(SincronizacionSii.mandatario_avisado.is_not(None))
                         .order_by(SincronizacionSii.empresa_id))
        return [fila.empresa_id for fila in filas if not mandato_verificado(fila)]


def rehacer_supresiones(archivo: str, desde: str, simular: bool = False) -> bool:
    """Después de restaurar una copia: vuelve a aplicar las supresiones registradas desde `desde` (la hora de la
    copia, en UTC con zona: «2026-11-30T03:00:00Z»). `archivo`: lo exportado del depósito de registros de
    supresiones (deploy/GOOGLE-CLOUD.md, 7.2). Corre con llaves (las huellas usan LLAVE_HMAC y el borrado de los datos
    del SII abre sobres), con la cuenta de la aplicación. Imprime solo ids de entrada, tablas y números internos.
    Devuelve True si no quedó nada por revisar."""
    from . import supresiones

    try:
        inicio = supresiones.fecha_utc(desde)
    except supresiones.EntradaInvalida:
        sys.exit("--desde: fecha y hora con zona, p. ej. 2026-11-30T03:00:00Z")
    with open(archivo, encoding="utf-8-sig") as f:
        entradas, malas = supresiones.leer_entradas(f.read())
    r = supresiones.rehacer(entradas, inicio, simular=simular, invalidas=malas, actor=_actor())
    print("\n".join(r.lineas()))
    return r.ok


def _cifrado_total(orden: str) -> None:
    from . import cifrado_total

    try:
        r = cifrado_total.ORDENES[orden]()
    except cifrado_total.ErrorTraspaso as x:
        sys.exit(f"cifrado-total {orden}: {x}")
    print("\n".join(r.lineas()))
    if not r.ok:
        sys.exit(1)


def _preparar(orden: str) -> None:
    """Al partir cada orden: configuración válida y, si la orden usa llaves, autoprueba del cifrado contra la fila
    testigo de esta base. Las órdenes sin llaves (SIN_LLAVES) no las exigen ni las cargan."""
    con_llaves = orden not in SIN_LLAVES
    config.validar_trabajo(con_llaves=con_llaves)
    for nombre in ("httpx", "httpcore", "httpx2", "httpcore2"):  # sus registros anotan direcciones completas
        logging.getLogger(nombre).setLevel(logging.WARNING)
    if con_llaves and orden == "cifrado-total":
        # El traspaso hace sus propias comprobaciones contra la base antes de escribir (la fila testigo si existe; si
        # no, las llaves contra los datos ya guardados). Con el testigo vacío y sobres v2 la autoprueba con sesión no
        # deja partir a nadie, y «cifrado-total ejecutar» es justamente lo que crea el testigo.
        cifrado.autoprueba()
    elif con_llaves:
        with sesion() as s:
            cifrado.autoprueba(s)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m app.admin")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("generar-llaves")
    sub.add_parser("migrar")
    sub.add_parser("verificar-base")
    ayuda_exportar = ("CSV para presentar la petición: nombre, región y día de confirmación (día de Chile) de cada "
                      "firma confirmada; sin RUT ni correo")
    e = sub.add_parser("exportar-firmas", help=ayuda_exportar, description=ayuda_exportar)
    e.add_argument("archivo", help="archivo CSV que se escribe")
    sub.add_parser("sanear-autorizadas")
    li = sub.add_parser("limpiar-identity"); li.add_argument("--edad-horas", type=int, default=48)
    sub.add_parser("limpiar")
    sub.add_parser("recifrar")
    sub.add_parser("respaldar")
    fc = sub.add_parser("feedback-chat"); fc.add_argument("--motivos", action="store_true")
    b = sub.add_parser("buscar-firma"); b.add_argument("rut"); b.add_argument("--datos", action="store_true")
    ayuda_borrar = ("borra la firma de un RUT y el contacto que nació de su casilla «revisar_caso» "
                    "(derecho de supresión)")
    d = sub.add_parser("borrar-firma", help=ayuda_borrar, description=ayuda_borrar); d.add_argument("rut")
    pr = sub.add_parser("parametros-remu"); pr.add_argument("archivo", nargs="?")
    ab = sub.add_parser("abogado"); ab.add_argument("correo"); ab.add_argument("--quitar", action="store_true")
    vm = sub.add_parser("verificar-mandato"); vm.add_argument("empresa_id", type=int, nargs="?")
    vm.add_argument("--quitar", action="store_true")
    lm = sub.add_parser("levantar-mandatario"); lm.add_argument("evento_id", type=int, nargs="?")
    ct = sub.add_parser("cifrado-total"); ct.add_argument("orden", choices=("ejecutar", "verificar", "limpiar", "revertir"))
    co = sub.add_parser("compactar"); co.add_argument("--solo-analizar", action="store_true")
    ayuda_rehacer = ("después de restaurar una copia: vuelve a aplicar las supresiones registradas desde la hora de "
                     "esa copia (archivo exportado de Cloud Logging)")
    rs = sub.add_parser("rehacer-supresiones", help=ayuda_rehacer, description=ayuda_rehacer)
    rs.add_argument("--archivo", required=True, help="JSON exportado del depósito de registros de supresiones")
    rs.add_argument("--desde", required=True, help="hora de la copia restaurada, UTC con zona: 2026-11-30T03:00:00Z")
    rs.add_argument("--simular", action="store_true", help="solo dice qué haría; no cambia nada")
    ayuda_celulares = ("cuentas cuyo celular quedó como forma de entrar solo por el SMS del paso de la clave del SII "
                       "(antes del lote 2D); por ahora solo --simular")
    cp = sub.add_parser("celulares-paso-sii", help=ayuda_celulares, description=ayuda_celulares)
    cp.add_argument("--simular", action="store_true", required=True, help="solo lista; no cambia nada")
    a = p.parse_args(argv)
    _preparar(a.cmd)
    if a.cmd == "abogado":
        try:
            hecho = rol_abogado(a.correo, a.quitar)
        except CorreoSinVerificar:
            sys.exit("Esa cuenta no ha verificado su correo: que entre una vez con el código que llega al correo "
                     "(ACCESO_CORREO=1) y repite la orden.")
        if not hecho:
            sys.exit("No hay una cuenta con ese correo. La persona debe registrarse primero.")
        print("Rol de abogado " + ("quitado." if a.quitar else "asignado."))
        return
    if a.cmd == "sanear-autorizadas":
        from .miva.registros_sii import sanear_autorizadas

        with sesion() as s:
            cantidad = sanear_autorizadas(s)
        print(f"Filas históricas saneadas: {cantidad}")
        return
    if a.cmd == "limpiar-identity":
        from .miva import verificacion_sms
        try:
            cantidad = verificacion_sms.limpiar_cuentas_identity(timedelta(hours=a.edad_horas))
        except Exception as x:  # noqa: BLE001 - no imprime respuestas ni datos de credenciales
            sys.exit(f"No se pudo completar el barrido: {type(x).__name__}")
        print(f"Cuentas temporales retiradas: {cantidad}")
        return
    if a.cmd == "verificar-mandato":
        if a.empresa_id is None:
            ids = mandatos_por_verificar()
            print("Por verificar: " + (", ".join(map(str, ids)) if ids else "ninguna"))
        elif not verificar_mandato(a.empresa_id, a.quitar):
            sys.exit("No existe esa empresa.")
        else:
            print("Mandato " + ("desverificado." if a.quitar else "verificado: el Job la toma en la próxima pasada."))
        return
    if a.cmd == "levantar-mandatario":
        if a.evento_id is None:
            cortes = marcas_mandatario()
            print("Cortes vigentes del mandatario: " + (", ".join(f"{i} ({f:%d-%m-%Y %H:%M} UTC)" for i, f in cortes)
                                                        if cortes else "ninguno"))
        elif not (levantados := levantar_mandatario(a.evento_id)):
            sys.exit("No hay un corte vigente del mandatario con ese número.")
        else:
            otros = [i for i in levantados if i != a.evento_id]
            junto = f" (junto con {', '.join(map(str, otros))}, de la misma clave)" if otros else ""
            print(f"Corte levantado{junto}: el trabajo vuelve a usar la clave del mandatario en su próximo proceso.")
        return
    if a.cmd == "generar-llaves":
        from .claves_sii import generar_rsa_local_b64
        print(f"LLAVE_DATOS={generar_llave_b64()}\nLLAVE_HMAC={generar_llave_b64()}\nLLAVE_SII={generar_llave_b64()}\n"
              f"LLAVE_SII_RSA={generar_rsa_local_b64()}")
    elif a.cmd == "migrar":
        migrar()
    elif a.cmd == "verificar-base":
        _imprimir_verificacion()
    elif a.cmd == "exportar-firmas":
        exportar_firmas(a.archivo)
    elif a.cmd == "limpiar":
        limpiar()
    elif a.cmd == "recifrar":
        recifrar()
    elif a.cmd == "respaldar":
        try:
            respaldar()
        except RespaldoFallido as x:
            sys.exit(f"respaldar: {x}")
    elif a.cmd == "rehacer-supresiones":
        if not rehacer_supresiones(a.archivo, a.desde, a.simular):
            sys.exit(1)
    elif a.cmd == "celulares-paso-sii":
        r = celulares_del_paso_sii()
        print("celulares-paso-sii (simulación: no se cambió nada)")
        for clave in ("retirar", "revisar"):
            print(f"  {clave}: {len(r[clave])}" + (" — cuentas " + ", ".join(map(str, r[clave])) if r[clave] else ""))
    elif a.cmd == "feedback-chat":
        _imprimir_feedback(a.motivos)
    elif a.cmd == "buscar-firma":
        buscar_firma(a.rut, a.datos)
    elif a.cmd == "borrar-firma":
        borrar_firma(a.rut)
    elif a.cmd == "parametros-remu":
        parametros_remu(a.archivo)
    elif a.cmd == "cifrado-total":
        _cifrado_total(a.orden)
    elif a.cmd == "compactar":
        if not compactar(a.solo_analizar):
            sys.exit(1)


if __name__ == "__main__":
    main()
