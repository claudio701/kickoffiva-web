"""Copiar un valor cifrado debe fallar (diseño j.2 y d.2, correcciones P8.4).

Cada sobre va atado a su tabla, su columna, su dueño (empresa o cuenta) y el sello de su fila. Aquí se prueba, sobre
los modelos reales y por SQL directo, que un sobre llevado a otra fila, a otro dueño, a otra tabla o a otra columna
no abre; que un valor antiguo (v1) puesto en la columna se rechaza siempre; y que un sello o un dueño mal formados
se rechazan antes de cifrar. Las pruebas van parametrizadas sobre `sobre.REGISTRO`: cubren los 15 modelos sin lista
a mano, y un modelo nuevo con sobre entra solo.

No repite lo que ya prueban tests/test_cifrado_v2.py (el cifrador, con valores sueltos) ni tests/test_sobre.py (la
clase base, con modelos de ejemplo): aquí todo pasa por las tablas de verdad.

Lo que el diseño NO promete queda escrito al final como «riesgo residual declarado»: son pruebas que muestran el
comportamiento de hoy. Si algún día se cierra uno de esos riesgos, esa prueba falla y hay que cambiarla a propósito.

Nada queda en la base: cada prueba trabaja dentro de una transacción que se deshace al terminar. Corre en SQLite y,
con tests/canario/ejecutar_postgresql.py, en PostgreSQL migrado (donde además la base rechaza varias de estas
copias antes de que el programa llegue a leerlas)."""

from __future__ import annotations

import json
import secrets
from datetime import date, datetime, timezone

import pytest
from cryptography.exceptions import InvalidTag
from sqlalchemy import Boolean, Date, DateTime, Integer, String, inspect, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import sessionmaker

from app import sobre
from app.cifrado import SEPARADOR, cifrador
from app.db import motor
from app.modelos import Base

MODELOS = list(sobre.REGISTRO)
CON_DUENO = [m for m in MODELOS if m.__dueno__ is not None]
POR_TABLA = {m.class_.__tablename__: m.class_ for m in Base.registry.mappers}
NO_ABRE = (InvalidTag, ValueError)  # la etiqueta no calza, o el texto ni siquiera tiene forma de sobre


def _nombre(modelo) -> str:
    return modelo.__tablename__


# ---------------------------------------------------------------- filas de prueba, para cualquier modelo

def contenido(n: int) -> dict:
    """Contenido que cualquier modelo acepta: un texto propio y, para el asiento, dos líneas cuadradas."""
    return {"canario": f"contenido {n} {secrets.token_hex(4)}", "lineas": [["1.1.01", n, 0], ["4.1.01", 0, n]]}


def crear(s, modelo, familia: dict, datos: dict | None = None):
    """Crea y guarda (sin confirmar) una fila válida de `modelo`. `familia` reúne las filas de un mismo dueño, por
    tabla: los padres que falten se crean ahí y se reutilizan, así dos filas creadas con la misma familia son de
    la misma empresa o cuenta. Se llenan solo las columnas obligatorias sin valor por omisión."""
    valores = {}
    for col in modelo.__table__.columns:
        if col.name in (modelo.__sobre__, "sello", "version"):
            continue
        if col.foreign_keys:
            if col.nullable:
                continue
            padre = POR_TABLA[next(iter(col.foreign_keys)).column.table.name]
            if _nombre(padre) not in familia:
                familia[_nombre(padre)] = crear(s, padre, familia)
            valores[col.name] = inspect(familia[_nombre(padre)]).identity[0]
            continue
        if col.nullable or col.default is not None or col.server_default is not None:
            continue
        if col.primary_key and isinstance(col.type, Integer):
            continue  # la numera la base
        if isinstance(col.type, String):
            largo = col.type.length or 16
            valores[col.name] = secrets.token_hex(32) if largo == 64 else secrets.token_hex(8)[:min(largo, 10)]
        elif isinstance(col.type, Boolean):
            valores[col.name] = False
        elif isinstance(col.type, Integer):
            valores[col.name] = 0
        elif isinstance(col.type, DateTime):
            valores[col.name] = datetime.now(timezone.utc)
        elif isinstance(col.type, Date):
            valores[col.name] = date.today()
        else:  # un tipo nuevo: mejor fallar aquí con un mensaje claro que crear filas a medias
            raise NotImplementedError(f"{_nombre(modelo)}.{col.name}: tipo {col.type!r} sin valor de prueba")
    fila = modelo(**valores)
    fila.sellar(datos if datos is not None else contenido(1))
    s.add(fila)
    s.flush()
    familia.setdefault(_nombre(modelo), fila)
    return fila


def _dueno_unico(modelo) -> bool:
    """¿La base admite una sola fila de este modelo por dueño (por ejemplo, un estado del SII por empresa)?"""
    if modelo.__dueno__ is None:
        return False
    col = modelo.__table__.c[modelo.__dueno__[1]]
    solas = [set(c.columns.keys()) for c in modelo.__table__.constraints if getattr(c, "columns", None) is not None
             and type(c).__name__ in ("PrimaryKeyConstraint", "UniqueConstraint")]
    solas += [set(i.columns.keys()) for i in modelo.__table__.indexes if i.unique]
    return bool(col.unique) or {col.name} in solas


def _dueno_id(fila):
    return None if fila.__dueno__ is None else getattr(fila, fila.__dueno__[1])


def _llave(fila) -> dict:
    return {c.name: getattr(fila, c.name) for c in fila.__table__.primary_key.columns}


def _donde(fila):
    tabla = fila.__table__
    return [tabla.c[k] == v for k, v in _llave(fila).items()]


def poner(s, fila, **columnas) -> None:
    """UPDATE directo sobre la tabla (sin pasar por el modelo), como lo haría alguien con acceso a la base.
    `sobre_` nombra la columna del sobre, se llame como se llame."""
    valores = {(fila.__sobre__ if k == "sobre_" else k): v for k, v in columnas.items()}
    r = s.execute(fila.__table__.update().where(*_donde(fila)).values(valores))
    assert r.rowcount == 1
    s.expire_all()  # lo que la sesión tenía en memoria deja de valer: la próxima lectura va a la base


def crudo(s, fila) -> tuple[str, str]:
    """(sello, sobre) tal como están guardados."""
    tabla = fila.__table__
    return tuple(s.execute(select(tabla.c.sello, tabla.c[fila.__sobre__]).where(*_donde(fila))).one())


def releer(s, fila):
    s.expire_all()
    return s.get(type(fila), tuple(_llave(fila).values()))


def rechaza_la_base(s, accion) -> bool:
    """Ejecuta `accion` dentro de un punto de retorno. Verdadero si la base la rechazó (una restricción de formato
    o de unicidad): en ese caso no cambió nada."""
    try:
        with s.begin_nested():
            accion()
        return False
    except (IntegrityError, DBAPIError):
        s.expire_all()
        return True


@pytest.fixture()
def s():
    """Una sesión cuya transacción se deshace al terminar: la prueba no deja filas ni sobres alterados."""
    sesion = sessionmaker(bind=motor(), expire_on_commit=False)()
    try:
        yield sesion
    finally:
        sesion.rollback()
        sesion.close()


def test_el_registro_trae_los_modelos_y_la_fabrica_los_sabe_crear(s):
    assert len(MODELOS) >= 15 and len({_nombre(m) for m in MODELOS}) == len(MODELOS)
    for modelo in MODELOS:
        fila = crear(s, modelo, {}, contenido(7))
        assert releer(s, fila).abrir()["lineas"] == [["1.1.01", 7, 0], ["4.1.01", 0, 7]], _nombre(modelo)
        sello, valor = crudo(s, fila)
        assert sobre.FORMATO_SELLO.fullmatch(sello) and sobre.FORMATO_SOBRE.fullmatch(valor), _nombre(modelo)
        assert "contenido" not in valor and "canario" not in valor


# ---------------------------------------------------------------- otra fila, otro dueño

@pytest.mark.parametrize("modelo", MODELOS, ids=_nombre)
def test_sobre_copiado_a_otra_fila_del_mismo_dueno_no_abre(modelo, s):
    familia: dict = {}
    a = crear(s, modelo, familia, contenido(1))
    if _dueno_unico(modelo):
        # no hay «otra fila del mismo dueño»: la base admite una sola por empresa (se intenta con una copia exacta
        # de la fila, con otro sello y otro número interno)
        tabla = modelo.__table__
        copia = dict(s.execute(select(tabla).where(*_donde(a))).mappings().one()) | {"sello": sobre.nuevo_sello()}
        for col in tabla.primary_key.columns:
            if col.name != modelo.__dueno__[1]:
                copia.pop(col.name)
        assert rechaza_la_base(s, lambda: s.execute(tabla.insert().values(copia)))
        return
    b = crear(s, modelo, familia, contenido(2))
    assert _dueno_id(a) == _dueno_id(b) and a.sello != b.sello
    sello_b, _ = crudo(s, b)
    poner(s, b, sobre_=crudo(s, a)[1])
    with pytest.raises(InvalidTag):
        releer(s, b).abrir()
    with pytest.raises(InvalidTag):  # el mismo rechazo por el camino sin instancia (sumas y balances)
        sobre.abrir_suelto(modelo, _dueno_id(b), sello_b, crudo(s, b)[1])
    assert releer(s, a).abrir()["lineas"][0][1] == 1  # la fila de origen sigue abriendo


@pytest.mark.parametrize("modelo", CON_DUENO, ids=_nombre)
def test_sobre_copiado_a_la_fila_de_otro_dueno_no_abre(modelo, s):
    a, c = crear(s, modelo, {}, contenido(1)), crear(s, modelo, {}, contenido(3))
    assert _dueno_id(a) != _dueno_id(c)
    poner(s, c, sobre_=crudo(s, a)[1])
    with pytest.raises(InvalidTag):
        releer(s, c).abrir()
    with pytest.raises(InvalidTag):
        sobre.abrir_suelto(modelo, _dueno_id(c), c.sello, crudo(s, c)[1])


@pytest.mark.parametrize("modelo", CON_DUENO, ids=_nombre)
def test_un_sobre_abre_solo_con_el_dueno_de_su_fila(modelo, s):
    a = crear(s, modelo, {}, contenido(1))
    sello, valor = crudo(s, a)
    assert sobre.abrir_suelto(modelo, _dueno_id(a), sello, valor)["lineas"][0][1] == 1
    with pytest.raises(InvalidTag):
        sobre.abrir_suelto(modelo, _dueno_id(a) + 1, sello, valor)
    with pytest.raises(ValueError):  # sin dueño no se intenta abrir
        sobre.abrir_suelto(modelo, None, sello, valor)
    otro = "u" if modelo.__dueno__[0] == "e" else "e"  # la empresa 5 y la cuenta 5 no son el mismo dueño
    with pytest.raises(InvalidTag):
        cifrador().abrir(valor, _nombre(modelo), modelo.__sobre__, f"{otro}{_dueno_id(a)}", sello)


# ---------------------------------------------------------------- sobre y sello juntos

@pytest.mark.parametrize("modelo", MODELOS, ids=_nombre)
def test_el_sello_de_una_fila_no_se_puede_repetir_en_otra(modelo, s):
    """Copiar sobre Y sello a otra fila la convertiría en un duplicado válido: lo impide el índice único."""
    a, b = crear(s, modelo, {}, contenido(1)), crear(s, modelo, {}, contenido(2))
    sello_a, valor_a = crudo(s, a)
    assert rechaza_la_base(s, lambda: poner(s, b, sello=sello_a, sobre_=valor_a))
    assert releer(s, b).abrir()["lineas"][0][1] == 2  # no cambió nada


@pytest.mark.parametrize("modelo", CON_DUENO, ids=_nombre)
def test_sobre_y_sello_llevados_a_la_fila_de_otro_dueno_no_abren(modelo, s):
    """Aunque se libere el sello borrando la fila original, en la fila de otra empresa o cuenta el dueño no calza."""
    a, c = crear(s, modelo, {}, contenido(1)), crear(s, modelo, {}, contenido(3))
    sello_a, valor_a = crudo(s, a)
    s.execute(a.__table__.delete().where(*_donde(a)))
    poner(s, c, sello=sello_a, sobre_=valor_a)
    with pytest.raises(InvalidTag):
        releer(s, c).abrir()


# ---------------------------------------------------------------- otra tabla, otra columna

def _mismo_tipo_de_dueno() -> list:
    pares = [(m, n) for m in MODELOS for n in MODELOS if m is not n
             and (m.__dueno__ or ("-",))[0] == (n.__dueno__ or ("-",))[0]]
    return [pytest.param(m, n, id=f"{_nombre(m)}->{_nombre(n)}") for m, n in pares]


@pytest.mark.parametrize("origen, destino", _mismo_tipo_de_dueno())
def test_sobre_llevado_a_otra_tabla_no_abre(origen, destino, s):
    """El caso más favorable para quien copia: misma empresa o cuenta y hasta el mismo sello (el sello es único
    por tabla, no entre tablas). Lo único que cambia es la tabla, y con eso basta para que no abra."""
    familia: dict = {}
    a = crear(s, origen, familia, contenido(1))
    b = familia.get(_nombre(destino)) or crear(s, destino, familia, contenido(2))
    assert _dueno_id(a) == _dueno_id(b)
    sello_a, valor_a = crudo(s, a)
    poner(s, b, sello=sello_a, sobre_=valor_a)
    with pytest.raises(InvalidTag):
        releer(s, b).abrir()


@pytest.mark.parametrize("modelo", MODELOS, ids=_nombre)
def test_sobre_leido_como_si_fuera_de_otra_columna_o_tabla_no_abre(modelo, s):
    a = crear(s, modelo, {}, contenido(1))
    sello, valor = crudo(s, a)
    dueno = "-" if modelo.__dueno__ is None else f"{modelo.__dueno__[0]}{_dueno_id(a)}"
    c = cifrador()
    assert c.abrir(valor, _nombre(modelo), modelo.__sobre__, dueno, sello)["lineas"][0][1] == 1
    columnas = {m.__sobre__ for m in MODELOS} | {"sii_clave_cifrada", "sii_rut_cifrado", "sobre", "otra_columna"}
    for columna in sorted(columnas - {modelo.__sobre__}):
        with pytest.raises(InvalidTag):
            c.abrir(valor, _nombre(modelo), columna, dueno, sello)
    for tabla in sorted(set(POR_TABLA) | {"llaves_testigo"}):
        if tabla != _nombre(modelo):
            with pytest.raises(InvalidTag):
                c.abrir(valor, tabla, modelo.__sobre__, dueno, sello)


# ---------------------------------------------------------------- sobre alterado, formato antiguo, sello mal formado

@pytest.mark.parametrize("modelo", MODELOS, ids=_nombre)
def test_un_caracter_cambiado_por_sql_no_abre(modelo, s):
    a = crear(s, modelo, {}, contenido(1))
    _, valor = crudo(s, a)
    for posicion in (len(valor) // 2, len(valor) - 1, valor.index(".", 3) + 1):
        otro = "A" if valor[posicion] != "A" else "B"
        poner(s, a, sobre_=valor[:posicion] + otro + valor[posicion + 1:])
        with pytest.raises(NO_ABRE):
            releer(s, a).abrir()
    poner(s, a, sobre_=valor)
    assert releer(s, a).abrir()["lineas"][0][1] == 1


@pytest.mark.parametrize("modelo", MODELOS, ids=_nombre)
def test_un_valor_v1_valido_puesto_en_la_columna_se_rechaza_siempre(modelo, s):
    """Corrección P8.4 (H12). El valor es un v1 de verdad: cifrado con la llave vigente y con el contexto con que
    el programa antiguo lo habría escrito. Aun así no entra: o lo rechaza la base (restricción de formato en
    PostgreSQL) o, si llega a quedar guardado, el modelo se niega a leerlo."""
    a = crear(s, modelo, {}, contenido(1))
    sello, _ = crudo(s, a)
    c = cifrador()
    contexto = f"{_nombre(modelo)}.datos"
    antiguo = c.cifrar(json.dumps(contenido(9)), contexto)
    assert antiguo.startswith("v1.") and json.loads(c.descifrar(antiguo, contexto))["lineas"][0][1] == 9
    with pytest.raises(ValueError, match="v1"):
        sobre.abrir_suelto(modelo, _dueno_id(a), sello, antiguo)
    with pytest.raises(ValueError, match="solo admite un sobre v2"):
        setattr(a, modelo.__sobre__, antiguo)
    s.expire_all()
    if not rechaza_la_base(s, lambda: poner(s, a, sobre_=antiguo)):
        with pytest.raises(ValueError, match="v1"):
            releer(s, a).abrir()
        fila = releer(s, a)
        for nombre in type(fila).__campos__:  # tampoco por un campo suelto: no hay valor por omisión que lo tape
            with pytest.raises(ValueError, match="v1"):
                getattr(fila, nombre)


@pytest.mark.parametrize("modelo", MODELOS, ids=_nombre)
def test_un_sello_terminado_en_salto_de_linea_se_rechaza(modelo, s):
    """Corrección P8.4 (H30): con «$» en vez de coincidencia completa, un salto de línea final pasaba la validación."""
    a = crear(s, modelo, {}, contenido(1))
    sello, valor = crudo(s, a)
    malo = sello[:-1] + "\n"
    with pytest.raises(ValueError):
        sobre.sellar_suelto(modelo, _dueno_id(a), malo, contenido(2))
    with pytest.raises(ValueError):  # ni siquiera intenta descifrar
        sobre.abrir_suelto(modelo, _dueno_id(a), malo, valor)
    with pytest.raises(ValueError):
        sobre.sellar_suelto(modelo, _dueno_id(a), sello + "\n", contenido(2))
    if not rechaza_la_base(s, lambda: poner(s, a, sello=malo)):
        with pytest.raises(ValueError):
            releer(s, a).abrir()
        poner(s, a, sello=sello)
    assert releer(s, a).abrir()["lineas"][0][1] == 1


@pytest.mark.parametrize("modelo", MODELOS, ids=_nombre)
def test_sello_o_dueno_con_el_separador_se_rechazan_antes_de_cifrar(modelo, s, monkeypatch):
    a = crear(s, modelo, {}, contenido(1))
    sello, valor = crudo(s, a)
    c = cifrador()
    usos = []
    original = c._derivada
    monkeypatch.setattr(c, "_derivada", lambda *a_, **k: usos.append(a_) or original(*a_, **k))
    for malo in (sello[:10] + SEPARADOR + sello[11:], sello + SEPARADOR + "x", SEPARADOR, "", "a b", "sello|x"):
        with pytest.raises(ValueError):
            sobre.sellar_suelto(modelo, _dueno_id(a), malo, contenido(2))
        with pytest.raises(ValueError):
            sobre.abrir_suelto(modelo, _dueno_id(a), malo, valor)
    for dueno in (f"1{SEPARADOR}2", "1", 1.5, True, "e1"):
        with pytest.raises(ValueError):
            sobre.sellar_suelto(modelo, dueno, sello, contenido(2))
    tabla = _nombre(modelo)
    for dueno in (f"e1{SEPARADOR}e2", "e1\n", "e01", "x1", "e", "e-1", "-\n"):
        with pytest.raises(ValueError):
            c.sellar(contenido(2), tabla, modelo.__sobre__, dueno, sello)
        with pytest.raises(ValueError):
            c.abrir(valor, tabla, modelo.__sobre__, dueno, sello)
    assert usos == []  # ninguna de esas llamadas llegó a pedir la llave: se rechazaron antes de cifrar o descifrar


def test_una_fila_nueva_con_sello_mal_formado_no_se_guarda(s):
    for modelo in MODELOS:
        fila = crear(s, modelo, {}, contenido(1))
        s.expunge(fila)
    usuario = POR_TABLA["usuarios"]
    for malo in ("x" * 21 + "\n", "x" * 21 + SEPARADOR, "corto", "x" * 23):
        fila = usuario(sello=malo)
        fila.sellar(contenido(1))
        s.add(fila)
        with pytest.raises(ValueError):
            s.flush()
        s.expunge(fila)


# ---------------------------------------------------------------- estados que dan permisos (d.8)

def test_el_rol_y_la_contrasena_no_son_columnas_que_alguien_pueda_escribir(s):
    """d.8 y corrección P8.2: el rol de abogado y el derivado de la contraseña viven dentro del sobre de la cuenta.
    En el esquema final no hay columna que cambiar ni que leer."""
    columnas = {c["name"] for c in inspect(s.connection()).get_columns("usuarios")}
    assert not columnas & {"rol", "password_hash"}, columnas
    usuario = POR_TABLA["usuarios"]
    u = usuario(rol="abogado", password_hash="pbkdf2_sha256$1$sal$resumen")
    s.add(u)
    s.flush()
    fila = s.execute(select(usuario.__table__).where(usuario.__table__.c.id == u.id)).mappings().one()
    assert not any("abogado" in str(v) or "pbkdf2" in str(v) for v in fila.values())
    assert (releer(s, u).rol, releer(s, u).password_hash) == ("abogado", "pbkdf2_sha256$1$sal$resumen")


def test_marcar_el_mandato_como_verificado_por_sql_no_cambia_la_copia_sellada(s):
    """d.8: `mandatario_verificado` queda en claro para buscar; lo que manda es `verificado`, dentro del sobre."""
    estado = crear(s, POR_TABLA["sincronizaciones_sii"], {}, {"verificado": False})
    poner(s, estado, mandatario_verificado=datetime.now(timezone.utc))
    fila = releer(s, estado)
    assert fila.mandatario_verificado is not None and fila.verificado is False


# ---------------------------------------------------------------- riesgo residual declarado (lo que NO se promete)

@pytest.mark.parametrize("modelo", MODELOS, ids=_nombre)
def test_riesgo_residual_declarado_un_sobre_anterior_de_la_misma_fila_si_abre(modelo, s):
    """Diseño d.8 con la corrección 5 a su texto (H34): «un sobre anterior de la misma fila se puede reponer desde
    un respaldo». El sobre no lleva la versión en su dato autenticado, así que quien pueda escribir en la base
    puede devolver una fila a un contenido anterior SUYO (no al de otra fila ni al de otro dueño). Lo que sí se
    promete es otra cosa: que dos escrituras cruzadas no se pisen (StaleDataError, tests/test_sobre.py). Para el
    rol de abogado el riesgo lo cubre la segunda llave (el correo en ABOGADOS_KICKOFF).

    Esta prueba deja constancia del comportamiento de hoy. Si falla es porque alguien cerró el riesgo (por ejemplo
    atando la versión al sobre): entonces hay que invertirla, no borrarla."""
    a = crear(s, modelo, {}, contenido(1))
    _, anterior = crudo(s, a)
    a.sellar(contenido(2))
    s.flush()
    assert releer(s, a).abrir()["lineas"][0][1] == 2 and crudo(s, a)[1] != anterior
    poner(s, a, sobre_=anterior)
    assert releer(s, a).abrir()["lineas"][0][1] == 1  # abre: riesgo residual declarado


@pytest.mark.parametrize("modelo", [m for m in MODELOS if not _dueno_unico(m)], ids=_nombre)
def test_riesgo_residual_declarado_mover_sobre_y_sello_dentro_del_mismo_dueno_si_abre(modelo, s):
    """Diseño d.2: «moverla dentro de la misma empresa exige borrar la original». Borrando la fila original, su
    sobre y su sello se pueden poner en otra fila de la misma empresa o cuenta (o, en las tablas sin dueño, en
    cualquier otra fila de la tabla) y abren: el contenido cambia de número interno, no de dueño. No se puede
    duplicar (el sello es único) ni llevar a otro dueño ni a otra tabla (pruebas de arriba). Excepción: los modelos
    con `__atar_id__` (usuarios), cuyo sobre lleva el id de la fila y no abre en otra."""
    familia: dict = {}
    a, b = crear(s, modelo, familia, contenido(1)), crear(s, modelo, familia, contenido(2))
    sello_a, valor_a = crudo(s, a)
    s.execute(a.__table__.delete().where(*_donde(a)))
    poner(s, b, sello=sello_a, sobre_=valor_a)
    if modelo.__atar_id__:
        # Revisión criptográfica, hallazgo 1a: el sobre de la cuenta lleva el id de su fila y no abre en otra
        with pytest.raises(ValueError, match="no corresponde a esta fila"):
            releer(s, b).abrir()
        return
    assert releer(s, b).abrir()["lineas"][0][1] == 1  # abre: riesgo residual declarado
