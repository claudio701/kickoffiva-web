"""Contabilidad: asientos automáticos desde el RCV, partida doble y estados financieros."""

import uuid

import pytest

from app.miva import cuentas
from tests.test_miva import COMPRAS, VENTAS


@pytest.fixture()
def empresa(cliente, monkeypatch):
    from app.rutas import miva as rutas_miva
    rutas_miva._limite_registro._marcas.clear()
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    cliente.post("/api/auth/register", json={"nombre": "Conta", "email": f"c-{uuid.uuid4().hex[:6]}@example.com",
                                             "password": "clave-segura-1", "consentimiento": {"terminos": True}})
    cliente.post("/api/empresas", json={"nombre": "Pyme Contable", "rut": "76.086.428-5"})
    cliente.post("/api/rcv?periodo=2026-10", files={"archivo": ("v.csv", VENTAS.encode(), "text/csv")})
    cliente.post("/api/rcv?periodo=2026-10", files={"archivo": ("c.csv", COMPRAS.encode(), "text/csv")})
    return cliente


def test_asientos_y_balance_8_columnas(empresa):
    diario = empresa.get("/api/contabilidad/diario?periodo=2026-10").json()["asientos"]
    assert len(diario) == 4  # 3 ventas (una nota de crédito) + 1 compra
    for a in diario:
        assert sum(l["debe"] for l in a["lineas"]) == sum(l["haber"] for l in a["lineas"])
    nc = next(a for a in diario if "DTE 61" in a["glosa"])
    clientes = next(l for l in nc["lineas"] if l["codigo"] == "1.1.03")
    assert clientes["haber"] == 119_000 and clientes["debe"] == 0  # la nota de crédito se invierte

    b = empresa.get("/api/contabilidad/balance?desde=2026-10&hasta=2026-10").json()
    assert b["cuadra"] is True
    assert b["sumas"]["debe"] == b["sumas"]["haber"]
    ventas = next(c for c in b["cuentas"] if c["codigo"] == "4.1.01")
    assert ventas["ganancia"] == 1_400_000  # 1.000.000 + 500.000 − 100.000
    assert b["resultado"] == 1_400_000 - 2_000_000


def test_estados_financieros(empresa):
    r = empresa.get("/api/contabilidad/resultados?desde=2026-10&hasta=2026-10").json()
    assert r["ingresos"] == 1_400_000 and r["gastosOperacion"] == 2_000_000 and r["resultadoNeto"] == -600_000
    g = empresa.get("/api/contabilidad/balance-general?hasta=2026-12").json()
    assert g["cuadra"] is True
    assert g["activos"] == (1_190_000 + 595_000 - 119_000) + 380_000  # clientes + IVA crédito


def test_reclasificar_compra_y_asiento_manual(empresa):
    from sqlalchemy import select

    from app.db import sesion
    from app.modelos import Documento
    with sesion() as s:
        # `libro` va dentro del sobre: se busca por la empresa (columna en claro) y se compara en Python
        empresa_id = empresa.get("/api/empresa").json()["id"]
        doc_id = next(d.id for d in s.scalars(select(Documento).where(Documento.empresa_id == empresa_id)
                                              .order_by(Documento.id.desc())) if d.libro == "compras")
    assert empresa.put(f"/api/contabilidad/documentos/{doc_id}/cuenta", json={"cuenta": "5.2.03"}).status_code == 200
    b = empresa.get("/api/contabilidad/balance?desde=2026-10&hasta=2026-10").json()
    assert next(c for c in b["cuentas"] if c["codigo"] == "5.2.03")["perdida"] == 2_000_000
    assert empresa.put(f"/api/contabilidad/documentos/{doc_id}/cuenta", json={"cuenta": "2.1.01"}).status_code == 422

    ok = {"fecha": "2026-10-01", "glosa": "Aporte de capital",
          "lineas": [{"cuenta": "1.1.02", "debe": 5_000_000, "haber": 0}, {"cuenta": "3.1.01", "debe": 0, "haber": 5_000_000}]}
    assert empresa.post("/api/contabilidad/asientos", json=ok).status_code == 201
    malo = dict(ok, lineas=[{"cuenta": "1.1.02", "debe": 5_000_000, "haber": 0}, {"cuenta": "3.1.01", "debe": 0, "haber": 4_000_000}])
    r = empresa.post("/api/contabilidad/asientos", json=malo)
    assert r.status_code == 422 and "cuadran" in r.json()["error"]
    assert empresa.get("/api/contabilidad/balance-general?hasta=2026-10").json()["cuadra"] is True


def test_plan_de_cuentas(empresa):
    plan = empresa.get("/api/contabilidad/plan").json()["cuentas"]
    assert {"codigo": "2.1.02", "nombre": "IVA débito fiscal", "tipo": "pasivo"} in plan


# ---------------------------------------------------------------- directo, sin HTTP (cifrado total)

def _empresa_directa(s, tasa="0"):
    """Cuenta y empresa creadas por el modelo, sin rutas: el dueño existe antes de sellar a sus hijos."""
    from decimal import Decimal

    from app.cifrado import cifrador
    from app.modelos import Empresa, Usuario
    marca = uuid.uuid4().hex[:10]
    u = Usuario(email_hash=cifrador().indice(f"{marca}@example.com", "email"))
    u.sellar({"nombre": "Directa", "email": f"{marca}@example.com", "telefono": ""})
    s.add(u)
    s.flush()
    e = Empresa(usuario_id=u.id, rut_hash=cifrador().indice(marca, "rut_empresa"))
    e.sellar({"nombre": "Pyme Directa", "rut": "76086428-5", "tasa_ppm": str(Decimal(tasa))})
    s.add(e)
    s.flush()
    return e.id


def _asientos(s, empresa_id):
    from sqlalchemy import select

    from app.modelos import Asiento
    return list(s.scalars(select(Asiento).where(Asiento.empresa_id == empresa_id).order_by(Asiento.id)))


def test_directo_cargar_asientos_cierre_y_rehacer_sin_duplicar():
    from sqlalchemy import func, select

    from app import contabilidad
    from app.db import sesion
    from app.miva import carga, cierre, rcv
    from app.modelos import Asiento, Documento
    with sesion() as s:
        eid = _empresa_directa(s, "1.5")
        libro_v, ventas = rcv.leer(VENTAS.encode())
        libro_c, compras = rcv.leer(COMPRAS.encode())
        assert (libro_v, libro_c) == ("ventas", "compras")
        assert carga.cargar(s, eid, "2026-10", "ventas", ventas, origen="sii") == 3
        assert carga.cargar(s, eid, "2026-10", "compras", compras, origen="sii") == 1
    # cierre: débito 190.000 + 95.000 − 19.000 = 266.000; crédito 380.000; PPM 1,5 % de 1.400.000
    c = cierre.calcular(eid, "2026-10")
    assert (c["documentos"], c["debitoFiscal"], c["creditoFiscal"]) == (4, 266_000, 380_000)
    assert (c["ivaAPagar"], c["creditoArrastrable"], c["ppm"], c["totalAPagar"]) == (0, 114_000, 21_000, 21_000)
    # reajustado (antes 114.000): 114.000 / 72.440 = 1,57 UTM; 1,57 × 72.802 = 114.299,14 → 114.299
    assert cierre.calcular(eid, "2026-11")["remanenteAnterior"] == 114_299
    with sesion() as s:
        antes = _asientos(s, eid)
        assert len(antes) == 4 and {a.origen for a in antes} == {"rcv"} and {a.periodo for a in antes} == {"2026-10"}
        assert all(a.periodo_hash == contabilidad.huella_periodo(eid, "2026-10") for a in antes)
        grupos = {a.grupo_hash for a in antes}
        assert grupos == {contabilidad.huella_grupo(eid, "2026-10", "rcv", "ventas"),
                          contabilidad.huella_grupo(eid, "2026-10", "rcv", "compras")}
        nc = next(a for a in antes if "DTE 61" in a.glosa)
        assert ["1.1.03", 0, 119_000] in nc.lineas  # la nota de crédito se invierte
        # un asiento por documento, numerados en el orden de los documentos (el diario ordena por fecha y número)
        assert [a.documento_id for a in antes] == sorted(a.documento_id for a in antes) and all(a.id for a in antes)
        assert len({a.documento_id for a in antes}) == 4
        for a in antes:
            assert sum(d for _, d, _ in a.lineas) == sum(h for _, _, h in a.lineas)
            assert contabilidad._lineas(a) == [tuple(l) for l in a.lineas]
        docs_antes = sorted(s.scalars(select(Documento.id).where(Documento.empresa_id == eid)))
        b1 = contabilidad.balance_ocho_columnas(s, eid, "2026-10", "2026-10")
        diario1 = contabilidad.libro_diario(s, eid, "2026-10")

        # borrar un grupo y rehacerlo: no quedan asientos repetidos y los números son los mismos
        contabilidad.borrar_grupo(s, eid, "2026-10", "rcv", "ventas")
        s.flush()
        assert s.scalar(select(func.count()).select_from(Asiento).where(Asiento.empresa_id == eid)) == 1
        assert contabilidad.asientos_desde_documentos(s, eid, "2026-10", "ventas") == 3
        assert contabilidad.asientos_desde_documentos(s, eid, "2026-10", "ventas") == 3  # dos veces: sigue sin duplicar
        assert contabilidad.asientos_desde_documentos(s, eid, "2026-10", "compras") == 1
        assert s.scalar(select(func.count()).select_from(Asiento).where(Asiento.empresa_id == eid)) == 4
        b2 = contabilidad.balance_ocho_columnas(s, eid, "2026-10", "2026-10")
        assert b2 == b1 and b2["cuadra"] is True and b2["resultado"] == 1_400_000 - 2_000_000
        diario2 = contabilidad.libro_diario(s, eid, "2026-10")
        sin_id = lambda d: [{k: v for k, v in a.items() if k != "id"} for a in d]  # noqa: E731
        assert sorted(sin_id(diario2), key=lambda a: a["glosa"]) == sorted(sin_id(diario1), key=lambda a: a["glosa"])

        # volver a cargar el mismo libro: mismos documentos (mismo número interno), sin duplicar nada
        assert carga.cargar(s, eid, "2026-10", "ventas", ventas, origen="sii") == 3
        assert sorted(s.scalars(select(Documento.id).where(Documento.empresa_id == eid))) == docs_antes
        assert s.scalar(select(func.count()).select_from(Asiento).where(Asiento.empresa_id == eid)) == 4
        # un documento cambia de monto y otro desaparece: se reemplaza solo lo que cambió
        cambiadas = [ventas[0], rcv.Linea(**{**ventas[1].__dict__, "neto": 600_000, "iva": 114_000, "total": 714_000})]
        assert carga.cargar(s, eid, "2026-10", "ventas", cambiadas, origen="sii") == 2
        ahora = sorted(s.scalars(select(Documento.id).where(Documento.empresa_id == eid)))
        assert len(ahora) == 3 and len(set(ahora) & set(docs_antes)) == 2  # 1 venta igual + la compra
        assert s.scalar(select(func.count()).select_from(Asiento).where(Asiento.empresa_id == eid)) == 3
    c = cierre.calcular(eid, "2026-10")
    assert (c["documentos"], c["debitoFiscal"], c["creditoFiscal"]) == (3, 190_000 + 114_000, 380_000)


def test_directo_una_empresa_no_ve_ni_borra_lo_de_otra():
    from sqlalchemy import func, select

    from app import contabilidad
    from app.db import sesion
    from app.miva import carga, cierre, rcv
    from app.modelos import Asiento
    with sesion() as s:
        a, b = _empresa_directa(s), _empresa_directa(s)
        ventas = rcv.leer(VENTAS.encode())[1]
        carga.cargar(s, a, "2026-10", "ventas", ventas)
        carga.cargar(s, b, "2026-10", "ventas", ventas[:1])
        assert contabilidad.huella_periodo(a, "2026-10") != contabilidad.huella_periodo(b, "2026-10")
        assert carga.huella_particion(a, "2026-10", "ventas") != carga.huella_particion(b, "2026-10", "ventas")
        contabilidad.borrar_grupo(s, a, "2026-10", "rcv", "ventas")
        cuenta = lambda e: s.scalar(select(func.count()).select_from(Asiento).where(Asiento.empresa_id == e))  # noqa: E731
        assert (cuenta(a), cuenta(b)) == (0, 1)
        assert contabilidad.libro_diario(s, a, "2026-10") == [] and len(contabilidad.libro_diario(s, b, "2026-10")) == 1
    assert cierre.calcular(a, "2026-10")["debitoFiscal"] == 266_000
    assert cierre.calcular(b, "2026-10")["debitoFiscal"] == 190_000


def _consultas(tabla: str):
    """Cuenta las sentencias SELECT sobre `tabla` mientras dura el bloque."""
    from contextlib import contextmanager

    from sqlalchemy import event

    from app.db import motor

    @contextmanager
    def contar():
        vistas = []

        def antes(conexion, cursor, sentencia, parametros, contexto, muchos):
            if sentencia.lstrip().upper().startswith("SELECT") and f"FROM {tabla}" in sentencia:
                vistas.append(sentencia)

        event.listen(motor(), "before_cursor_execute", antes)
        try:
            yield vistas
        finally:
            event.remove(motor(), "before_cursor_execute", antes)

    return contar()


def test_directo_cierre_con_remanente_de_24_meses_en_una_sola_consulta():
    """j.4: remanente arrastrado (sin ventana, reajustado), notas de crédito y PPM dan lo calculado a mano; c.2: una
    consulta para todos los meses."""
    from datetime import date

    from app.db import sesion
    from app.miva import carga, cierre
    from app.miva.rcv import Linea

    def linea(tipo, folio, neto, fecha):
        signo = -1 if tipo == 61 else 1
        return Linea(tipo, str(folio), fecha, "76086428-5", "Contraparte SpA", 0, signo * neto, signo * neto * 19 // 100,
                     signo * (neto + neto * 19 // 100))

    with sesion() as s:
        eid = _empresa_directa(s, "0.25")
        # 2024-10 (24 meses antes de 2026-10): compra de 1.000.000 -> crédito 190.000, sin ventas: remanente 190.000
        carga.cargar(s, eid, "2024-10", "compras", [linea(33, 1, 1_000_000, date(2024, 10, 3))], origen="sii")
        # 2024-09 (25 meses antes): ya no hay ventana de 24 meses, cuenta (antes quedaba fuera)
        carga.cargar(s, eid, "2024-09", "compras", [linea(33, 2, 9_000_000, date(2024, 9, 3))], origen="sii")
        # 2025-06: venta de 500.000 -> débito 95.000; consume parte del remanente: queda 95.000
        carga.cargar(s, eid, "2025-06", "ventas", [linea(33, 10, 500_000, date(2025, 6, 9))], origen="sii")
        # 2026-09: venta de 200.000 y nota de crédito de 100.000 -> débito 19.000; remanente 76.000
        carga.cargar(s, eid, "2026-09", "ventas", [linea(33, 11, 200_000, date(2026, 9, 1)),
                                                    linea(61, 3, 100_000, date(2026, 9, 2))], origen="sii")
        # 2026-10: venta de 1.000.000 (débito 190.000) y compra de 300.000 (crédito 57.000)
        carga.cargar(s, eid, "2026-10", "ventas", [linea(33, 12, 1_000_000, date(2026, 10, 5))], origen="sii")
        carga.cargar(s, eid, "2026-10", "compras", [linea(33, 4, 300_000, date(2026, 10, 6))], origen="sii")
    with _consultas("documentos") as vistas:
        c = cierre.calcular(eid, "2026-10")
    assert len(vistas) == 1, vistas  # todos los meses de una vez
    # Sin ventana y con reajuste en UTM cada mes (antes: 76.000, IVA a pagar 57.000, sin crédito arrastrable, total
    # 59.500). Detalle mes a mes: tests/test_cierre_remanente.py::_a_mano con estos movimientos.
    # 2024-09 1.710.000 → 2024-10 25,69 UTM × 66.628 = 1.711.673 + 190.000 = 1.901.673 → … → 2025-06 1.967.062 −
    # 95.000 = 1.872.062 → … → 2026-09 1.959.621 − 19.000 = 1.940.621 → 2026-10 1.940.621 / 72.151 = 26,90 UTM;
    # 26,90 × 72.440 = 1.948.636
    assert c["remanenteAnterior"] == 1_948_636
    assert (c["debitoFiscal"], c["creditoFiscal"], c["documentos"]) == (190_000, 57_000, 2)
    assert c["ivaAPagar"] == 0 and c["creditoArrastrable"] == 1_948_636 - 190_000 + 57_000 == 1_815_636
    assert c["ppm"] == 2_500 and c["totalAPagar"] == 2_500  # 0,25 % de 1.000.000
    sept = cierre.calcular(eid, "2026-09")
    # antes: 1.710.000 + 190.000 − 95.000 = 1.805.000 sin reajuste; ahora 1.947.942 / 71.721 = 27,16 UTM;
    # 27,16 × 72.151 = 1.959.621,16 → 1.959.621
    assert sept["remanenteAnterior"] == 1_959_621 and sept["creditoArrastrable"] == 1_959_621 - 19_000
    assert sept["ppm"] == 250  # 0,25 % de (200.000 − 100.000)


def test_directo_rango_largo_lee_todo_y_filtra_por_el_periodo_de_adentro():
    """Corrección 3: sobre 60 meses no se arma la lista IN; el resultado es el mismo."""
    from datetime import date

    from app import contabilidad
    from app.db import sesion
    with sesion() as s:
        eid = _empresa_directa(s)
        plan = contabilidad.asegurar_plan(s, eid)
        for fecha, monto in ((date(2019, 1, 15), 100), (date(2022, 6, 1), 20), (date(2026, 10, 1), 3)):
            contabilidad.crear_asiento(s, eid, fecha, "Aporte", [(plan["1.1.02"], monto, 0), (plan["3.1.01"], 0, monto)], "manual")
        assert contabilidad._meses("2026-01", "2026-12") == [f"2026-{m:02d}" for m in range(1, 13)]
        assert len(contabilidad._meses("2021-11", "2026-10")) == 60 and contabilidad._meses("2021-10", "2026-10") is None
        assert contabilidad._meses("0000-00", "2026-10") is None and contabilidad._meses("2026-10", "2026-09") == []
        banco = lambda d, h: {f.codigo: f.debe for f in contabilidad._movimientos(s, eid, d, h)}.get("1.1.02", 0)  # noqa: E731
        with _consultas("asientos") as vistas:
            assert banco("2019-01", "2026-10") == 123  # 94 meses: todos los asientos, sin IN
        assert len(vistas) == 1 and " IN " not in vistas[0]
        with _consultas("asientos") as vistas:
            assert banco("2022-01", "2026-10") == 23  # 58 meses: por huella
        assert len(vistas) == 1 and " IN " in vistas[0]
        assert banco("2019-02", "2026-09") == 20  # rango largo: los extremos quedan fuera por el período de adentro
        assert banco("2026-10", "2026-10") == 3 and banco("2026-11", "2026-12") == 0
        assert contabilidad.balance_general(s, eid, "2022-06")["activos"] == 120
        assert contabilidad.balance_general(s, eid, "2026-10")["cuadra"] is True


def test_directo_asiento_descuadrado_o_con_cuenta_inexistente(caplog):
    """j.4 y corrección 4: crear_asiento rechaza lo que no cuadra o nombra una cuenta ajena al plan; al leer, una
    línea con cuenta inexistente no se omite: lanza y deja registro crítico sin montos."""
    import logging

    from datetime import date

    from sqlalchemy import delete

    from app import contabilidad
    from app.db import sesion
    from app.modelos import Asiento, AsientoDescuadrado, Cuenta
    assert contabilidad.AsientoDescuadrado is AsientoDescuadrado  # una sola clase en todo el sistema
    with sesion() as s:
        eid = _empresa_directa(s)
        plan = contabilidad.asegurar_plan(s, eid)
        assert plan["1.1.02"] == "1.1.02" and len(plan) == len(contabilidad.PLAN_BASE)
        hoy = date(2026, 10, 1)
        with pytest.raises(AsientoDescuadrado, match="cuadran"):
            contabilidad.crear_asiento(s, eid, hoy, "Malo", [("1.1.02", 5, 0), ("3.1.01", 0, 4)], "manual")
        with pytest.raises(AsientoDescuadrado, match="montos"):
            contabilidad.crear_asiento(s, eid, hoy, "Vacío", [("1.1.02", 0, 0)], "manual")
        with pytest.raises(AsientoDescuadrado, match="plan"):
            contabilidad.crear_asiento(s, eid, hoy, "Otra", [("9.9.99", 5, 0), ("3.1.01", 0, 5)], "manual")
        a = contabilidad.crear_asiento(s, eid, hoy, "Aporte 7777777", [("1.1.02", 7_777_777, 0), ("3.1.01", 0, 7_777_777)], "manual")
        assert a.lineas == [["1.1.02", 7_777_777, 0], ["3.1.01", 0, 7_777_777]] and a.periodo == "2026-10"
        with pytest.raises(AsientoDescuadrado):  # ni asignando las líneas por fuera de crear_asiento
            a.lineas = [["1.1.02", 1, 0], ["3.1.01", 0, 2]]
            s.flush()
        s.rollback()
    with sesion() as s:
        eid = _empresa_directa(s)
        contabilidad.asegurar_plan(s, eid)
        contabilidad.crear_asiento(s, eid, hoy, "Aporte 7777777", [("1.1.02", 7_777_777, 0), ("3.1.01", 0, 7_777_777)], "manual")
        assert contabilidad.balance_general(s, eid, "2026-10")["activos"] == 7_777_777
        # la cuenta desaparece de `cuentas` (por fuera del programa): el asiento ya no se puede leer a medias
        s.execute(delete(Cuenta).where(Cuenta.empresa_id == eid, Cuenta.codigo == "3.1.01"))
        with caplog.at_level(logging.CRITICAL, logger="kickoffiva.contabilidad"):
            for leer in (lambda: contabilidad.balance_general(s, eid, "2026-10"),
                         lambda: contabilidad.libro_diario(s, eid, "2026-10"),
                         lambda: contabilidad._lineas(s.query(Asiento).filter(Asiento.empresa_id == eid).one())):
                with pytest.raises(AsientoDescuadrado):
                    leer()
        criticos = [r.getMessage() for r in caplog.records if r.levelno == logging.CRITICAL]
        assert len(criticos) == 3 and all("cuenta_inexistente" in m and f"empresa {eid}" in m for m in criticos)
        assert not any("7777777" in m or "Aporte" in m for m in criticos)  # sin montos ni glosa
        s.rollback()


def test_directo_da_lo_mismo_con_un_asiento_de_remuneraciones():
    """j.4: con un juego fijo (ventas con nota de crédito, una compra y el asiento de sueldos del mes), los cuatro
    reportes entregan los valores calculados a mano; rehacer el asiento de sueldos tres veces deja uno solo."""
    from datetime import date

    from sqlalchemy import func, select

    from app import contabilidad
    from app.db import sesion
    from app.miva import carga, rcv
    from app.modelos import Asiento
    with sesion() as s:
        eid = _empresa_directa(s)
        carga.cargar(s, eid, "2026-10", "ventas", rcv.leer(VENTAS.encode())[1], origen="sii")
        carga.cargar(s, eid, "2026-10", "compras", rcv.leer(COMPRAS.encode())[1], origen="sii")
        plan = contabilidad.asegurar_plan(s, eid)
        # sueldos del mes: 800.000 de remuneraciones + 40.000 de leyes sociales del empleador
        sueldos = [(plan["5.2.02"], 800_000, 0), (plan["5.2.07"], 40_000, 0),
                   (plan["2.1.05"], 0, 640_000), (plan["2.1.06"], 0, 20_000), (plan["2.1.07"], 0, 180_000)]
        for _ in range(3):  # como lo hace remuneraciones.asiento_del_mes: borra su grupo y lo vuelve a crear
            contabilidad.borrar_grupo(s, eid, "2026-10", "remu")
            contabilidad.crear_asiento(s, eid, date(2026, 10, 31), "Remuneraciones 2026-10", sueldos, "remu")
        todos = list(s.scalars(select(Asiento).where(Asiento.empresa_id == eid,
                                                     Asiento.periodo_hash == contabilidad.huella_periodo(eid, "2026-10"))))
        assert sorted(a.origen for a in todos) == ["rcv"] * 4 + ["remu"]
        remu = next(a for a in todos if a.origen == "remu")
        assert remu.grupo_hash == contabilidad.huella_grupo(eid, "2026-10", "remu", "-") and remu.documento_id is None
        # rehacer un libro del RCV no toca el asiento de sueldos, ni al revés
        contabilidad.asientos_desde_documentos(s, eid, "2026-10", "ventas")
        assert s.scalar(select(func.count()).select_from(Asiento).where(Asiento.empresa_id == eid)) == 5

        b = contabilidad.balance_ocho_columnas(s, eid, "2026-10", "2026-10")
        por = {c["codigo"]: c for c in b["cuentas"]}
        assert [c["codigo"] for c in b["cuentas"]] == sorted(por) == [
            "1.1.03", "1.1.04", "2.1.01", "2.1.02", "2.1.05", "2.1.06", "2.1.07", "4.1.01", "5.2.01", "5.2.02", "5.2.07"]
        # clientes: debe 1.190.000 + 595.000, haber 119.000 (nota de crédito) -> saldo deudor 1.666.000
        assert (por["1.1.03"]["debe"], por["1.1.03"]["haber"], por["1.1.03"]["activo"]) == (1_785_000, 119_000, 1_666_000)
        assert por["1.1.03"]["cuenta"] == "Clientes" and por["1.1.04"]["activo"] == 380_000
        assert por["2.1.01"]["pasivo"] == 2_380_000 and por["2.1.02"]["pasivo"] == 266_000  # 190.000 + 95.000 − 19.000
        assert (por["2.1.05"]["pasivo"], por["2.1.06"]["pasivo"], por["2.1.07"]["pasivo"]) == (640_000, 20_000, 180_000)
        assert por["4.1.01"]["ganancia"] == 1_400_000 and por["5.2.01"]["perdida"] == 2_000_000
        assert por["5.2.02"]["perdida"] == 800_000 and por["5.2.07"]["perdida"] == 40_000
        # sumas: debe = haber = 1.785.000 + 380.000 + 19.000 (NC en IVA débito) + 100.000 (NC en ventas) + 2.000.000 + 840.000
        assert b["sumas"]["debe"] == b["sumas"]["haber"] == 5_124_000
        assert b["sumas"]["activo"] == 2_046_000 and b["sumas"]["pasivo"] == 3_486_000
        assert b["resultado"] == 1_400_000 - 2_840_000 == b["sumas"]["activo"] - b["sumas"]["pasivo"] and b["cuadra"] is True

        r = contabilidad.estado_resultados(s, eid, "2026-10", "2026-10")
        assert r == {"desde": "2026-10", "hasta": "2026-10", "ingresos": 1_400_000, "costoVentas": 0,
                     "margenBruto": 1_400_000, "gastosOperacion": 2_840_000, "otrosResultados": 0,
                     "resultadoAntesImpuesto": -1_440_000, "impuestoRenta": 0, "resultadoNeto": -1_440_000}
        assert contabilidad.estado_resultados(s, eid, "2026-11", "2026-12")["resultadoNeto"] == 0

        g = contabilidad.balance_general(s, eid, "2026-12")
        assert (g["activos"], g["pasivos"], g["patrimonio"], g["resultadoEjercicio"]) == (2_046_000, 3_486_000, 0, -1_440_000)
        assert g["cuadra"] is True and {"codigo": "2.1.05", "cuenta": "Remuneraciones por pagar", "tipo": "pasivo",
                                        "saldo": -640_000} in g["detalle"]
        assert contabilidad.balance_general(s, eid, "2026-09")["activos"] == 0  # antes del mes no hay nada

        d = contabilidad.libro_diario(s, eid, "2026-10")
        assert [(a["fecha"], a["glosa"], a["origen"], a["estado"]) for a in d] == [
            ("2026-10-03", "Venta DTE 33 N° 101", "rcv", "confirmado"),
            ("2026-10-05", "Compra DTE 33 N° 900", "rcv", "confirmado"),
            ("2026-10-10", "Venta DTE 33 N° 102", "rcv", "confirmado"),
            ("2026-10-15", "Venta DTE 61 N° 5", "rcv", "confirmado"),
            ("2026-10-31", "Remuneraciones 2026-10", "remu", "confirmado")]
        assert d[0]["lineas"] == [{"codigo": "1.1.03", "cuenta": "Clientes", "debe": 1_190_000, "haber": 0},
                                  {"codigo": "4.1.01", "cuenta": "Ventas", "debe": 0, "haber": 1_000_000},
                                  {"codigo": "2.1.02", "cuenta": "IVA débito fiscal", "debe": 0, "haber": 190_000}]
        assert d[3]["lineas"] == [{"codigo": "1.1.03", "cuenta": "Clientes", "debe": 0, "haber": 119_000},
                                  {"codigo": "4.1.01", "cuenta": "Ventas", "debe": 100_000, "haber": 0},
                                  {"codigo": "2.1.02", "cuenta": "IVA débito fiscal", "debe": 19_000, "haber": 0}]
        assert d[4]["lineas"][0] == {"codigo": "5.2.02", "cuenta": "Remuneraciones", "debe": 800_000, "haber": 0}
        assert contabilidad.libro_diario(s, eid, "2026-11") == []


def test_directo_en_la_base_no_queda_nada_legible_de_asientos_ni_cuentas():
    from datetime import date

    from sqlalchemy import text

    from app import contabilidad, sobre
    from app.db import sesion
    with sesion() as s:
        eid = _empresa_directa(s)
        plan = contabilidad.asegurar_plan(s, eid)
        contabilidad.crear_asiento(s, eid, date(2026, 10, 1), "Glosa Reservada", [(plan["1.1.02"], 918_273_641, 0),
                                                                                   (plan["3.1.01"], 0, 918_273_641)], "manual")
        s.flush()
        asiento = s.execute(text("SELECT * FROM asientos WHERE empresa_id = :e"), {"e": eid}).mappings().one()
        cuentas_ = s.execute(text("SELECT * FROM cuentas WHERE empresa_id = :e"), {"e": eid}).mappings().all()
        tablas = {f[0] for f in s.execute(text("SELECT name FROM sqlite_master WHERE type = 'table'"))} \
            if s.get_bind().dialect.name == "sqlite" else set()
    assert set(asiento) == {"id", "empresa_id", "documento_id", "sello", "version", "periodo_hash", "grupo_hash",
                            "datos_cifrados", "creado"}
    assert sobre.FORMATO_SOBRE.fullmatch(asiento["datos_cifrados"])
    crudo = repr(dict(asiento)) + repr([dict(c) for c in cuentas_])
    for marca in ("Glosa", "Reservada", "918273641", "2026-10", "manual", "Banco", "Capital", "Clientes"):
        assert marca not in crudo
    assert set(cuentas_[0]) == {"id", "empresa_id", "codigo", "tipo", "sello", "version", "nombre_cifrado"}
    assert len(cuentas_) == len(contabilidad.PLAN_BASE) and "lineas_asiento" not in tablas


def test_directo_rendimiento_cierre_con_7500_documentos_en_25_meses():
    """j.7: 300 documentos al mes durante 25 meses; el cierre (que abre los 7.500 sobres) queda bajo 1 segundo."""
    import time
    from datetime import date

    from sqlalchemy import delete

    from app.db import sesion
    from app.miva import carga, cierre
    from app.modelos import Documento
    meses = ["2026-10"]
    for _ in range(24):
        meses.append(cierre._anterior(meses[-1]))
    with sesion() as s:
        eid = _empresa_directa(s, "0.25")
        for periodo in meses:  # documentos sin sus asientos: aquí se mide solo el cierre
            for libro, n in (("ventas", 200), ("compras", 100)):
                particion = carga.huella_particion(eid, periodo, libro)
                s.add_all(Documento(empresa_id=eid, origen="sii", particion_hash=particion, periodo=periodo, libro=libro,
                                    tipo_dte=33, folio=str(i), fecha=date(int(periodo[:4]), int(periodo[5:]), 1 + i % 28),
                                    rut="76086428-5", razon_social="Contraparte de Rendimiento SpA", exento=0,
                                    neto=1_000_000, iva=190_000, total=1_190_000) for i in range(n))
            s.flush()
    try:
        with sesion() as s, _consultas("documentos") as vistas:
            sumas = cierre._sumas_periodos(s, eid, meses)
        assert len(vistas) == 1 and sum(x["documentos"] for x in sumas.values()) == 7_500  # los 25 meses, de una vez
        tiempos = []
        for _ in range(3):
            t0 = time.perf_counter()
            c = cierre.calcular(eid, "2026-10")
            tiempos.append(time.perf_counter() - t0)
    finally:
        with sesion() as s:  # 7.500 filas no se quedan en la base compartida de las pruebas
            s.execute(delete(Documento).where(Documento.empresa_id == eid))
    # cada mes: débito 200 × 190.000 = 38.000.000; crédito 100 × 190.000 = 19.000.000; nunca hay remanente
    assert (c["documentos"], c["debitoFiscal"], c["creditoFiscal"], c["remanenteAnterior"]) == (300, 38_000_000, 19_000_000, 0)
    assert c["ivaAPagar"] == 19_000_000 and c["ppm"] == 500_000  # 0,25 % de 200.000.000
    assert min(tiempos) < 1.0, tiempos
