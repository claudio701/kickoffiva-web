"""Tablas de prescripción. Todo lo que identifica a la persona o a su deuda va dentro del sobre de cada fila; en
claro quedan solo los vínculos, el estado del trámite (máquina de estados) y las marcas de tiempo técnicas."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..modelos import Base, ahora
from ..sobre import ConSobre, campo

# Contextos del formato antiguo (v1). Solo los usa el traspaso (app/cifrado_total.py) para leer lo que había.
CONTEXTO = "prescripcion.datos"
CONTEXTO_CAUSA = "prescripcion.causa"


class DiagnosticoPrescripcion(ConSobre, Base):
    """Sobre (dueño: la cuenta): {categoria, persona, destino, juzgado, deudas, total, prescritas}: datos
    personales, juzgado, roles, patentes, montos y fechas."""

    __tablename__ = "diagnosticos_prescripcion"
    __dueno__ = ("u", "usuario_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    usuario_id: Mapped[int] = mapped_column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    creado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, index=True)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    categoria = campo("categoria", str)  # tesoreria | jpl | consumo | autopista
    total = campo("total", int, 0)
    prescritas = campo("prescritas", int, 0)


class CausaPrescripcion(ConSobre, Base):
    """Un trámite que revisa el abogado de Kickoff: un escrito por causa (solicitud, carta, excepción, demanda...).

    estado: por_revisar -> (observada) -> aprobada -> presentada -> acogida | rechazada -> cerrada.
    Sobre (dueño: la cuenta): {categoria, documento, plazo, plazo_motivo, urgente, pauta, historial, presentada,
    observaciones, respuestas, ingreso, correo_destino}. El abogado, el cliente y la tarea diaria escriben el mismo
    sobre: si la fila cambió entre leer y guardar, guardar lanza StaleDataError (409 en la web; recargar y
    reintentar una vez en la tarea)."""

    __tablename__ = "causas_prescripcion"
    __dueno__ = ("u", "usuario_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    diagnostico_id: Mapped[int] = mapped_column(Integer, ForeignKey("diagnosticos_prescripcion.id", ondelete="CASCADE"), index=True)
    usuario_id: Mapped[int] = mapped_column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    estado: Mapped[str] = mapped_column(String(12), default="por_revisar", index=True)
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text)
    creada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)
    actualizada: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora, onupdate=ahora)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    categoria = campo("categoria", str)
    documento = campo("documento", str, "")  # '' | judicial | carta | sernac | excepcion | multas
    plazo = campo("plazo", date)  # próxima fecha límite (legal o de seguimiento)
    plazo_motivo = campo("plazo_motivo", str, "")
    urgente = campo("urgente", bool, False)
    pauta = campo("pauta", list, [])  # [{id, texto, ok}]
    historial = campo("historial", list, [])  # [{fecha, evento, actor}]
    presentada = campo("presentada", date)
