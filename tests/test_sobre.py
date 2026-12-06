"""Clase base de sobres (app/sobre.py) y modelos con sobre.

Primera parte: el «primer paso obligatorio» del paquete P1, con modelos de ejemplo en su propia base declarativa.
Corre siempre en SQLite y además en PostgreSQL si viene SOBRE_PG_URL (por ejemplo
postgresql+psycopg://usuario@127.0.0.1:55461/sobre_prueba). Segunda parte: los modelos reales."""

from __future__ import annotations

import os
import re
import tempfile
import time
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from cryptography.exceptions import InvalidTag
from sqlalchemy import (Boolean, ForeignKey, Integer, String, Text, create_engine, delete, event, func, select,
                        text, update)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from app import cifrado, sobre
from app.sobre import ConSobre, abrir_suelto, campo, nuevo_sello, sellar_suelto


# ---------------------------------------------------------------- modelos de ejemplo

class BaseEj(DeclarativeBase):
    pass


class EjEmpresa(ConSobre, BaseEj):
    __tablename__ = "ej_empresas"
    __registrar__ = False
    __dueno__ = ("u", "usuario_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    usuario_id: Mapped[int] = mapped_column(Integer)
    estado: Mapped[str] = mapped_column(String(16), default="a")  # columna en claro
    intentos: Mapped[int] = mapped_column(Integer, default=0)  # columna en claro
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text, nullable=False)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    nombre = campo("nombre", str, "")
    tasa_ppm = campo("tasa_ppm", Decimal, "0")
    ccaf = campo("ccaf", str, "")
    huellas = campo("huellas", dict, {})
    pauta = campo("pauta", list, [])
    plazo = campo("plazo", date)
    documentos = campo("documentos", int, 0)
    urgente = campo("urgente", bool, False)


class EjDocumento(ConSobre, BaseEj):
    __tablename__ = "ej_documentos"
    __registrar__ = False
    __dueno__ = ("e", "empresa_id")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empresa_id: Mapped[int] = mapped_column(Integer, ForeignKey("ej_empresas.id", ondelete="CASCADE"))
    documento_id: Mapped[int | None] = mapped_column(Integer, index=True)  # como asientos.documento_id
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    datos_cifrados: Mapped[str] = mapped_column(Text, nullable=False)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    periodo = campo("periodo", str)
    folio = campo("folio", str)
    neto = campo("neto", int, 0)
    lineas = campo("lineas", list, [])

    @classmethod
    def validar_sobre(cls, datos: dict) -> None:
        if datos.get("neto", 0) < 0:
            raise ValueError("neto negativo")


class EjConversacion(ConSobre, BaseEj):
    """Control de versión propio (como `conversaciones`): sin version_id_col."""

    __tablename__ = "ej_conversaciones"
    __registrar__ = False
    __sobre__ = "historial_cifrado"
    __sin_version__ = True

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sello: Mapped[str] = mapped_column(String(22), nullable=False, unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, default=0)
    historial_cifrado: Mapped[str] = mapped_column(Text, nullable=False)
    activa: Mapped[bool] = mapped_column(Boolean, default=True)


URLS = ["sqlite"] + (["postgresql"] if os.environ.get("SOBRE_PG_URL") else [])


@pytest.fixture(params=URLS)
def motor(request):
    if request.param == "sqlite":
        carpeta = tempfile.mkdtemp()
        m = create_engine(f"sqlite:///{carpeta}/sobre.db", connect_args={"check_same_thread": False})
    else:
        m = create_engine(os.environ["SOBRE_PG_URL"])
    BaseEj.metadata.drop_all(m)
    BaseEj.metadata.create_all(m)
    try:
        yield m
    finally:
        BaseEj.metadata.drop_all(m)
        m.dispose()


@pytest.fixture()
def F(motor):
    return sessionmaker(bind=motor, expire_on_commit=False)


@pytest.fixture()
def eid(F):
    with F() as s:
        e = EjEmpresa(usuario_id=1, nombre="Pyme", tasa_ppm=Decimal("0.25"), huellas={"2026-10:ventas": "abc"},
                      pauta=[{"id": "escrito", "ok": False}])
        s.add(e)
        s.commit()
        return e.id


class Contador:
    """Cuenta sentencias UPDATE/INSERT/DELETE y sellados mientras está activa."""

    def __init__(self, motor, monkeypatch):
        self.sentencias: list[str] = []
        self.sellados = 0
        self._motor = motor

        def antes(conn, cursor, sentencia, parametros, contexto, muchos):
            if sentencia.lstrip().split(None, 1)[0].upper() in ("UPDATE", "INSERT", "DELETE"):
                self.sentencias.append(sentencia)

        self._antes = antes
        event.listen(motor, "before_cursor_execute", antes)
        original = cifrado.Cifrador.sellar

        def sellar(yo, *a, **k):
            self.sellados += 1
            return original(yo, *a, **k)

        monkeypatch.setattr(cifrado.Cifrador, "sellar", sellar)

    def cerrar(self):
        event.remove(self._motor, "before_cursor_execute", self._antes)


@pytest.fixture()
def cuenta(motor, monkeypatch):
    c = Contador(motor, monkeypatch)
    yield c
    c.cerrar()


# ---------------------------------------------------------------- (1) constructor y (9) sello antes de sellar

def test_p1_constructor_acepta_los_campos_y_la_fila_nace_con_sello_y_version(F, motor):
    e = EjEmpresa(usuario_id=7, nombre="Panadería", tasa_ppm=Decimal("1.250"), plazo=date(2026, 12, 1),
                  documentos=3, urgente=True, pauta=[{"id": "a", "ok": True}], huellas={"k": "v"})
    assert sobre.FORMATO_SELLO.fullmatch(e.sello) and len(e.sello) == 22  # (9) antes de guardar
    assert e.version == 1
    assert (e.nombre, e.tasa_ppm, e.plazo, e.documentos, e.urgente) == ("Panadería", Decimal("1.250"),
                                                                        date(2026, 12, 1), 3, True)
    with F() as s:
        s.add(e)
        s.commit()
        clave = e.id
    with F() as s:
        fila = s.execute(text("SELECT sello, version, datos_cifrados FROM ej_empresas WHERE id = :i"),
                         {"i": clave}).one()
        assert len(fila.sello) == 22 and fila.version == 1
        assert sobre.FORMATO_SOBRE.fullmatch(fila.datos_cifrados)
        assert "Panader" not in fila.datos_cifrados
        e2 = s.get(EjEmpresa, clave)
        assert e2.abrir() == {"nombre": "Panadería", "tasa_ppm": "1.250", "plazo": "2026-12-01", "documentos": 3,
                              "urgente": True, "pauta": [{"id": "a", "ok": True}], "huellas": {"k": "v"}}
        assert e2.plazo == date(2026, 12, 1) and e2.tasa_ppm == Decimal("1.250")


def test_p1_constructor_rechaza_un_argumento_que_no_existe():
    with pytest.raises(TypeError):
        EjEmpresa(usuario_id=1, no_existe=1)


def test_p9_fila_nueva_sin_contenido_se_sella_como_diccionario_vacio(F):
    with F() as s:
        e = EjEmpresa(usuario_id=3)
        s.add(e)
        s.commit()
        assert sobre.FORMATO_SOBRE.fullmatch(e.datos_cifrados)
        clave = e.id
    with F() as s:
        assert s.get(EjEmpresa, clave).abrir() == {}


def test_p9_dos_filas_nuevas_tienen_sellos_distintos():
    assert len({EjEmpresa(usuario_id=1).sello for _ in range(200)}) == 200


def test_fila_nueva_sin_dueno_asignado_falla_al_guardar(F, eid):
    with F() as s:
        s.add(EjDocumento(folio="1"))
        with pytest.raises(ValueError, match="falta el dueño"):
            s.commit()


# ---------------------------------------------------------------- (2) asignar queda guardado

def test_p2_asignar_una_sola_propiedad_sin_nada_mas_sucio_queda_guardado(F, eid, cuenta):
    with F() as s:
        e = s.get(EjEmpresa, eid)
        e.tasa_ppm = Decimal("1.5")
        assert e in s.dirty  # la sesión lo sabe: no depende de otra fila
        s.commit()
    assert len([x for x in cuenta.sentencias if x.startswith("UPDATE")]) == 1 and cuenta.sellados == 1
    with F() as s:
        e = s.get(EjEmpresa, eid)
        assert e.tasa_ppm == Decimal("1.5") and e.nombre == "Pyme" and e.version == 2


def test_p2_cambiar_por_dentro_un_diccionario_queda_guardado(F, eid):
    with F() as s:
        e = s.get(EjEmpresa, eid)
        e.huellas["2026-11:compras"] = "def"
        assert e in s.dirty
        s.commit()
    with F() as s:
        assert s.get(EjEmpresa, eid).huellas == {"2026-10:ventas": "abc", "2026-11:compras": "def"}


def test_p2_cambiar_por_dentro_una_lista_y_sus_elementos_queda_guardado(F, eid):
    with F() as s:
        e = s.get(EjEmpresa, eid)
        e.pauta[0]["ok"] = True  # elemento anidado
        s.commit()
    with F() as s:
        e = s.get(EjEmpresa, eid)
        assert e.pauta == [{"id": "escrito", "ok": True}]
        pauta = e.pauta
        pauta.append({"id": "poder", "ok": False})
        pauta[-1]["ok"] = True  # lo recién agregado también avisa
        del pauta[0]
        s.commit()
    with F() as s:
        e = s.get(EjEmpresa, eid)
        assert e.pauta == [{"id": "poder", "ok": True}] and e.version == 3


def test_p2_leer_armar_y_asignar_queda_guardado(F, eid):
    with F() as s:
        e = s.get(EjEmpresa, eid)
        e.pauta = [{**p, "ok": True} for p in e.pauta]
        e.huellas = {k: v for k, v in e.huellas.items() if k != "2026-10:ventas"}
        s.commit()
    with F() as s:
        e = s.get(EjEmpresa, eid)
        assert e.pauta == [{"id": "escrito", "ok": True}] and e.huellas == {} and e.version == 2


def test_p2_sellar_reemplaza_el_contenido_y_queda_guardado(F, eid):
    with F() as s:
        e = s.get(EjEmpresa, eid)
        e.sellar(e.abrir() | {"giro": "Panadería", "desde": date(2026, 1, 2), "tasa": Decimal("0.5")})
        s.commit()
    with F() as s:
        d = s.get(EjEmpresa, eid).abrir()
        assert d["giro"] == "Panadería" and d["desde"] == "2026-01-02" and d["tasa"] == "0.5" and d["nombre"] == "Pyme"


def test_p2_sellar_no_borra_en_silencio_un_campo_declarado(F, eid):
    with F() as s:
        e = s.get(EjEmpresa, eid)
        with pytest.raises(ValueError, match="omite campos"):
            e.sellar({"giro": "x"})
        e.sellar({"giro": "x", "nombre": None, "tasa_ppm": None, "huellas": None, "pauta": None})
        s.commit()
    with F() as s:
        assert s.get(EjEmpresa, eid).abrir()["giro"] == "x"


def test_p2_instancia_suelta_de_su_sesion_y_vuelta_a_agregar_tambien_se_guarda(F, eid):
    with F() as s:
        e = s.get(EjEmpresa, eid)
    e.ccaf = "Los Andes"  # ya sin sesión
    with F() as s:
        s.add(e)
        s.commit()
    with F() as s:
        assert s.get(EjEmpresa, eid).ccaf == "Los Andes"


def test_p2_lo_que_entrega_abrir_es_inerte(F, eid, cuenta):
    with F() as s:
        e = s.get(EjEmpresa, eid)
        d = e.abrir()
        d["nombre"] = "Otro"
        d["huellas"]["x"] = 1
        assert e.nombre == "Pyme" and "x" not in e.huellas and e not in s.dirty
        s.commit()
    assert cuenta.sentencias == [] and cuenta.sellados == 0


def test_p2_un_valor_leido_antes_de_otro_cambio_no_pisa_al_nuevo(F, eid):
    with F() as s:
        e = s.get(EjEmpresa, eid)
        viejo = e.huellas
        e.huellas = {"nuevo": "1"}
        with pytest.raises(RuntimeError, match="se leyó antes"):
            viejo["x"] = "2"
        assert e.huellas == {"nuevo": "1"}


def test_p2_tipos_de_campo(F):
    e = EjEmpresa(usuario_id=1)
    for nombre, malo in (("documentos", "3"), ("documentos", True), ("urgente", 1), ("nombre", 5),
                         ("pauta", {"a": 1}), ("huellas", [1]), ("plazo", 20261201),
                         ("plazo", datetime(2026, 1, 1, tzinfo=timezone.utc)), ("tasa_ppm", "abc")):
        with pytest.raises((TypeError, ValueError, ArithmeticError)):
            setattr(e, nombre, malo)
    e.tasa_ppm = 0.25
    e.plazo = "2026-12-01"
    e.pauta = ({"a": 1},)
    e.nombre = None
    assert (e.tasa_ppm, e.plazo, e.pauta, e.nombre) == (Decimal("0.25"), date(2026, 12, 1), [{"a": 1}], None)
    with pytest.raises((TypeError, ValueError)):
        e.sellar({"x": float("nan")})
    with pytest.raises(TypeError):
        e.sellar({"x": object()})


# ---------------------------------------------------------------- (3) un campo no es una columna

@pytest.mark.parametrize("uso", [
    lambda: select(EjDocumento).where(EjDocumento.periodo == "2026-10"),
    lambda: select(EjDocumento).where(EjDocumento.periodo != "2026-10"),
    lambda: select(EjDocumento).where(EjDocumento.folio.is_(None)),
    lambda: select(EjDocumento).where(EjDocumento.folio.is_not(None)),
    lambda: select(EjDocumento).where(EjDocumento.folio.in_(["1", "2"])),
    lambda: select(EjDocumento).where(EjDocumento.periodo.like("2026%")),
    lambda: select(EjDocumento).where(EjDocumento.neto > 0),
    lambda: select(EjDocumento).where(EjDocumento.neto >= 0),
    lambda: select(EjDocumento).where(EjDocumento.neto < 0),
    lambda: select(EjDocumento).where(EjDocumento.neto <= 0),
    lambda: select(EjDocumento).order_by(EjDocumento.folio),
    lambda: select(EjDocumento).order_by(EjDocumento.folio.desc()),
    lambda: select(EjDocumento).group_by(EjDocumento.periodo),
    lambda: select(func.sum(EjDocumento.neto)),
    lambda: select(EjDocumento.neto),
    lambda: select(EjDocumento.neto + 1),
    lambda: delete(EjDocumento).where(EjDocumento.periodo == "2026-10"),
    lambda: update(EjDocumento).where(EjDocumento.periodo == "2026-10").values(documento_id=1),
    lambda: select(EjDocumento).filter_by(periodo="2026-10"),
    lambda: select(EjDocumento).where(EjDocumento.id == EjDocumento.neto),
], ids=["eq", "ne", "is_", "is_not", "in_", "like", "gt", "ge", "lt", "le", "order_by", "desc", "group_by",
        "func.sum", "select", "aritmetica", "delete", "update.where", "filter_by", "columna==campo"])
def test_p3_usar_un_campo_como_columna_lanza_typeerror(uso):
    with pytest.raises(TypeError, match="vive dentro del sobre cifrado: no se puede usar en SQL"):
        uso()


def test_p3_update_values_de_un_campo_falla_y_no_escribe(F, eid, cuenta):
    with F() as s:
        with pytest.raises(Exception) as x:
            s.execute(update(EjEmpresa).where(EjEmpresa.id == eid).values(nombre="texto legible"))
        assert not isinstance(x.value, AssertionError)
    assert cuenta.sentencias == []


def test_p3_el_mensaje_nombra_el_modelo_y_el_campo():
    with pytest.raises(TypeError, match=r"EjDocumento\.periodo vive dentro del sobre"):
        EjDocumento.periodo == "2026-10"  # noqa: B015


# ---------------------------------------------------------------- (4) dos escrituras del mismo sobre

def test_p4_dos_sesiones_cambian_campos_distintos_del_sobre_la_segunda_falla_y_no_pisa(F, eid):
    with F() as s1, F() as s2:
        e1, e2 = s1.get(EjEmpresa, eid), s2.get(EjEmpresa, eid)
        assert (e1.nombre, e2.nombre) == ("Pyme", "Pyme")
        e1.tasa_ppm = Decimal("3.0")
        s1.commit()
        e2.ccaf = "Los Andes"
        with pytest.raises(StaleDataError):
            s2.commit()
        s2.rollback()
    with F() as s:
        e = s.get(EjEmpresa, eid)
        assert (e.tasa_ppm, e.ccaf, e.version) == (Decimal("3.0"), "", 2)


def test_p4_dos_sesiones_cambian_columnas_en_claro_distintas_pasan_las_dos_y_la_version_no_sube(F, eid):
    with F() as s1, F() as s2:
        e1, e2 = s1.get(EjEmpresa, eid), s2.get(EjEmpresa, eid)
        e1.estado = "b"
        s1.commit()
        e2.intentos = 7
        s2.commit()
    with F() as s:
        e = s.get(EjEmpresa, eid)
        assert (e.estado, e.intentos, e.version) == ("b", 7, 1)


def test_p4_columna_en_claro_con_lectura_anterior_a_un_cambio_de_sobre_tambien_se_rechaza(F, eid):
    with F() as s1, F() as s2:
        e1, e2 = s1.get(EjEmpresa, eid), s2.get(EjEmpresa, eid)
        e1.nombre = "Otra"
        s1.commit()
        e2.estado = "z"
        with pytest.raises(StaleDataError):
            s2.commit()


def test_p4_la_version_sube_una_vez_por_guardado_y_solo_al_sellar(F, eid):
    with F() as s:
        e = s.get(EjEmpresa, eid)
        e.nombre, e.ccaf, e.tasa_ppm = "A", "B", Decimal("1")  # tres campos, un guardado
        e.estado = "c"
        s.commit()
        assert e.version == 2
        e.estado = "d"  # solo columna en claro
        s.commit()
        assert e.version == 2
        e.nombre = "C"
        s.flush()
        e.nombre = "D"  # otro guardado dentro de la misma transacción
        s.commit()
        assert e.version == 4


def test_p4_despues_de_recargar_el_segundo_intento_pasa(F, eid):
    with F() as s1, F() as s2:
        e1, e2 = s1.get(EjEmpresa, eid), s2.get(EjEmpresa, eid)
        e1.nombre = "Uno"
        s1.commit()
        e2.ccaf = "Dos"
        with pytest.raises(StaleDataError):
            s2.commit()
        s2.rollback()
        e2 = s2.get(EjEmpresa, eid, populate_existing=True)
        e2.ccaf = "Dos"
        s2.commit()
    with F() as s:
        e = s.get(EjEmpresa, eid)
        assert (e.nombre, e.ccaf, e.version) == ("Uno", "Dos", 3)


def test_modelo_con_control_propio_no_toca_su_version(F):
    with F() as s:
        c = EjConversacion()
        assert c.version is None and len(c.sello) == 22
        c.sellar({"mensajes": [1]})
        s.add(c)
        s.commit()
        assert c.version == 0
        c.sellar({"mensajes": [1, 2]})
        s.commit()
        assert c.version == 0
        clave = c.id
    with F() as s:
        assert s.get(EjConversacion, clave).abrir() == {"mensajes": [1, 2]}


# ---------------------------------------------------------------- (5) solo lectura

def test_p5_una_sesion_que_solo_lee_no_escribe_ni_vuelve_a_sellar(F, eid, cuenta):
    with F() as s:
        s.add_all([EjDocumento(empresa_id=eid, periodo="2026-10", folio=str(i), neto=i,
                               lineas=[["5.2.01", i, 0], ["2.1.01", 0, i]]) for i in range(20)])
        s.commit()
    cuenta.sentencias.clear()
    cuenta.sellados = 0
    with F() as s:
        e = s.get(EjEmpresa, eid)
        _ = e.nombre, e.tasa_ppm, e.huellas, e.pauta, e.plazo, e.abrir()
        for h in e.huellas.items():
            pass
        total = sum(d.neto + len(d.lineas) + len(d.abrir()) for d in s.scalars(select(EjDocumento)))
        assert total > 0 and not s.dirty and not s.new
        s.flush()
        s.commit()
    assert cuenta.sentencias == [] and cuenta.sellados == 0


# ---------------------------------------------------------------- (6) refresh y expire

def test_p6_refresh_descarta_la_copia_en_memoria(F, eid):
    with F() as s:
        e = s.get(EjEmpresa, eid)
        assert e.nombre == "Pyme"
        with F() as otra:
            o = otra.get(EjEmpresa, eid)
            o.nombre = "Cambiada por otro"
            otra.commit()
        assert e.nombre == "Pyme"  # todavía la copia en memoria
        s.refresh(e)
        assert e.nombre == "Cambiada por otro" and e.version == 2


def test_p6_refresh_y_expire_descartan_lo_cambiado_y_no_confirmado(F, eid, cuenta):
    with F() as s:
        e = s.get(EjEmpresa, eid)
        e.nombre = "Sin confirmar"
        s.refresh(e)
        assert e.nombre == "Pyme" and e.version == 1
        e.nombre = "Tampoco"
        s.expire(e)
        assert e.nombre == "Pyme" and e.version == 1
        s.commit()
    assert [x for x in cuenta.sentencias if x.startswith("UPDATE")] == []


def test_p6_expire_all_rollback_y_populate_existing_tambien(F, eid):
    with F() as s:
        e = s.get(EjEmpresa, eid)
        e.nombre = "X"
        s.rollback()
        assert e.nombre == "Pyme"
        with F() as otra:
            o = otra.get(EjEmpresa, eid)
            o.ccaf = "Nueva"
            otra.commit()
        assert e.ccaf == ""
        s.expire_all()
        assert e.ccaf == "Nueva"
        with F() as otra:
            o = otra.get(EjEmpresa, eid)
            o.ccaf = "Otra más"
            otra.commit()
        e = s.scalar(select(EjEmpresa).where(EjEmpresa.id == eid).execution_options(populate_existing=True))
        assert e.ccaf == "Otra más"


def test_p6_expirar_solo_una_columna_en_claro_conserva_lo_cambiado(F, eid):
    with F() as s:
        e = s.get(EjEmpresa, eid)
        e.nombre = "Se conserva"
        s.expire(e, ["estado"])
        assert e.estado == "a" and e.nombre == "Se conserva"
        s.commit()
    with F() as s:
        assert s.get(EjEmpresa, eid).nombre == "Se conserva"


# ---------------------------------------------------------------- (7) costo

def _carga(F, eid, n: int) -> tuple[float, int]:
    """n documentos cargados; por cada uno, un borrado, una fila nueva y un guardado (como los asientos)."""
    with F() as s:
        s.execute(delete(EjDocumento))
        s.add_all([EjDocumento(empresa_id=eid, periodo="2026-10", folio=str(i), neto=100000 + i) for i in range(n)])
        s.commit()
    t0 = time.perf_counter()
    with F() as s:
        docs = list(s.scalars(select(EjDocumento).where(EjDocumento.empresa_id == eid)))
        assert len(docs) == n and all(d.folio is not None for d in docs)
        for d in docs:
            s.execute(delete(EjDocumento).where(EjDocumento.documento_id == d.id)
                      .execution_options(synchronize_session=False))
            s.add(EjDocumento(empresa_id=eid, documento_id=d.id, periodo="2026-10", folio="A" + d.folio,
                              lineas=[["5.2.01", d.neto, 0], ["2.1.01", 0, d.neto]]))
            s.flush()
        s.commit()
    return time.perf_counter() - t0, n


def test_p7_2000_filas_cargadas_y_2000_guardados_no_cuestan_tiempo_cuadratico(F, eid, cuenta):
    t500, _ = _carga(F, eid, 500)
    cuenta.sellados = 0
    t2000, _ = _carga(F, eid, 2000)
    sellados = cuenta.sellados
    print(f"\n[p7] 500 filas: {t500:.2f} s; 2.000 filas: {t2000:.2f} s; razón {t2000 / t500:.1f} (lineal = 4); "
          f"sellados en la pasada de 2.000: {sellados - 2000} (más 2.000 de la siembra)")
    assert sellados == 4000  # 2.000 de la siembra + 2.000 filas nuevas: ninguna fila cargada se volvió a sellar
    assert t2000 / t500 < 8  # cuadrático daría 16
    # Tope absoluto: 3 s en SQLite. En PostgreSQL manda el ida y vuelta del controlador (dos sentencias por fila;
    # con pg8000, que es Python puro, ronda los 3 s en una máquina compartida): ahí el tope es holgado.
    assert t2000 < (3.0 if F.kw["bind"].dialect.name == "sqlite" else 8.0)


def test_p7_cargar_2000_filas_cambiar_una_y_confirmar_sella_una(F, eid, cuenta):
    with F() as s:
        s.add_all([EjDocumento(empresa_id=eid, periodo="2026-10", folio=str(i), neto=i) for i in range(2000)])
        s.commit()
    cuenta.sentencias.clear()
    cuenta.sellados = 0
    t0 = time.perf_counter()
    with F() as s:
        docs = list(s.scalars(select(EjDocumento)))
        assert sum(d.neto for d in docs) == sum(range(2000))
        docs[1000].neto = 5
        s.commit()
    t = time.perf_counter() - t0
    print(f"\n[p7] cargar 2.000, abrirlas, cambiar una y confirmar: {t:.2f} s")
    assert cuenta.sellados == 1 and len(cuenta.sentencias) == 1 and t < 3.0


# ---------------------------------------------------------------- (8) valor por omisión mutable

def test_p8_el_valor_por_omision_mutable_no_se_comparte_entre_filas(F, eid):
    a, b = EjEmpresa(usuario_id=7), EjEmpresa(usuario_id=8)
    h = a.huellas
    h["x"] = "de-la-7"
    a.pauta.append({"id": "solo-a"})
    assert a.huellas == {"x": "de-la-7"} and a.pauta == [{"id": "solo-a"}]
    assert b.huellas == {} and b.pauta == []
    assert EjEmpresa(usuario_id=9).huellas == {} and EjEmpresa(usuario_id=9).pauta == []
    assert a.huellas is not a.huellas
    with F() as s:  # tampoco entre filas ya guardadas
        e = s.get(EjEmpresa, eid)
        e.sellar({"nombre": "sin huellas", "tasa_ppm": None, "huellas": None, "pauta": None})
        s.commit()
        d = EjDocumento(empresa_id=eid)
        d.lineas.append(["5.2.01", 1, 0])
        assert EjDocumento(empresa_id=eid).lineas == []


# ---------------------------------------------------------------- columna del sobre protegida y sobres sueltos

@pytest.mark.parametrize("valor", ["texto", "", None, "v1.0123abcd." + "A" * 60, "v2.0123abcd.corto", 5,
                                   "v2.0123abcd." + "A" * 60 + "\n"])
def test_asignar_a_la_columna_del_sobre_algo_que_no_es_un_sobre_v2_lanza(valor):
    e = EjEmpresa(usuario_id=1)
    with pytest.raises(ValueError, match="solo admite un sobre v2"):
        e.datos_cifrados = valor
    with pytest.raises(ValueError, match="solo admite un sobre v2"):
        EjEmpresa(usuario_id=1, datos_cifrados=valor)


def test_sobre_suelto_se_puede_insertar_y_actualizar_y_se_comprueba_contra_la_fila(F, eid):
    sello = nuevo_sello()
    with F() as s:
        c = EjConversacion(sello=sello, historial_cifrado=sellar_suelto(EjConversacion, None, sello, {"m": [1]}))
        s.add(c)
        s.commit()
        clave = c.id
    with F() as s:
        fila = s.execute(select(EjConversacion.sello, EjConversacion.historial_cifrado)
                         .where(EjConversacion.id == clave)).one()
        assert abrir_suelto(EjConversacion, None, fila.sello, fila.historial_cifrado) == {"m": [1]}
        r = s.execute(update(EjConversacion).where(EjConversacion.id == clave, EjConversacion.sello == sello)
                      .values(historial_cifrado=sellar_suelto(EjConversacion, None, sello, {"m": [1, 2]}),
                              version=EjConversacion.version + 1))
        assert r.rowcount == 1
        s.commit()
    with F() as s:
        assert s.get(EjConversacion, clave).abrir() == {"m": [1, 2]}
    with F() as s:  # un sobre hecho para otra fila no entra
        s.add(EjConversacion(historial_cifrado=sellar_suelto(EjConversacion, None, nuevo_sello(), {"m": []})))
        with pytest.raises(InvalidTag):
            s.commit()


def test_sobre_suelto_con_dueno(F, eid):
    with F() as s:
        d = EjDocumento(empresa_id=eid, folio="77", neto=5)
        s.add(d)
        s.commit()
        fila = s.execute(select(EjDocumento.sello, EjDocumento.datos_cifrados, EjDocumento.empresa_id)).one()
    assert abrir_suelto(EjDocumento, fila.empresa_id, fila.sello, fila.datos_cifrados) == {"folio": "77", "neto": 5}
    with pytest.raises(InvalidTag):
        abrir_suelto(EjDocumento, fila.empresa_id + 1, fila.sello, fila.datos_cifrados)  # otra empresa
    with pytest.raises(InvalidTag):
        abrir_suelto(EjDocumento, fila.empresa_id, nuevo_sello(), fila.datos_cifrados)  # otra fila
    with pytest.raises(ValueError):
        abrir_suelto(EjDocumento, None, fila.sello, fila.datos_cifrados)
    with pytest.raises(ValueError):
        sellar_suelto(EjConversacion, 5, fila.sello, {})
    with pytest.raises(ValueError, match="neto negativo"):
        sellar_suelto(EjDocumento, eid, nuevo_sello(), {"neto": -1})  # validar_sobre también aquí


def test_un_sobre_copiado_a_otra_fila_no_abre(F, eid):
    with F() as s:
        a, b = EjDocumento(empresa_id=eid, folio="1"), EjDocumento(empresa_id=eid, folio="2")
        s.add_all([a, b])
        s.commit()
        s.execute(text("UPDATE ej_documentos SET datos_cifrados = (SELECT datos_cifrados FROM ej_documentos "
                       "WHERE id = :a) WHERE id = :b"), {"a": a.id, "b": b.id})
        s.commit()
        ib = b.id
    with F() as s:
        with pytest.raises(InvalidTag):
            _ = s.get(EjDocumento, ib).folio


def test_validar_sobre_corre_antes_de_sellar_y_no_guarda(F, eid, cuenta):
    with F() as s:
        s.add(EjDocumento(empresa_id=eid, folio="1", neto=-5))
        with pytest.raises(ValueError, match="neto negativo"):
            s.commit()
    with F() as s:
        d = EjDocumento(empresa_id=eid, folio="1", neto=5)
        s.add(d)
        s.commit()
        d.neto = -1
        with pytest.raises(ValueError, match="neto negativo"):
            s.commit()
        s.rollback()
    with F() as s:
        assert [x.neto for x in s.scalars(select(EjDocumento))] == [5]


def test_el_sello_y_el_dueno_de_una_fila_guardada_no_se_cambian(F, eid):
    with F() as s:
        e = s.get(EjEmpresa, eid)
        e.usuario_id = 99
        with pytest.raises(ValueError, match="no se cambian"):
            s.commit()
        s.rollback()
        e.sello = nuevo_sello()
        with pytest.raises(ValueError, match="no se cambian"):
            s.commit()


def test_un_modelo_mal_declarado_falla_al_importar():
    with pytest.raises(TypeError, match="version_id_col"):
        class SinVersion(ConSobre, BaseEj):
            __tablename__ = "ej_sin_version"
            id: Mapped[int] = mapped_column(Integer, primary_key=True)
            sello: Mapped[str] = mapped_column(String(22))
            datos_cifrados: Mapped[str] = mapped_column(Text)
    with pytest.raises(TypeError, match="le falta la columna"):
        class SinSello(ConSobre, BaseEj):
            __tablename__ = "ej_sin_sello"
            __sin_version__ = True
            id: Mapped[int] = mapped_column(Integer, primary_key=True)
            datos_cifrados: Mapped[str] = mapped_column(Text)
    for nombre in ("ej_sin_version", "ej_sin_sello"):
        BaseEj.metadata.remove(BaseEj.metadata.tables[nombre])
    assert all(c.__module__.startswith("app.") for c in sobre.REGISTRO)  # ni mal declarados ni de ejemplo


def test_huella_es_la_de_p0():
    assert sobre.huella("documentos.particion", 5, "2026-10", "ventas") == \
        cifrado.cifrador().indice_partes("documentos.particion", 5, "2026-10", "ventas")


# ================================================================ segunda parte: los modelos reales

from app import modelos  # noqa: E402
from app.miva.modelo_registros_sii import NotificacionSii  # noqa: E402
from app.miva.modelo_sii import SincronizacionSii  # noqa: E402
from app.modelos import (Asiento, AsientoDescuadrado, ConfigRemuneraciones, Contacto, Conversacion, Cuenta,  # noqa: E402
                         Documento, Empresa, FeedbackChat, Firma, RemuneracionMes, Trabajador, Usuario)
from app.prescripcion.modelo import CausaPrescripcion, DiagnosticoPrescripcion  # noqa: E402

TABLAS_CON_SOBRE = {
    "usuarios": ("datos_cifrados", None), "empresas": ("datos_cifrados", ("u", "usuario_id")),
    "sincronizaciones_sii": ("datos_cifrados", ("e", "empresa_id")), "documentos": ("datos_cifrados", ("e", "empresa_id")),
    "cuentas": ("nombre_cifrado", ("e", "empresa_id")), "asientos": ("datos_cifrados", ("e", "empresa_id")),
    "remu_empresas": ("datos_cifrados", ("e", "empresa_id")), "trabajadores": ("datos_cifrados", ("e", "empresa_id")),
    "remuneraciones_mes": ("datos_cifrados", ("e", "empresa_id")),
    "diagnosticos_prescripcion": ("datos_cifrados", ("u", "usuario_id")),
    "causas_prescripcion": ("datos_cifrados", ("u", "usuario_id")), "firmas": ("datos_cifrados", None),
    "contactos": ("datos_cifrados", None), "conversaciones": ("historial_cifrado", None),
    "feedback_chat": ("motivo_cifrado", None),
    # base de datos 2.0 (migración 0016): las 8 tablas nuevas, todas con dueño la empresa
    **{t: ("datos_cifrados", ("e", "empresa_id")) for t in (
        "rcv_documentos_estado", "rcv_resumenes", "f29_declaraciones", "giros_sii", "anotaciones_sii",
        "cumplimiento_sii", "contribuyentes_sii", "empresas_autorizadas_sii")},
    "notificaciones_sii": ("datos_cifrados", ("e", "empresa_id")),
}
N_MODELOS = 24  # 15 del cifrado total + 8 de la 0016 + notificaciones_sii
# Campos 2.0 del documento del RCV (van en el mismo sobre: la tabla documentos no cambió)
CAMPOS_DOCUMENTO_2_0 = {
    "estado_rcv", "tipo_transaccion", "fecha_recepcion", "fecha_acuse", "fecha_reclamo", "iva_no_recuperable",
    "codigo_iva_no_recuperable", "iva_uso_comun", "neto_activo_fijo", "iva_activo_fijo", "otros_impuestos",
    "otros_impuestos_detalle", "impuesto_sin_credito", "iva_retenido_total", "iva_retenido_parcial", "iva_no_retenido",
    "iva_propio", "iva_terceros", "iva_fuera_plazo", "tipo_doc_referencia", "folio_doc_referencia", "anulado",
    "evento_receptor", "evento_receptor_leyenda"}
# Columnas que el esquema final ya no tiene (diseño f.5 y correcciones): ningún modelo las puede mapear
COLUMNAS_ELIMINADAS = {
    "documentos": {"periodo", "libro", "tipo_dte", "folio", "fecha", "contraparte_cifrada", "exento", "neto", "iva",
                   "total", "cuenta_codigo"},
    "asientos": {"fecha", "periodo", "glosa", "origen", "estado"}, "cuentas": {"nombre"},
    "feedback_chat": {"motivo"}, "firmas": {"region", "revisar_caso", "noticias", "ref"},
    "contactos": {"categoria", "urgencia"}, "empresas": {"tasa_ppm"}, "remu_empresas": {"datos"},
    "remuneraciones_mes": {"periodo"}, "diagnosticos_prescripcion": {"categoria", "total", "prescritas"},
    "causas_prescripcion": {"categoria", "documento", "plazo", "plazo_motivo", "urgente", "pauta", "historial",
                            "presentada"},
    "sincronizaciones_sii": {"mensaje", "documentos", "huellas", "alertas", "situacion"},
    "usuarios": {"rol", "password_hash"},
}


def _h(contexto: str, *partes) -> str:
    return sobre.huella(contexto, *partes)


def uno_de_cada(s) -> dict:
    """Crea una fila de cada modelo con sobre y devuelve las
    llaves primarias. (Lo usa también la comprobación contra PostgreSQL migrado: trabajo/modelos_en_postgresql.py.)"""
    marca = nuevo_sello()[:10]
    u = Usuario(email_hash=_h("prueba.email", marca), intentos_fallidos=0)
    u.sellar({"nombre": "Ana Pérez", "email": "ana@example.cl", "telefono": "+56911112222", "telefono_verificado": True})
    u.password_hash = "pbkdf2$600000$sal$resumen"
    u.rol = "abogado"
    s.add(u)
    s.flush()
    e = Empresa(usuario_id=u.id, rut_hash=_h("prueba.rut", marca))
    e.sellar({"nombre": "Panadería Ana SpA", "rut": "76.123.456-7"})
    e.tasa_ppm = Decimal("0.250")
    s.add(e)
    s.flush()
    est = SincronizacionSii(empresa_id=e.id, estado="pendiente", mensaje_codigo="pendiente", documentos=3,
                            huellas={"2026-10:ventas": "ab" * 32}, alertas={"periodo": "2026-10"}, verificado=True)
    d = Documento(empresa_id=e.id, origen="sii", particion_hash=_h("documentos.particion", e.id, "2026-10", "ventas"),
                  periodo="2026-10", libro="ventas", tipo_dte=33, folio="1001", fecha=date(2026, 10, 5),
                  rut="77.777.777-7", razon_social="Cliente Ltda", exento=0, neto=100000, iva=19000, total=119000)
    cuentas = [Cuenta(empresa_id=e.id, codigo=c, tipo=t, nombre=n) for c, n, t in
               (("1.1.03", "Clientes", "activo"), ("2.1.02", "IVA débito fiscal", "pasivo"), ("4.1.01", "Ventas", "ingreso"))]
    s.add_all([est, d, *cuentas])
    s.flush()
    a = Asiento(empresa_id=e.id, documento_id=d.id, periodo_hash=_h("asientos.periodo", e.id, "2026-10"),
                grupo_hash=_h("asientos.grupo", e.id, "2026-10", "rcv", "ventas"), fecha=date(2026, 10, 5),
                periodo="2026-10", glosa="Venta DTE 33 N° 1001", origen="rcv", estado="confirmado",
                lineas=[["1.1.03", 119000, 0], ["4.1.01", 0, 100000], ["2.1.02", 0, 19000]])
    cfg = ConfigRemuneraciones(empresa_id=e.id)
    cfg.sellar({"mutual": "ACHS", "tasa_mutual": "0.93", "ccaf": "Los Andes"})
    t = Trabajador(empresa_id=e.id, rut_hash=_h("prueba.trabajador", marca))
    t.sellar({"rut": "11.111.111-1", "nombre": "Luis Soto", "sueldo": 650000})
    s.add_all([a, cfg, t])
    s.flush()
    r = RemuneracionMes(empresa_id=e.id, trabajador_id=t.id, periodo_hash=_h("remuneraciones_mes.periodo", e.id, "2026-10"))
    r.sellar({"periodo": "2026-10", "mes": {"dias": 30}, "liquidacion": {"liquido": 520000}})
    x = DiagnosticoPrescripcion(usuario_id=u.id)
    x.sellar({"categoria": "tesoreria", "persona": {"nombre": "Ana Pérez"}, "deudas": [{"monto": 500000}],
              "total": 4, "prescritas": 2})
    s.add_all([r, x])
    s.flush()
    c = CausaPrescripcion(diagnostico_id=x.id, usuario_id=u.id, categoria="tesoreria", documento="carta",
                          plazo=date(2026, 12, 1), plazo_motivo="Seguimiento", urgente=True,
                          pauta=[{"id": "escrito", "texto": "Revisar el escrito", "ok": False}],
                          historial=[{"fecha": "2026-11-01", "evento": "Creada", "actor": "sistema"}])
    f = Firma(rut_hash=_h("prueba.firma", marca), version_peticion="1", ip_hash=_h("ip.firmas", marca))
    f.sellar({"nombre": "Ana Pérez", "rut": "12.345.678-5", "email": "ana@example.cl", "region": "Maule", "ref": "tv",
              "revisar_caso": True, "noticias": False})
    k = Contacto(id="LEA-" + marca[:8], tipo="lead", canal="web")
    k.sellar({"nombre": "Ana", "interes": "fiscalización", "urgencia": "alta"})
    sello = nuevo_sello()
    conv = Conversacion(canal="web", usuario_hash=_h("kiko.web", marca), sello=sello, version=0,
                        historial_cifrado=sellar_suelto(Conversacion, None, sello, {"mensajes": [{"rol": "user", "t": "hola"}]}))
    fb1 = FeedbackChat(util=True, respuesta_id="a" * 12 + "-1")
    fb2 = FeedbackChat(util=False, motivo="no_respondio", respuesta_id="a" * 12 + "-2")
    s.add_all([c, f, k, conv, fb1, fb2])
    aviso = NotificacionSii(empresa_id=e.id, clave_hash=_h("notificaciones_sii.clave", e.id, "mensajes", "1"),
                            tipo="mensajes", contenido={"texto": "Seguimiento"})
    s.add(aviso)
    s.flush()
    registros = uno_de_cada_2_0(s, e.id)
    return {"usuario": u.id, "empresa": e.id, "sii": est.id, "documento": d.id, "cuentas": [q.id for q in cuentas],
            "asiento": a.id, "config": cfg.empresa_id, "trabajador": t.id, "remu": r.id, "diagnostico": x.id,
            "causa": c.id, "firma": f.id, "contacto": k.id, "conversacion": conv.id, "feedback": [fb1.id, fb2.id],
            "registros_2_0": registros, "aviso": aviso.id}


def uno_de_cada_2_0(s, empresa_id: int) -> dict:
    """Una fila de cada tabla de la base de datos 2.0, con datos que el SII entregaría (marcas como «Panader»,
    «2026-10» o «119000» van dentro de los sobres: la búsqueda por SQL directo no tiene que encontrarlas)."""
    from app.miva import modelo_registros_sii as m2

    e = empresa_id
    filas = {
        "rcv_documentos_estado": m2.DocumentoRcvEstado(
            empresa_id=e, particion_hash=_h("rcv_documentos_estado.particion", e, "2026-10", "compras", "pendiente"),
            periodo="2026-10", libro="compras", estado="pendiente", tipo_dte=33, folio="5001", fecha=date(2026, 10, 7),
            rut="76.123.456-7", razon_social="Panadería Proveedora", neto=100000, iva=19000, total=119000,
            fecha_recepcion="2026-10-08 10:00:00"),
        "rcv_resumenes": m2.ResumenRcv(
            empresa_id=e, periodo_hash=_h("rcv_resumenes.periodo", e, "2026-10"), periodo="2026-10",
            factor_proporcionalidad="1.0000", compras={"registro": [{"tipo_dte": 33, "documentos": 1, "total": 119000}]},
            observados=[{"tipo_dte": 33, "folio": "5002", "razon_social": "Panadería Observada"}]),
        "f29_declaraciones": m2.DeclaracionF29(
            empresa_id=e, periodo_hash=_h("f29_declaraciones.periodo", e, "2026-10"), periodo="2026-10",
            estado="con_observaciones", estado_numero=2, folio="7777777", monto_observado=119000,
            observaciones=[{"observacion": "Seguimiento", "descripcion": "Diferencia"}],
            eventos=[{"fecha": "2026-11-20", "descripcion": "Recepción"}]),
        "giros_sii": m2.GiroSii(empresa_id=e, folio_hash=_h("giros_sii.folio", e, "8888888"), periodo="2026-10",
                                folio="8888888", formulario="21", fecha_emision=date(2026, 11, 1), saldo=119000),
        "anotaciones_sii": m2.AnotacionSii(empresa_id=e, clave_hash=_h("anotaciones_sii.clave", e, "Anotación Ana", ""),
                                           anotacion="Anotación Ana", cantidad=1, descripcion="Seguimiento"),
        "cumplimiento_sii": m2.CumplimientoSii(empresa_id=e, clave_hash=_h("cumplimiento_sii.clave", e, "Req", "2026-2"),
                                               requisito="Requisito de Ana", estado="Cumple", periodo="2026-2"),
        "contribuyentes_sii": m2.ContribuyenteSii(empresa_id=e, razon_social="Panadería Ana SpA", regimen="Pro Pyme",
                                                  inicio_actividades=date(2020, 3, 1),
                                                  actividades=[{"codigo": "107100", "afecta_iva": True}]),
        "empresas_autorizadas_sii": m2.EmpresaAutorizadaSii(
            empresa_id=e, rut_hash=_h("empresas_autorizadas_sii.rut", e, "76123456-7"), rut="76123456-7",
            razon_social="Panadería Ana SpA", privilegios=["CONSULTA"]),
    }
    s.add_all(filas.values())
    s.flush()
    return {t: f.id for t, f in filas.items()}


def comprobar_uno_de_cada_2_0(s, ids: dict) -> None:
    from app.miva import modelo_registros_sii as m2

    assert set(ids) == set(m2.TABLAS_2_0)
    por_tabla = {m.__tablename__: m for m in m2.MODELOS_2_0}
    p = s.get(por_tabla["rcv_documentos_estado"], ids["rcv_documentos_estado"])
    assert (p.estado, p.folio, p.total, p.fecha, p.fecha_recepcion) == ("pendiente", "5001", 119000, date(2026, 10, 7),
                                                                         "2026-10-08 10:00:00")
    r = s.get(por_tabla["rcv_resumenes"], ids["rcv_resumenes"])
    assert r.factor_proporcionalidad == "1.0000" and r.compras["registro"][0]["total"] == 119000 and r.ventas == {}
    f = s.get(por_tabla["f29_declaraciones"], ids["f29_declaraciones"])
    assert (f.estado, f.estado_numero, f.monto_observado, f.varias_vigentes) == ("con_observaciones", 2, 119000, False)
    g = s.get(por_tabla["giros_sii"], ids["giros_sii"])
    assert (g.folio, g.fecha_emision, g.saldo) == ("8888888", date(2026, 11, 1), 119000)
    assert s.get(por_tabla["anotaciones_sii"], ids["anotaciones_sii"]).cantidad == 1
    assert s.get(por_tabla["cumplimiento_sii"], ids["cumplimiento_sii"]).estado == "Cumple"
    c = s.get(por_tabla["contribuyentes_sii"], ids["contribuyentes_sii"])
    assert c.inicio_actividades == date(2020, 3, 1) and c.actividades[0]["afecta_iva"] is True
    assert s.get(por_tabla["empresas_autorizadas_sii"], ids["empresas_autorizadas_sii"]).privilegios == ["CONSULTA"]


def comprobar_uno_de_cada(s, ids: dict) -> None:
    """Relee todo en una sesión nueva: cada campo sale del sobre con su tipo."""
    u = s.get(Usuario, ids["usuario"])
    assert (u.rol, u.password_hash, u.telefono_verificado, u.email_verificado) == ("abogado", "pbkdf2$600000$sal$resumen", True, False)
    assert u.abrir()["nombre"] == "Ana Pérez" and u.version == 1
    e = s.get(Empresa, ids["empresa"])
    assert e.tasa_ppm == Decimal("0.250") and e.abrir()["rut"] == "76.123.456-7"
    est = s.get(SincronizacionSii, ids["sii"])
    assert (est.documentos, est.verificado, est.situacion, est.mensaje_codigo) == (3, True, None, "pendiente")
    assert est.huellas == {"2026-10:ventas": "ab" * 32} and est.alertas == {"periodo": "2026-10"}
    d = s.scalars(select(Documento).where(Documento.empresa_id == e.id, Documento.particion_hash ==
                                          _h("documentos.particion", e.id, "2026-10", "ventas"))).one()
    assert (d.periodo, d.libro, d.tipo_dte, d.folio, d.fecha, d.rut, d.razon_social, d.exento, d.neto, d.iva, d.total,
            d.cuenta_codigo, d.origen) == ("2026-10", "ventas", 33, "1001", date(2026, 10, 5), "77.777.777-7",
                                           "Cliente Ltda", 0, 100000, 19000, 119000, None, "sii")
    assert sorted(q.nombre for q in s.scalars(select(Cuenta).where(Cuenta.empresa_id == e.id).order_by(Cuenta.codigo))) \
        == ["Clientes", "IVA débito fiscal", "Ventas"]
    a = s.scalars(select(Asiento).where(Asiento.empresa_id == e.id, Asiento.grupo_hash ==
                                        _h("asientos.grupo", e.id, "2026-10", "rcv", "ventas"))).one()
    assert (a.fecha, a.periodo, a.glosa, a.origen, a.estado) == (date(2026, 10, 5), "2026-10", "Venta DTE 33 N° 1001",
                                                                  "rcv", "confirmado")
    assert a.lineas == [["1.1.03", 119000, 0], ["4.1.01", 0, 100000], ["2.1.02", 0, 19000]]
    assert s.get(ConfigRemuneraciones, ids["config"]).abrir() == {"mutual": "ACHS", "tasa_mutual": "0.93", "ccaf": "Los Andes"}
    assert s.get(Trabajador, ids["trabajador"]).abrir()["sueldo"] == 650000
    r = s.get(RemuneracionMes, ids["remu"])
    assert r.periodo == "2026-10" and r.abrir()["liquidacion"] == {"liquido": 520000}
    x = s.get(DiagnosticoPrescripcion, ids["diagnostico"])
    assert (x.categoria, x.total, x.prescritas) == ("tesoreria", 4, 2) and x.abrir()["deudas"] == [{"monto": 500000}]
    c = s.get(CausaPrescripcion, ids["causa"])
    assert (c.categoria, c.documento, c.plazo, c.plazo_motivo, c.urgente, c.presentada, c.estado) == \
        ("tesoreria", "carta", date(2026, 12, 1), "Seguimiento", True, None, "por_revisar")
    assert c.pauta == [{"id": "escrito", "texto": "Revisar el escrito", "ok": False}] and len(c.historial) == 1
    f = s.get(Firma, ids["firma"])
    assert (f.region, f.ref, f.revisar_caso, f.noticias) == ("Maule", "tv", True, False) and f.abrir()["nombre"] == "Ana Pérez"
    assert s.get(Contacto, ids["contacto"]).abrir() == {"nombre": "Ana", "interes": "fiscalización", "urgencia": "alta"}
    conv = s.get(Conversacion, ids["conversacion"])
    assert conv.abrir() == {"mensajes": [{"rol": "user", "t": "hola"}]} and conv.version == 0
    fb1, fb2 = (s.get(FeedbackChat, i) for i in ids["feedback"])
    assert (fb1.motivo, fb2.motivo) == (None, "no_respondio")
    assert sobre.FORMATO_SOBRE.fullmatch(fb1.motivo_cifrado)  # se sella siempre, con o sin motivo
    comprobar_uno_de_cada_2_0(s, ids["registros_2_0"])
    aviso = s.get(NotificacionSii, ids["aviso"])
    assert aviso.tipo == "mensajes" and aviso.contenido == {"texto": "Seguimiento"}


def cambiar_y_comprobar(F, ids: dict) -> None:
    """Cambios como los que hacen las rutas, cada uno solo en su sesión."""
    with F() as s:
        s.get(Empresa, ids["empresa"]).tasa_ppm = Decimal("1.5")
        s.commit()
    with F() as s:
        c = s.get(CausaPrescripcion, ids["causa"])
        c.pauta = [{**p, "ok": True} for p in c.pauta]
        c.historial = [*c.historial, {"fecha": "2026-11-21", "evento": "Aprobada", "actor": "abogado"}]
        c.estado = "aprobada"
        s.commit()
    with F() as s:
        s.get(Documento, ids["documento"]).cuenta_codigo = "5.2.03"
        est = s.get(SincronizacionSii, ids["sii"])
        est.huellas = {k: v for k, v in est.huellas.items() if k != "2026-10:ventas"}
        s.commit()
    with F() as s:
        u = s.get(Usuario, ids["usuario"])
        u.sellar(u.abrir() | {"email_verificado": True})
        s.commit()
    with F() as s:
        assert s.get(Empresa, ids["empresa"]).tasa_ppm == Decimal("1.5")
        c = s.get(CausaPrescripcion, ids["causa"])
        assert c.pauta[0]["ok"] is True and len(c.historial) == 2 and c.version == 2 and c.estado == "aprobada"
        assert s.get(Documento, ids["documento"]).cuenta_codigo == "5.2.03"
        assert s.get(SincronizacionSii, ids["sii"]).huellas == {}
        u = s.get(Usuario, ids["usuario"])
        assert (u.email_verificado, u.rol, u.password_hash, u.version) == (True, "abogado", "pbkdf2$600000$sal$resumen", 2)


@pytest.fixture()
def Fapp():
    from app.db import motor as motor_app
    return sessionmaker(bind=motor_app(), expire_on_commit=False)


def test_registro_lista_las_clases_con_sobre():
    assert len(sobre.REGISTRO) == N_MODELOS and len(set(sobre.REGISTRO)) == N_MODELOS
    assert {c.__tablename__: (c.__sobre__, c.__dueno__) for c in sobre.REGISTRO} == TABLAS_CON_SOBRE
    for c in sobre.REGISTRO:
        t = c.__table__
        assert t.c.sello.type.length == 22 and not t.c.sello.nullable and t.c.sello.default is None
        assert not t.c[c.__sobre__].nullable and t.c[c.__sobre__].default is None
        assert any(i.unique and [x.name for x in i.columns] == ["sello"] for i in t.indexes), c.__name__
        if c is Conversacion:
            assert c.__mapper__.version_id_col is None
        else:
            assert c.__mapper__.version_id_col is t.c.version and c.__mapper__.version_id_generator is False
            assert not t.c.version.nullable and t.c.version.default is None and t.c.version.server_default is None


def test_los_modelos_no_mapean_ninguna_columna_antigua():
    tablas = modelos.Base.metadata.tables
    for tabla, columnas in COLUMNAS_ELIMINADAS.items():
        assert not columnas & set(tablas[tabla].c.keys()), tabla
    assert "lineas_asiento" not in tablas
    assert not [c.name for t in tablas.values() for c in t.c if c.name.endswith("_v1")]
    assert set(tablas["llaves_testigo"].c.keys()) == {"id", "sello", "sobre", "huella", "creada"}


def test_los_campos_tienen_los_nombres_de_las_columnas_de_antes():
    for clase, nombres in ((Documento, COLUMNAS_ELIMINADAS["documentos"] - {"contraparte_cifrada"} | {"rut", "razon_social"}
                            | CAMPOS_DOCUMENTO_2_0),
                           (Asiento, COLUMNAS_ELIMINADAS["asientos"] | {"lineas"}), (Cuenta, {"nombre"}),
                           (FeedbackChat, {"motivo"}), (Firma, COLUMNAS_ELIMINADAS["firmas"]), (Empresa, {"tasa_ppm"}),
                           (RemuneracionMes, {"periodo"}), (DiagnosticoPrescripcion, COLUMNAS_ELIMINADAS["diagnosticos_prescripcion"]),
                           (CausaPrescripcion, COLUMNAS_ELIMINADAS["causas_prescripcion"]),
                           # más los campos que no fueron columnas: «verificado» y los de la revisión de Codex de lo
                           # integrado (hallazgos 1, 3 y 12)
                           (SincronizacionSii, COLUMNAS_ELIMINADAS["sincronizaciones_sii"] - {"mensaje"}
                            | {"verificado", "lectura", "sin_respuesta", "revisada", "titularidad", "revision_mandato", "mandato_bloqueado", "cargas_manuales", "clave_rechazada", "relecturas", "limites_libro", "mandato_fuente", "mandato_confirmado", "mandato_desde", "mandato_evidencia", "supresiones"}),
                           (Usuario, {"rol", "password_hash", "email_verificado", "telefono_verificado"})):
        assert set(clase.__campos__) == set(nombres), clase.__name__
    assert "mensaje_codigo" in SincronizacionSii.__table__.c and "mensaje" not in SincronizacionSii.__table__.c


def test_los_15_modelos_se_guardan_se_releen_y_se_cambian(Fapp):
    with Fapp() as s:
        ids = uno_de_cada(s)
        s.commit()
    with Fapp() as s:
        comprobar_uno_de_cada(s, ids)
        assert not s.dirty
    cambiar_y_comprobar(Fapp, ids)
    with Fapp() as s:  # por SQL directo no se lee nada: solo sobres, huellas y columnas técnicas
        for tabla, (columna, _) in TABLAS_CON_SOBRE.items():
            for fila in s.execute(text(f"SELECT * FROM {tabla}")).mappings():
                assert sobre.FORMATO_SOBRE.fullmatch(fila[columna]) and len(fila["sello"]) == 22
                # Las columnas con azar a veces contienen una marca por pura coincidencia («Ana» en base64url,
                # «119000» en hexadecimal): se comprueba su forma exacta aparte y se excluyen de la búsqueda de marcas.
                # Son el sobre, el sello (22 caracteres base64url, token_urlsafe(16)), datos_cifrados, las huellas
                # *_hash (HMAC-SHA256 en hexadecimal), en_curso_por (un sello de la ejecución que tomó la empresa; queda
                # escrito si una prueba corta la ejecución), el id del contacto («LEA-» o «DER-» y un código al azar;
                # aquí, 8 caracteres de un sello) y el RUT y la clave del SII de la empresa (cifrados con su propia
                # llave). La base es compartida: también se revisan filas de otras pruebas.
                assert re.fullmatch(r"[A-Za-z0-9_-]{22}", fila["sello"]), (tabla, "sello")
                huellas = {k for k in fila.keys() if k.endswith("_hash")}
                for k in huellas:
                    assert fila[k] is None or re.fullmatch(r"[0-9a-f]{64}", fila[k]), (tabla, k)
                azar = {columna, "sello", "datos_cifrados", *huellas}
                if "datos_cifrados" in fila.keys():
                    assert sobre.FORMATO_SOBRE.fullmatch(fila["datos_cifrados"]), (tabla, "datos_cifrados")
                if "en_curso_por" in fila.keys():
                    assert fila["en_curso_por"] is None or re.fullmatch(r"[A-Za-z0-9_-]{22}", fila["en_curso_por"]), (
                        tabla, "en_curso_por")
                    azar.add("en_curso_por")
                if tabla == "contactos":
                    assert re.fullmatch(r"[A-Z]{3}-[A-Za-z0-9_-]{1,12}", fila["id"]), (tabla, "id")
                    azar.add("id")
                if tabla == "empresas":
                    # el RUT y la clave del SII van cifrados aparte (app/claves_sii.py: «loc1.» o «kms1.» y base64, o
                    # el sobre del navegador «rsa1.<versión>.» y base64): también son azar y a veces traen «Ana»
                    for k in ("sii_rut_cifrado", "sii_clave_cifrada"):
                        assert fila[k] is None or re.fullmatch(
                            r"(?:(?:loc1|kms1)\.|rsa1\.[A-Za-z0-9]+\.)[A-Za-z0-9+/]+={0,2}", fila[k]), (tabla, k)
                        azar.add(k)
                plano = " ".join(str(v) for k, v in fila.items() if k not in azar)
                for marca in ("Ana", "76.123.456", "Panader", "abogado", "pbkdf2", "119000", "Venta DTE", "Maule",
                              "tesoreria", "2026-10", "Clientes", "no_respondio", "ACHS", "Seguimiento"):
                    assert marca not in plano, (tabla, marca)


def test_usuario_la_contrasena_y_el_rol_no_se_pierden_al_volver_a_sellar(Fapp):
    u = Usuario(email_hash=_h("prueba.email", nuevo_sello()), password_hash="pbkdf2$x")
    assert u.rol is None and Usuario().password_hash == "!"
    with pytest.raises(ValueError, match="omite campos"):
        u.sellar({"nombre": "N", "email": "n@example.cl", "telefono": ""})  # borraría la contraseña en silencio
    u.sellar({"nombre": "N", "email": "n@example.cl", "telefono": "", "password_hash": "pbkdf2$x"})
    with Fapp() as s:
        s.add(u)
        s.commit()
        u.rol = "abogado"
        s.commit()
        with pytest.raises(ValueError, match="omite campos"):
            u.sellar({"nombre": "Otro"})
        datos = u.abrir()
        datos["email_verificado"] = True
        u.sellar(datos)
        s.commit()
    with Fapp() as s:
        u = s.get(Usuario, u.id)
        assert (u.rol, u.password_hash, u.email_verificado, u.version) == ("abogado", "pbkdf2$x", True, 3)
    with pytest.raises(TypeError, match="vive dentro del sobre"):
        select(Usuario).where(Usuario.rol == "abogado")
    with pytest.raises(TypeError, match="vive dentro del sobre"):
        select(Usuario).where(Usuario.password_hash != "!")


def test_quitar_el_rol_de_abogado_no_se_deshace_con_una_escritura_cruzada(Fapp):
    """H03: la solicitud que leyó antes de la quita ya no puede reescribir el sobre con el rol adentro."""
    with Fapp() as s:
        u = Usuario(email_hash=_h("prueba.email", nuevo_sello()), rol="abogado")
        s.add(u)
        s.commit()
        clave = u.id
    with Fapp() as web, Fapp() as admin:
        en_web, en_admin = web.get(Usuario, clave), admin.get(Usuario, clave)
        en_admin.rol = None
        admin.commit()
        datos = en_web.abrir()
        datos["email_verificado"] = True
        en_web.sellar(datos)
        with pytest.raises(StaleDataError):
            web.commit()
    with Fapp() as s:
        assert s.get(Usuario, clave).rol is None


@pytest.mark.parametrize("lineas", [
    [], None, [["1.1.03", 100, 0]], [["1.1.03", 100, 0], ["4.1.01", 0, 99]], [["1.1.03", 100, 0], ["4.1.01", 0, -100]],
    [["1.1.03", 100.0, 0], ["4.1.01", 0, 100]], [["1.1.03", True, 0], ["4.1.01", 0, 1]], [["1103", 100, 0], ["4.1.01", 0, 100]],
    [[5, 100, 0], ["4.1.01", 0, 100]], [["1.1.03", 100], ["4.1.01", 0, 100]], [["1.1.03", "100", 0], ["4.1.01", 0, 100]],
    [{"cuenta": "1.1.03"}, ["4.1.01", 0, 0]], [["1.1.03\n", 100, 0], ["4.1.01", 0, 100]], [["1.1.003", 100, 0], ["4.1.01", 0, 100]],
])
def test_asiento_descuadrado_o_mal_formado_no_se_puede_sellar(lineas, Fapp):
    with pytest.raises(AsientoDescuadrado):
        Asiento.validar_sobre({"lineas": lineas})
    with pytest.raises(AsientoDescuadrado):
        sellar_suelto(Asiento, 1, nuevo_sello(), {"fecha": "2026-10-05", "lineas": lineas})
    if isinstance(lineas, list):
        with Fapp() as s:
            ids = uno_de_cada(s)
            a = s.get(Asiento, ids["asiento"])
            a.lineas = lineas
            with pytest.raises(AsientoDescuadrado):
                s.flush()
            s.rollback()


def test_asiento_cuadrado_pasa_y_asiento_descuadrado_es_un_valueerror():
    Asiento.validar_sobre({"lineas": [["1.1.03", 119000, 0], ["4.1.01", 0, 100000], ["2.1.02", 0, 19000]]})
    Asiento.validar_sobre({"lineas": [["1.1.03", 0, 0], ["4.1.01", 0, 0]]})
    assert issubclass(AsientoDescuadrado, ValueError)


def test_documento_origen_solo_admite_el_catalogo():
    for origen in ("sii", "rcv_csv", "migrado"):
        assert Documento(empresa_id=1, origen=origen).origen == origen
    for origen in ("manual", "", None, "SII"):
        with pytest.raises(ValueError, match="solo admite"):
            Documento(empresa_id=1, origen=origen)


def test_feedback_se_sella_siempre_con_o_sin_motivo(Fapp):
    with Fapp() as s:
        a, b = FeedbackChat(util=True, motivo=None, respuesta_id="x-1"), FeedbackChat(util=False, respuesta_id="x-2")
        s.add_all([a, b])
        s.commit()
        assert sobre.FORMATO_SOBRE.fullmatch(a.motivo_cifrado) and sobre.FORMATO_SOBRE.fullmatch(b.motivo_cifrado)
        assert len(a.motivo_cifrado) == len(b.motivo_cifrado)  # el largo no dice si hay comentario
        assert (a.abrir(), b.abrir()) == ({"motivo": None}, {})


def test_un_sobre_de_una_empresa_no_abre_en_otra(Fapp):
    with Fapp() as s:
        uno, dos = uno_de_cada(s), uno_de_cada(s)
        s.commit()
        s.execute(text("UPDATE empresas SET datos_cifrados = (SELECT datos_cifrados FROM empresas WHERE id = :a) "
                       "WHERE id = :b"), {"a": uno["empresa"], "b": dos["empresa"]})
        s.commit()
    with Fapp() as s:
        with pytest.raises(InvalidTag):
            s.get(Empresa, dos["empresa"]).abrir()


def test_importar_los_modelos_no_carga_el_cifrado_ni_pide_llaves():
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "-c", "import sys; import app.modelos; from app import sobre; "
                        "assert 'app.cifrado' not in sys.modules; print(len(sobre.REGISTRO))"],
                       capture_output=True, text=True, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       env={k: v for k, v in os.environ.items() if k not in ("LLAVE_DATOS", "LLAVE_HMAC")})
    assert r.returncode == 0 and r.stdout.strip() == str(N_MODELOS), r.stderr[-400:]


def test_las_migraciones_del_cifrado_total_no_usan_llaves_ni_importan_el_cifrado():
    carpeta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "migrations", "versions")
    for nombre in ("0014_cifrado_total_expandir.py", "0015_cifrado_total_contraer.py"):
        fuente = open(os.path.join(carpeta, nombre), encoding="utf-8").read()
        for prohibido in ("app.cifrado", "from app", "import app", "LLAVE_DATOS", "LLAVE_HMAC", "cifrador("):
            assert prohibido not in fuente, (nombre, prohibido)


def test_las_lineas_del_asiento_ya_no_tienen_modelo_propio():
    """El marcador temporal de P1 se borró en la integración: las líneas van dentro del sobre (Asiento.lineas)."""
    assert [n for n in dir(modelos) if n.startswith("Linea")] == []
    assert "lineas_asiento" not in modelos.Base.metadata.tables
    assert "lineas" in Asiento.__campos__


def test_merge_no_guarda_un_sobre_vacio_en_silencio(F, eid):
    with F() as s:
        s.merge(EjEmpresa(usuario_id=5, nombre="Con contenido"))
        with pytest.raises(ValueError, match="merge no está soportado"):
            s.commit()


def test_validar_sobre_tiene_que_ser_de_clase():
    with pytest.raises(TypeError, match="classmethod"):
        class ValidaMal(ConSobre, BaseEj):
            __tablename__ = "ej_valida_mal"
            __registrar__ = False
            __sin_version__ = True
            id: Mapped[int] = mapped_column(Integer, primary_key=True)
            sello: Mapped[str] = mapped_column(String(22))
            datos_cifrados: Mapped[str] = mapped_column(Text)

            def validar_sobre(self, datos):
                return None
    BaseEj.metadata.remove(BaseEj.metadata.tables["ej_valida_mal"])


def test_sellar_puede_omitir_un_campo_declarado_que_esta_en_none(F, eid):
    with F() as s:
        e = s.get(EjEmpresa, eid)
        e.pauta = None
        e.huellas = None
        e.sellar({"nombre": "N", "tasa_ppm": "1"})
        s.commit()
    with F() as s:
        assert s.get(EjEmpresa, eid).abrir() == {"nombre": "N", "tasa_ppm": "1"}


def test_insercion_masiva_del_orm_no_pasa_por_el_sellado_y_la_base_la_rechaza(F, eid):
    from sqlalchemy import insert
    from sqlalchemy.exc import DBAPIError  # pg8000 entrega la falta de un obligatorio con otra clase que psycopg

    with F() as s:
        with pytest.raises(DBAPIError, match="(?i)null"):
            s.execute(insert(EjDocumento), [{"empresa_id": eid}, {"empresa_id": eid}])
        s.rollback()
        assert s.scalar(select(func.count()).select_from(EjDocumento)) == 0
