"""Acceso a una versión fija y transición explícita de cortes del mandatario."""
from __future__ import annotations

import base64
import hashlib
import re

_VERSION = re.compile(r"projects/[A-Za-z0-9._-]+/secrets/[A-Za-z0-9_-]+/versions/[1-9][0-9]*")
_CANDADO = int.from_bytes(hashlib.sha256(b"sii_traslado_corte_mandatario").digest()[:8], "big", signed=True)


def version_valida(referencia: str) -> bool:
    return isinstance(referencia, str) and _VERSION.fullmatch(referencia) is not None


def huella_version(rut: str, referencia: str) -> str:
    if not version_valida(referencia):
        raise ValueError("Referencia de secreto inválida")
    from .. import rut as rutmod
    if not rutmod.valido(rut):
        raise ValueError("RUT inválido")
    return hashlib.sha256(f"sii-mandatario-version|{rutmod.normalizar(rut)}|{referencia}".encode()).hexdigest()


def acceder_version(referencia: str) -> str:
    """Obtiene el valor de esa misma versión; nunca acepta alias como latest."""
    if not version_valida(referencia):
        raise ValueError("Referencia de secreto inválida")
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    try:
        credenciales, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        respuesta = AuthorizedSession(credenciales).get(
            "https://secretmanager.googleapis.com/v1/" + referencia + ":access", timeout=10)
        respuesta.raise_for_status()
        cuerpo = respuesta.json()
        if cuerpo.get("name") != referencia:
            raise ValueError()
        valor = base64.b64decode(cuerpo["payload"]["data"], validate=True).decode("utf-8")
        if not valor:
            raise ValueError()
        return valor
    except Exception:
        raise ValueError("No se pudo leer la versión del secreto") from None


def trasladar_corte(evento_id: int, huella_anterior: str, referencia: str, rut: str) -> int | None:
    """Solo para una correspondencia acreditada por soporte; no se ejecuta automáticamente.

    La comprobación de identidad histórica exige evidencia externa: la huella antigua no contiene la versión.
    Inserta la nueva marca y levanta la anterior en una única transacción serializada y repetible.
    """
    from sqlalchemy import select, text
    from ..db import sesion
    from ..modelos import Auditoria
    from ..seguridad import detalle_auditoria
    from . import conector_sii as con, sincronizar_sii as sync

    if not isinstance(huella_anterior, str) or re.fullmatch(r"[0-9a-f]{64}", huella_anterior) is None:
        return None
    destino = huella_version(rut, referencia)
    with sesion() as s:
        if s.get_bind().dialect.name == "postgresql":
            s.connection(execution_options={"isolation_level": "READ COMMITTED"})
            s.execute(text("SELECT pg_advisory_xact_lock(CAST(:llave AS BIGINT))"), {"llave": _CANDADO})
        sync.reservar_escritura(s)
        origen = s.get(Auditoria, evento_id)
        if (origen is None or origen.evento != con.EVENTO_MANDATARIO_BLOQUEADO
                or not isinstance(origen.detalle, dict) or origen.detalle.get("credencial") != huella_anterior):
            return None
        vigentes = sync.marcas_vigentes(s)
        if evento_id not in vigentes:
            correlacionados = [a.id for a in s.scalars(select(Auditoria).where(
                Auditoria.evento == con.EVENTO_MANDATARIO_BLOQUEADO,
                Auditoria.detalle["id"].as_integer() == evento_id))
                if isinstance(a.detalle, dict) and a.detalle.get("credencial") == destino]
            return min(correlacionados) if correlacionados else None
        nuevo = Auditoria(evento=con.EVENTO_MANDATARIO_BLOQUEADO, actor="admin",
                          detalle=detalle_auditoria(con.EVENTO_MANDATARIO_BLOQUEADO,
                                                    credencial=destino, id=evento_id, revision="version_fija"))
        s.add(nuevo)
        s.flush()
        nuevo_id = nuevo.id
        s.add(Auditoria(evento=sync.EVENTO_MANDATARIO_LEVANTADO, actor="admin",
                        detalle=detalle_auditoria(sync.EVENTO_MANDATARIO_LEVANTADO, id=evento_id)))
        return nuevo_id


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("evento_id", type=int)
    parser.add_argument("huella_anterior")
    parser.add_argument("referencia")
    parser.add_argument("rut")
    parser.add_argument("--correspondencia-acreditada", action="store_true", required=True)
    args = parser.parse_args()
    nuevo = trasladar_corte(args.evento_id, args.huella_anterior, args.referencia, args.rut)
    if nuevo is None:
        parser.exit(1, "No se encontró una correspondencia vigente o previamente trasladada.\n")
    print(f"Corte correlacionado: {nuevo}")


if __name__ == "__main__":
    main()
