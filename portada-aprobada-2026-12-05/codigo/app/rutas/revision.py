"""Revisión tributaria gratis: cualquier persona la pide.

Guarda la solicitud como contacto (todo dentro de su sobre cifrado) y el consentimiento con su versión de texto.
El Mandatario Digital lo otorga la persona en sii.cl; aquí solo se registra si dice que ya lo dio.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import consentimientos, rut
from ..cifrado import cifrador
from ..db import sesion
from ..seguridad import LimiteMemoria, exigir_origen, ip_cliente

router = APIRouter()
_limite = LimiteMemoria(maximo=8, ventana_seg=3600)
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")


class Solicitud(BaseModel):
    nombre: str = Field(min_length=1, max_length=120)
    rut: str = Field(max_length=20)
    email: str = Field(max_length=160)
    telefono: str = Field(default="", max_length=20)
    que_pasa: str = Field(default="", max_length=1000)
    mandato: bool = False          # la persona dice que ya otorgó el Mandatario Digital
    acepta: bool = False           # consentimiento «revision_gratis»
    origen: str = Field(default="web", max_length=12)  # lo manda el navegador: solo se compara, nunca se guarda


@router.post("/api/revision", status_code=201, dependencies=[Depends(exigir_origen)])
def pedir_revision(d: Solicitud, request: Request):
    from kiko import registro  # el mismo registro de contactos que usa Kidzalito

    c = cifrador()
    ip = ip_cliente(request)
    _limite.revisar(c.indice(ip, "ip"))  # solo en memoria: no llega a la base
    nombre = re.sub(r"\s+", " ", d.nombre).strip()
    email = d.email.strip().lower()
    telefono = re.sub(r"[^\d+]", "", d.telefono)
    if len(nombre) < 2 or re.search(r"\d", nombre):
        raise HTTPException(422, "Escribe tu nombre (solo letras).")
    if not rut.valido(d.rut):
        raise HTTPException(422, "Revisa el RUT: el dígito verificador no coincide.")
    if not EMAIL_RE.match(email):
        raise HTTPException(422, "Revisa tu correo.")
    if telefono and not re.fullmatch(r"(\+?56)?9\d{8}", telefono):
        raise HTTPException(422, "Revisa tu WhatsApp: debe ser un celular chileno (ej: +56 9 1234 5678).")
    if not d.acepta:
        raise HTTPException(422, "Para revisar tu situación necesitamos tu autorización (la casilla).")
    rut_n = rut.normalizar(d.rut)
    # El navegador no elige la procedencia: todo pedido que entra por esta ruta viene del formulario web. (El que
    # nace de la casilla «revisar mi caso» al confirmar una firma lo crea app/rutas/firmas.py, con el origen «firma».)
    origen = "web"
    # Primero la prueba de la autorización y después la solicitud: nunca queda un caso guardado sin su consentimiento
    with sesion() as s:
        consentimientos.registrar(s, c.indice(email, "email"), "revision_gratis", True, origen,
                                  consentimientos.huella_ip(ip))
    id_ = registro.guardar("lead", {
        "canal": "web", "usuario": email, "nombre": nombre, "rut": rut_n, "correo": email, "telefono": telefono,
        "interes": "revision_tributaria", "resumen": d.que_pasa.strip(), "mandato_digital": d.mandato,
        "origen": origen,
    })
    return {"ok": True, "id": id_}
