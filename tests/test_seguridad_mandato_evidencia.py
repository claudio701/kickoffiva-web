"""Auditoría 21-11-2026, hallazgo A-02: entrar con la clave propia solo acredita que la empresa es de esa cuenta
si el SII entregó documentos de esa empresa. Un «éxito» vacío no habilita la clave del Mandatario Digital de Kickoff.

Con el cifrado total la marca que habilita esa clave vive dentro del sobre del estado (`verificado`); la columna en
claro `mandatario_verificado` solo sirve para buscar. Aquí se exigen las dos."""

from sqlalchemy import select

from app.db import sesion
from app.miva import sincronizar_sii as sync
from app.miva.conector_sii import ConectorSimulado
from app.modelos import Auditoria, Documento

from .test_sincronizacion_sii import P, RUT_EMPRESA, _estado, _guardar_clave, _sii, cuenta, sin_limites  # noqa: F401

VACIO = {(RUT_EMPRESA, P, "ventas"): None, (RUT_EMPRESA, P, "compras"): None}


def _mandatario(monkeypatch):
    monkeypatch.setenv("SII_MANDATARIO_RUT", "22.222.222-2")
    monkeypatch.setenv("SII_MANDATARIO_CLAVE", "ClaveDePruebaMandatario")


def _sin_verificar(empresa_id):
    est = _estado(empresa_id)
    assert est.mandatario_verificado is None and est.verificado is False and not sync.mandato_verificado(est)


def test_exito_sin_documentos_no_verifica_el_mandato(cuenta, monkeypatch):  # noqa: F811
    c, empresa_id = cuenta
    _mandatario(monkeypatch)
    _guardar_clave(c)
    vacio = ConectorSimulado(respuestas=VACIO)
    assert sync.sincronizar_empresa(empresa_id, vacio, periodos=[P]) == "ok"
    _sin_verificar(empresa_id)

    # avisa el mandato: sigue en «por verificar» y el Job no usa la clave del mandatario
    c.post("/api/sii/mandatario")
    assert c.get("/api/sii/estado").json()["mensaje"] == sync.MENSAJES["por_verificar"]
    sii = _sii()
    sync.sincronizar_empresa(empresa_id, sii, periodos=[P])
    assert "mandatario" not in {v for v, *_ in sii.llamadas}


def test_exito_sin_documentos_que_llega_tarde_tampoco_verifica(cuenta, monkeypatch):  # noqa: F811
    """La misma descarga vacía, pero mientras corre la persona avisa el mandato. Eso cambia lo pedido y el
    resultado se guarda como «reemplazado» (defecto 8): por ese camino tampoco se puede dar por verificada la
    empresa sin documentos, o bastaría con apretar «Ya lo autoricé» a tiempo para saltarse la evidencia."""
    c, empresa_id = cuenta
    _mandatario(monkeypatch)
    _guardar_clave(c)

    class VacioConAviso(ConectorSimulado):
        def descargar(self, cred, rut_empresa, periodo, libro):
            if not self.llamadas:
                assert c.post("/api/sii/mandatario").status_code == 200  # durante la primera descarga
            return super().descargar(cred, rut_empresa, periodo, libro)

    vacio = VacioConAviso(respuestas=VACIO)
    assert sync.sincronizar_empresa(empresa_id, vacio, periodos=[P]) == "pendiente"  # manda el pedido nuevo
    assert {v for v, *_ in vacio.llamadas} == {"clave"}
    _sin_verificar(empresa_id)
    with sesion() as s:  # el resultado sí llegó por el camino «reemplazado»
        eventos = [a.evento for a in s.scalars(select(Auditoria).where(Auditoria.evento.like("sii_sincronizacion%"))
                                               .order_by(Auditoria.id)) if a.detalle.get("empresa") == empresa_id]
    assert eventos == [sync.EVENTO_REEMPLAZADA]
    # la pasada siguiente no usa la clave del mandatario
    otro_vacio = ConectorSimulado(respuestas=VACIO)
    sync.sincronizar_empresa(empresa_id, otro_vacio, periodos=[P])
    assert otro_vacio.llamadas and "mandatario" not in {v for v, *_ in otro_vacio.llamadas}
    _sin_verificar(empresa_id)


def test_exito_con_documentos_si_verifica(cuenta, monkeypatch):  # noqa: F811
    c, empresa_id = cuenta
    _guardar_clave(c)  # RUT personal del representante (no el de la empresa), como en main
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    with sesion() as s:
        assert s.query(Documento).filter_by(empresa_id=empresa_id).count() > 0
    est = _estado(empresa_id)
    assert est.mandatario_verificado is not None and est.verificado is True and sync.mandato_verificado(est)


def test_archivo_igual_al_de_la_vez_anterior_no_cuenta_como_evidencia_nueva(cuenta, monkeypatch):  # noqa: F811
    """Kickoff retiró la verificación. Una pasada que no carga ningún documento (el archivo es el mismo de la última
    vez) no la repone. Tampoco una que sí cargue documentos con la clave propia: «verificar-mandato --quitar» es
    durable (H3) y solo un «verificar-mandato» explícito de soporte la devuelve."""
    from app import admin

    c, empresa_id = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    assert admin.verificar_mandato(empresa_id, quitar=True) is True
    _sin_verificar(empresa_id)
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"  # mismos archivos: 0 documentos cargados
    assert _estado(empresa_id).documentos == 0
    _sin_verificar(empresa_id)
