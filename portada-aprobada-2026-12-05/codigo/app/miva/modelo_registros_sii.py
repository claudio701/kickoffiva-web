"""Registros cifrados del SII de las migraciones 0016 y 0017.

Mismo patrón que el resto de los modelos con sobre (app/sobre.py, «cifrado total»): cada fila lleva un sobre v2
atado a su tabla, su columna, su dueño (la empresa, «e<id>») y el sello al azar de la fila. En claro solo quedan:
número interno, vínculo con la empresa, UNA huella HMAC para encontrar la fila sin leerla (período, folio,
anotación…), el sello, la versión del sobre y una marca de tiempo técnica. Todo lo que trae el SII (montos, folios,
fechas del SII, textos, estados, RUT, nombres) va dentro del sobre.

Quién escribe: solo el trabajo del SII (app/miva/sincronizar_sii.py → app/miva/registros_sii.py), con lo que entrega
el conector. El cliente no sube nada y nada de esto vuelve al SII: son copias de lectura.

Las huellas usan contextos propios («<tabla>.<qué>») y siempre llevan el número de la empresa: la misma huella no
sirve para cruzar empresas. Agregar un campo al sobre no cambia la tabla: basta declararlo aquí con `campo`."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..modelos import Base, ahora
from ..sobre import ConSobre, campo

# Estados del RCV (vistas del SII): el Registro vive en `documentos`; los otros tres, aquí abajo
ESTADOS_RCV = ("registro", "pendiente", "no_incluir", "reclamado")
ESTADOS_FUERA_DEL_REGISTRO = ("pendiente", "no_incluir", "reclamado")

# Los 5 estados de la Consulta Integral F29 (código interno -> número del ícono en la grilla del SII)
ESTADOS_F29 = {"sin_observaciones": 1, "con_observaciones": 2, "sin_procesar": 3, "debe_declarar": 4,
               "sin_declaracion": 5}

# Tablas nuevas de la 2.0. Nacieron cifradas: no tienen nada que traspasar desde el formato antiguo, por eso no
# están en app/cifrado_total.ESPECIFICACIONES (que describe solo el traspaso de las migraciones 0014 y 0015).
TABLAS_2_0 = ("rcv_documentos_estado", "rcv_resumenes", "f29_declaraciones", "giros_sii", "anotaciones_sii",
              "cumplimiento_sii", "contribuyentes_sii", "empresas_autorizadas_sii")


class DocumentoRcvEstado(ConSobre, Base):
    """Documento del RCV que NO está en el Registro: pendiente de acuse, «no incluir» o reclamado. Va aparte de
    `documentos` para que el cierre de IVA, la contabilidad y las listas sigan leyendo solo el Registro.
    Sobre (dueño: la empresa): {periodo, libro, estado, tipo_dte, folio, fecha, rut, razon_social, exento, neto, iva,
    total, y los mismos campos 2.0 de Documento}. Huella: empresa, período, libro y estado."""

    __tablename__ = "rcv_documentos_estado"
    __table_args__ = (Index("ix_rcv_documentos_estado_particion", "empresa_id", "particion_hash"),)
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"))
    particion_hash: Mapped[str] = mapped_column(String(64))
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    actualizada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, onupdate=ahora)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    periodo = campo("periodo", str)
    libro = campo("libro", str)
    estado = campo("estado", str)  # pendiente | no_incluir | reclamado
    tipo_dte = campo("tipo_dte", int)
    folio = campo("folio", str)
    fecha = campo("fecha", date)
    rut = campo("rut", str)
    razon_social = campo("razon_social", str)
    exento = campo("exento", int, 0)
    neto = campo("neto", int, 0)
    iva = campo("iva", int, 0)
    total = campo("total", int, 0)
    tipo_transaccion = campo("tipo_transaccion", int)
    fecha_recepcion = campo("fecha_recepcion", str)
    fecha_acuse = campo("fecha_acuse", str)
    fecha_reclamo = campo("fecha_reclamo", str)
    iva_no_recuperable = campo("iva_no_recuperable", int)
    codigo_iva_no_recuperable = campo("codigo_iva_no_recuperable", int)
    iva_uso_comun = campo("iva_uso_comun", int)
    neto_activo_fijo = campo("neto_activo_fijo", int)
    iva_activo_fijo = campo("iva_activo_fijo", int)
    otros_impuestos = campo("otros_impuestos", int)
    otros_impuestos_detalle = campo("otros_impuestos_detalle", list)
    impuesto_sin_credito = campo("impuesto_sin_credito", int)
    iva_retenido_total = campo("iva_retenido_total", int)
    iva_retenido_parcial = campo("iva_retenido_parcial", int)
    iva_no_retenido = campo("iva_no_retenido", int)
    iva_propio = campo("iva_propio", int)
    iva_terceros = campo("iva_terceros", int)
    iva_fuera_plazo = campo("iva_fuera_plazo", int)
    tipo_doc_referencia = campo("tipo_doc_referencia", int)
    folio_doc_referencia = campo("folio_doc_referencia", str)
    anulado = campo("anulado", bool)
    evento_receptor = campo("evento_receptor", str)
    evento_receptor_leyenda = campo("evento_receptor_leyenda", str)

    @classmethod
    def validar_sobre(cls, datos: dict) -> None:
        # Si vienen, tienen que ser válidos (el Registro nunca entra aquí); que falten lo decide quien guarda
        if datos.get("estado") is not None and datos["estado"] not in ESTADOS_FUERA_DEL_REGISTRO:
            raise ValueError("DocumentoRcvEstado.estado: pendiente, no_incluir o reclamado.")
        if datos.get("libro") is not None and datos["libro"] not in ("compras", "ventas"):
            raise ValueError("DocumentoRcvEstado.libro: compras o ventas.")


class ResumenRcv(ConSobre, Base):
    """Resumen del RCV de un período (una fila por empresa y mes). Sobre (dueño: la empresa): {periodo,
    factor_proporcionalidad (texto decimal o None), fecha_actualizacion, compras: {registro|pendiente|no_incluir|
    reclamado: [fila]}, ventas: {registro: [fila]}, observados: [documento observado]}. Cada fila: {tipo_dte,
    documentos, exento, neto, iva, iva_uso_comun, iva_no_recuperable, total, con_detalle}. Huella: empresa y período."""

    __tablename__ = "rcv_resumenes"
    __table_args__ = (UniqueConstraint("empresa_id", "periodo_hash"),)
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"))
    periodo_hash: Mapped[str] = mapped_column(String(64))
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    actualizada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, onupdate=ahora)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    periodo = campo("periodo", str)
    factor_proporcionalidad = campo("factor_proporcionalidad", str)  # «1.0000»: texto, para no perder decimales
    fecha_actualizacion = campo("fecha_actualizacion", str)
    compras = campo("compras", dict, {})
    ventas = campo("ventas", dict, {})
    observados = campo("observados", list, [])


class DeclaracionF29(ConSobre, Base):
    """Situación de un F29 en la Consulta Integral del SII (una fila por empresa y mes). Sobre (dueño: la empresa):
    {periodo, estado (código de ESTADOS_F29), estado_numero (1 a 5), varias_vigentes, folio, vigencia, pago,
    monto_observado, notificacion, declaraciones_vigentes, intentos, observaciones: [{observacion, descripcion,
    discrepancia, orientacion}], eventos: [{fecha, descripcion, detalle}]}. Huella: empresa y período."""

    __tablename__ = "f29_declaraciones"
    __table_args__ = (UniqueConstraint("empresa_id", "periodo_hash"),)
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"))
    periodo_hash: Mapped[str] = mapped_column(String(64))
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    actualizada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, onupdate=ahora)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    periodo = campo("periodo", str)
    estado = campo("estado", str)
    estado_numero = campo("estado_numero", int)
    varias_vigentes = campo("varias_vigentes", bool, False)
    folio = campo("folio", str)
    vigencia = campo("vigencia", str)
    pago = campo("pago", str)
    monto_observado = campo("monto_observado", int)
    notificacion = campo("notificacion", str)
    declaraciones_vigentes = campo("declaraciones_vigentes", int)
    intentos = campo("intentos", int)
    observaciones = campo("observaciones", list, [])
    eventos = campo("eventos", list, [])

    @classmethod
    def validar_sobre(cls, datos: dict) -> None:
        estado = datos.get("estado")
        if estado is not None and estado not in ESTADOS_F29:
            raise ValueError("DeclaracionF29.estado: uno de los 5 estados del SII.")


class GiroSii(ConSobre, Base):
    """Giro del SII (multas e impuestos girados). Sobre (dueño: la empresa): {periodo, folio, formulario,
    formulario_asociado, fecha_emision, fecha_vencimiento, estado, moneda, saldo}. Huella: empresa y folio del giro.
    Pagar un giro NO es algo que haga el sistema: aquí solo se lee."""

    __tablename__ = "giros_sii"
    __table_args__ = (UniqueConstraint("empresa_id", "folio_hash"),)
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"))
    folio_hash: Mapped[str] = mapped_column(String(64))
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    actualizada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, onupdate=ahora)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    periodo = campo("periodo", str)
    folio = campo("folio", str)
    formulario = campo("formulario", str)
    formulario_asociado = campo("formulario_asociado", str)
    fecha_emision = campo("fecha_emision", date)
    fecha_vencimiento = campo("fecha_vencimiento", date)
    estado = campo("estado", str)
    moneda = campo("moneda", str)
    saldo = campo("saldo", int)


class AnotacionSii(ConSobre, Base):
    """Anotación vigente en Mi SII. Sobre (dueño: la empresa): {anotacion, cantidad, fecha_activacion, descripcion
    (descripción y efectos), accion_requerida}. Huella: empresa, anotación y fecha de activación. La lista es una
    foto: lo que ya no viene deja de estar vigente y se borra."""

    __tablename__ = "anotaciones_sii"
    __table_args__ = (UniqueConstraint("empresa_id", "clave_hash"),)
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"))
    clave_hash: Mapped[str] = mapped_column(String(64))
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    actualizada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, onupdate=ahora)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    anotacion = campo("anotacion", str)
    cantidad = campo("cantidad", int)
    fecha_activacion = campo("fecha_activacion", date)
    descripcion = campo("descripcion", str)
    accion_requerida = campo("accion_requerida", str)


class CumplimientoSii(ConSobre, Base):
    """Estado de cumplimiento de las obligaciones tributarias (Mi SII). Sobre (dueño: la empresa): {requisito,
    estado, periodo}. Huella: empresa, requisito y período. Foto: se reemplaza entera en cada lectura."""

    __tablename__ = "cumplimiento_sii"
    __table_args__ = (UniqueConstraint("empresa_id", "clave_hash"),)
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"))
    clave_hash: Mapped[str] = mapped_column(String(64))
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    actualizada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, onupdate=ahora)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    requisito = campo("requisito", str)
    estado = campo("estado", str)
    periodo = campo("periodo", str)


class ContribuyenteSii(ConSobre, Base):
    """Datos del contribuyente tal como los informa el SII (una fila por empresa). Sobre (dueño: la empresa):
    {razon_social, regimen, categoria_tributaria, fecha_constitucion, inicio_actividades, actividades: [{codigo,
    descripcion, categoria, afecta_iva, desde}], sucursales: [{codigo, tipo, direccion, desde}], caracteristicas:
    [{descripcion, desde}]}. No reemplaza lo que la persona escribió en `empresas`: queda al lado, para comparar."""

    __tablename__ = "contribuyentes_sii"
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"), unique=True)
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    actualizada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, onupdate=ahora)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    razon_social = campo("razon_social", str)
    regimen = campo("regimen", str)
    categoria_tributaria = campo("categoria_tributaria", str)
    fecha_constitucion = campo("fecha_constitucion", date)
    inicio_actividades = campo("inicio_actividades", date)
    actividades = campo("actividades", list, [])
    sucursales = campo("sucursales", list, [])
    caracteristicas = campo("caracteristicas", list, [])


class EmpresaAutorizadaSii(ConSobre, Base):
    """Empresa que la credencial de la persona puede consultar en el RCV (getDcvEmpresasAutorizadas). Sobre (dueño:
    la empresa desde cuya clave se leyó): {rut, razon_social, privilegios, desautorizado_usuario,
    desautorizada_empresa}. Huella: empresa dueña y RUT autorizado. Solo se guarda cuando se entró con la clave
    del propio contribuyente: con el Mandatario Digital de Kickoff la lista sería la de TODOS los clientes, y no se
    guarda bajo ninguna empresa (app/miva/registros_sii.py)."""

    __tablename__ = "empresas_autorizadas_sii"
    __table_args__ = (UniqueConstraint("empresa_id", "rut_hash"),)
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"))
    rut_hash: Mapped[str] = mapped_column(String(64))
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    actualizada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, onupdate=ahora)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    rut = campo("rut", str)
    razon_social = campo("razon_social", str)
    privilegios = campo("privilegios", list, [])
    desautorizado_usuario = campo("desautorizado_usuario", date)
    desautorizada_empresa = campo("desautorizada_empresa", date)


MODELOS_2_0 = (DocumentoRcvEstado, ResumenRcv, DeclaracionF29, GiroSii, AnotacionSii, CumplimientoSii,
               ContribuyenteSii, EmpresaAutorizadaSii)
assert tuple(m.__tablename__ for m in MODELOS_2_0) == TABLAS_2_0


class NotificacionSii(ConSobre, Base):
    """Una entrada de notificaciones, mensajes, revisiones_a_distancia o transferencias_bancarias.

    El sobre guarda la categoría en `tipo` y el registro del SII en `contenido`. La huella usa el contexto
    `notificaciones_sii.clave`, la empresa, la categoría y la clave del registro dentro de esa categoría.
    """

    __tablename__ = "notificaciones_sii"
    __table_args__ = (UniqueConstraint("empresa_id", "clave_hash"),)
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"))
    clave_hash: Mapped[str] = mapped_column(String(64))
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    actualizada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, onupdate=ahora)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    tipo = campo("tipo", str)
    contenido = campo("contenido", dict)
