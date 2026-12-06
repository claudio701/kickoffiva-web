"""Reglas del cifrador (diseño de cifrado total, secciones d y j.3, con las correcciones de la revisión).

Formato v2 con dato autenticado atado a tabla, columna, dueño y sello; llave por dueño (HKDF); relleno a largo
fijo; huellas por partes; rechazo de v1; autoprueba de llaves con fila testigo; y arranque: sin llaves buenas, con
llaves que no son las de la base, o en Cloud Run sin ENTORNO=produccion, el proceso no parte.
"""

import base64
import dataclasses
import datetime
import hashlib
import hmac
import inspect
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app import cifrado
from app.cifrado import Cifrador, cifrador
from app.config import config

RAIZ = Path(__file__).resolve().parents[1]
LLAVE_DATOS, LLAVE_HMAC = b"d" * 32, b"h" * 32  # las de tests/conftest.py
TABLA, COLUMNA, DUENO, SELLO = "documentos", "datos_cifrados", "e7", "Zx3_-AbCdEfGhIjKlMnOpQ"
DONDE = (TABLA, COLUMNA, DUENO, SELLO)
OBJ = {"rut": "11.111.111-1", "razon_social": "Ñandú & Cía. «ZZ»", "neto": 918273641, "lineas": [{"debe": 1, "haber": 0}]}
FORMATO = re.compile(r"v2\.([0-9a-f]{8})\.([A-Za-z0-9_-]+)")
SEP = "\x1f"


def b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _crudo(sobre: str) -> bytes:
    cuerpo = sobre.split(".", 2)[2]
    return base64.urlsafe_b64decode(cuerpo + "=" * (-len(cuerpo) % 4))


def _armar(sobre: str, crudo: bytes) -> str:
    version, llave, _ = sobre.split(".", 2)
    return f"{version}.{llave}.{base64.urlsafe_b64encode(crudo).decode().rstrip('=')}"


def _cfg(**cambios):
    return dataclasses.replace(config, **cambios)


def _llave_del_dueno(dueno: str, madre: bytes = LLAVE_DATOS) -> bytes:
    """La derivación del diseño, hecha a mano con la biblioteca: HKDF-SHA256, info = kiva2|<id de llave>|<dueño>."""
    id_llave = hashlib.sha256(b"kickoffiva-id-llave" + madre).hexdigest()[:8]
    info = b"kiva2|" + id_llave.encode() + b"|" + dueno.encode()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(madre)


def _aad(tabla=TABLA, columna=COLUMNA, dueno=DUENO, sello=SELLO) -> bytes:
    return SEP.join(("kiva2", tabla, columna, dueno, sello)).encode()


@pytest.fixture()
def otra_config(monkeypatch):
    """Cambia la configuración que ve el cifrador y obliga a cargar las llaves de nuevo; al terminar lo deshace."""
    def cambiar(**cambios):
        monkeypatch.setattr(cifrado, "config", _cfg(**cambios))
        cifrador.cache_clear()
    yield cambiar
    cifrador.cache_clear()


# ---------------------------------------------------------------- formato y nonce

def test_formato_v2_trae_el_id_de_la_llave():
    c = cifrador()
    sobre = c.sellar(OBJ, *DONDE)
    m = FORMATO.fullmatch(sobre)
    assert m, sobre
    assert m.group(1) == c.id_activa == hashlib.sha256(b"kickoffiva-id-llave" + LLAVE_DATOS).hexdigest()[:8]
    assert len(_crudo(sobre)) == 12 + 512 + 16  # nonce de 96 bits + contenido rellenado (mínimo 512) + etiqueta de 128 bits
    assert c.abrir(sobre, *DONDE) == OBJ
    assert not c.necesita_recifrar(sobre)
    for marca in ("11.111.111-1", "918273641", "andú"):  # nada legible en el sobre
        assert marca not in sobre


def test_es_aes_256_gcm_con_la_llave_del_dueno_y_el_dato_autenticado_del_diseno():
    # Se abre a mano con la biblioteca: llave derivada para el dueño, nonce = primeros 12 bytes,
    # AAD = kiva2 ␟ tabla ␟ columna ␟ dueño ␟ sello
    crudo = _crudo(cifrador().sellar(OBJ, *DONDE))
    claro = AESGCM(_llave_del_dueno(DUENO)).decrypt(crudo[:12], crudo[12:], _aad())
    assert json.loads(claro) == OBJ
    assert claro == json.dumps(OBJ, ensure_ascii=False, separators=(",", ":")).encode().ljust(512, b" ")  # relleno mínimo
    with pytest.raises(InvalidTag):  # el contexto antiguo «tabla.columna» ya no sirve
        AESGCM(_llave_del_dueno(DUENO)).decrypt(crudo[:12], crudo[12:], b"documentos.datos_cifrados")


def test_llave_por_dueno_derivada_de_la_llave_de_datos():
    c = cifrador()
    crudo = _crudo(c.sellar(OBJ, *DONDE))
    with pytest.raises(InvalidTag):  # la llave de datos, directa, no abre: cada dueño tiene la suya
        AESGCM(LLAVE_DATOS).decrypt(crudo[:12], crudo[12:], _aad())
    for otro in ("e8", "u7", "-", "e70"):  # la llave de otro dueño no abre ni presentando el dato autenticado correcto
        assert _llave_del_dueno(otro) != _llave_del_dueno(DUENO)
        with pytest.raises(InvalidTag):
            AESGCM(_llave_del_dueno(otro)).decrypt(crudo[:12], crudo[12:], _aad())
    # el id del formato sigue siendo el de la llave de datos, no el de la derivada
    assert c.sellar(OBJ, TABLA, COLUMNA, "e8", SELLO).split(".")[1] == c.sellar(OBJ, *DONDE).split(".")[1] == c.id_activa
    # dos tablas del mismo dueño comparten llave; las separa el dato autenticado
    crudo2 = _crudo(c.sellar(OBJ, "asientos", COLUMNA, DUENO, SELLO))
    assert json.loads(AESGCM(_llave_del_dueno(DUENO)).decrypt(crudo2[:12], crudo2[12:], _aad(tabla="asientos"))) == OBJ


def test_memoria_de_las_ultimas_1024_llaves_derivadas():
    c = Cifrador(config)
    assert c._derivada.cache_info().maxsize == 1024
    sobres = {n: c.sellar({"n": n}, TABLA, COLUMNA, f"e{n}", SELLO) for n in range(1, 1101)}
    assert c._derivada.cache_info().currsize == 1024  # no crece sin límite
    for n in (1, 2, 76, 77, 1100):  # los que salieron de la memoria se vuelven a derivar y abren igual
        assert c.abrir(sobres[n], TABLA, COLUMNA, f"e{n}", SELLO) == {"n": n}
    fallos = c._derivada.cache_info().misses
    c.sellar({}, TABLA, COLUMNA, "e1100", SELLO)
    assert c._derivada.cache_info().misses == fallos  # un dueño reciente no se deriva de nuevo


# ---------------------------------------------------------------- relleno

def _largo(obj) -> int:
    return len(cifrador().sellar(obj, *DONDE))


def test_el_largo_del_sobre_no_delata_el_monto():
    asiento = lambda monto: {"glosa": "Venta del mes", "lineas": [["1.1.01", monto, 0], ["4.1.01", 0, monto - monto * 19 // 119],
                                                                   ["2.1.05", 0, monto * 19 // 119]]}
    assert _largo(asiento(1190)) == _largo(asiento(119000000)) == _largo(asiento(999999999999))  # 4, 9 y 12 dígitos
    assert _largo({"neto": 1234}) == _largo({"neto": 123456789}) == _largo({})
    assert len(cifrador().sellar({"neto": 1234}, *DONDE)) == len(cifrador().sellar({"neto": 123456789}, TABLA, COLUMNA, "e8", SELLO))


# Revisión criptográfica, hallazgo 3: nunca menos de 512 (con 256, el tramo de una línea del RCV dependía de los
# dígitos del neto). Desde ahí, múltiplos de 256, y de 1.024 sobre 2.048.
@pytest.mark.parametrize("largo_json, largo_rellenado", [
    (2, 512), (255, 512), (256, 512), (257, 512), (511, 512), (512, 512), (513, 768), (1024, 1024), (1793, 2048),
    (2048, 2048), (2049, 3072), (3072, 3072), (3073, 4096), (10000, 10240),
])
def test_relleno_minimo_512_y_luego_multiplo_de_256_y_de_1024_sobre_2048(largo_json, largo_rellenado):
    obj = {"t": "x" * (largo_json - len('{"t":""}'))} if largo_json > 2 else {}
    assert len(json.dumps(obj, separators=(",", ":")).encode()) == largo_json
    sobre = cifrador().sellar(obj, *DONDE)
    assert len(_crudo(sobre)) == 12 + largo_rellenado + 16
    assert cifrador().abrir(sobre, *DONDE) == obj  # el relleno no cambia el contenido
    assert cifrado._rellenar(b"x" * largo_json) == b"x" * largo_json + b" " * (largo_rellenado - largo_json)


def test_relleno_cuenta_bytes_y_no_caracteres():
    obj = {"t": "ñ" * 260}  # 260 caracteres, 520 bytes en UTF-8: pasa del mínimo de 512 al bloque siguiente
    assert len(_crudo(cifrador().sellar(obj, *DONDE))) == 12 + 768 + 16
    assert cifrador().abrir(cifrador().sellar(obj, *DONDE), *DONDE) == obj


def test_100_000_sellados_seguidos_con_nonce_distinto():
    c = cifrador()
    nonces = set()
    for _ in range(100_000):
        nonces.add(_crudo(c.sellar({"n": 1}, *DONDE))[:12])
    assert len(nonces) == 100_000


def test_no_hay_cifrado_determinista():
    c = cifrador()
    assert c.sellar(OBJ, *DONDE) != c.sellar(OBJ, *DONDE)
    assert c.cifrar("x", "ctx") != c.cifrar("x", "ctx")


def test_sellar_exige_un_diccionario_y_json_valido():
    c = cifrador()
    for malo in (["lista"], "texto", None, 5):
        with pytest.raises(TypeError):
            c.sellar(malo, *DONDE)
    with pytest.raises(ValueError):
        c.sellar({"monto": float("nan")}, *DONDE)
    assert c.abrir(c.sellar({}, *DONDE), *DONDE) == {}


# ---------------------------------------------------------------- dato autenticado

@pytest.mark.parametrize("cambio", [
    {"tabla": "asientos"}, {"columna": "historial_cifrado"}, {"dueno": "e8"}, {"dueno": "u7"}, {"dueno": "-"},
    {"sello": "Zx3_-AbCdEfGhIjKlMnOpR"}, {"sello": "zx3_-AbCdEfGhIjKlMnOpQ"},
])
def test_un_sobre_no_abre_en_otra_tabla_columna_dueno_o_fila(cambio):
    c = cifrador()
    sobre = c.sellar(OBJ, *DONDE)
    donde = {"tabla": TABLA, "columna": COLUMNA, "dueno": DUENO, "sello": SELLO, **cambio}
    with pytest.raises(InvalidTag):
        c.abrir(sobre, **donde)


def test_un_sello_terminado_en_salto_de_linea_se_rechaza():
    # Con re.match y «$» pasaría; se valida con fullmatch
    c = cifrador()
    for donde in ((TABLA, COLUMNA, DUENO, SELLO + "\n"), (TABLA + "\n", COLUMNA, DUENO, SELLO),
                  (TABLA, COLUMNA + "\n", DUENO, SELLO), (TABLA, COLUMNA, DUENO + "\n", SELLO)):
        with pytest.raises(ValueError):
            c.sellar(OBJ, *donde)
        with pytest.raises(ValueError):
            c.abrir(c.sellar(OBJ, *DONDE), *donde)
    assert cifrado._COMPONENTE.fullmatch("abc\n") is None and cifrado._COMPONENTE.match("abc\n") is not None


def test_los_componentes_no_se_pueden_correr_de_lugar():
    # Sin separador validado, («ab», «c») y («a», «bc») darían el mismo dato autenticado
    c = cifrador()
    sobre = c.sellar(OBJ, "ab", "c", "-", "s")
    with pytest.raises(InvalidTag):
        c.abrir(sobre, "a", "bc", "-", "s")
    with pytest.raises(InvalidTag):
        c.abrir(sobre, "ab", "c.-", "-", "s")


MALOS = ["a" + SEP + "b", SEP, "", " ", "a b", "a|b", "a/b", "a\n", "\na", "ñandú", "a,b", "a;b", "a'b", "a\x00b",
         None, 7, b"bytes", ["a"]]


@pytest.mark.parametrize("posicion", range(4))
@pytest.mark.parametrize("malo", MALOS, ids=repr)
def test_componentes_con_separador_o_fuera_del_patron_se_rechazan(posicion, malo):
    c = cifrador()
    donde = list(DONDE)
    donde[posicion] = malo
    with pytest.raises(ValueError) as e:
        c.sellar(OBJ, *donde)
    if isinstance(malo, str) and len(malo) > 2:
        assert malo not in str(e.value)  # el error nombra el componente, no copia su valor
    with pytest.raises(ValueError):
        c.abrir(c.sellar(OBJ, *DONDE), *donde)


@pytest.mark.parametrize("dueno", ["e1", "e7", "u22", "u0", "-"])
def test_duenos_validos(dueno):
    c = cifrador()
    assert c.abrir(c.sellar(OBJ, TABLA, COLUMNA, dueno, SELLO), TABLA, COLUMNA, dueno, SELLO) == OBJ


@pytest.mark.parametrize("dueno", ["eNone", "uNone", "e", "u", "x5", "5", "e-1", "e01", "E5", "U5", "e5.1", "e5_", "--",
                                   "empresa5", "e5u6"])
def test_dueno_que_no_es_empresa_cuenta_ni_guion_se_rechaza(dueno):
    # «eNone» es lo que saldría al cifrar una fila que todavía no tiene su empresa asignada
    c = cifrador()
    with pytest.raises(ValueError, match="dueño"):
        c.sellar(OBJ, TABLA, COLUMNA, dueno, SELLO)
    with pytest.raises(ValueError, match="dueño"):
        c.abrir(c.sellar(OBJ, *DONDE), TABLA, COLUMNA, dueno, SELLO)


# ---------------------------------------------------------------- alteraciones

def test_un_bit_alterado_en_cualquier_parte_no_abre():
    c = cifrador()
    sobre = c.sellar({"neto": 918273641}, *DONDE)
    crudo = _crudo(sobre)
    assert c.abrir(_armar(sobre, crudo), *DONDE) == {"neto": 918273641}  # rearmar sin cambios sí abre
    for i in range(len(crudo)):  # nonce, texto cifrado y etiqueta
        for bit in range(8):
            alterado = bytearray(crudo)
            alterado[i] ^= 1 << bit
            with pytest.raises(InvalidTag):
                c.abrir(_armar(sobre, bytes(alterado)), *DONDE)


def test_un_caracter_cambiado_en_cualquier_posicion_no_abre():
    c = cifrador()
    sobre = c.sellar({"neto": 918273641}, *DONDE)
    for i, original in enumerate(sobre):
        for nuevo in ("A", "B", "-", "0", "f", "."):
            if nuevo == original:
                continue
            with pytest.raises((InvalidTag, ValueError)):
                c.abrir(sobre[:i] + nuevo + sobre[i + 1:], *DONDE)


@pytest.mark.parametrize("deformar", [
    lambda s: s[:-1], lambda s: s[:-20], lambda s: s + "A", lambda s: s + "=", lambda s: s + "\n", lambda s: " " + s,
    lambda s: s + ".x", lambda s: s.replace("v2.", "v3.", 1), lambda s: s.replace("v2.", "V2.", 1),
    lambda s: s.replace("v2.", "", 1), lambda s: "v2." + "0" * 8 + "." + s.split(".", 2)[2],
    lambda s: s.split(".", 2)[2], lambda s: "v2.." + s.split(".", 2)[2], lambda s: "v2." + s.split(".")[1] + ".",
    lambda s: "", lambda s: None, lambda s: s.encode(), lambda s: {"sobre": s},
    lambda s: s[:len(s) // 2] + "!" + s[len(s) // 2:], lambda s: s[:len(s) // 2] + "\n" + s[len(s) // 2:],
])
def test_texto_deformado_no_abre(deformar):
    c = cifrador()
    with pytest.raises((InvalidTag, ValueError)):
        c.abrir(deformar(c.sellar(OBJ, *DONDE)), *DONDE)


def test_base64_con_bits_sobrantes_se_rechaza():
    # Un mismo sobre no puede escribirse de dos maneras: el último carácter no admite bits de relleno distintos
    c = cifrador()
    for obj in ({"a": 1}, {"a": 12}, {"a": 123}):  # los tres largos posibles módulo 3
        sobre = c.sellar(obj, *DONDE)
        alfabeto = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
        abren = [x for x in alfabeto if _abre(c, sobre[:-1] + x)]
        assert abren == [sobre[-1]]


def _abre(c, sobre) -> bool:
    try:
        c.abrir(sobre, *DONDE)
        return True
    except (InvalidTag, ValueError):
        return False


def test_sobre_que_no_guarda_un_diccionario_se_rechaza():
    # Un valor v2 bien cifrado pero que no es un diccionario (no lo produce sellar) tampoco se acepta
    c = cifrador()
    nonce = os.urandom(12)
    ct = AESGCM(_llave_del_dueno(DUENO)).encrypt(nonce, b'["lista"]', _aad())
    sobre = f"v2.{c.id_activa}.{base64.urlsafe_b64encode(nonce + ct).decode().rstrip('=')}"
    with pytest.raises(ValueError, match="diccionario"):
        c.abrir(sobre, *DONDE)


# ---------------------------------------------------------------- v1

def test_abrir_nunca_acepta_v1():
    c = cifrador()
    assert list(inspect.signature(Cifrador.abrir).parameters) == ["self", "valor", "tabla", "columna", "dueno", "sello"]
    assert not hasattr(config, "cifrado_acepta_v1")  # no existe interruptor que lo vuelva a permitir
    antiguo = c.cifrar_json(OBJ, "usuarios.datos")
    assert antiguo.startswith("v1.")
    with pytest.raises(ValueError, match="v1"):
        c.abrir(antiguo, "usuarios", "datos_cifrados", "-", SELLO)
    with pytest.raises(TypeError):
        c.abrir(antiguo, "usuarios", "datos_cifrados", "-", SELLO, contexto_v1="usuarios.datos")
    assert c.descifrar_json(antiguo, "usuarios.datos") == OBJ  # la función antigua sigue leyendo lo antiguo (traspaso)


def test_la_variable_antigua_no_enciende_nada(monkeypatch):
    from app.config import Config

    monkeypatch.setenv("CIFRADO_ACEPTA_V1", "1")
    assert not hasattr(Config(), "cifrado_acepta_v1") and Config().validar() == []
    c = Cifrador(Config())
    with pytest.raises(ValueError, match="v1"):
        c.abrir(c.cifrar_json(OBJ, "usuarios.datos"), "usuarios", "datos_cifrados", "-", SELLO)


# ---------------------------------------------------------------- funciones antiguas, sin cambio

def test_funciones_antiguas_sin_cambio():
    c = cifrador()
    # un valor v1 armado a mano con la biblioteca (formato y dato autenticado de siempre) se sigue leyendo
    nonce = bytes(range(12))
    ct = AESGCM(LLAVE_DATOS).encrypt(nonce, "Ñandú".encode(), b"firmas.datos")
    antiguo = f"v1.{c.id_activa}.{base64.urlsafe_b64encode(nonce + ct).decode().rstrip('=')}"
    assert c.descifrar(antiguo, "firmas.datos") == "Ñandú"
    # y lo que escriben cifrar / cifrar_json sigue siendo v1 con el contexto como dato autenticado
    t = c.cifrar("Ñandú", "firmas.datos")
    assert re.fullmatch(r"v1\.[0-9a-f]{8}\.[A-Za-z0-9_-]+", t)
    crudo = _crudo(t)
    assert AESGCM(LLAVE_DATOS).decrypt(crudo[:12], crudo[12:], b"firmas.datos") == "Ñandú".encode()
    assert c.descifrar(t, "firmas.datos") == "Ñandú"
    j = c.cifrar_json(OBJ, "usuarios.datos")
    assert j.startswith("v1.") and c.descifrar_json(j, "usuarios.datos") == OBJ
    with pytest.raises(InvalidTag):
        c.descifrar_json(j, "empresas.datos")
    with pytest.raises(ValueError, match="Versión de cifrado desconocida"):  # no lee v2: eso es de abrir
        c.descifrar(c.sellar(OBJ, *DONDE), "documentos.datos_cifrados")
    assert c.necesita_recifrar(t) is False


def test_indice_sin_cambio():
    c = cifrador()
    esperado = hmac.new(LLAVE_HMAC, "email|persona@example.invalid".encode(), hashlib.sha256).hexdigest()
    assert c.indice("persona@example.invalid", "email") == esperado


# ---------------------------------------------------------------- huellas por partes

def test_indice_partes_es_hmac_sha256_con_la_llave_de_huellas():
    c = cifrador()
    mensaje = SEP.join(("documentos.particion", "7", "2026-11", "ventas")).encode()
    esperado = hmac.new(LLAVE_HMAC, mensaje, hashlib.sha256).hexdigest()
    h = c.indice_partes("documentos.particion", 7, "2026-11", "ventas")
    assert h == esperado and re.fullmatch(r"[0-9a-f]{64}", h)
    assert c.indice_partes("documentos.particion", "7", "2026-11", "ventas") == h  # el número y su texto dan lo mismo
    assert c.indice_partes("documentos.particion", 7, "2026-11", "ventas") == h  # estable: sirve para buscar
    assert h != hmac.new(LLAVE_DATOS, mensaje, hashlib.sha256).hexdigest()  # no usa la llave de datos
    assert h != hashlib.sha256(mensaje).hexdigest()  # ni SHA-256 solo


def test_indice_partes_distingue_empresa_contexto_y_orden():
    c = cifrador()
    base = c.indice_partes("documentos.particion", 7, "2026-11", "ventas")
    distintos = [
        c.indice_partes("documentos.particion", 8, "2026-11", "ventas"),  # otra empresa
        c.indice_partes("documentos.particion", 7, "2026-12", "ventas"),
        c.indice_partes("documentos.particion", 7, "2026-11", "compras"),
        c.indice_partes("asientos.periodo", 7, "2026-11", "ventas"),  # otro contexto
        c.indice_partes("documentos.particion", "2026-11", 7, "ventas"),  # otro orden
        c.indice_partes("documentos.particion", 7, "2026-11"),
        c.indice_partes("documentos.particion", 72, "026-11", "ventas"),  # las partes no se corren de lugar
        c.indice_partes("documentos.particion", 7, "2026-11ventas"),
        c.indice_partes("documentos.particion", 7, "2026-11", "ventas", ""),
        c.indice_partes("documentos.particion", 7, "2026-11", "None"),
        c.indice("7" + SEP + "2026-11" + SEP + "ventas", "documentos.particion"),  # la huella antigua es otra
    ]
    assert base not in distintos and len(set(distintos)) == len(distintos)


@pytest.mark.parametrize("contexto, partes", [
    ("documentos.particion", ("a" + SEP + "b",)), ("documentos.particion", (7, SEP)),
    ("documentos.particion", (None,)), ("documentos.particion", (7, None, "ventas")),
    ("documentos.particion", (type("ConSeparador", (), {"__str__": lambda self: "a" + SEP + "b"})(),)),
    ("documentos.particion", ()),
    ("documentos|particion", (7,)), ("documentos" + SEP + "particion", (7,)), ("", (7,)), (None, (7,)), (7, (7,)),
], ids=lambda x: None)
def test_indice_partes_rechaza_separador_y_vacios(contexto, partes):
    with pytest.raises(ValueError):
        cifrador().indice_partes(contexto, *partes)


def test_indice_partes_convierte_cada_parte_a_texto():
    c = cifrador()
    assert c.indice_partes("ctx", datetime.date(2026, 11, 21)) == c.indice_partes("ctx", "2026-11-21")
    assert c.indice_partes("ctx", 1.5, True) == c.indice_partes("ctx", "1.5", "True")
    assert c.indice_partes("ctx", 7) == c.indice_partes("ctx", "7") != c.indice_partes("ctx", "07")


# ---------------------------------------------------------------- rotación

def test_rotacion_el_id_de_llave_cambia_al_volver_a_sellar():
    antes = cifrador()
    sobre = antes.sellar(OBJ, *DONDE)
    nueva = b64(b"n" * 32)
    despues = Cifrador(_cfg(llave_datos=nueva, llaves_anteriores=[b64(LLAVE_DATOS)]))
    assert despues.id_activa != antes.id_activa
    assert despues.abrir(sobre, *DONDE) == OBJ  # la llave anterior sigue abriendo
    assert despues.necesita_recifrar(sobre)
    resellado = despues.sellar(despues.abrir(sobre, *DONDE), *DONDE)
    assert resellado.startswith(f"v2.{despues.id_activa}.") and not despues.necesita_recifrar(resellado)
    assert despues.indice_partes("ctx", 1) == antes.indice_partes("ctx", 1)  # las huellas no dependen de la llave de datos
    # sin la llave anterior configurada el sobre viejo no abre, y lo dice
    with pytest.raises(ValueError, match="llave que ya no está configurada"):
        Cifrador(_cfg(llave_datos=nueva)).abrir(sobre, *DONDE)
    with pytest.raises(ValueError, match="llave que ya no está configurada"):
        antes.abrir(resellado, *DONDE)


# ---------------------------------------------------------------- autoprueba

def test_autoprueba_pasa_con_llaves_buenas():
    assert cifrado.autoprueba() is None
    assert cifrador().autoprueba() is None


@pytest.mark.parametrize("cambios, mensaje", [
    ({"llave_datos": ""}, "Falta una llave"),
    ({"llave_hmac": ""}, "Falta una llave"),
    ({"llave_datos": b64(b"d" * 16)}, "32 bytes"),
    ({"llave_datos": b64(b"d" * 31)}, "32 bytes"),
    ({"llave_datos": b64(b"d" * 33)}, "32 bytes"),
    ({"llave_hmac": b64(b"h" * 24)}, "32 bytes"),
    ({"llave_hmac": b64(LLAVE_DATOS)}, "LLAVE_HMAC debe ser distinta"),
    ({"llaves_anteriores": [b64(LLAVE_HMAC)]}, "LLAVE_HMAC debe ser distinta"),
    ({"llaves_anteriores": [b64(b"x" * 8)]}, "32 bytes"),
])
def test_autoprueba_falla_sin_llave_con_largo_incorrecto_o_llaves_iguales(otra_config, cambios, mensaje):
    otra_config(**cambios)
    with pytest.raises(RuntimeError, match=mensaje):
        cifrado.autoprueba()
    with pytest.raises(RuntimeError, match=mensaje):  # y nada se guarda legible: sellar también lanza
        cifrador().sellar(OBJ, *DONDE)


def test_autoprueba_falla_si_kms_rechaza_la_llave(otra_config, monkeypatch):
    class Rechazo(Exception):
        pass

    def kms_rechaza(cfg, envuelta):
        raise Rechazo("permiso denegado")

    monkeypatch.setattr(cifrado, "_desenvolver_kms", kms_rechaza)
    otra_config(llaves_modo="kms", kms_llave="projects/p/locations/l/keyRings/k/cryptoKeys/datos")
    with pytest.raises(Rechazo):
        cifrado.autoprueba()


def test_autoprueba_falla_si_kms_devuelve_una_llave_mal_envuelta(otra_config, monkeypatch):
    monkeypatch.setattr(cifrado, "_desenvolver_kms", lambda cfg, envuelta: b"corta")
    otra_config(llaves_modo="kms", kms_llave="projects/p/locations/l/keyRings/k/cryptoKeys/datos")
    with pytest.raises(RuntimeError, match="32 bytes"):
        cifrado.autoprueba()


def test_autoprueba_detecta_un_cifrador_que_no_funciona(monkeypatch):
    c = Cifrador(config)
    monkeypatch.setattr(cifrado.os, "urandom", lambda n: b"\x00" * n)  # nonce repetido
    with pytest.raises(RuntimeError, match="Autoprueba de cifrado fallida"):
        c.autoprueba()
    monkeypatch.undo()
    monkeypatch.setattr(Cifrador, "abrir", lambda self, *a, **k: {"otra": "cosa"})  # abre cualquier cosa
    with pytest.raises(RuntimeError, match="Autoprueba de cifrado fallida"):
        c.autoprueba()
    monkeypatch.undo()
    monkeypatch.setattr(Cifrador, "indice_partes", lambda self, *a: "0" * 64)  # huella que no distingue
    with pytest.raises(RuntimeError, match="Autoprueba de cifrado fallida"):
        c.autoprueba()
    monkeypatch.undo()
    secreto = "ZZCANARIO-material-sensible"

    def falla(self, *a, **k):
        raise KeyError(secreto)

    monkeypatch.setattr(Cifrador, "sellar", falla)
    with pytest.raises(RuntimeError, match="Autoprueba de cifrado fallida") as e:
        c.autoprueba()
    assert secreto not in str(e.value) and e.value.__cause__ is None  # el error no arrastra el mensaje original


# ---------------------------------------------------------------- fila testigo: ¿son las llaves de esta base?

DDL_TESTIGO = ("CREATE TABLE llaves_testigo (id integer primary key, sello varchar(22), sobre text, "
               "huella varchar(64), creada timestamp)")
INSERTAR_TESTIGO = "INSERT INTO llaves_testigo (sello, sobre, huella) VALUES (:sello, :sobre, :huella)"


@pytest.fixture()
def base(tmp_path):
    """Base SQLite propia de la prueba (la tabla real la crea la migración 0014, que no es de este paquete)."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    motor = create_engine(f"sqlite:///{tmp_path}/testigo.db")

    class Base:
        url = str(motor.url)

        @staticmethod
        def sql(sentencia, **parametros):
            with motor.begin() as con:
                return con.execute(text(sentencia), parametros)

        @staticmethod
        def filas():
            with motor.connect() as con:
                return [tuple(f) for f in con.execute(text("SELECT sello, sobre, huella FROM llaves_testigo ORDER BY id"))]

        @staticmethod
        def autoprueba(c=None):
            with Session(motor) as sesion:
                return (c or cifrador()).autoprueba(sesion)

    yield Base
    motor.dispose()


def test_testigo_nuevo_trae_sello_sobre_y_huella():
    c = cifrador()
    t = cifrado.testigo_nuevo()
    assert set(t) == {"sello", "sobre", "huella"} and len(t["sello"]) == 22
    assert FORMATO.fullmatch(t["sobre"]) and re.fullmatch(r"[0-9a-f]{64}", t["huella"])
    assert c.abrir(t["sobre"], "llaves_testigo", "sobre", "-", t["sello"]) == {"testigo": "kickoffiva"}
    assert t["huella"] == c.indice_partes("llaves_testigo.huella", "kickoffiva")
    assert cifrado.testigo_nuevo()["sello"] != t["sello"]
    assert c.testigo(t["sello"])[1] == t["huella"]


def test_autoprueba_sin_tabla_testigo_avisa_y_sigue(base, caplog):
    with caplog.at_level(logging.WARNING, logger="kickoffiva"):
        assert base.autoprueba() is None
    assert "llaves_testigo todavía no existe" in caplog.text


def test_autoprueba_con_tabla_testigo_vacia_avisa_y_sigue(base, caplog):
    base.sql(DDL_TESTIGO)
    with caplog.at_level(logging.WARNING, logger="kickoffiva"):
        assert base.autoprueba() is None
    assert "llaves_testigo está vacía" in caplog.text


def test_autoprueba_con_las_llaves_de_la_base_pasa_y_no_escribe(base, caplog):
    base.sql(DDL_TESTIGO)
    base.sql(INSERTAR_TESTIGO, **cifrado.testigo_nuevo())
    antes = base.filas()
    with caplog.at_level(logging.WARNING, logger="kickoffiva"):
        assert base.autoprueba() is None
    assert caplog.text == "" and base.filas() == antes
    with caplog.at_level(logging.WARNING, logger="kickoffiva"):
        assert cifrado.autoprueba() is None  # sin sesión no mira la base
    assert caplog.text == ""


def test_autoprueba_con_otra_llave_de_huellas_no_pasa(base):
    # Una llave de huellas equivocada no tiene id que la delate: las búsquedas dejarían de calzar en silencio
    base.sql(DDL_TESTIGO)
    base.sql(INSERTAR_TESTIGO, **cifrado.testigo_nuevo())
    otra = Cifrador(_cfg(llave_hmac=b64(b"x" * 32)))
    assert otra.autoprueba() is None  # sola, pasa: sellar y abrir lo propio funciona con cualquier llave
    with pytest.raises(RuntimeError, match="la llave de huellas cargada no es la de esta base"):
        base.autoprueba(otra)


def test_autoprueba_con_otra_llave_de_datos_no_pasa(base):
    base.sql(DDL_TESTIGO)
    base.sql(INSERTAR_TESTIGO, **cifrado.testigo_nuevo())
    otra = Cifrador(_cfg(llave_datos=b64(b"n" * 32)))
    assert otra.autoprueba() is None
    with pytest.raises(RuntimeError, match="la llave de datos cargada no abre el sobre testigo"):
        base.autoprueba(otra)
    # rotación: con la llave anterior todavía configurada el testigo sigue abriendo
    assert base.autoprueba(Cifrador(_cfg(llave_datos=b64(b"n" * 32), llaves_anteriores=[b64(LLAVE_DATOS)]))) is None


@pytest.mark.parametrize("danar", [
    lambda t: dict(t, huella="0" * 64),
    lambda t: dict(t, huella=None),
    lambda t: dict(t, huella="ñ" * 64),
    lambda t: dict(t, sello="otro-sello"),
    lambda t: dict(t, sobre=None),
    lambda t: dict(t, sobre="texto legible"),
    lambda t: dict(t, sobre=t["sobre"][:-2] + ("AA" if not t["sobre"].endswith("AA") else "BB")),
    lambda t: dict(t, sobre=cifrador().cifrar_json({"testigo": "kickoffiva"}, "llaves_testigo.sobre")),  # v1
    lambda t: dict(t, sobre=cifrador().sellar({"otro": "contenido"}, "llaves_testigo", "sobre", "-", t["sello"])),
    lambda t: dict(t, sobre=cifrador().sellar({"testigo": "kickoffiva"}, "documentos", "sobre", "-", t["sello"])),
])
def test_autoprueba_con_fila_testigo_danada_no_pasa(base, danar):
    base.sql(DDL_TESTIGO)
    base.sql(INSERTAR_TESTIGO, **cifrado.testigo_nuevo())  # una buena no salva a la mala
    base.sql(INSERTAR_TESTIGO, **danar(cifrado.testigo_nuevo()))
    with pytest.raises(RuntimeError, match="Autoprueba de cifrado fallida"):
        base.autoprueba()


# ---------------------------------------------------------------- arranque del proceso

def _proceso(codigo: str, **entorno) -> subprocess.CompletedProcess:
    """Proceso nuevo con el entorno de pruebas (tests/conftest.py ya lo dejó en os.environ) más los cambios."""
    env = dict(os.environ, PYTHON_DOTENV_DISABLED="1", PYTHONIOENCODING="utf-8")
    for nombre in ("K_SERVICE", "CLOUD_RUN_JOB", "MANTENIMIENTO", "CARGAS_CLIENTE", "CLASIFICADOR_IA"):
        env.pop(nombre, None)
    for nombre, valor in entorno.items():
        if valor is None:
            env.pop(nombre, None)
        else:
            env[nombre] = valor
    return subprocess.run([sys.executable, "-B", "-c", codigo], cwd=RAIZ, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120, stdin=subprocess.DEVNULL)


WEB = "import app.main; print('ARRANCO')"


def test_la_web_arranca_con_llaves_buenas():
    r = _proceso(WEB)
    assert r.returncode == 0 and "ARRANCO" in r.stdout, r.stderr[-800:]


@pytest.mark.parametrize("entorno, mensaje", [
    ({"LLAVE_DATOS": None}, "Falta una llave de cifrado"),
    ({"LLAVE_DATOS": ""}, "Falta una llave de cifrado"),
    ({"LLAVE_HMAC": None}, "Falta una llave de cifrado"),
    ({"LLAVE_DATOS": b64(b"d" * 16)}, "Las llaves deben ser de 32 bytes"),
    ({"LLAVE_HMAC": b64(LLAVE_DATOS)}, "LLAVE_HMAC debe ser distinta de LLAVE_DATOS"),
    ({"K_SERVICE": "kickoffiva-web"}, "solo arranca con ENTORNO=produccion"),
    ({"K_SERVICE": "kickoffiva-web", "ENTORNO": None}, "solo arranca con ENTORNO=produccion"),
    ({"CLOUD_RUN_JOB": "kickoffiva-cifrar", "ENTORNO": "desarrollo"}, "solo arranca con ENTORNO=produccion"),
    ({"MANTENIMIENTO": "si"}, "MANTENIMIENTO solo admite 0 o 1"),
    ({"CARGAS_CLIENTE": "rcv,todo"}, "grupos desconocidos"),
], ids=lambda x: "+".join(f"{k}={'∅' if v is None else v[:12]}" for k, v in x.items()) if isinstance(x, dict) else None)
def test_la_web_no_arranca(entorno, mensaje):
    r = _proceso(WEB, **entorno)
    assert r.returncode != 0 and "ARRANCO" not in r.stdout
    assert mensaje in r.stderr, r.stderr[-800:]
    assert b64(LLAVE_DATOS) not in r.stderr and b64(LLAVE_HMAC) not in r.stderr  # el error no muestra llaves


@pytest.mark.parametrize("entorno", [{"K_SERVICE": "kickoffiva-web"}, {"CLOUD_RUN_JOB": "kickoffiva-sync-sii"}])
def test_un_trabajo_en_cloud_run_sin_entorno_de_produccion_no_parte(entorno):
    r = _proceso("from app.config import config; config.validar_trabajo(); print('ARRANCO')", **entorno)
    assert r.returncode != 0 and "ARRANCO" not in r.stdout
    assert "solo arranca con ENTORNO=produccion" in r.stderr, r.stderr[-800:]


TRABAJO = ("from app import cifrado; from app.config import config; from app.db import sesion\n"
           "config.validar_trabajo()\n"
           "with sesion() as s: cifrado.autoprueba(s)\n"
           "print('ARRANCO')")


def test_un_trabajo_sin_llave_no_parte():
    assert "ARRANCO" in _proceso(TRABAJO).stdout
    r = _proceso(TRABAJO, LLAVE_DATOS=None)
    assert r.returncode != 0 and "ARRANCO" not in r.stdout and "Falta una llave de cifrado" in r.stderr


def test_un_proceso_sin_llaves_valida_sin_exigirlas_y_no_llama_a_la_autoprueba():
    # El migrador no recibe llaves: valida su configuración con con_llaves=False y no toca el cifrador
    codigo = "from app.config import config; config.validar_trabajo(con_llaves=False); print('ARRANCO')"
    r = _proceso(codigo, LLAVE_DATOS=None, LLAVE_HMAC=None)
    assert r.returncode == 0 and "ARRANCO" in r.stdout, r.stderr[-800:]
    r = _proceso(codigo, LLAVE_DATOS=None, LLAVE_HMAC=None, CLOUD_RUN_JOB="kickoffiva-migrar")
    assert r.returncode != 0 and "solo arranca con ENTORNO=produccion" in r.stderr  # lo demás se sigue exigiendo


@pytest.mark.parametrize("codigo", [WEB, TRABAJO], ids=["web", "trabajo"])
def test_con_llaves_que_no_son_las_de_la_base_no_arranca(base, codigo):
    base.sql(DDL_TESTIGO)
    base.sql(INSERTAR_TESTIGO, **cifrado.testigo_nuevo())  # la base quedó marcada con las llaves de las pruebas
    r = _proceso(codigo, DATABASE_URL=base.url)
    assert r.returncode == 0 and "ARRANCO" in r.stdout, r.stderr[-800:]
    for entorno, mensaje in [({"LLAVE_HMAC": b64(b"x" * 32)}, "la llave de huellas cargada no es la de esta base"),
                             ({"LLAVE_DATOS": b64(b"n" * 32)}, "la llave de datos cargada no abre el sobre testigo")]:
        r = _proceso(codigo, DATABASE_URL=base.url, **entorno)
        assert r.returncode != 0 and "ARRANCO" not in r.stdout
        assert mensaje in r.stderr, r.stderr[-800:]
