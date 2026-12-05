"""Carga de un libro del Registro de Compras y Ventas en la base. La usan la subida manual (POST /api/rcv) y la
sincronización automática con el SII, para que las dos dejen exactamente lo mismo.

El archivo del SII es el registro completo del período: reemplaza lo cargado antes de ese libro. Las cuentas de
gasto que la persona (o la IA) ya eligió para una compra se conservan si la compra sigue ahí.

Cada documento va entero dentro de su sobre cifrado (app/sobre.py). Para encontrar un libro sin ver el contenido se
usa la huella de la partición (empresa, período y libro), y lo que manda es siempre el período y el libro de adentro.
Al recargar un libro, los documentos que no cambiaron se quedan como están (mismo número interno, sin volver a
cifrarlos); solo se agregan los nuevos y se borran los que ya no vienen.
"""

from __future__ import annotations

from collections import Counter, defaultdict

from sqlalchemy import delete, select

from .. import clasificador, contabilidad, sobre
from ..modelos import Documento
from .rcv import Linea

_LOTE = 500


def huella_particion(empresa_id: int, periodo: str, libro: str) -> str:
    """Huella de (empresa, período, libro) de un documento: columna `documentos.particion_hash`. Contexto
    `documentos.particion`."""
    return sobre.huella("documentos.particion", empresa_id, periodo, libro)


def _clave(tipo: int, folio: str, rut: str) -> tuple[int, str, str]:
    return tipo, (folio or "").strip(), (rut or "").strip().upper().replace(".", "")


def _identidad(tipo: int, folio: str, rut: str, fecha, exento: int, neto: int, iva: int, total: int) -> tuple:
    """Lo que hace que un documento sea «el mismo» entre una carga y la siguiente: tipo, folio, RUT, fecha y montos."""
    return (*_clave(tipo, folio, rut), fecha, exento or 0, neto or 0, iva or 0, total or 0)


def cargar(s, empresa_id: int, periodo: str, libro: str, lineas: list[Linea], origen: str = "rcv_csv") -> int:
    """Reemplaza el libro del período por `lineas`, rehace sus asientos y devuelve cuántos documentos quedaron."""
    particion = huella_particion(empresa_id, periodo, libro)
    anteriores = [d for d in s.scalars(select(Documento).where(Documento.empresa_id == empresa_id,
                                                               Documento.particion_hash == particion)
                                       .order_by(Documento.id))
                  if d.periodo == periodo and d.libro == libro]  # manda lo de adentro, no la huella
    cuentas_elegidas: dict[tuple, str] = {}
    iguales: dict[tuple, list[Documento]] = defaultdict(list)
    por_clave: dict[tuple, list[Documento]] = defaultdict(list)
    recibidas = Counter(_clave(l.tipo_dte, l.folio, l.rut) for l in lineas)
    for d in anteriores:
        por_clave[_clave(d.tipo_dte, d.folio, d.rut)].append(d)
        if libro == "compras" and d.cuenta_codigo:
            cuentas_elegidas[_clave(d.tipo_dte, d.folio, d.rut)] = d.cuenta_codigo
        iguales[_identidad(d.tipo_dte, d.folio, d.rut, d.fecha, d.exento, d.neto, d.iva, d.total)].append(d)

    def cuenta(l: Linea, identificable: bool) -> str | None:
        if libro != "compras":
            return None
        elegida = cuentas_elegidas.get(_clave(l.tipo_dte, l.folio, l.rut)) if identificable else None
        return elegida or clasificador.por_reglas(l.razon_social)

    nuevos = []
    tomados: Counter = Counter()  # idénticos no identificables ya usados, por identidad (de a uno por línea)
    for l in lineas:
        clave = _clave(l.tipo_dte, l.folio, l.rut)
        previos = por_clave.get(clave, ())
        identificable = (all(clave) and l.fecha is not None and recibidas[clave] == len(previos) == 1
                          and previos[0].fecha == l.fecha)
        identidad = _identidad(l.tipo_dte, l.folio, l.rut, l.fecha, l.exento, l.neto, l.iva, l.total)
        candidatos = iguales.get(identidad)
        if candidatos and identificable:
            # el mismo documento sigue en el libro: se conserva la fila. Solo se actualiza lo que puede haber
            # cambiado sin que cambie el documento (procedencia, nombre de la contraparte, cuenta propuesta);
            # asignar un valor igual al que ya tiene no vuelve a cifrar nada.
            d = candidatos.pop(0)
            if d.origen != origen:
                d.origen = origen
            if d.rut != l.rut:
                d.rut = l.rut
            if d.razon_social != l.razon_social:
                d.razon_social = l.razon_social
            if d.folio != l.folio:
                d.folio = l.folio
            propuesta = cuenta(l, identificable)
            if d.cuenta_codigo != propuesta:
                d.cuenta_codigo = propuesta
        else:
            propuesta = cuenta(l, identificable)
            if libro == "compras" and candidatos and not identificable:
                # Revisión de Claude (29-11): un documento idéntico en todo (tipo, folio, RUT, fecha y montos) cuya
                # identidad no es única se rehace sin traspasar sus datos auxiliares, pero la cuenta que eligió la
                # persona sigue con él. Antes se perdía en cada recarga del libro.
                i = tomados[identidad]
                tomados[identidad] += 1
                if i < len(candidatos) and candidatos[i].cuenta_codigo:
                    propuesta = candidatos[i].cuenta_codigo
            nuevo = Documento(
                empresa_id=empresa_id, origen=origen, particion_hash=particion, periodo=periodo, libro=libro,
                tipo_dte=l.tipo_dte, folio=l.folio, fecha=l.fecha, rut=l.rut, razon_social=l.razon_social,
                exento=l.exento, neto=l.neto, iva=l.iva, total=l.total, cuenta_codigo=propuesta)
            clave = _clave(l.tipo_dte, l.folio, l.rut)
            previos = por_clave.get(clave, ())
            if identificable:
                from .registros_sii import CAMPOS_DOCUMENTO_2_0

                anterior = previos[0].abrir()
                auxiliares = {k: anterior[k] for k in CAMPOS_DOCUMENTO_2_0 if k in anterior}
                if auxiliares:
                    nuevo.sellar(nuevo.abrir() | auxiliares)
            nuevos.append(nuevo)
    sobran = [d.id for restantes in iguales.values() for d in restantes]
    for i in range(0, len(sobran), _LOTE):  # ya no vienen en el libro (sus asientos se van con ellos)
        s.execute(delete(Documento).where(Documento.empresa_id == empresa_id, Documento.id.in_(sobran[i:i + _LOTE])))
    s.add_all(nuevos)
    s.flush()
    contabilidad.asientos_desde_documentos(s, empresa_id, periodo, libro)
    return len(lineas)
