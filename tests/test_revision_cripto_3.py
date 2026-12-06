"""Hallazgo 3. El relleno a múltiplos de 256 bytes no oculta el orden de magnitud de los montos en una parte grande
de los documentos: el JSON de una línea del RCV mide entre ~220 y ~300 bytes, justo alrededor del primer corte.
Con los mismos datos, pasar el neto de 4 a 9 dígitos (más IVA y total) cambia el sobre de 391 a 732 caracteres.
Medido con 20.000 documentos sintéticos: 21,8 % cambian de tramo (salidas/relleno-medicion.log).

Promesa (app/cifrado.py, encabezado): «el contenido se rellena a largos fijos para que el tamaño del sobre no deje
ver el orden de magnitud de los montos». La prueba exige eso para razones sociales de 1 a 100 caracteres y FALLA.

Integración final (21-11-2026): copiada de /home/claude/rev/a-cripto/ENTREGA/pruebas/test_hallazgo_3.py; con la corrección 3 (relleno mínimo de 512 en app/cifrado.py) aplicada, pasa."""

from __future__ import annotations

from app import sobre
from app.modelos import Documento


def _datos(razon: str, neto: int) -> dict:
    iva = round(neto * 0.19)
    return {"periodo": "2026-10", "libro": "compras", "tipo_dte": 33, "folio": "48213", "fecha": "2026-10-05",
            "rut": "76123456-7", "razon_social": razon, "exento": 0, "neto": neto, "iva": iva, "total": neto + iva,
            "cuenta_codigo": "5.1.01"}


def test_el_largo_del_sobre_de_un_documento_no_depende_de_los_digitos_de_los_montos():
    sello = sobre.nuevo_sello()
    delatan = []
    for n in range(1, 101):
        razon = ("COMERCIAL LOS ANDES Y CIA LIMITADA " * 4)[:n]
        chico = len(sobre.sellar_suelto(Documento, 1, sello, _datos(razon, 1_500)))
        grande = len(sobre.sellar_suelto(Documento, 1, sello, _datos(razon, 250_000_000)))
        if chico != grande:
            delatan.append((n, chico, grande))
    assert not delatan, (f"{len(delatan)} de 100 largos de razón social dejan ver si el neto tiene 4 o 9 dígitos "
                         f"(largo de razón social, sobre con neto chico, con neto grande): {delatan[:5]} …")
