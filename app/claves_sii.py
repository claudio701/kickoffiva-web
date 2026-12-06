"""Custodia de la clave tributaria (clave del SII).

Producción: cada clave se cifra directamente con Cloud KMS (llave `claves-sii`). La cuenta de servicio de la web
solo tiene permiso para CIFRAR (`cloudkms.cryptoKeyEncrypter`); el permiso para descifrar lo tiene únicamente la
cuenta del proceso que se conecta al SII. Así, aunque alguien tome control del sitio o de la base, no puede leer
ninguna clave.

Lo que NO está comprobado (lote 2A.4, 30-11-2026): que la llave tenga nivel de protección HSM (depende de cómo se
creó; revisar `protectionLevel` con `gcloud kms keys describe claves-sii`) y que los registros de acceso a datos de
Cloud KMS (Data Access audit logs: DATA_READ/DATA_WRITE) estén activados. Sin ellos, Cloud Logging solo guarda las
operaciones de administración de la llave, no cada cifrado o descifrado. Hasta confirmarlo, no afirmar «HSM» ni
«cada uso queda registrado» en ningún texto.

Cada valor se cifra atado a su empresa (datos autenticados): una clave copiada a otra empresa no se descifra.
Desarrollo: AES-256-GCM con LLAVE_SII (base64), distinta de las demás llaves.
"""

from __future__ import annotations

import base64
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import config


def _aad(empresa_id: int, campo: str) -> bytes:
    return f"kickoffiva|empresa:{empresa_id}|{campo}".encode()


def _llave_local() -> AESGCM:
    if not config.llave_sii:
        raise RuntimeError("Falta LLAVE_SII")
    llave = base64.b64decode(config.llave_sii)
    if len(llave) != 32:
        raise RuntimeError("LLAVE_SII debe ser de 32 bytes")
    return AESGCM(llave)


def cifrar(texto: str, empresa_id: int, campo: str) -> str:
    if config.llaves_modo == "kms":
        from google.cloud import kms

        r = kms.KeyManagementServiceClient().encrypt(request={
            "name": config.kms_llave_sii, "plaintext": texto.encode(),
            "additional_authenticated_data": _aad(empresa_id, campo)})
        return "kms1." + base64.b64encode(r.ciphertext).decode()
    nonce = os.urandom(12)
    return "loc1." + base64.b64encode(nonce + _llave_local().encrypt(nonce, texto.encode(), _aad(empresa_id, campo))).decode()


def descifrar(token: str, empresa_id: int, campo: str) -> str:
    """Solo para el proceso que se conecta al SII. En producción la web no tiene permiso: KMS lo rechaza."""
    tipo, cuerpo = token.split(".", 1)
    crudo = base64.b64decode(cuerpo)
    if tipo == "kms1":
        from google.cloud import kms

        r = kms.KeyManagementServiceClient().decrypt(request={
            "name": config.kms_llave_sii, "ciphertext": crudo,
            "additional_authenticated_data": _aad(empresa_id, campo)})
        return r.plaintext.decode()
    if tipo == "loc1":
        return _llave_local().decrypt(crudo[:12], crudo[12:], _aad(empresa_id, campo)).decode()
    raise ValueError("Formato de clave cifrada desconocido")


# ---------------------------------------------------------------- cifrado en el navegador
#
# Para que Kickoff nunca vea la clave: el navegador de la persona la cifra con la llave PÚBLICA de una llave KMS
# asimétrica (`claves-sii-rsa`, RSA-OAEP 3072 con SHA-256, en HSM). La web recibe y guarda solo el sobre cifrado;
# no tiene la llave privada ni permiso para usarla. Solo el Job que se conecta al SII puede abrirlo, dentro de KMS.
#
# Sobre: "rsa1.<versión>.<base64 del cifrado>"; adentro, JSON {"v":1, "empresa":id, "rut":"…", "clave":"…"}.
# RSA-OAEP no tiene datos autenticados, así que la empresa va adentro y el Job la compara: un sobre copiado a otra
# empresa no sirve.
#
# Desarrollo y pruebas: llave RSA local en LLAVE_SII_RSA (PEM privado en base64; `python -m app.admin generar-llaves`).

PREFIJO_SOBRE = "rsa1"
BYTES_SOBRE = 384  # RSA de 3072 bits


class SobreInvalido(ValueError):
    pass


_local_rsa = None


def _rsa_local():
    """Llave privada local (solo desarrollo y pruebas). Sin LLAVE_SII_RSA se crea una por proceso."""
    global _local_rsa
    if _local_rsa is None:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        if config.llave_sii_rsa:
            _local_rsa = serialization.load_pem_private_key(base64.b64decode(config.llave_sii_rsa), password=None)
        elif config.produccion:
            raise RuntimeError("En producción el sobre de la clave del SII se abre con KMS (KMS_LLAVE_SII_RSA)")
        else:
            _local_rsa = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    return _local_rsa


def generar_rsa_local_b64() -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    k = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return base64.b64encode(pem).decode()


def _version_kms() -> str:
    return f"{config.kms_llave_sii_rsa}/cryptoKeyVersions/{config.kms_llave_sii_rsa_version}"


def sobre_disponible() -> bool:
    return bool(config.kms_llave_sii_rsa) if config.llaves_modo == "kms" else True


_publica_cache: dict | None = None


def llave_publica() -> dict:
    """{"version", "spki"}: la llave pública (DER SubjectPublicKeyInfo en base64) para WebCrypto RSA-OAEP SHA-256.
    En producción se pide a KMS (la web tiene solo `cloudkms.publicKeyViewer` sobre esta llave) y se guarda en memoria."""
    global _publica_cache
    if _publica_cache is not None:
        return _publica_cache
    from cryptography.hazmat.primitives import serialization

    if config.llaves_modo == "kms":
        if not config.kms_llave_sii_rsa:
            raise RuntimeError("Falta KMS_LLAVE_SII_RSA")
        from google.cloud import kms

        pem = kms.KeyManagementServiceClient().get_public_key(request={"name": _version_kms()}).pem
        publica, version = serialization.load_pem_public_key(pem.encode()), str(config.kms_llave_sii_rsa_version)
    else:
        publica, version = _rsa_local().public_key(), "local"
    der = publica.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    _publica_cache = {"version": version, "spki": base64.b64encode(der).decode(), "algoritmo": "RSA-OAEP-256"}
    return _publica_cache


def validar_sobre(version: str, cifrado_b64: str) -> str:
    """Lo único que la web puede revisar sin abrirlo: que venga con la llave vigente y tenga el largo justo.
    Devuelve el texto a guardar."""
    if version != llave_publica()["version"]:
        raise SobreInvalido("La página quedó desactualizada. Recárgala e inténtalo de nuevo.")
    try:
        crudo = base64.b64decode(cifrado_b64, validate=True)
    except (ValueError, TypeError) as e:
        raise SobreInvalido("No pudimos recibir tu clave cifrada. Inténtalo de nuevo.") from e
    if len(crudo) != BYTES_SOBRE:
        raise SobreInvalido("No pudimos recibir tu clave cifrada. Inténtalo de nuevo.")
    return f"{PREFIJO_SOBRE}.{version}.{base64.b64encode(crudo).decode()}"


def es_sobre(token: str | None) -> bool:
    return bool(token) and token.startswith(PREFIJO_SOBRE + ".")


def abrir_sobre(token: str, empresa_id: int) -> tuple[str, str]:
    """Solo para el Job. Devuelve (rut, clave). En producción KMS rechaza a cualquier otra cuenta."""
    import json

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    try:
        _, version, cuerpo = token.split(".", 2)
        crudo = base64.b64decode(cuerpo)
    except ValueError as e:
        raise SobreInvalido("sobre mal formado") from e
    if version == "local":
        oaep = padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
        try:
            claro = _rsa_local().decrypt(crudo, oaep)
        except ValueError as e:
            raise SobreInvalido("no se pudo abrir") from e
    else:
        from google.cloud import kms

        nombre = f"{config.kms_llave_sii_rsa}/cryptoKeyVersions/{version}"
        claro = kms.KeyManagementServiceClient().asymmetric_decrypt(request={"name": nombre, "ciphertext": crudo}).plaintext
    try:
        d = json.loads(claro.decode())
    except ValueError:
        # El error de lectura lleva adentro el texto abierto (UnicodeDecodeError.object, JSONDecodeError.doc), que
        # puede traer la clave: no se encadena ni se conserva. El rechazo sale fuera de este bloque, limpio.
        d = None
    if not isinstance(d, dict):
        raise SobreInvalido("contenido ilegible")
    if d.get("v") != 1 or d.get("empresa") != empresa_id:
        raise SobreInvalido("el sobre es de otra empresa")
    from . import rut as rutmod

    if not rutmod.valido(str(d.get("rut", ""))) or not d.get("clave"):
        raise SobreInvalido("RUT o clave vacíos")
    return rutmod.normalizar(d["rut"]), str(d["clave"])
