"""Tablas. Regla general: se cifra todo dato personal, tributario, contable, laboral, de contacto, texto libre o
traído del SII. Cada tabla con datos lleva un «sobre» (app/sobre.py): una columna con el JSON completo cifrado,
atado a su tabla, su dueño (empresa o cuenta) y el sello de su fila. Para buscar se usan huellas HMAC (columnas
*_hash). En claro queda solo lo técnico: números internos, vínculos, marcas de tiempo, estados de máquina.

Los nombres de siempre (`d.neto`, `a.glosa`, `e.tasa_ppm`, `u.rol`…) son campos del sobre: se leen y se asignan
igual que antes, pero NO son columnas: no se pueden usar en una consulta (lanza TypeError).

Este archivo describe el esquema final (migración 0017)."""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    ForeignKey,
    Date,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, validates

from .sobre import ConSobre, campo


def ahora() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Firma(ConSobre, Base):
    """Firma de la petición «No más abusos». Cuenta solo si se confirmó por correo.
    Sobre (sin dueño): {nombre, rut, email, region, ref, revisar_caso, noticias, textos}.
    «textos»: versión y huella SHA-256 de los 4 textos que se le mostraron (adhesion_peticion, privacidad,
    revisar_caso, noticias), tal como estaban al firmar, aceptara o no los dos opcionales: no prueba que los aceptó.
    Lo que aceptó lo dicen «revisar_caso» y «noticias» del sobre y los Consentimiento que se anotan al confirmar.
    Si al confirmar alguno de los 4 textos cambió, o la firma no los trae, no se confirma."""

    __tablename__ = "firmas"
    __table_args__ = (Index("ix_firmas_ip_creada", "ip_hash", "creada"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rut_hash: Mapped[str] = mapped_column(String(64), unique=True)
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}
    region = campo("region", str)
    revisar_caso = campo("revisar_caso", bool, False)
    noticias = campo("noticias", bool, False)
    ref = campo("ref", str)
    version_peticion: Mapped[str] = mapped_column(String(20))
    token_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    ip_hash: Mapped[str] = mapped_column(String(64))
    creada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)
    confirmada: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmada_dia: Mapped[date | None] = mapped_column(Date, index=True)


class Consentimiento(Base):
    """Prueba de cada consentimiento (Ley 21.719): qué texto vio, cuándo y por qué canal.
    Solo se agregan filas; retirar un consentimiento es una fila nueva con otorgado=False."""

    __tablename__ = "consentimientos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    titular_hash: Mapped[str] = mapped_column(String(64), index=True)
    tipo: Mapped[str] = mapped_column(String(40))  # adhesion_peticion | privacidad | noticias | revisar_caso | recordatorios_whatsapp | terminos
    otorgado: Mapped[bool] = mapped_column(Boolean)
    version_texto: Mapped[str] = mapped_column(String(20))
    texto_hash: Mapped[str] = mapped_column(String(64))  # SHA-256 del texto exacto mostrado
    origen: Mapped[str] = mapped_column(String(20))  # firma | kiko | registro
    ip_hash: Mapped[str | None] = mapped_column(String(64))
    creado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)


class Contacto(ConSobre, Base):
    """Leads y derivaciones que registra Kiko (antes en archivos JSONL). Sobre (sin dueño): todo lo que la persona
    dijo, incluidos el interés o motivo y la urgencia (ya no hay columnas `categoria` ni `urgencia`)."""

    __tablename__ = "contactos"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)  # LEA-xxxxxxxx | DER-xxxxxxxx
    tipo: Mapped[str] = mapped_column(String(12))  # lead | derivacion
    canal: Mapped[str] = mapped_column(String(12))  # web | whatsapp
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}
    estado: Mapped[str] = mapped_column(String(16), default="nuevo")  # nuevo | contactado | cerrado
    creado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, index=True)


class FeedbackChat(ConSobre, Base):
    """Voto «me sirvió / no me sirvió» del chat. Sin datos personales ni texto de la conversación: solo fecha,
    útil sí/no, un motivo y un identificador anónimo (HMAC) de la respuesta. Sobre (sin dueño): {motivo}. Se sella
    siempre, haya o no motivo: que la columna tenga valor no significa «tiene comentario»."""

    __tablename__ = "feedback_chat"
    __sobre__ = "motivo_cifrado"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    util: Mapped[bool] = mapped_column(Boolean)
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    motivo_cifrado: Mapped[str] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}
    motivo = campo("motivo", str)
    respuesta_id: Mapped[str] = mapped_column(String(24))  # <12 hex del HMAC de la sesión>-<n.º de voto>
    creado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, index=True)


class Conversacion(ConSobre, Base):
    """Historial de Kiko por persona y canal, cifrado (sobre sin dueño). Conserva su control propio: `version` la
    sube quien escribe con update() condicionado a la versión y al sello leídos (kiko/agente.py); por eso no usa el
    control de versión de la clase base. El sobre se arma con sobre.sellar_suelto y se lee con sobre.abrir_suelto."""

    __tablename__ = "conversaciones"
    __table_args__ = (UniqueConstraint("canal", "usuario_hash"),)
    __sobre__ = "historial_cifrado"
    __sin_version__ = True

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    canal: Mapped[str] = mapped_column(String(12))
    usuario_hash: Mapped[str] = mapped_column(String(64))
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    historial_cifrado: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=0)
    actualizada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, index=True)


class MensajeProcesado(Base):
    """Ids de mensajes de WhatsApp ya atendidos: Meta reintenta y Cloud Run puede tener varias instancias."""

    __tablename__ = "mensajes_procesados"

    id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    creado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, index=True)


# ---------------------------------------------------------------- Mi IVA

class Usuario(ConSobre, Base):
    """Cuenta de Mi IVA. El correo se busca por HMAC. Sobre (sin dueño): {nombre, email, telefono,
    email_verificado?, telefono_verificado?, rol?, password_hash?}. El rol y la contraseña van dentro del sobre:
    nadie los cambia ni los lee escribiendo o copiando la base.

    Ojo con el orden al crear: `sellar()` reemplaza todo el contenido. Primero `u.sellar({...})` y después
    `u.password_hash = …`, o todo junto dentro del diccionario (si no, sellar lanza para no borrar la contraseña)."""

    __tablename__ = "usuarios"
    __atar_id__ = True  # el sobre de la cuenta no abre en otra fila (dueño «-»: si no, se podría trasladar)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email_hash: Mapped[str | None] = mapped_column(String(64), unique=True)  # vacío si entró solo con su celular
    telefono_hash: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)  # para entrar con código
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}
    # PBKDF2 de la contraseña; "!" si no tiene (entra con código)
    password_hash = campo("password_hash", str, "!")
    # «abogado»: solo lo asigna Kickoff (python -m app.admin abogado CORREO). Nunca se deduce del correo declarado.
    rol = campo("rol", str)
    # Marcas de verificación (las escriben el registro por celular y la verificación de correo). Sin
    # `telefono_verificado` un celular deja de abrir su cuenta: hay que conservarlas al volver a sellar.
    email_verificado = campo("email_verificado", bool, False)
    telefono_verificado = campo("telefono_verificado", bool, False)
    empresa_activa_id: Mapped[int | None] = mapped_column(Integer)
    intentos_fallidos: Mapped[int] = mapped_column(Integer, default=0)
    bloqueado_hasta: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    creado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)


class CodigoAcceso(Base):
    """Código de 6 números para entrar sin contraseña: por WhatsApp (celular) o por correo. Solo huellas (HMAC): ni
    el número, ni el correo, ni el código quedan guardados. `telefono_hash` es la huella del celular o, en los
    códigos por correo, la del correo (la misma de usuarios.email_hash). `registro_hash`: después de verificar el
    código de un número o correo nuevo, permite crear la cuenta una sola vez y por pocos minutos."""

    __tablename__ = "codigos_acceso"
    __table_args__ = (Index("ix_codigos_acceso_telefono_creado", "telefono_hash", "creado"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    telefono_hash: Mapped[str] = mapped_column(String(64))
    codigo_hash: Mapped[str] = mapped_column(String(64))
    registro_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    intentos: Mapped[int] = mapped_column(Integer, default=0)
    usado: Mapped[bool] = mapped_column(Boolean, default=False)
    ip_hash: Mapped[str | None] = mapped_column(String(64))
    vence: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    creado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)


class SesionUsuario(Base):
    """Sesiones revocables: solo se guarda el SHA-256 del token."""

    __tablename__ = "sesiones"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    usuario_id: Mapped[int] = mapped_column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    creada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)
    vence: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Empresa(ConSobre, Base):
    """Sobre (dueño: la cuenta): {nombre, rut, giro, régimen, comuna, domicilio, representante, correo, tasa_ppm}."""

    __tablename__ = "empresas"
    __table_args__ = (UniqueConstraint("usuario_id", "rut_hash"),)
    __dueno__ = ("u", "usuario_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    usuario_id: Mapped[int] = mapped_column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    rut_hash: Mapped[str] = mapped_column(String(64))
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}
    tasa_ppm = campo("tasa_ppm", Decimal, "0")
    # Clave del SII: cifrada con una llave distinta (KMS claves-sii) que la web puede usar para cifrar
    # pero no para descifrar. Solo el proceso que se conecta al SII puede leerla.
    sii_rut_cifrado: Mapped[str | None] = mapped_column(Text)
    sii_clave_cifrada: Mapped[str | None] = mapped_column(Text)
    sii_actualizada: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    creada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)


ORIGENES_DOCUMENTO = ("sii", "rcv_csv", "migrado")  # procedencia de la carga; `migrado` = traspaso hecho por Kickoff

# SQLite ya usa 64 bits para INTEGER PRIMARY KEY y necesita ese nombre para generar los id.
_ID_CONTABLE = BigInteger().with_variant(Integer(), "sqlite")


class Documento(ConSobre, Base):
    """Línea del Registro de Compras y Ventas. Sobre (dueño: la empresa): {periodo, libro, tipo_dte, folio, fecha,
    rut, razon_social, exento, neto, iva, total, cuenta_codigo}. Para leer un libro se filtra por `particion_hash`
    (huella de empresa, período y libro: miva.carga.huella_particion) y se suma en Python."""

    __tablename__ = "documentos"
    __table_args__ = (Index("ix_documentos_particion", "empresa_id", "particion_hash"),)
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(_ID_CONTABLE, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"))
    origen: Mapped[str] = mapped_column(String(12), default="rcv_csv")  # sii | rcv_csv | migrado
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    particion_hash: Mapped[str] = mapped_column(String(64))
    datos_cifrados: Mapped[str] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}
    periodo = campo("periodo", str)  # AAAA-MM
    libro = campo("libro", str)  # compras | ventas
    tipo_dte = campo("tipo_dte", int)
    folio = campo("folio", str)
    fecha = campo("fecha", date)
    rut = campo("rut", str)  # contraparte
    razon_social = campo("razon_social", str)
    exento = campo("exento", int, 0)
    neto = campo("neto", int, 0)
    iva = campo("iva", int, 0)  # IVA recuperable en compras
    total = campo("total", int, 0)
    # Cuenta de gasto o costo para compras (la propone la IA o la elige la persona); vacío = gastos generales
    cuenta_codigo = campo("cuenta_codigo", str)

    # ---- base de datos 2.0: el resto del detalle del RCV (app/miva/registros_sii.py los llena desde el conector).
    # Son campos del mismo sobre: agregarlos no cambió la tabla. Entre paréntesis, el nombre del dato en el SII.
    # Los documentos de esta tabla son los del Registro (la vista oficial del SII, la que da crédito y débito); los
    # pendientes, «no incluir» y reclamados van en `rcv_documentos_estado`, para que el cierre de IVA no cambie.
    estado_rcv = campo("estado_rcv", str)  # registro (único valor en esta tabla; vacío = cargado antes de la 2.0)
    tipo_transaccion = campo("tipo_transaccion", int)  # tipo de compra o de venta (detTipoTransaccion)
    fecha_recepcion = campo("fecha_recepcion", str)  # AAAA-MM-DD HH:MM:SS (detFecRecepcion)
    fecha_acuse = campo("fecha_acuse", str)  # acuse de recibo (detFecAcuse)
    fecha_reclamo = campo("fecha_reclamo", str)  # (detFecReclamado)
    iva_no_recuperable = campo("iva_no_recuperable", int)  # (detMntIVANoRec)
    codigo_iva_no_recuperable = campo("codigo_iva_no_recuperable", int)  # (detMntCodNoRec)
    iva_uso_comun = campo("iva_uso_comun", int)  # (detIVAUsoComun)
    neto_activo_fijo = campo("neto_activo_fijo", int)  # (detMntActFijo)
    iva_activo_fijo = campo("iva_activo_fijo", int)  # (detMntIVAActFijo)
    otros_impuestos = campo("otros_impuestos", int)  # total de otros impuestos (nombre por confirmar con el proveedor)
    otros_impuestos_detalle = campo("otros_impuestos_detalle", list)  # [{tipo (detTpoImp), tasa (detTasaImp)}]
    impuesto_sin_credito = campo("impuesto_sin_credito", int)  # (detMntSinCredito)
    iva_retenido_total = campo("iva_retenido_total", int)  # (detIVARetTotal)
    iva_retenido_parcial = campo("iva_retenido_parcial", int)  # (detIVARetParcial)
    iva_no_retenido = campo("iva_no_retenido", int)  # (detIVANoRetenido)
    iva_propio = campo("iva_propio", int)  # ventas (detIVAPropio)
    iva_terceros = campo("iva_terceros", int)  # ventas (detIVATerceros)
    iva_fuera_plazo = campo("iva_fuera_plazo", int)  # (detIVAFueraPlazo)
    tipo_doc_referencia = campo("tipo_doc_referencia", int)  # (detTipoDocRef)
    folio_doc_referencia = campo("folio_doc_referencia", str)  # (detFolioDocRef)
    anulado = campo("anulado", bool)  # (detAnulado)
    evento_receptor = campo("evento_receptor", str)  # código del evento del receptor (detEventoReceptor)
    evento_receptor_leyenda = campo("evento_receptor_leyenda", str)  # (detEventoReceptorLeyenda)

    @validates("origen")
    def _origen_conocido(self, _clave, valor):
        if valor not in ORIGENES_DOCUMENTO:
            raise ValueError("Documento.origen solo admite: " + ", ".join(ORIGENES_DOCUMENTO))
        return valor


# ---------------------------------------------------------------- Contabilidad (partida doble)

class AsientoDescuadrado(ValueError):
    """El asiento no cumple la partida doble o trae una línea inválida. (app.contabilidad debe usar esta misma.)"""


_CODIGO_CUENTA = re.compile(r"\d\.\d\.\d{2}")


class Cuenta(ConSobre, Base):
    """Plan de cuentas por empresa. tipo: activo | pasivo | patrimonio | ingreso | gasto. El código y el tipo son de
    un catálogo público; el nombre va en el sobre (dueño: la empresa): {nombre}."""

    __tablename__ = "cuentas"
    __table_args__ = (UniqueConstraint("empresa_id", "codigo"),)
    __sobre__ = "nombre_cifrado"
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"), index=True)
    codigo: Mapped[str] = mapped_column(String(12))
    tipo: Mapped[str] = mapped_column(String(10))
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    nombre_cifrado: Mapped[str] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}
    nombre = campo("nombre", str)


class Asiento(ConSobre, Base):
    """Asiento contable, con sus líneas adentro. Sobre (dueño: la empresa): {fecha, periodo, glosa, origen, estado,
    lineas: [[código de cuenta, debe, haber], …]}. Siempre cuadrado: se comprueba cada vez que se sella, venga de
    donde venga (`validar_sobre`). El asiento y sus líneas son un solo bloque: nadie cambia un monto sin la llave.
    estado: propuesto (lo armó el sistema o la IA) | confirmado (lo revisó una persona o una regla segura).
    `periodo_hash` = huella de (empresa, período); `grupo_hash` = huella de (empresa, período, origen, libro)."""

    __tablename__ = "asientos"
    __table_args__ = (Index("ix_asientos_periodo_hash", "empresa_id", "periodo_hash"),
                      Index("ix_asientos_grupo_hash", "empresa_id", "grupo_hash"))
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(_ID_CONTABLE, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"))
    documento_id: Mapped[int | None] = mapped_column(_ID_CONTABLE, ForeignKey("documentos.id", ondelete="CASCADE"), unique=True)
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    periodo_hash: Mapped[str] = mapped_column(String(64))
    grupo_hash: Mapped[str] = mapped_column(String(64))
    datos_cifrados: Mapped[str] = mapped_column(Text)
    creado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}
    fecha = campo("fecha", date)
    periodo = campo("periodo", str)
    glosa = campo("glosa", str)
    origen = campo("origen", str)  # rcv | manual | remu | cartola | ia
    estado = campo("estado", str, "confirmado")
    lineas = campo("lineas", list, [])  # [[código, debe, haber], …]

    @classmethod
    def validar_sobre(cls, datos: dict) -> None:
        """Partida doble: al menos dos líneas [código, debe, haber], enteros no negativos, código de cuenta con
        forma n.n.nn y suma del debe igual a la del haber. Reemplaza al disparador `lineas_cuadradas`."""
        lineas = datos.get("lineas")
        if not isinstance(lineas, list) or len(lineas) < 2:
            raise AsientoDescuadrado("El asiento necesita al menos dos líneas.")
        debe = haber = 0
        for linea in lineas:
            if not isinstance(linea, list) or len(linea) != 3:
                raise AsientoDescuadrado("Cada línea del asiento es [código de cuenta, debe, haber].")
            codigo, d, h = linea
            if not isinstance(codigo, str) or _CODIGO_CUENTA.fullmatch(codigo) is None:
                raise AsientoDescuadrado("Una línea del asiento trae un código de cuenta inválido.")
            for monto in (d, h):
                if isinstance(monto, bool) or not isinstance(monto, int) or monto < 0:
                    raise AsientoDescuadrado("Los montos del asiento son enteros no negativos.")
            debe, haber = debe + d, haber + h
        if debe != haber:
            raise AsientoDescuadrado("El debe y el haber no cuadran.")


# ---------------------------------------------------------------- Remuneraciones

class ParametroMensual(Base):
    """Indicadores previsionales de un período de remuneraciones (UF, UTM, topes, tasas de AFP, SIS,
    seguro de cesantía, asignación familiar, tabla del impuesto único). No son datos personales: van en claro.
    Se cargan con `python -m app.admin parametros-remu ARCHIVO.json` y nunca se fijan en el código."""

    __tablename__ = "parametros_mensuales"

    periodo: Mapped[str] = mapped_column(String(7), primary_key=True)  # AAAA-MM de las remuneraciones
    datos: Mapped[dict] = mapped_column(JSON)
    fuente: Mapped[str] = mapped_column(String(300), default="")
    actualizado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, onupdate=ahora)


class ConfigRemuneraciones(ConSobre, Base):
    """Datos del empleador para Previred: mutual (o ISL), tasa de accidentes del trabajo y caja de compensación.
    Sobre (dueño: la empresa): {mutual, tasa_mutual, sucursal_mutual, ccaf}. Se lee con abrir() y se escribe con
    sellar(datos)."""

    __tablename__ = "remu_empresas"
    __dueno__ = ("e", "empresa_id")

    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"), primary_key=True)
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


class Trabajador(ConSobre, Base):
    """Ficha de un trabajador. Todo va en el sobre (dueño: la empresa): RUT, nombre, sueldo, AFP, salud, cargas,
    domicilio, correo. El RUT se busca por HMAC."""

    __tablename__ = "trabajadores"
    __table_args__ = (UniqueConstraint("empresa_id", "rut_hash"),)
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"), index=True)
    rut_hash: Mapped[str] = mapped_column(String(64))
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    creado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)


class RemuneracionMes(ConSobre, Base):
    """Lo variable de un mes (días, horas extra, bonos, licencias) y la liquidación calculada. Sobre (dueño: la
    empresa): {periodo, mes: {...}, liquidacion: {...}}. `periodo_hash` = huella de (empresa, período):
    remuneraciones.servicio.huella_periodo."""

    __tablename__ = "remuneraciones_mes"
    __table_args__ = (Index("uq_remu_trabajador_periodo_hash", "trabajador_id", "periodo_hash", unique=True),
                      Index("ix_remu_periodo_hash", "empresa_id", "periodo_hash"))
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"))
    trabajador_id: Mapped[int] = mapped_column(Integer, ForeignKey("trabajadores.id", ondelete="CASCADE"))
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    periodo_hash: Mapped[str] = mapped_column(String(64))
    datos_cifrados: Mapped[str] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}
    periodo = campo("periodo", str)  # AAAA-MM
    actualizado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, onupdate=ahora)


class Auditoria(Base):
    """Registro de eventos sensibles (exportes, borrados, accesos de administración). Sin datos personales.
    En PostgreSQL el usuario de la app no tiene permiso de UPDATE ni DELETE sobre esta tabla."""

    __tablename__ = "auditoria"
    __table_args__ = (Index("ix_auditoria_evento_creado", "evento", "creado"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    evento: Mapped[str] = mapped_column(String(40))
    actor: Mapped[str] = mapped_column(String(80))
    detalle: Mapped[dict] = mapped_column(JSON, default=dict)
    creado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, index=True)


class LlaveTestigo(Base):
    """Fila testigo de las llaves de esta base: un sobre y una huella de textos fijos. La autoprueba de arranque
    (app.cifrado.autoprueba(sesion)) exige que el sobre abra y que la huella calce; así una versión equivocada de
    LLAVE_DATOS o de LLAVE_HMAC no arranca. La llena «cifrado-total ejecutar» con cifrado.testigo_nuevo(). No es un
    modelo con sobre de la clase base: su dato autenticado lo fija app/cifrado.py."""

    __tablename__ = "llaves_testigo"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sello: Mapped[str] = mapped_column(String(22))
    sobre: Mapped[str] = mapped_column(Text)
    huella: Mapped[str] = mapped_column(String(64))
    creada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, server_default=func.now())


# Tablas de otros módulos que usan la misma Base (se importan aquí para que Alembic y create_all las vean)
from .prescripcion import modelo as _prescripcion  # noqa: E402,F401
from .miva import modelo_sii as _sincronizacion_sii  # noqa: E402,F401
from .miva import modelo_registros_sii as _registros_sii  # noqa: E402,F401
