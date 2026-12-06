"""Estado de la conexión automática con el SII, una fila por empresa. El RUT y la clave viven cifrados en
`empresas`. Aquí quedan en claro solo las fechas, contadores y estados de máquina que las consultas necesitan; lo
que trae contenido (cuántos documentos llegaron, qué meses tienen datos, avisos y situación tributaria, que traen
textos y montos del SII) va en el sobre de la fila."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..modelos import Base, ahora
from ..sobre import ConSobre, campo

# estado: sin_conectar | pendiente | ok | error | clave_invalida | sin_permiso
ESTADOS = ("sin_conectar", "pendiente", "ok", "error", "clave_invalida", "sin_permiso")


class SincronizacionSii(ConSobre, Base):
    """Sobre (dueño: la empresa): {documentos, huellas, alertas, situacion, verificado}."""

    __tablename__ = "sincronizaciones_sii"
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"), unique=True)
    # La persona dijo que ya autorizó a Kickoff como Mandatario Digital en sii.cl (se confirma al bajar el RCV)
    mandatario_avisado: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Kickoff confirmó que la cuenta es de verdad de esa empresa (python -m app.admin verificar-mandato ID), o la
    # empresa ya entró una vez con su propia clave. Esta columna en claro sirve para BUSCAR; lo que manda para usar
    # la clave del mandatario es la marca `verificado` de adentro del sobre, que nadie cambia escribiendo en la base.
    mandatario_verificado: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    via: Mapped[str | None] = mapped_column(String(12))  # mandatario | clave: la que funcionó la última vez
    estado: Mapped[str] = mapped_column(String(16), default="sin_conectar", index=True)
    # Clave del catálogo MENSAJES (app/miva/sincronizar_sii.py). El texto para la persona se arma al mostrar: aquí
    # nunca se guarda una frase.
    mensaje_codigo: Mapped[str | None] = mapped_column(String(16))
    ultimo_intento: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ultima_ok: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    intentos_fallidos: Mapped[int] = mapped_column(Integer, default=0)
    solicitada: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)  # «Actualizar ahora»
    en_curso_desde: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # evita dos procesos a la vez
    # Identificador al azar de la ejecución que tiene tomada la empresa (dueño del bloqueo). Opcional: mientras el
    # trabajo no lo escriba, la identidad sigue siendo la marca de tiempo de `en_curso_desde`.
    en_curso_por: Mapped[str | None] = mapped_column(String(22))
    # Momento del último lanzamiento del trabajo para esta empresa (para no lanzar dos veces seguidas). Opcional:
    # mientras `disparar` no lo escriba, los lanzamientos se siguen contando en `auditoria`.
    job_lanzado: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    creada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)
    actualizada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, onupdate=ahora)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    documentos = campo("documentos", int, 0)  # cargados en la última sincronización
    clave_rechazada = campo("clave_rechazada", str)  # SHA-256 del sobre, nunca de la contraseña
    cargas_manuales = campo("cargas_manuales", dict, {})
    huellas = campo("huellas", dict, {})  # "AAAA-MM:libro" -> SHA-256 del archivo bajado
    # Avisos del mes en curso: {"periodo", "pendientes": {documentos, iva}, "observados": {documentos, iva}}
    alertas = campo("alertas", dict)
    # Situación tributaria: {"f29": [...], "dj": [...]} y avisos del SII, con textos y montos
    situacion = campo("situacion", dict)
    # Copia cifrada de «mandato verificado»: el trabajo del SII solo confía en esta
    revision_mandato = campo("revision_mandato", int, 0)
    mandato_bloqueado = campo("mandato_bloqueado", bool)
    mandato_fuente = campo("mandato_fuente", str)  # "soporte" o "clave"
    mandato_confirmado = campo("mandato_confirmado", str)  # momento UTC de la evidencia automática, dentro del sobre
    # Lote 2A.2 (vencimiento a 12 meses): {"t": momento ISO UTC, "rev": revision_mandato} del inicio de la cadena de
    # verificación vigente. Renovar con la clave (cada 30 días) no lo reescribe; quitar la verificación lo borra. Si
    # `rev` no es la `revision_mandato` actual (soporte volvió a decidir con `admin verificar-mandato`), no vale y manda
    # la fecha de la columna `mandatario_verificado` (sincronizar_sii.inicio_mandato).
    mandato_desde = campo("mandato_desde", dict)
    # Lote 2A.1: con qué se acreditó la última verificación automática: "clave_propia" (entra el RUT de la empresa) o
    # "clave_tercero" (entra otro RUT, p. ej. el personal del representante: decisión del dueño H1). Soporte: None.
    mandato_evidencia = campo("mandato_evidencia", str)
    titularidad = campo("titularidad", bool, False)
    verificado = campo("verificado", bool, False)
    # Revisión de Codex de lo integrado (hallazgos 1, 3 y 12; app/miva/sincronizar_sii.py):
    # rcv.VERSION_LECTURA con que se calcularon las huellas de archivo de `huellas` (None: antes de la revisión)
    lectura = campo("lectura", str)
    # Huellas antiguas aún pendientes de relectura; la huella cargada permanece en `huellas`.
    relecturas = campo("relecturas", dict, {})
    # Libro que superó el límite, asociado a la huella de su última carga.
    limites_libro = campo("limites_libro", dict, {})
    # "AAAA-MM:libro" -> fecha de Chile (AAAA-MM-DD) de su última marca «sin_respuesta»: la marca vence
    sin_respuesta = campo("sin_respuesta", dict, {})
    # momento (ISO, UTC) de la última pasada automática buena: desde ahí se cuenta una racha de fallas. "" = todavía
    # ninguna; None = antes de la revisión (vale `ultima_ok`)
    revisada = campo("revisada", str)
    # Revisión de Codex de la Etapa 2 (hallazgos 7 y 9): ids de las supresiones de datos del SII y de las desconexiones
    # ya aplicadas a esta empresa (app/supresiones.py). Viajan con la base en los respaldos: al restaurar una copia que
    # ya las tiene, `rehacer-supresiones` no las vuelve a aplicar sobre lo que se cargó o conectó después.
    supresiones = campo("supresiones", list, [])
