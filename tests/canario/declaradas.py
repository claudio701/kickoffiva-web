"""Inventario del esquema final: qué es cada columna de la base. Regla del diseño (sección b): se cifra todo; queda
en claro solo lo que es número interno, vínculo entre tablas, marca de tiempo técnica, contador, estado de máquina
sin contenido o catálogo público, y cada una de esas columnas se justifica aquí, una por una.

Toda columna que exista en la base tiene que estar en una (y solo una) de estas listas:

    SOBRES      valor cifrado «v2»: en todas las filas tiene que calzar con el formato
    SELLOS      identificador al azar de la fila (22 caracteres), sin contenido
    HUELLAS     HMAC o resumen de 64 hexadecimales; sirve para buscar, no se lee
    OTRAS_HUELLAS  derivados de una huella con otra forma
    LLAVE_SII   la clave del SII, cifrada con su llave aparte (formatos rsa1, kms1, loc1)
    EN_CLARO    lo declarado en claro, con su motivo

Una columna nueva que no esté aquí hace fallar el canario hasta que alguien decida, a conciencia, si va dentro del
sobre o si se agrega a EN_CLARO con su motivo. Este módulo no importa la aplicación."""

from __future__ import annotations

import re

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

FORMATO_SOBRE = re.compile(r"v2\.[0-9a-f]{8}\.[A-Za-z0-9_-]{38,}")
FORMATO_SELLO = re.compile(r"[A-Za-z0-9_-]{22}")
FORMATO_HUELLA = re.compile(r"[0-9a-f]{64}")
FORMATO_LLAVE_SII = re.compile(r"(?:kms1|loc1)\.[A-Za-z0-9+/=]{24,}|rsa1\.[A-Za-z0-9_-]{1,20}\.[A-Za-z0-9+/=_-]{24,}")

_CON_SOBRE = {  # tabla -> columna del sobre
    "usuarios": "datos_cifrados", "empresas": "datos_cifrados", "sincronizaciones_sii": "datos_cifrados",
    "documentos": "datos_cifrados", "cuentas": "nombre_cifrado", "asientos": "datos_cifrados",
    "remu_empresas": "datos_cifrados", "trabajadores": "datos_cifrados", "remuneraciones_mes": "datos_cifrados",
    "diagnosticos_prescripcion": "datos_cifrados", "causas_prescripcion": "datos_cifrados", "firmas": "datos_cifrados",
    "contactos": "datos_cifrados", "conversaciones": "historial_cifrado", "feedback_chat": "motivo_cifrado",
    # base de datos 2.0 (migración 0016): todo lo que trae el SII va en el sobre
    "rcv_documentos_estado": "datos_cifrados", "rcv_resumenes": "datos_cifrados", "f29_declaraciones": "datos_cifrados",
    "giros_sii": "datos_cifrados", "anotaciones_sii": "datos_cifrados", "cumplimiento_sii": "datos_cifrados",
    "contribuyentes_sii": "datos_cifrados", "empresas_autorizadas_sii": "datos_cifrados",
    "notificaciones_sii": "datos_cifrados",  # migración 0017
}
_TABLAS_2_0 = ("rcv_documentos_estado", "rcv_resumenes", "f29_declaraciones", "giros_sii", "anotaciones_sii",
               "cumplimiento_sii", "contribuyentes_sii", "empresas_autorizadas_sii",
               "notificaciones_sii")  # la última es de la 0017 y tiene el mismo patrón
SOBRES = {f"{t}.{c}" for t, c in _CON_SOBRE.items()} | {"llaves_testigo.sobre"}
SELLOS = {f"{t}.sello" for t in _CON_SOBRE} | {"llaves_testigo.sello"}
HUELLAS = {
    "usuarios.email_hash", "usuarios.telefono_hash", "sesiones.token_hash", "codigos_acceso.telefono_hash",
    "codigos_acceso.codigo_hash", "codigos_acceso.registro_hash", "codigos_acceso.ip_hash", "empresas.rut_hash",
    "documentos.particion_hash", "asientos.periodo_hash", "asientos.grupo_hash", "trabajadores.rut_hash",
    "remuneraciones_mes.periodo_hash", "firmas.rut_hash", "firmas.token_hash", "firmas.ip_hash",
    "consentimientos.titular_hash", "consentimientos.texto_hash", "consentimientos.ip_hash",
    "conversaciones.usuario_hash", "mensajes_procesados.id_hash", "llaves_testigo.huella",
    # base de datos 2.0: una huella por tabla (siempre con la empresa adentro), para encontrar la fila sin leerla
    "rcv_documentos_estado.particion_hash", "rcv_resumenes.periodo_hash", "f29_declaraciones.periodo_hash",
    "giros_sii.folio_hash", "anotaciones_sii.clave_hash", "cumplimiento_sii.clave_hash", "empresas_autorizadas_sii.rut_hash",
    "notificaciones_sii.clave_hash",
}
# 12 hexadecimales del HMAC de la sesión del chat más el número de voto (rutas/kiko.py): anónimo, no se lee
OTRAS_HUELLAS = {"feedback_chat.respuesta_id": re.compile(r"[0-9a-f]{12}-[0-9]{1,3}")}
LLAVE_SII = {"empresas.sii_rut_cifrado", "empresas.sii_clave_cifrada"}

_ID = "número interno: no dice nada de la persona (su orden muestra el orden en que se crearon las filas)"
_VINCULO = "vínculo entre tablas: deja ver qué filas son de cada empresa o cuenta y cuántas tiene"
_TIEMPO = "marca de tiempo técnica: deja ver cuándo hubo actividad, no qué se hizo"
_CONTADOR = "contador técnico"
_VERSION = "contador de versiones del sobre (control de escrituras cruzadas); sin contenido"

EN_CLARO: dict[str, str] = {
    # ---- usuarios
    "usuarios.id": _ID,
    "usuarios.empresa_activa_id": _VINCULO,
    "usuarios.intentos_fallidos": _CONTADOR,
    "usuarios.bloqueado_hasta": "marca técnica de bloqueo: deja ver que hubo intentos fallidos de ingreso",
    "usuarios.creado": _TIEMPO,
    "usuarios.version": _VERSION,
    # ---- sesiones
    "sesiones.usuario_id": _VINCULO,
    "sesiones.creada": _TIEMPO,
    "sesiones.vence": _TIEMPO,
    # ---- codigos_acceso
    "codigos_acceso.id": _ID,
    "codigos_acceso.intentos": _CONTADOR,
    "codigos_acceso.usado": "marca técnica: el código ya se usó",
    "codigos_acceso.vence": _TIEMPO,
    "codigos_acceso.creado": _TIEMPO,
    # ---- empresas
    "empresas.id": _ID,
    "empresas.usuario_id": _VINCULO,
    "empresas.sii_actualizada": "marca de tiempo: cuándo se guardó la clave del SII, no la clave",
    "empresas.creada": _TIEMPO,
    "empresas.version": _VERSION,
    # ---- sincronizaciones_sii
    "sincronizaciones_sii.id": _ID,
    "sincronizaciones_sii.empresa_id": _VINCULO,
    "sincronizaciones_sii.mandatario_avisado": "marca de tiempo que se filtra en SQL: qué empresas avisaron el mandato y cuándo",
    "sincronizaciones_sii.mandatario_verificado": "marca de tiempo para BUSCAR; lo que da permiso es la copia `verificado` de adentro del sobre (d.8)",
    "sincronizaciones_sii.via": "estado de máquina: mandatario o clave (la vía que funcionó)",
    "sincronizaciones_sii.estado": "estado de máquina que se filtra en SQL: conexión bien, pendiente o clave rechazada",
    "sincronizaciones_sii.mensaje_codigo": "clave del catálogo de frases fijas del programa (MENSAJES); el texto ya no se guarda",
    "sincronizaciones_sii.ultimo_intento": _TIEMPO,
    "sincronizaciones_sii.ultima_ok": _TIEMPO,
    "sincronizaciones_sii.intentos_fallidos": _CONTADOR,
    "sincronizaciones_sii.solicitada": "marca de tiempo de la cola que se filtra en SQL: quién pidió actualizar y cuándo",
    "sincronizaciones_sii.en_curso_desde": "bloqueo técnico: evita dos procesos a la vez",
    "sincronizaciones_sii.en_curso_por": "identificador al azar de la ejecución que tiene tomada la empresa; sin contenido",
    "sincronizaciones_sii.job_lanzado": "marca de tiempo técnica del último lanzamiento del trabajo",
    "sincronizaciones_sii.creada": _TIEMPO,
    "sincronizaciones_sii.actualizada": _TIEMPO,
    "sincronizaciones_sii.version": _VERSION,
    # ---- documentos
    "documentos.id": _ID,
    "documentos.empresa_id": _VINCULO,
    "documentos.origen": "marca de procedencia (sii, rcv_csv, migrado), sin contenido: permite comprobar por SQL que no hay cargas manuales",
    "documentos.version": _VERSION,
    # ---- cuentas
    "cuentas.id": _ID,
    "cuentas.empresa_id": _VINCULO,
    "cuentas.codigo": "catálogo público: el mismo plan de cuentas para todas las empresas (el nombre va en el sobre)",
    "cuentas.tipo": "catálogo público: activo, pasivo, patrimonio, ingreso, gasto",
    "cuentas.version": _VERSION,
    # ---- asientos
    "asientos.id": _ID,
    "asientos.empresa_id": _VINCULO,
    "asientos.documento_id": _VINCULO + "; vacío o no, deja ver si el asiento es automático",
    "asientos.creado": _TIEMPO,
    "asientos.version": _VERSION,
    # ---- remuneraciones
    "remu_empresas.empresa_id": _VINCULO,
    "remu_empresas.version": _VERSION,
    "trabajadores.id": _ID,
    "trabajadores.empresa_id": _VINCULO,
    "trabajadores.activo": "marca vigente o dado de baja, que se filtra en SQL: cuántos trabajadores vigentes tiene cada empresa",
    "trabajadores.creado": _TIEMPO,
    "trabajadores.version": _VERSION,
    "remuneraciones_mes.id": _ID,
    "remuneraciones_mes.empresa_id": _VINCULO,
    "remuneraciones_mes.trabajador_id": _VINCULO,
    "remuneraciones_mes.actualizado": _TIEMPO,
    "remuneraciones_mes.version": _VERSION,
    "parametros_mensuales.periodo": "dato público: mes de los indicadores previsionales",
    "parametros_mensuales.datos": "dato público: UF, UTM, topes y tasas",
    "parametros_mensuales.fuente": "dato público: lo escribe Kickoff al cargar los indicadores, nunca el cliente",
    "parametros_mensuales.actualizado": _TIEMPO,
    # ---- prescripción
    "diagnosticos_prescripcion.id": _ID,
    "diagnosticos_prescripcion.usuario_id": _VINCULO,
    "diagnosticos_prescripcion.creado": _TIEMPO,
    "diagnosticos_prescripcion.version": _VERSION,
    "causas_prescripcion.id": _ID,
    "causas_prescripcion.diagnostico_id": _VINCULO,
    "causas_prescripcion.usuario_id": _VINCULO,
    "causas_prescripcion.estado": "estado de máquina que se filtra en SQL: en qué paso va el trámite, sin el tipo de deuda ni su contenido",
    "causas_prescripcion.creada": _TIEMPO,
    "causas_prescripcion.actualizada": _TIEMPO,
    "causas_prescripcion.version": _VERSION,
    # ---- firmas y consentimientos
    "firmas.id": _ID,
    "firmas.version_peticion": "versión de un texto público",
    "firmas.creada": _TIEMPO,
    "firmas.confirmada": "marca de tiempo: cuándo se confirmó cada firma, sin saber de quién",
    "firmas.confirmada_dia": "día en que se confirmó cada firma, sin saber de quién (el número de firmas no se publica)",
    "firmas.version": _VERSION,
    "consentimientos.id": _ID,
    "consentimientos.tipo": "catálogo de consentimientos (prueba legal que solo admite agregar): qué tipo de permiso dio una huella",
    "consentimientos.otorgado": "sí o no de la prueba legal",
    "consentimientos.version_texto": "versión de un texto público",
    "consentimientos.origen": "código del formulario de origen, de una lista cerrada (nunca texto que mande el navegador)",
    "consentimientos.creado": _TIEMPO,
    # ---- contactos, chat
    "contactos.id": "código al azar que genera el programa (LEA-… o DER-…)",
    "contactos.tipo": "estado de máquina: lead o derivación",
    "contactos.canal": "código de canal (web o whatsapp), de una lista cerrada",
    "contactos.estado": "estado de máquina sin contenido: nuevo, contactado, cerrado",
    "contactos.creado": _TIEMPO,
    "contactos.version": _VERSION,
    "conversaciones.id": _ID,
    "conversaciones.canal": "código de canal (web o whatsapp)",
    "conversaciones.version": _CONTADOR + " (control propio de la conversación)",
    "conversaciones.actualizada": _TIEMPO,
    "mensajes_procesados.creado": _TIEMPO,
    "feedback_chat.id": _ID,
    "feedback_chat.util": "voto anónimo sí o no, que se cuenta en SQL: no se puede asociar a una persona",
    "feedback_chat.creado": _TIEMPO,
    "feedback_chat.version": _VERSION,
    # ---- auditoría y llaves
    "auditoria.id": _ID,
    "auditoria.evento": "nombre del evento, de un catálogo: qué acciones ocurrieron y cuándo",
    "auditoria.actor": "rol o nombre del trabajo, de una lista cerrada (nunca el usuario del computador)",
    "auditoria.detalle": "números internos, conteos y códigos cortos, con lista cerrada de claves (seguridad.detalle_auditoria): "
                         "nunca período, categoría, causal, cantidad de documentos ni vía",
    "auditoria.creado": _TIEMPO,
    "llaves_testigo.id": _ID,
    "llaves_testigo.creada": _TIEMPO,
    # ---- base de datos 2.0: en claro solo número interno, vínculo con la empresa, versión y marca de tiempo
    **{f"{t}.{c}": motivo for t in _TABLAS_2_0
       for c, motivo in (("id", _ID), ("empresa_id", _VINCULO), ("version", _VERSION), ("actualizada", _TIEMPO))},
}

# Tablas que no son del programa y pueden o no estar (según cómo se creó la base)
OPCIONALES: dict[str, str] = {
    "alembic_version.version_num": "número de la última migración aplicada (lo lleva Alembic)",
}

# Marcas que sí pueden verse en una columna en claro, con su motivo. Clave: (tabla.columna, comienzo del nombre de
# la marca). Hoy hay una sola: los meses de los indicadores previsionales, que son públicos y los carga Kickoff
# (el canario usa meses propios para sus sueldos y por eso tiene que cargar esos indicadores).
MARCAS_PERMITIDAS: dict[tuple[str, str], str] = {
    ("parametros_mensuales.periodo", "a.remu.periodo"): "mes de un indicador público, cargado por el propio canario",
    ("parametros_mensuales.periodo", "b.remu.periodo"): "mes de un indicador público, cargado por el propio canario",
}

CLASES = (("sobre", SOBRES), ("sello", SELLOS), ("huella", HUELLAS), ("huella", set(OTRAS_HUELLAS)),
          ("llave del SII", LLAVE_SII), ("en claro", set(EN_CLARO)), ("en claro", set(OPCIONALES)))


def clase_de(columna: str) -> str | None:
    """«sobre», «sello», «huella», «llave del SII», «en claro» o None si la columna no está declarada."""
    clases = [nombre for nombre, grupo in CLASES if columna in grupo]
    if len(clases) > 1:
        raise ValueError(f"{columna} está declarada dos veces: {clases}")
    return clases[0] if clases else None


def columnas_de(conexion: Connection | Engine) -> dict[str, list[str]]:
    """Tablas y columnas que existen de verdad en la base, por reflexión."""
    if isinstance(conexion, Engine):
        with conexion.connect() as c:
            return columnas_de(c)
    insp = inspect(conexion)
    return {t: [c["name"] for c in insp.get_columns(t)] for t in insp.get_table_names()}


def revisar_inventario(columnas: dict[str, list[str]]) -> list[str]:
    """Problemas del inventario contra lo que existe en la base: columnas sin declarar y declaraciones de columnas
    que ya no existen. Lista vacía = todo calza."""
    existentes = {f"{t}.{c}" for t, cs in columnas.items() for c in cs}
    declaradas = set().union(*(grupo for _, grupo in CLASES))
    problemas = [f"{c}: existe en la base y no está declarada (¿va dentro del sobre, o es técnica y falta su motivo en EN_CLARO?)"
                 for c in sorted(existentes - declaradas)]
    problemas += [f"{c}: está declarada y ya no existe en la base (lista vieja)"
                  for c in sorted(declaradas - existentes - set(OPCIONALES))]
    for c in sorted(existentes):
        if c in declaradas:
            clase_de(c)  # lanza si está en dos listas
    return problemas


def revisar_formatos(conexion: Connection | Engine) -> list[str]:
    """Celdas que no tienen la forma de su clase: un sobre que no es v2, una huella que no son 64 hexadecimales, un
    sello que no son 22 caracteres. Las columnas con otro nombre pero terminadas en `_cifrado`, `_cifrada`,
    `_cifrados` o `_hash` se revisan igual, estén o no declaradas. Lista vacía = todo calza."""
    if isinstance(conexion, Engine):
        with conexion.connect() as c:
            return revisar_formatos(c)
    problemas = []
    for tabla, columnas in sorted(columnas_de(conexion).items()):
        for columna in columnas:
            nombre = f"{tabla}.{columna}"
            if nombre in LLAVE_SII:
                formato, que = FORMATO_LLAVE_SII, "la clave del SII cifrada"
            elif nombre in SOBRES or columna.endswith(("_cifrado", "_cifrada", "_cifrados")):
                formato, que = FORMATO_SOBRE, "un sobre v2"
            elif nombre in OTRAS_HUELLAS:
                formato, que = OTRAS_HUELLAS[nombre], "su huella"
            elif nombre in HUELLAS or columna.endswith("_hash"):
                formato, que = FORMATO_HUELLA, "una huella de 64 hexadecimales"
            elif nombre in SELLOS:
                formato, que = FORMATO_SELLO, "un sello de 22 caracteres"
            else:
                continue
            valores = conexion.execute(text(f'SELECT "{columna}" FROM "{tabla}" WHERE "{columna}" IS NOT NULL')).scalars()
            malos = [v for v in valores if not isinstance(v, str) or formato.fullmatch(v) is None]
            if malos:
                problemas.append(f"{nombre}: {len(malos)} valores que no son {que} (el primero mide {len(str(malos[0]))} caracteres)")
    return problemas
