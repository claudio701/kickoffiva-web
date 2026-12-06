"""Ayuda de pruebas: verificación por SMS antes de guardar la clave del SII (decisión del 22-11-2026).

Desde la base de datos 2.0, PUT /api/empresa/sii responde 403 si la sesión no confirmó un código por SMS hace
menos de 10 minutos. Las pruebas que guardan una clave hacen primero este paso, por el canal simulado (que no envía
nada y guarda lo «enviado» solo en memoria)."""

from app.miva import verificacion_sms

CELULAR_PRUEBA = "+56 9 8765 4321"  # de ejemplo


def verificar_sms(cliente, telefono: str = CELULAR_PRUEBA, pedir=None) -> None:
    """Pide el código y lo confirma. `pedir(cliente, método, ruta, json=...)` permite pasar por el ambiente del
    canario (que registra cada respuesta)."""
    pedir = pedir or (lambda c, metodo, ruta, **kw: c.request(metodo, ruta, **kw))
    r = pedir(cliente, "POST", "/api/sii/verificacion-sms", json={"telefono": telefono})
    assert r.status_code == 200, r.text
    codigo = verificacion_sms.ultimo_simulado()
    r = pedir(cliente, "POST", "/api/sii/verificacion-sms/confirmar", json={"codigo": codigo, "telefono": telefono})
    assert r.status_code == 200, r.text


def con_sms(cliente):
    """Deja verificada por SMS la sesión de `cliente` (si ya lo está, no pide otro código) y devuelve el cliente,
    para escribir `con_sms(c).put("/api/empresa/sii", ...)`."""
    from app.db import sesion
    from app.miva import cuentas

    token = cliente.cookies.get(cuentas.COOKIE)
    with sesion() as s:
        listo = verificacion_sms.paso_vigente(s, token)
    if not listo:
        verificar_sms(cliente)
    return cliente


def vencer_paso(cliente) -> None:
    """Deja vencida la confirmación de la sesión de `cliente`, como si hubieran pasado más de 10 minutos."""
    from datetime import timedelta

    from sqlalchemy import update

    from app.db import sesion
    from app.miva import cuentas
    from app.modelos import CodigoAcceso

    huella = verificacion_sms._huella_paso(cliente.cookies.get(cuentas.COOKIE))
    with sesion() as s:
        s.execute(update(CodigoAcceso).where(CodigoAcceso.registro_hash == huella)
                  .values(vence=verificacion_sms.base.ahora() - timedelta(seconds=1)))


def envejecer_codigos(usuario_id: int, telefono: str = CELULAR_PRUEBA, minutos: int = 2, vencer: bool = False) -> None:
    """Como si los códigos enviados a ese número de esa cuenta se hubieran pedido hace `minutos` más: así una prueba
    puede pedir otro sin esperar el minuto de verdad. Con `vencer`, además quedan vencidos."""
    from datetime import timedelta

    from app.db import sesion

    th = verificacion_sms._huella_numero(usuario_id, verificacion_sms.base.normalizar(telefono))
    with sesion() as s:
        for c in s.scalars(select_codigos(th)):
            c.creado = verificacion_sms.base._utc(c.creado) - timedelta(minutes=minutos)
            if vencer:
                c.vence = verificacion_sms.base.ahora() - timedelta(seconds=1)


def select_codigos(th: str):
    """Consulta de los códigos guardados bajo esa huella (cuenta + número), del más antiguo al más nuevo."""
    from sqlalchemy import select

    from app.modelos import CodigoAcceso

    return select(CodigoAcceso).where(CodigoAcceso.telefono_hash == th).order_by(CodigoAcceso.id)
