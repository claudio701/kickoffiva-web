"""Etapa 1, tarea 0.4 (PLAN-BASE-SII-2026-11-26.md) y contratos 0.5 (PLAN-INTEGRACION-CODEX-ETAPA1-2026-11-28.md,
B.3): los nombres que comparten los lotes 1A y 1B, fijados antes de repartir el trabajo. Estas pruebas solo fijan el
contrato (nombre, tipo, forma); los usos los prueban los lotes."""

import copy
import hashlib
import pickle
import re

import pytest

from app.miva import conector_sii
from app.miva.conector_sii import (CONTEXTO_HUELLA_CREDENCIAL, DETALLE_HUELLA_CREDENCIAL, EVENTO_MANDATARIO_BLOQUEADO,
                                   VACIO_CONFIRMADO, ConectorApi, ConectorSimulado, Credencial, ProveedorSinCupo,
                                   RcvAsincronoPendiente, RcvSobreLimite, SiiNoDisponible, freno_402_429,
                                   huella_credencial, ritmo_por_minuto, simulado_permitido)

RUT_EMPRESA, P = "76086428-5", "2026-10"


# ---------------------------------------------------------------- VACIO_CONFIRMADO

def test_vacio_confirmado_es_un_centinela_unico_y_distinto_de_none():
    assert VACIO_CONFIRMADO is not None
    assert VACIO_CONFIRMADO != b"" and VACIO_CONFIRMADO != b"Nro;"
    # falso: el código que pregunta `if not contenido` lo trata como a None (no borra nada)
    assert not VACIO_CONFIRMADO
    # uno solo: crearlo de nuevo, copiarlo o serializarlo da el mismo objeto, para comparar siempre con `is`
    assert type(VACIO_CONFIRMADO)() is VACIO_CONFIRMADO
    assert copy.copy(VACIO_CONFIRMADO) is VACIO_CONFIRMADO
    assert copy.deepcopy({"x": VACIO_CONFIRMADO})["x"] is VACIO_CONFIRMADO
    assert pickle.loads(pickle.dumps(VACIO_CONFIRMADO)) is VACIO_CONFIRMADO
    assert repr(VACIO_CONFIRMADO) == "VACIO_CONFIRMADO"


def test_el_simulado_entrega_vacio_confirmado_tal_cual():
    """Las pruebas de los lotes arman el caso «el proveedor confirmó vacío» con el conector simulado."""
    con = ConectorSimulado(respuestas={(RUT_EMPRESA, P, "compras"): VACIO_CONFIRMADO})
    cred = Credencial("clave", "12345678-5", "x")
    assert con.descargar(cred, RUT_EMPRESA, P, "compras") is VACIO_CONFIRMADO
    assert con.descargar(cred, RUT_EMPRESA, P, "ventas") is None  # sin respuesta: sigue siendo None


# ---------------------------------------------------------------- RcvSobreLimite

def test_rcv_sobre_limite_es_un_sii_no_disponible_con_frase_fija():
    assert issubclass(RcvSobreLimite, SiiNoDisponible)
    assert not issubclass(RcvSobreLimite, ProveedorSinCupo)  # no es un 402/429: no entra en la espera del proveedor
    error = RcvSobreLimite()
    assert str(error) == RcvSobreLimite.MOTIVO == "RCV sobre 1.000 documentos: falta la consulta asíncrona"
    assert conector_sii.motivo_registrable(error) == RcvSobreLimite.MOTIVO
    # un texto ajeno no pasa al registro: solo el nombre de la clase
    assert conector_sii.motivo_registrable(RcvSobreLimite("76.086.428-5")) == "RcvSobreLimite"
    with pytest.raises(SiiNoDisponible):
        raise RcvSobreLimite()


# ---------------------------------------------------------------- evento sii_mandatario_bloqueado y su huella

def test_evento_del_mandatario_bloqueado_y_clave_de_su_detalle():
    assert EVENTO_MANDATARIO_BLOQUEADO == "sii_mandatario_bloqueado"
    assert re.fullmatch(r"[a-z0-9_]{1,40}", EVENTO_MANDATARIO_BLOQUEADO)  # la forma que exige detalle_auditoria
    assert DETALLE_HUELLA_CREDENCIAL == "credencial"


def test_huella_de_la_credencial_es_un_hmac_de_via_rut_y_clave():
    cred = Credencial("mandatario", "12345678-5", "Clave.Secreta-1")
    h = huella_credencial(cred)
    assert re.fullmatch(r"[0-9a-f]{64}", h)
    assert h == huella_credencial(Credencial("mandatario", "12345678-5", "Clave.Secreta-1"))  # estable
    # cambia si cambia cualquiera de los tres (una clave nueva del mandatario deja de coincidir con la marca)
    assert h != huella_credencial(Credencial("mandatario", "12345678-5", "Clave.Secreta-2"))
    assert h != huella_credencial(Credencial("mandatario", "11111111-1", "Clave.Secreta-1"))
    assert h != huella_credencial(Credencial("clave", "12345678-5", "Clave.Secreta-1"))
    # es el HMAC con LLAVE_HMAC de app/cifrado.py, no un hash sin llave
    from app.cifrado import cifrador

    texto = "mandatario|12345678-5|Clave.Secreta-1"
    assert h == cifrador().indice(texto, CONTEXTO_HUELLA_CREDENCIAL)
    assert h != hashlib.sha256(texto.encode()).hexdigest()


def test_huella_de_la_credencial_admite_cualquier_clave_y_rechaza_rut_con_barra():
    assert re.fullmatch(r"[0-9a-f]{64}", huella_credencial(Credencial("mandatario", "12345678-5", "a|b\x1fc")))
    with pytest.raises(ValueError) as error:
        huella_credencial(Credencial("mandatario", "1234|5678-5", "x"))
    assert "1234" not in str(error.value)  # el mensaje no lleva el valor


# ---------------------------------------------------------------- SII_RITMO_POR_MINUTO y SII_SIMULADO_PERMITIDO

def test_ritmo_por_minuto(monkeypatch):
    monkeypatch.delenv("SII_RITMO_POR_MINUTO", raising=False)
    assert ritmo_por_minuto() == conector_sii.RITMO_POR_MINUTO_POR_OMISION == 50
    for texto, valor in (("", 50), (" 30 ", 30), ("1", 1), ("60", 60)):
        monkeypatch.setenv("SII_RITMO_POR_MINUTO", texto)
        assert ritmo_por_minuto() == valor
    for malo in ("0", "61", "-5", "50.0", "treinta", "²", "1e2"):
        monkeypatch.setenv("SII_RITMO_POR_MINUTO", malo)
        with pytest.raises(RuntimeError, match="SII_RITMO_POR_MINUTO"):
            ritmo_por_minuto()


def test_simulado_permitido(monkeypatch):
    monkeypatch.delenv("SII_SIMULADO_PERMITIDO", raising=False)
    assert simulado_permitido() is False
    for texto, valor in (("", False), ("0", False), ("1", True), (" 1 ", True)):
        monkeypatch.setenv("SII_SIMULADO_PERMITIDO", texto)
        assert simulado_permitido() is valor
    for malo in ("si", "true", "on", "2"):
        monkeypatch.setenv("SII_SIMULADO_PERMITIDO", malo)
        with pytest.raises(RuntimeError, match="SII_SIMULADO_PERMITIDO"):
            simulado_permitido()


# ================================================================ contratos 0.5 (28-11-2026)

# ---------------------------------------------------------------- RcvAsincronoPendiente

def test_rcv_asincrono_pendiente_es_un_rcv_sobre_limite_con_frase_fija():
    assert issubclass(RcvAsincronoPendiente, RcvSobreLimite)  # 1A captura solo RcvSobreLimite (1A.4)
    assert not issubclass(RcvAsincronoPendiente, ProveedorSinCupo)
    error = RcvAsincronoPendiente()
    assert str(error) == RcvAsincronoPendiente.MOTIVO == "consulta asíncrona RCV sigue pendiente"
    assert RcvAsincronoPendiente.MOTIVO != RcvSobreLimite.MOTIVO
    assert conector_sii.motivo_registrable(error) == RcvAsincronoPendiente.MOTIVO
    assert conector_sii.motivo_registrable(RcvAsincronoPendiente("76.086.428-5")) == "RcvAsincronoPendiente"
    with pytest.raises(RcvSobreLimite):
        raise RcvAsincronoPendiente()


# ---------------------------------------------------------------- frase del adaptador y marcador {referencia}

def test_frase_fija_del_error_del_adaptador_asincrono():
    frase = "consulta asíncrona RCV con error del adaptador"
    assert frase in conector_sii._MOTIVOS_FIJOS
    assert conector_sii.motivo_registrable(SiiNoDisponible(frase)) == frase


def test_marcador_referencia_documentado_en_el_flujo_asincrono():
    doc = conector_sii.FlujoAsincronoRCV.__doc__
    assert "{referencia}" in doc and 'quote(referencia, safe="")' in doc
    assert "consultar(plantilla, referencia=" in doc


# ---------------------------------------------------------------- SII_FRENO_402_429

def test_freno_402_429(monkeypatch):
    monkeypatch.delenv("SII_FRENO_402_429", raising=False)
    assert freno_402_429() == conector_sii.FRENO_402_429_POR_OMISION == 8 == ConectorApi.FRENO_402_429
    for texto, valor in (("", 8), (" 4 ", 4), ("1", 1), ("8", 8)):
        monkeypatch.setenv("SII_FRENO_402_429", texto)
        assert freno_402_429() == valor
    for malo in ("0", "9", "10", "-1", "4.0", "cuatro", "²", "1e1"):
        monkeypatch.setenv("SII_FRENO_402_429", malo)
        with pytest.raises(RuntimeError, match="SII_FRENO_402_429"):
            freno_402_429()


def test_el_conector_toma_el_freno_del_entorno(monkeypatch):
    """ConectorApi(..., freno=None) lo lee de SII_FRENO_402_429 al crearse. Desde el arreglo C1 del lote 1B queda en
    el atributo de instancia FRENO_402_429 (como RITMO_POR_MINUTO), que es el que usa el freno; el de la clase sigue
    siendo el por omisión."""
    monkeypatch.delenv("SII_RITMO_POR_MINUTO", raising=False)
    monkeypatch.delenv("SII_FRENO_402_429", raising=False)

    def crear(**kw):
        return ConectorApi("https://proveedor.invalid/{libro}/{rut}/{periodo}/{tipo}", "token", cliente=object(), **kw)

    assert crear().FRENO_402_429 == 8
    monkeypatch.setenv("SII_FRENO_402_429", "4")
    assert crear().FRENO_402_429 == 4
    monkeypatch.setenv("SII_FRENO_402_429", "9")
    with pytest.raises(RuntimeError, match="SII_FRENO_402_429"):
        crear()
    assert crear(freno=3).FRENO_402_429 == 3  # con argumento no se lee el entorno
    assert ConectorApi.FRENO_402_429 == 8
    for malo in (0, 9, True, "4", 4.0):
        with pytest.raises(RuntimeError, match="freno"):
            crear(freno=malo)


# ---------------------------------------------------------------- clave «credencial» en la auditoría

def test_detalle_de_auditoria_admite_la_huella_solo_en_el_mandatario_bloqueado():
    from app.seguridad import detalle_auditoria

    h = huella_credencial(Credencial("mandatario", "12345678-5", "Clave.Secreta-1"))
    detalle = {DETALLE_HUELLA_CREDENCIAL: h}
    assert detalle_auditoria(EVENTO_MANDATARIO_BLOQUEADO, **detalle) == detalle
    malos = [("sii_sincronizacion", h), ("sii_mandatario_avisado", h), ("x", h),  # otro evento
             (EVENTO_MANDATARIO_BLOQUEADO, h.upper()), (EVENTO_MANDATARIO_BLOQUEADO, h[:-1]),
             (EVENTO_MANDATARIO_BLOQUEADO, h + "0"), (EVENTO_MANDATARIO_BLOQUEADO, "g" * 64),
             (EVENTO_MANDATARIO_BLOQUEADO, None), (EVENTO_MANDATARIO_BLOQUEADO, int(h[:8], 16))]
    for evento, valor in malos:
        with pytest.raises(ValueError) as error:
            detalle_auditoria(evento, **{DETALLE_HUELLA_CREDENCIAL: valor})
        assert h[:16] not in str(error.value) and h.upper()[:16] not in str(error.value)  # nombra la clave, no el valor
