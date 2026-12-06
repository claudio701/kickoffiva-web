"""Revisión i-final, punto 2 (traspaso). Casos que las pruebas de P7 no siembran: nulos y textos vacíos en columnas
antiguas, JSON v1 con claves de valor nulo y tipos inesperados, montos de 16 cifras, montos negativos fuera de una
nota de crédito, `remu_empresas.datos` vacío o con forma rara, y `limpiar` cortado a la mitad seguido de `revertir`.
Propiedad que se exige: o el traspaso termina bien y los modelos leen lo mismo que había, o termina con error y no
toca nada antiguo. Nunca un «terminó bien» con un dato cambiado.

Corre con el conftest del repositorio (copiar a tests/), junto a tests/test_cifrado_total_migracion.py, del que
toma la base de prueba (SQLite; PostgreSQL si hay ejecutor). Debe pasar.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
import sqlalchemy as sa

from app import cifrado_total as ct
from app.cifrado import cifrador
from app.modelos import ConfigRemuneraciones, Documento, Empresa, FeedbackChat, Usuario
from tests.test_cifrado_total_migracion import (AHORA, CTX, base, en_la_0014, lo_antiguo, traspasar,  # noqa: F401
                                                volcado)


def _insertar(b, tabla, **fila):
    t = b.tablas()[tabla]
    with b.migrador.begin() as con:
        return con.execute(t.insert().values(**{k: v for k, v in fila.items() if k in t.c})).inserted_primary_key[0]


def _raros(b, contraparte_nula: bool = True):
    c = cifrador()
    datos_u = {"nombre": "Raro ZZMARCA", "email": "raro@marca.invalid", "telefono": None, "lista": [1, "dos", None],
               "anidado": {"x": None}}
    u = _insertar(b, "usuarios", email_hash=c.indice("raro@marca.invalid", "email"),
                  datos_cifrados=c.cifrar_json(datos_u, CTX["usuarios"]), password_hash=None, rol="",
                  intentos_fallidos=0, creado=AHORA)
    datos_e = {"nombre": "Empresa rara", "rut": "76.086.428-5", "giro": "", "regimen": "no_se", "comuna": ""}
    e = _insertar(b, "empresas", usuario_id=u, rut_hash=c.indice("76.086.428-5", "rut_empresa"),
                  datos_cifrados=c.cifrar_json(datos_e, CTX["empresas"]), tasa_ppm=None, creada=AHORA)
    grande = 9_000_000_000_000_000
    d = _insertar(b, "documentos", empresa_id=e, periodo="2026-10", libro="compras", tipo_dte=33, folio="",
                  fecha=None, exento=0,
                  contraparte_cifrada=None if contraparte_nula else c.cifrar_json({}, ct.CONTEXTO_CONTRAPARTE), neto=grande, iva=-5, total=grande - 5,
                  origen="sii", cuenta_codigo="")
    f = _insertar(b, "feedback_chat", util=True, motivo="", respuesta_id="b" * 12 + "-1", creado=AHORA)
    r = _insertar(b, "remu_empresas", empresa_id=e, datos={})
    return {"u": (u, datos_u), "e": e, "d": (d, grande), "f": f, "r": r}


def test_valores_raros_pasan_iguales_o_frenan(base):
    b = base
    en_la_0014(b, "0007")
    x = _raros(b)
    traspasar(b)  # exige ok en ejecutar, verificar y limpiar
    b.subir("0015")
    with b.sesiones()() as s:
        u = s.get(Usuario, x["u"][0])
        esperado = {k: v for k, v in x["u"][1].items() if v is not None}
        assert u.abrir() == {**esperado, "rol": ""}, u.abrir()
        assert u.password_hash == "!"  # sin contraseña antes (NULL), sin contraseña después
        assert s.get(Empresa, x["e"]).tasa_ppm == Decimal("0")
        d = s.get(Documento, x["d"][0])
        assert (d.folio, d.fecha, d.neto, d.iva, d.total, d.cuenta_codigo, d.rut) == ("", None, x["d"][1], -5,
                                                                                      x["d"][1] - 5, "", None)
        assert s.get(FeedbackChat, x["f"]).motivo == ""
        assert s.get(ConfigRemuneraciones, x["r"]).abrir() == {}


@pytest.mark.parametrize("datos", [[], "texto", 7])
def test_remu_empresas_con_forma_rara_frena_y_no_toca_nada(base, datos):
    b = base
    en_la_0014(b, "0007")
    T = b.tablas()
    with b.migrador.connect() as con:
        e = con.execute(sa.select(T["empresas"].c.id).order_by(T["empresas"].c.id.desc())).scalar()
    with b.migrador.begin() as con:
        con.execute(T["remu_empresas"].delete().where(T["remu_empresas"].c.empresa_id == e))
    _insertar(b, "remu_empresas", empresa_id=e, datos=datos)
    r = ct.ejecutar(b.app)
    assert not r.ok and r.tablas["remu_empresas"]["no_convertidas"] == 1
    assert not ct.limpiar(b.app).ok
    assert ct.revertir(b.app).ok


def test_limpiar_cortado_a_la_mitad_y_revertir_deja_lo_antiguo(base):
    b = base
    en_la_0014(b, "0007")
    _raros(b, contraparte_nula=False)  # lo_antiguo (de P7) descifra la contraparte de cada documento
    antiguo = lo_antiguo(b)
    assert ct.ejecutar(b.app).ok and ct.verificar(b.app).ok
    original = ct._por_lotes
    llamadas = {"n": 0}

    def cortar(motor, t, pk, lote, trabajo, bloquear, condicion=None, tope=None):
        llamadas["n"] += 1
        if t.name == "asientos":  # usuarios, empresas, sincronizaciones y documentos ya quedaron limpios
            raise RuntimeError("corte inyectado en limpiar")
        return original(motor, t, pk, lote, trabajo, bloquear, condicion, tope)

    ct._por_lotes = cortar
    try:
        with pytest.raises(RuntimeError, match="corte inyectado"):
            ct.limpiar(b.app, lote=2)
    finally:
        ct._por_lotes = original
    rev = ct.revertir(b.app, lote=3)
    assert rev.ok, rev.lineas()
    # Lo que lee el programa antiguo vuelve idéntico (los textos v1 rehechos desde el sobre cambian de cifrado,
    # no de contenido: por eso se compara lo descifrado y no el texto)
    assert lo_antiguo(b) == antiguo
