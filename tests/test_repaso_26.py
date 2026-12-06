import pytest
from app.miva import conector_sii as api
from tests.test_conector_api_documentado import CRED, _api


def test_vencimiento_tras_reservar_devuelve_marca_de_ritmo(monkeypatch):
    con, cli = _api(None)
    t = [0.0]
    monkeypatch.setattr(con, '_reloj', lambda: t[0])
    turno = con._esperar_turno
    def esperar(*args, **kwargs):
        marca = turno(*args, **kwargs)
        t[0] = 2.0
        return marca
    monkeypatch.setattr(con, '_esperar_turno', esperar)
    with pytest.raises(api.RcvAsincronoPendiente):
        con._enviar(con.url, CRED, limite=1.0)
    assert con._en_vuelo == 0
    assert con._marcas == []
    assert not cli.pedidos


def test_reparacion_no_espera_el_candado_pasado_el_plazo():
    import threading
    import time
    con, _ = _api(None)
    candado = threading.Lock()
    candado.acquire()
    con._sesion_candados[CRED.rut_usuario] = candado
    terminado = threading.Event()
    errores = []
    def ejecutar():
        try:
            con._reparar_sesion(con.url, CRED, 0, 0, None, con._reloj() + 0.1)
        except Exception as error:
            errores.append(error)
        finally:
            terminado.set()
    hilo = threading.Thread(target=ejecutar)
    hilo.start()
    try:
        assert terminado.wait(0.7)
        assert len(errores) == 1 and isinstance(errores[0], api.RcvAsincronoPendiente)
    finally:
        candado.release()
        hilo.join(2)
