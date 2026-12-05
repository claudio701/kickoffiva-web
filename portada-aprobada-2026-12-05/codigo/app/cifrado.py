"""Cifrado de datos personales con cifrado de sobre (envelope encryption).

- Los datos se cifran con AES-256-GCM usando una llave de datos (DEK).
- En producción la DEK se guarda *envuelta* por Cloud KMS (Secret Manager tiene solo la versión cifrada).
  Al arrancar, la cuenta de servicio de Cloud Run pide a KMS que la desenvuelva; nadie más tiene ese permiso.
- Cada texto cifrado lleva el id de la llave que lo cifró, así se pueden rotar llaves sin perder datos
  (LLAVES_DATOS_ANTERIORES) y re-cifrar después con `python -m app.admin recifrar`.
- Formato vigente «v2» (sellar / abrir): el dato autenticado (AAD) ata cada sobre a su tabla, su columna, su
  dueño (empresa o cuenta) y el sello al azar de su fila. Un sobre copiado a otra columna, tabla, empresa,
  cuenta o fila no abre. Además cada dueño se cifra con su propia llave, derivada de la llave de datos con
  HKDF-SHA256 (así el tope de cifrados por llave corre por dueño y no por toda la base), y el contenido se
  rellena a largos fijos para que el tamaño del sobre no deje ver el orden de magnitud de los montos.
- Formato antiguo «v1» (cifrar / descifrar): el dato autenticado es solo un "contexto", por ejemplo
  "firmas.datos". Queda únicamente para que el traspaso lea lo antiguo con descifrar / descifrar_json.
  `abrir` nunca acepta v1: un valor antiguo no está atado a ninguna fila y se podría reinyectar desde un respaldo.
- Para buscar sin guardar el dato en claro (RUT repetido, IP, período) se usa un HMAC con una llave aparte.
- Nada se guarda legible por falta de llave: sin llave, cifrador() lanza y la transacción se deshace.
- La autoprueba de arranque comprueba además, contra la fila de `llaves_testigo`, que las llaves cargadas sean
  las de esta base (una versión equivocada del secreto pasaría cualquier prueba que solo selle y abra).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
from functools import lru_cache

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .config import Config, config

VERSION = "v1"  # formato antiguo: lo escriben cifrar / cifrar_json
VERSION_2 = "v2"  # formato vigente: lo escribe sellar
SEPARADOR = "\x1f"  # separador de unidades (␟): no puede venir dentro de ningún componente
PREFIJO_AAD = "kiva2"
LARGO_NONCE = 12  # 96 bits al azar por cada sellado
LARGO_ETIQUETA = 16
# Relleno: el JSON se completa con espacios hasta el siguiente múltiplo de 256 bytes (de 1.024 si pasa de 2.048), y
# nunca a menos de 512: una línea del RCV mide entre ~220 y ~330 bytes y con 256 el tramo dependía de los montos
BLOQUE_RELLENO, BLOQUE_RELLENO_GRANDE, UMBRAL_RELLENO_GRANDE, RELLENO_MINIMO = 256, 1024, 2048, 512
DERIVADAS_EN_MEMORIA = 1024  # llaves por dueño que se conservan en memoria (las últimas usadas)
# Fila testigo (tabla llaves_testigo): un sobre y una huella de textos fijos, para reconocer las llaves de esta base
TESTIGO_TABLA, TESTIGO_COLUMNA, TESTIGO_DUENO = "llaves_testigo", "sobre", "-"
TESTIGO_CONTENIDO = {"testigo": "kickoffiva"}
TESTIGO_CONTEXTO, TESTIGO_TEXTO = "llaves_testigo.huella", "kickoffiva"

_COMPONENTE = re.compile(r"[A-Za-z0-9_.-]+")  # siempre con fullmatch: «$» dejaría pasar un salto de línea final
_DUENO = re.compile(r"-|[eu](?:0|[1-9][0-9]*)")  # "-" | e<empresa_id> | u<usuario_id>
_SOBRE_V2 = re.compile(r"v2\.([0-9a-f]{8})\.([A-Za-z0-9_-]+)")
_HUELLA = re.compile(r"[0-9a-f]{64}")


def _b64d(s: str) -> bytes:
    return base64.b64decode(s + "=" * (-len(s) % 4))


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _b64ud(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _desenvolver_kms(cfg: Config, envuelta_b64: str) -> bytes:
    from google.cloud import kms  # import tardío: en desarrollo no hace falta la librería configurada

    cliente = kms.KeyManagementServiceClient()
    r = cliente.decrypt(request={"name": cfg.kms_llave, "ciphertext": _b64d(envuelta_b64)})
    return r.plaintext


def _llave(cfg: Config, valor_b64: str) -> bytes:
    if not valor_b64:
        raise RuntimeError("Falta una llave de cifrado (LLAVE_DATOS / LLAVE_HMAC).")
    llave = _desenvolver_kms(cfg, valor_b64) if cfg.llaves_modo == "kms" else _b64d(valor_b64)
    if len(llave) != 32:
        raise RuntimeError("Las llaves deben ser de 32 bytes (256 bits).")
    return llave


def _id_llave(llave: bytes) -> str:
    return hashlib.sha256(b"kickoffiva-id-llave" + llave).hexdigest()[:8]


def _dato_autenticado(tabla: str, columna: str, dueno: str, sello: str) -> bytes:
    """kiva2 ␟ tabla ␟ columna ␟ dueño ␟ sello. Cada componente se valida antes de usarse: así ninguno puede
    traer el separador ni hacerse pasar por otro. El mensaje de error nombra el componente, nunca su valor."""
    for nombre, valor in (("tabla", tabla), ("columna", columna), ("dueño", dueno), ("sello", sello)):
        if not isinstance(valor, str) or _COMPONENTE.fullmatch(valor) is None:
            raise ValueError(f"Dato autenticado inválido: {nombre} debe ser texto de letras, números, «_», «.» o «-».")
    if _DUENO.fullmatch(dueno) is None:
        raise ValueError("Dato autenticado inválido: el dueño debe ser «e<empresa_id>», «u<usuario_id>» o «-».")
    return SEPARADOR.join((PREFIJO_AAD, tabla, columna, dueno, sello)).encode("ascii")


def _rellenar(claro: bytes) -> bytes:
    """Espacios al final hasta el siguiente múltiplo del bloque; json.loads los ignora al abrir."""
    bloque = BLOQUE_RELLENO_GRANDE if len(claro) > UMBRAL_RELLENO_GRANDE else BLOQUE_RELLENO
    return claro + b" " * max(RELLENO_MINIMO - len(claro), -len(claro) % bloque)


class Cifrador:
    def __init__(self, cfg: Config):
        activa = _llave(cfg, cfg.llave_datos)
        self._activa = _id_llave(activa)
        self._llaves = {self._activa: AESGCM(activa)}  # formato v1: la llave de datos, directa
        self._madres = {self._activa: activa}  # formato v2: de cada una se derivan las llaves por dueño
        for anterior in cfg.llaves_anteriores:
            k = _llave(cfg, anterior)
            self._llaves.setdefault(_id_llave(k), AESGCM(k))
            self._madres.setdefault(_id_llave(k), k)
        self._hmac = _llave(cfg, cfg.llave_hmac)
        # Separación de llaves: la de huellas no puede ser ninguna de las de datos (vigente o anteriores)
        if any(hmac.compare_digest(self._hmac, k) for k in self._madres.values()):
            raise RuntimeError("LLAVE_HMAC debe ser distinta de LLAVE_DATOS.")
        self._derivada = lru_cache(maxsize=DERIVADAS_EN_MEMORIA)(self._derivar)

    def _derivar(self, id_llave: str, dueno: str) -> AESGCM:
        """Llave del dueño: HKDF-SHA256 de la llave de datos con info = kiva2|<id de llave>|<dueño>."""
        info = b"kiva2|" + id_llave.encode("ascii") + b"|" + dueno.encode("ascii")
        return AESGCM(HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(self._madres[id_llave]))

    @property
    def id_activa(self) -> str:
        return self._activa

    def cifrar(self, texto: str, contexto: str) -> str:
        nonce = os.urandom(12)
        ct = self._llaves[self._activa].encrypt(nonce, texto.encode("utf-8"), contexto.encode())
        return f"{VERSION}.{self._activa}.{_b64u(nonce + ct)}"

    def descifrar(self, token: str, contexto: str) -> str:
        version, id_llave, cuerpo = token.split(".", 2)
        if version != VERSION:
            raise ValueError("Versión de cifrado desconocida")
        aes = self._llaves.get(id_llave)
        if aes is None:
            raise ValueError("El dato está cifrado con una llave que ya no está configurada")
        crudo = _b64ud(cuerpo)
        return aes.decrypt(crudo[:12], crudo[12:], contexto.encode()).decode("utf-8")

    def cifrar_json(self, obj: dict, contexto: str) -> str:
        return self.cifrar(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), contexto)

    def descifrar_json(self, token: str, contexto: str) -> dict:
        return json.loads(self.descifrar(token, contexto))

    def necesita_recifrar(self, token: str) -> bool:
        return token.split(".", 2)[1] != self._activa

    def indice(self, texto: str, contexto: str) -> str:
        """HMAC-SHA256 para buscar o deduplicar sin guardar el dato en claro."""
        return hmac.new(self._hmac, f"{contexto}|{texto}".encode("utf-8"), hashlib.sha256).hexdigest()

    # ---------------------------------------------------------------- formato v2

    def sellar(self, obj: dict, tabla: str, columna: str, dueno: str, sello: str) -> str:
        """Cifra un diccionario como sobre «v2.<id de llave>.<base64url(nonce + cifrado + etiqueta)>» con
        AES-256-GCM, un nonce nuevo de 96 bits al azar y la llave del dueño (derivada de la llave de datos; el id
        del formato es el de la llave de datos). El JSON se rellena con espacios hasta un largo fijo. El dato
        autenticado ata el sobre a tabla, columna, dueño («e<empresa_id>», «u<usuario_id>» o «-») y sello de la
        fila. Lanza ValueError si un componente no cumple el formato (se rechaza antes de cifrar) y TypeError si
        `obj` no es un diccionario."""
        if not isinstance(obj, dict):
            raise TypeError("sellar recibe un diccionario.")
        aad = _dato_autenticado(tabla, columna, dueno, sello)
        claro = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        nonce = os.urandom(LARGO_NONCE)
        ct = self._derivada(self._activa, dueno).encrypt(nonce, _rellenar(claro), aad)
        return f"{VERSION_2}.{self._activa}.{_b64u(nonce + ct)}"

    def abrir(self, valor: str, tabla: str, columna: str, dueno: str, sello: str) -> dict:
        """Abre un sobre v2 y devuelve su diccionario. Si el sobre no corresponde a esa tabla, columna, dueño y
        sello, o fue alterado, lanza cryptography.exceptions.InvalidTag. Si el texto no tiene el formato exacto
        (incluido un base64 no canónico), la llave ya no está configurada o un componente es inválido, ValueError.
        Un valor «v1» se rechaza siempre con ValueError: lo antiguo solo lo lee el traspaso con descifrar_json."""
        aad = _dato_autenticado(tabla, columna, dueno, sello)
        if isinstance(valor, str) and valor.startswith(VERSION + "."):
            raise ValueError("Sobre en formato antiguo (v1) rechazado: abrir solo acepta v2.")
        m = _SOBRE_V2.fullmatch(valor) if isinstance(valor, str) else None
        if m is None:
            raise ValueError("Formato de sobre desconocido.")
        if m.group(1) not in self._madres:
            raise ValueError("El dato está cifrado con una llave que ya no está configurada")
        crudo = _b64ud(m.group(2))
        # Un solo texto por sobre: se rechaza el base64 con bits sobrantes y lo que no alcanza para nonce y etiqueta
        if len(crudo) < LARGO_NONCE + LARGO_ETIQUETA or _b64u(crudo) != m.group(2):
            raise ValueError("Formato de sobre desconocido.")
        claro = self._derivada(m.group(1), dueno).decrypt(crudo[:LARGO_NONCE], crudo[LARGO_NONCE:], aad)
        obj = json.loads(claro.decode("utf-8"))
        if not isinstance(obj, dict):
            raise ValueError("El sobre no contiene un diccionario.")
        return obj

    def indice_partes(self, contexto: str, *partes) -> str:
        """Huella por partes: HMAC-SHA256(llave de huellas, contexto ␟ parte1 ␟ parte2 …), en hexadecimal.
        El contexto es una constante del código (sin «|» ni el separador). Cada parte se convierte a texto (por
        ejemplo empresa, período, libro) y se rechaza si trae el separador, para que dos listas distintas de
        partes nunca den el mismo mensaje. None se rechaza en vez de huellarse como el texto «None»: es lo que
        llegaría de una fila que todavía no tiene su empresa asignada."""
        if not isinstance(contexto, str) or not contexto or "|" in contexto or SEPARADOR in contexto:
            raise ValueError("Contexto de huella inválido: texto fijo, sin «|» ni el separador.")
        if not partes:
            raise ValueError("La huella por partes necesita al menos una parte.")
        textos = [contexto]
        for parte in partes:
            if parte is None:
                raise ValueError("Parte de huella inválida: viene vacía (None).")
            texto = str(parte)
            if SEPARADOR in texto:
                raise ValueError("Parte de huella inválida: trae el separador.")
            textos.append(texto)
        return hmac.new(self._hmac, SEPARADOR.join(textos).encode("utf-8"), hashlib.sha256).hexdigest()

    # ---------------------------------------------------------------- autoprueba y fila testigo

    def testigo(self, sello: str) -> tuple[str, str]:
        """Sobre y huella de la fila testigo para ese sello, con las llaves cargadas (para llenar o rehacer la
        fila de `llaves_testigo`: columnas sello, sobre y huella)."""
        sobre = self.sellar(TESTIGO_CONTENIDO, TESTIGO_TABLA, TESTIGO_COLUMNA, TESTIGO_DUENO, sello)
        return sobre, self.indice_partes(TESTIGO_CONTEXTO, TESTIGO_TEXTO)

    def autoprueba(self, sesion=None) -> None:
        """Comprueba, con las llaves ya cargadas, que el cifrador funciona de punta a punta: sella y abre un valor
        de prueba, exige que no abra con otro sello ni alterado, y calcula una huella. Con una sesión de base de
        datos comprueba además que las llaves sean las de esta base: el sobre de cada fila de `llaves_testigo`
        tiene que abrir y su huella tiene que calzar. Lanza RuntimeError si algo falla. Si la tabla todavía no
        existe, o está vacía en una base sin sobres v2 en `usuarios`, deja un aviso y sigue; vacía con sobres v2,
        lanza (revisión criptográfica, hallazgo 7). No escribe en la base."""
        tabla, columna, dueno, sello = "autoprueba", "valor", "-", "autoprueba-1"
        prueba = {"autoprueba": "kickoffiva", "n": 1}
        try:
            sobre = self.sellar(prueba, tabla, columna, dueno, sello)
            otro = self.sellar(prueba, tabla, columna, dueno, sello)
            if not sobre.startswith(f"{VERSION_2}.{self._activa}.") or sobre == otro:
                raise RuntimeError("el sobre no trae el formato esperado o el nonce se repitió")
            if self.abrir(sobre, tabla, columna, dueno, sello) != prueba:
                raise RuntimeError("el sobre no devolvió lo que se selló")
            alterado = sobre[:-1] + ("A" if sobre[-1] != "A" else "B")
            for valor, otro_sello in ((sobre, "autoprueba-2"), (alterado, sello)):
                try:
                    self.abrir(valor, tabla, columna, dueno, otro_sello)
                except (InvalidTag, ValueError):
                    continue
                raise RuntimeError("un sobre abrió con otro sello o alterado")
            huella = self.indice_partes("autoprueba", "a", 1)
            if (_HUELLA.fullmatch(huella) is None
                    or not hmac.compare_digest(huella, self.indice_partes("autoprueba", "a", 1))
                    or hmac.compare_digest(huella, self.indice_partes("autoprueba", "a", 2))):
                raise RuntimeError("la huella no es estable o no distingue sus partes")
        except RuntimeError as e:
            raise RuntimeError(f"Autoprueba de cifrado fallida: {e}.") from None
        except Exception as e:  # nunca se copia el mensaje original: podría traer material sensible
            raise RuntimeError(f"Autoprueba de cifrado fallida ({type(e).__name__}).") from None
        if sesion is not None:
            self._comprobar_testigo(sesion)

    def _comprobar_testigo(self, sesion) -> None:
        from sqlalchemy import inspect, text  # import tardío: el cifrador no depende de la base

        registro = logging.getLogger("kickoffiva")
        if not inspect(sesion.connection()).has_table(TESTIGO_TABLA):
            registro.warning("Autoprueba: la tabla llaves_testigo todavía no existe; no se comprobó que las llaves "
                             "cargadas sean las de esta base.")
            return
        filas = sesion.execute(text("SELECT sello, sobre, huella FROM llaves_testigo ORDER BY id")).all()
        if not filas and inspect(sesion.connection()).has_table("usuarios") and sesion.execute(
                text("SELECT 1 FROM usuarios WHERE datos_cifrados LIKE 'v2.%' LIMIT 1")).first():
            # Ya hay sobres v2 y nada con qué reconocer las llaves: con otra llave de huellas nada calzaría y se
            # duplicarían cuentas y documentos en silencio. «cifrado-total ejecutar» llena el testigo ANTES de sellar.
            raise RuntimeError("Autoprueba de cifrado fallida: la base ya tiene sobres v2 pero llaves_testigo está "
                               "vacía; no se puede comprobar que las llaves cargadas sean las de esta base. Corre "
                               "«python -m app.admin cifrado-total ejecutar»: comprueba las llaves contra los datos "
                               "guardados y crea la fila testigo.")
        if not filas:
            registro.warning("Autoprueba: la tabla llaves_testigo está vacía; no se comprobó que las llaves cargadas "
                             "sean las de esta base (la llena «cifrado-total ejecutar»).")
            return
        esperada = self.indice_partes(TESTIGO_CONTEXTO, TESTIGO_TEXTO).encode()
        for sello, sobre, huella in filas:
            try:
                contenido = self.abrir(sobre, TESTIGO_TABLA, TESTIGO_COLUMNA, TESTIGO_DUENO, sello)
            except (InvalidTag, ValueError):
                contenido = None
            if contenido != TESTIGO_CONTENIDO:
                raise RuntimeError("Autoprueba de cifrado fallida: la llave de datos cargada no abre el sobre testigo "
                                   "de esta base (¿versión equivocada del secreto LLAVE_DATOS?).")
            if not isinstance(huella, str) or not hmac.compare_digest(huella.encode(), esperada):
                raise RuntimeError("Autoprueba de cifrado fallida: la llave de huellas cargada no es la de esta base "
                                   "(¿versión equivocada del secreto LLAVE_HMAC?).")
        if filas and not any(isinstance(f[1], str) and f[1].startswith(f"{VERSION_2}.{self._activa}.") for f in filas):
            # Igual que una rotación a medio camino... o una LLAVE_DATOS equivocada con la buena entre las anteriores:
            # todo lo nuevo se sellaría con una llave que no es la de la base. No se distingue solo: se avisa fuerte.
            registro.error("Autoprueba: ninguna fila de llaves_testigo está sellada con la llave de datos activa; "
                           "si no hay una rotación en curso, LLAVE_DATOS es la equivocada.")


@lru_cache(maxsize=1)
def cifrador() -> Cifrador:
    return Cifrador(config)


def autoprueba(sesion=None) -> None:
    """Se llama al arrancar la web y al comienzo de cada trabajo que usa llaves, antes de atender nada (los
    procesos sin llaves, como el migrador, no la llaman). Carga las llaves (en producción pide a KMS que las
    abra) y prueba el cifrador. Si falta una llave, está mal envuelta, no mide 32 bytes, KMS la rechaza o la de
    huellas es igual a la de datos, lanza y el proceso termina con error. Con `sesion` (una sesión de SQLAlchemy)
    comprueba además contra `llaves_testigo` que las llaves cargadas sean las de esta base."""
    cifrador().autoprueba(sesion)


def testigo_nuevo() -> dict:
    """Valores de una fila testigo nueva con las llaves cargadas: {"sello", "sobre", "huella"}. La inserta
    «cifrado-total ejecutar» si la tabla está vacía; hay que rehacerla al rotar la llave de datos (antes de
    quitar la anterior) o la de huellas."""
    sello = secrets.token_urlsafe(16)
    sobre, huella = cifrador().testigo(sello)
    return {"sello": sello, "sobre": sobre, "huella": huella}


def generar_llave_b64() -> str:
    return base64.b64encode(os.urandom(32)).decode()
