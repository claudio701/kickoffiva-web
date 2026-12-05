"""Marcas del canario: valores inventados e inconfundibles que se cargan por las rutas reales del sistema y que
después no pueden aparecer legibles en ninguna parte.

- Hay dos titulares, A («alfa») y B («beta»), con todos sus valores distintos: así se ve también si lo de uno
  aparece en lo que recibe el otro.
- Los textos llevan «zqx» (no existe en castellano). Los RUT son válidos (dígito verificador correcto) y están en
  el tramo 40 a 49 millones, que no corresponde a personas ni a empresas inscritas hoy. Los montos son números
  grandes (casi todos primos de 10 dígitos; los sueldos, de 7, para quedar bajo los topes imponibles y que lo
  calculado para A y para B no coincida). Los períodos son meses de 2017 a 2019, todos distintos: ninguna marca
  de tiempo técnica de la base cae ahí.
- Cada marca se busca en varias formas (`formas`): tal cual, en mayúsculas y minúsculas, sin tildes, como va
  dentro de un JSON o de una dirección web, en base64 y en hexadecimal; un RUT, con y sin puntos ni guion; un
  monto, como dígitos seguidos y con separadores de miles; un secreto, además como resumen sin llave.

Este módulo no importa la aplicación."""

from __future__ import annotations

import base64
import hashlib
import html
import json
import unicodedata
from dataclasses import dataclass
from types import SimpleNamespace
from urllib.parse import quote, quote_plus

TIPOS = ("texto", "rut", "monto", "telefono", "correo", "fecha", "periodo", "secreto", "resumen")


@dataclass(frozen=True)
class Marca:
    nombre: str  # p. ej. «a.empresa.rut»
    valor: str
    tipo: str
    de: str  # «A», «B» o «-» (no es de un titular)

    def __post_init__(self):
        if self.tipo not in TIPOS:
            raise ValueError(f"Tipo de marca desconocido: {self.tipo}")

    def __str__(self) -> str:
        return f"{self.nombre} ({self.tipo})"


@dataclass(frozen=True)
class Forma:
    aguja: str
    nombre: str  # cómo se llama esta forma en el informe
    exacta: bool = False  # True: distingue mayúsculas (base64); False: se compara sin distinguirlas
    digitos: bool = False  # solo dígitos: no cuenta si cae dentro de una huella de 64 hexadecimales (azar)
    # «AAAA-MM»: no cuenta si empieza dentro de las fracciones de segundo de una hora. Una marca de tiempo técnica
    # como «19:56:08.572019-03» (microsegundos y desfase horario) arma por azar el texto «2019-03».
    en_hora: bool = False


# ---------------------------------------------------------------- formas de una marca

def _sin_tildes(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))


def _base64(datos: bytes) -> set[str]:
    """Lo que se ve de `datos` dentro de un base64 (común o «url») cuando va en medio de otro texto: las tres
    alineaciones posibles, sin los caracteres del borde que dependen de lo que venga antes o después."""
    vistas = set()
    for desfase in range(3):
        crudo = base64.b64encode(b"\0" * desfase + datos).decode()
        centro = crudo.rstrip("=")[(0, 2, 3)[desfase]:]
        if (desfase + len(datos)) % 3:
            centro = centro[:-1]
        if len(centro) >= 8:
            vistas.add(centro)
            vistas.add(centro.replace("+", "-").replace("/", "_"))
    return vistas


def _codificadas(texto: str, nombre: str) -> list[Forma]:
    """Formas en que un texto queda al pasar por un JSON, una dirección web, HTML, base64 o hexadecimal."""
    salida = []
    escapado = json.dumps(texto)[1:-1]
    for otro, etiqueta in ((escapado, "dentro de JSON"), (quote(texto, safe=""), "en dirección web"),
                           (quote_plus(texto), "en formulario web"), (html.escape(texto), "en HTML")):
        if otro != texto:
            salida.append(Forma(otro, f"{nombre}, {etiqueta}"))
    for codificacion in ("utf-8", "latin-1"):
        try:
            datos = texto.encode(codificacion)
        except UnicodeEncodeError:
            continue
        if codificacion == "latin-1" and datos == texto.encode("utf-8"):
            continue
        salida += [Forma(b, f"{nombre}, en base64 ({codificacion})", exacta=True) for b in sorted(_base64(datos))]
        if len(datos) >= 6:
            salida.append(Forma(datos.hex(), f"{nombre}, en hexadecimal ({codificacion})"))
    return salida


def _de_texto(texto: str, nombre: str = "tal cual") -> list[Forma]:
    salida = [Forma(texto, nombre)]
    variantes = {texto, texto.upper(), texto.lower(), texto.title(), unicodedata.normalize("NFD", texto),
                 _sin_tildes(texto)}
    for v in sorted(variantes - {texto}):
        if v.casefold() != texto.casefold():
            salida.append(Forma(v, f"{nombre}, sin tildes o descompuesta"))
    for v in sorted({texto, texto.upper(), texto.lower()}):
        etiqueta = nombre if v == texto else f"{nombre} ({'mayúsculas' if v == texto.upper() else 'minúsculas'})"
        salida += _codificadas(v, etiqueta)
    return salida


def _miles(digitos: str, separador: str) -> str:
    grupos = []
    while digitos:
        grupos.insert(0, digitos[-3:])
        digitos = digitos[:-3]
    return separador.join(grupos)


def _de_numero(digitos: str, nombre: str) -> list[Forma]:
    salida = [Forma(digitos, f"{nombre}, dígitos seguidos", digitos=True)]
    for b in sorted(_base64(digitos.encode())):
        salida.append(Forma(b, f"{nombre}, dígitos en base64", exacta=True))
    salida.append(Forma(digitos.encode().hex(), f"{nombre}, dígitos en hexadecimal"))
    return salida


def formas(m: Marca) -> list[Forma]:
    """Todas las formas en que se busca la marca. Sin repetidas."""
    v, salida = m.valor, []
    if m.tipo in ("texto", "correo", "secreto", "resumen"):
        salida += _de_texto(v)
        if m.tipo == "correo":
            salida += _de_texto(v.split("@")[0], "parte local del correo")
        if m.tipo == "secreto":
            # un resumen sin llave de un secreto es tan grave como el secreto: se prueba por fuerza bruta
            for algoritmo in ("sha256", "sha1", "md5"):
                salida.append(Forma(hashlib.new(algoritmo, v.encode()).hexdigest(), f"resumen {algoritmo} sin llave"))
    elif m.tipo == "rut":
        cuerpo, dv = v.split("-")
        con_puntos = _miles(cuerpo, ".")
        for texto, nombre in ((f"{con_puntos}-{dv}", "con puntos y guion"), (f"{cuerpo}-{dv}", "sin puntos"),
                              (f"{cuerpo}{dv}", "sin puntos ni guion"), (con_puntos, "cuerpo con puntos")):
            salida += _de_texto(texto, nombre)
        salida += _de_numero(cuerpo, "cuerpo del RUT")
        # d.5: una huella de un RUT se calcula con llave; un SHA-256 solo se recorre por fuerza bruta
        for texto in (f"{cuerpo}-{dv}", f"{cuerpo}{dv}", f"{con_puntos}-{dv}", cuerpo):
            salida.append(Forma(hashlib.sha256(texto.encode()).hexdigest(), "resumen sha256 sin llave"))
    elif m.tipo == "monto":
        salida += _de_numero(v, "monto")
        for separador, nombre in ((".", "puntos"), (",", "comas"), (" ", "espacios"), (" ", "espacio duro"),
                                  (" ", "espacio fino"), ("'", "apóstrofos"), ("_", "guiones bajos")):
            if len(v) > 3:
                salida += _de_texto(_miles(v, separador), f"monto con {nombre} de miles")
    elif m.tipo == "telefono":  # valor: 569XXXXXXXX
        n = v[3:]
        for texto in (f"+{v}", f"+56 9 {n[:4]} {n[4:]}", f"+56 9 {n}", f"56 9 {n[:4]} {n[4:]}", f"9 {n[:4]} {n[4:]}",
                      f"+56-9-{n[:4]}-{n[4:]}", f"(+56) 9 {n[:4]} {n[4:]}", f"+569 {n}", f"9-{n}", f"9 {n}"):
            salida += _de_texto(texto, "teléfono con formato")
        salida += _de_numero(v, "teléfono con 56") + _de_numero(v[2:], "teléfono de 9 dígitos") + _de_numero(n, "teléfono sin el 9")
        for texto in (v, f"+{v}", v[2:]):
            salida.append(Forma(hashlib.sha256(texto.encode()).hexdigest(), "resumen sha256 sin llave"))
    elif m.tipo == "fecha":  # valor: AAAA-MM-DD
        a, mes, d = v.split("-")
        for texto in (v, f"{d}/{mes}/{a}", f"{d}-{mes}-{a}", f"{d}.{mes}.{a}", f"{a}/{mes}/{d}", f"{int(d)}/{int(mes)}/{a}"):
            salida += _de_texto(texto, "fecha")
        salida += _de_numero(f"{a}{mes}{d}", "fecha") + _de_numero(f"{d}{mes}{a}", "fecha al revés")
    elif m.tipo == "periodo":  # valor: AAAA-MM. Sin la forma de solo dígitos: seis dígitos aparecen por azar
        a, mes = v.split("-")
        for texto in (v, f"{mes}/{a}", f"{mes}-{a}", f"{a}/{mes}", f"{a}_{mes}"):
            salida += [Forma(f.aguja, f.nombre, f.exacta, f.digitos, en_hora=True) for f in _de_texto(texto, "período")
                       if "base64" not in f.nombre and "hexadecimal" not in f.nombre]
    vistas, unicas = set(), []
    for f in salida:
        clave = (f.aguja if f.exacta else f.aguja.casefold(), f.exacta)
        if clave not in vistas and len(f.aguja) >= 6:
            vistas.add(clave)
            unicas.append(f)
    return unicas


# ---------------------------------------------------------------- juegos de marcas

class Juego(SimpleNamespace):
    """Valores de un titular. Cada valor se declara una vez con el método de su tipo, que además lo registra como
    marca: `j.empresa_rut = j.rut("empresa.rut", "46913525-K")`."""

    def __init__(self, de: str):
        super().__init__(de=de, marcas=[])

    def _marcar(self, nombre: str, valor, tipo: str) -> None:
        self.marcas.append(Marca(f"{self.de.lower()}.{nombre}", str(valor), tipo, self.de))

    def texto(self, nombre: str, valor: str, *fragmentos: str) -> str:
        """Registra `valor` completo; con `fragmentos`, cada palabra propia por separado (el sistema puede guardar
        o enviar solo una parte: el primer nombre, la razón social en mayúsculas…)."""
        if not fragmentos:
            self._marcar(nombre, valor, "texto")
        for i, f in enumerate(fragmentos, 1):
            if f not in valor:
                raise ValueError(f"{nombre}: «{f}» no es parte del valor")
            self._marcar(f"{nombre}.{i}" if len(fragmentos) > 1 else nombre, f, "texto")
        return valor

    def rut(self, nombre: str, valor: str) -> str:
        """`valor` normalizado («46913525-K»). Devuelve el RUT como lo escribiría una persona."""
        cuerpo, dv = valor.split("-")
        self._marcar(nombre, valor, "rut")
        return f"{_miles(cuerpo, '.')}-{dv}"

    def monto(self, nombre: str, valor: int) -> int:
        self._marcar(nombre, valor, "monto")
        return valor

    def telefono(self, nombre: str, valor: str) -> str:
        """`valor`: 569XXXXXXXX. Devuelve el número como lo escribiría una persona."""
        self._marcar(nombre, valor, "telefono")
        return f"+56 9 {valor[3:7]} {valor[7:]}"

    def correo(self, nombre: str, valor: str) -> str:
        self._marcar(nombre, valor, "correo")
        return valor

    def fecha(self, nombre: str, valor: str) -> str:
        self._marcar(nombre, valor, "fecha")
        return valor

    def periodo(self, nombre: str, valor: str) -> str:
        self._marcar(nombre, valor, "periodo")
        return valor

    def secreto(self, nombre: str, valor: str) -> str:
        self._marcar(nombre, valor, "secreto")
        return valor


def _iva(neto: int) -> int:
    return round(neto * 19 / 100)


def _titular(de: str, g: str, n: dict) -> Juego:
    """Arma el juego de un titular. `g` es la palabra que distingue sus textos; `n`, sus números."""
    G = g.upper()
    j = Juego(de)
    # ---- cuenta
    j.nombre = j.texto("cuenta.nombre", f"Zqx{g}dueña Zqx{g}apellido", f"Zqx{g}dueña", f"Zqx{g}apellido")
    j.email = j.correo("cuenta.email", f"zqx{g}.cuenta@canario.invalid")
    j.telefono_digitos = n["telefono"]
    j.telefono_ = j.telefono("cuenta.telefono", n["telefono"])
    j.password = j.secreto("cuenta.password", f"Zqx-{g}-Clave-{n['clave']}")
    # ---- empresa
    j.empresa_nombre = j.texto("empresa.nombre", f"ZQX{G}EMPRESA Comercial SpA", f"ZQX{G}EMPRESA")
    j.empresa_rut_norm = n["rut_empresa"]
    j.empresa_rut = j.rut("empresa.rut", n["rut_empresa"])
    j.empresa_giro = j.texto("empresa.giro", f"Zqx{g}giro de abarrotes", f"Zqx{g}giro")
    j.empresa_comuna = j.texto("empresa.comuna", f"Zqx{g}comuna")
    j.empleador_domicilio = j.texto("empleador.domicilio", f"Pasaje Zqx{g}domicilio {n['clave']}", f"Zqx{g}domicilio")
    j.empleador_representante = j.texto("empleador.representante", f"Zqx{g}representa Zqx{g}legal",
                                        f"Zqx{g}representa", f"Zqx{g}legal")
    j.empleador_representante_rut = j.rut("empleador.representante_rut", n["rut_representante"])
    j.empleador_email = j.correo("empleador.email", f"zqx{g}.empresa@canario.invalid")
    # ---- conexión con el SII y libros (archivos de tests/canario/sii/)
    j.sii_rut_norm = n["rut_sii"]
    j.sii_rut = j.rut("sii.rut_usuario", n["rut_sii"])
    j.sii_clave = j.secreto("sii.clave", f"Zqx{G}Sii#{n['clave']}")
    j.libros_periodo = j.periodo("libros.periodo", n["periodo"])
    a, m = n["periodo"].split("-")
    j.ventas = [
        SimpleNamespace(tipo=33, rut_norm=n["rut_cliente1"], rut=j.rut("venta1.rut", n["rut_cliente1"]),
                        razon=j.texto("venta1.razon_social", f"ZQX{G}CLIENTE Uno Ltda", f"ZQX{G}CLIENTE"),
                        folio=j.texto("venta1.folio", n["folio_v1"]), fecha=f"05/{m}/{a}",
                        neto=j.monto("venta1.neto", n["neto_v1"]), iva=j.monto("venta1.iva", _iva(n["neto_v1"])),
                        total=j.monto("venta1.total", n["neto_v1"] + _iva(n["neto_v1"]))),
        SimpleNamespace(tipo=33, rut_norm=n["rut_cliente2"], rut=j.rut("venta2.rut", n["rut_cliente2"]),
                        razon=j.texto("venta2.razon_social", f"ZQX{G}COMPRADOR Dos SpA", f"ZQX{G}COMPRADOR"),
                        folio=j.texto("venta2.folio", n["folio_v2"]), fecha=f"17/{m}/{a}",
                        neto=j.monto("venta2.neto", n["neto_v2"]), iva=j.monto("venta2.iva", _iva(n["neto_v2"])),
                        total=j.monto("venta2.total", n["neto_v2"] + _iva(n["neto_v2"]))),
    ]
    j.compras = [
        SimpleNamespace(tipo=33, rut_norm=n["rut_proveedor1"], rut=j.rut("compra1.rut", n["rut_proveedor1"]),
                        razon=j.texto("compra1.razon_social", f"ZQX{G}PROVEEDOR Uno SpA", f"ZQX{G}PROVEEDOR"),
                        folio=j.texto("compra1.folio", n["folio_c1"]), fecha=f"09/{m}/{a}",
                        neto=j.monto("compra1.neto", n["neto_c1"]), iva=j.monto("compra1.iva", _iva(n["neto_c1"])),
                        total=j.monto("compra1.total", n["neto_c1"] + _iva(n["neto_c1"]))),
        SimpleNamespace(tipo=33, rut_norm=n["rut_proveedor2"], rut=j.rut("compra2.rut", n["rut_proveedor2"]),
                        razon=j.texto("compra2.razon_social", f"ZQX{G}ABASTECE Dos Ltda", f"ZQX{G}ABASTECE"),
                        folio=j.texto("compra2.folio", n["folio_c2"]), fecha=f"21/{m}/{a}",
                        neto=j.monto("compra2.neto", n["neto_c2"]), iva=j.monto("compra2.iva", _iva(n["neto_c2"])),
                        total=j.monto("compra2.total", n["neto_c2"] + _iva(n["neto_c2"]))),
    ]
    j.fecha_venta1 = j.fecha("venta1.fecha", f"{a}-{m}-05")
    # lo que el sistema calcula con esos documentos también es dato tributario: no puede quedar sumado en claro
    j.debito = j.monto("cierre.debito_fiscal", sum(d.iva for d in j.ventas))
    j.credito = j.monto("cierre.credito_fiscal", sum(d.iva for d in j.compras))
    j.base_ventas = j.monto("cierre.ventas_netas", sum(d.neto for d in j.ventas))
    j.total_compras = j.monto("cierre.compras_totales", sum(d.total for d in j.compras))
    j.alerta_pendientes_iva = j.monto("sii.alerta.pendientes_iva", n["alerta_pendientes"])
    j.alerta_observados_iva = j.monto("sii.alerta.observados_iva", n["alerta_observados"])
    j.aviso_texto = j.texto("sii.aviso.texto", f"ZQX{G}AVISO giro por multa del SII", f"ZQX{G}AVISO")
    j.aviso_monto = j.monto("sii.aviso.monto", n["aviso_monto"])
    j.dj_nombre = j.texto("sii.dj.nombre", f"ZQX{G}DJ 1887", f"ZQX{G}DJ")
    # un libro con una celda que no se puede leer (mes anterior): su contenido no puede terminar en un registro
    j.periodo_ilegible = j.periodo("sii.periodo_del_libro_ilegible", n["periodo_ilegible"])
    j.celda_ilegible = j.texto("sii.celda_ilegible", f"ZQX{G}CELDAMALA")
    # ---- asiento a mano y libro subido a mano (solo con sus grupos encendidos en la prueba)
    j.glosa = j.texto("asiento.glosa", f"ZQX{G}GLOSA ajuste a mano", f"ZQX{G}GLOSA")
    j.asiento_monto = j.monto("asiento.monto", n["asiento_monto"])
    j.asiento_fecha = f"{a}-{m}-28"
    j.subida_razon = j.texto("subida.razon_social", f"ZQX{G}SUBIDA Manual Ltda", f"ZQX{G}SUBIDA")
    j.subida_rut_norm = n["rut_subida"]
    j.subida_rut = j.rut("subida.rut", n["rut_subida"])
    j.subida_folio = j.texto("subida.folio", n["folio_subida"])
    j.subida_neto = j.monto("subida.neto", n["neto_subida"])
    j.subida_iva = j.monto("subida.iva", _iva(n["neto_subida"]))
    j.subida_total = j.monto("subida.total", n["neto_subida"] + _iva(n["neto_subida"]))
    j.subida_periodo = j.periodo("subida.periodo", n["periodo_subida"])
    # ---- remuneraciones
    j.remu_periodo = j.periodo("remu.periodo", n["periodo_remu"])
    j.trabajador_rut_norm = n["rut_trabajador"]
    j.trabajador_rut = j.rut("trabajador.rut", n["rut_trabajador"])
    j.trabajador_nombres = j.texto("trabajador.nombres", f"Zqx{g}obrero")
    j.trabajador_paterno = j.texto("trabajador.apellido_paterno", f"Zqx{g}paterno")
    j.trabajador_materno = j.texto("trabajador.apellido_materno", f"Zqx{g}materno")
    j.trabajador_email = j.correo("trabajador.email", f"zqx{g}.obrero@canario.invalid")
    j.trabajador_domicilio = j.texto("trabajador.domicilio", f"Calle Zqx{g}casa {n['clave']}", f"Zqx{g}casa")
    j.trabajador_cargo = j.texto("trabajador.cargo", f"Zqx{g}cargo de bodega", f"Zqx{g}cargo")
    j.sueldo = j.monto("trabajador.sueldo_base", n["sueldo"])
    j.colacion = j.monto("trabajador.colacion", n["colacion"])
    j.movilizacion = j.monto("trabajador.movilizacion", n["movilizacion"])
    j.bono_nombre = j.texto("mes.bono.nombre", f"ZQX{G}BONO de temporada", f"ZQX{G}BONO")
    j.bono_monto = j.monto("mes.bono.monto", n["bono"])
    j.anticipo = j.monto("mes.anticipo", n["anticipo"])
    # ---- prescripción
    j.presc_nombre = j.texto("prescripcion.nombre", f"Zqx{g}deudor Zqx{g}prescrito", f"Zqx{g}deudor", f"Zqx{g}prescrito")
    j.presc_rut_norm = n["rut_prescripcion"]
    j.presc_rut = j.rut("prescripcion.rut", n["rut_prescripcion"])
    j.presc_domicilio = j.texto("prescripcion.domicilio", f"Avenida Zqx{g}morada {n['clave']}", f"Zqx{g}morada")
    j.presc_comuna = j.texto("prescripcion.comuna", f"Zqx{g}villa")
    j.presc_correo = j.correo("prescripcion.correo", f"zqx{g}.deudor@canario.invalid")
    j.presc_profesion = j.texto("prescripcion.profesion", f"Zqx{g}oficio")
    j.presc_destino = j.texto("prescripcion.destino", f"Tesorería Zqx{g}regional", f"Zqx{g}regional")
    j.presc_juzgado = j.texto("prescripcion.juzgado", f"Juzgado de Policía Local de Zqx{g}juzgado", f"Zqx{g}juzgado")
    j.presc_periodo = j.periodo("prescripcion.deuda.periodo", n["periodo_deuda"])
    j.presc_impuesto = j.texto("prescripcion.deuda.tipo", f"Zqx{g}impuesto F29", f"Zqx{g}impuesto")
    j.presc_folio = j.texto("prescripcion.deuda.folio", n["folio_deuda"])
    j.presc_monto = j.monto("prescripcion.deuda.monto", n["monto_deuda"])
    j.presc_vencimiento = j.fecha("prescripcion.deuda.vencimiento", n["vencimiento_deuda"])
    j.presc_concesionaria = j.texto("prescripcion.autopista", f"Autopista Zqx{g}peaje", f"Zqx{g}peaje")
    j.presc_cobranza = j.texto("prescripcion.cobranza", f"Cobranzas Zqx{g}cobra", f"Zqx{g}cobra")
    j.presc_peaje_monto = j.monto("prescripcion.peaje.monto", n["monto_peaje"])
    j.presc_peaje_vencimiento = j.fecha("prescripcion.peaje.vencimiento", n["vencimiento_peaje"])
    j.presc_patente = j.texto("prescripcion.patente", f"ZQ{G[:2]}{n['clave'][:4]}")
    j.presc_rol = j.texto("prescripcion.rol", f"ROL-ZQX{G}-{n['clave']}", f"ZQX{G}-{n['clave']}")
    j.presc_observacion = j.texto("prescripcion.observacion", f"Falta el certificado Zqx{g}observa de la deuda",
                                  f"Zqx{g}observa")
    j.presc_respuesta = j.texto("prescripcion.respuesta", f"Listo, va el antecedente Zqx{g}responde", f"Zqx{g}responde")
    j.presc_ingreso = j.texto("prescripcion.ingreso", f"ZQX{G}INGRESO-{n['clave']}")
    j.presc_correo_destino = j.correo("prescripcion.correo_destino", f"zqx{g}destino@autopista.invalid")
    return j


A = _titular("A", "alfa", {
    "telefono": "56980705473", "clave": "32893", "rut_empresa": "44713120-K", "rut_representante": "45847362-5",
    "rut_sii": "41378747-5", "periodo": "2019-03", "periodo_ilegible": "2018-11",
    "rut_cliente1": "45662475-8", "rut_cliente2": "41237436-3", "rut_proveedor1": "40067716-6", "rut_proveedor2": "43031399-1",
    "folio_v1": "32207961462", "folio_v2": "59801049319", "folio_c1": "58935445760", "folio_c2": "93082156697",
    "neto_v1": 2981679563, "neto_v2": 2685126943, "neto_c1": 2599672073, "neto_c2": 3345610133,
    "alerta_pendientes": 1505732989, "alerta_observados": 1142090993, "aviso_monto": 4428834257,
    "asiento_monto": 5274758851, "rut_subida": "42689344-4", "folio_subida": "66885952023", "neto_subida": 8085973003, "periodo_subida": "2019-08",
    "periodo_remu": "2019-04", "rut_trabajador": "46066273-7", "sueldo": 2847193, "colacion": 3036899, "movilizacion": 9349289, "bono": 1362759, "anticipo": 1158427,
    "rut_prescripcion": "45880347-1", "periodo_deuda": "2017-08", "folio_deuda": "20603627895", "monto_deuda": 2379279491, "vencimiento_deuda": "2017-09-12",
    "monto_peaje": 9474737401, "vencimiento_peaje": "2018-02-14",
})

B = _titular("B", "beta", {
    "telefono": "56951054832", "clave": "81320", "rut_empresa": "46193418-8", "rut_representante": "40791468-6",
    "rut_sii": "41489517-4", "periodo": "2019-05", "periodo_ilegible": "2018-12",
    "rut_cliente1": "43885121-6", "rut_cliente2": "43010119-6", "rut_proveedor1": "44356486-1", "rut_proveedor2": "45715148-9",
    "folio_v1": "34015253457", "folio_v2": "12718363949", "folio_c1": "84339745051", "folio_c2": "91486063613",
    "neto_v1": 1442092217, "neto_v2": 3142001321, "neto_c1": 1597644527, "neto_c2": 4308828739,
    "alerta_pendientes": 3434060561, "alerta_observados": 1997128921, "aviso_monto": 1660509691,
    "asiento_monto": 9951454519, "rut_subida": "43965733-2", "folio_subida": "56227984123", "neto_subida": 7382825029, "periodo_subida": "2019-10",
    "periodo_remu": "2019-06", "rut_trabajador": "42918947-0", "sueldo": 2613847, "colacion": 1273001, "movilizacion": 3716627, "bono": 1479263, "anticipo": 1205639,
    "rut_prescripcion": "48435783-8", "periodo_deuda": "2017-11", "folio_deuda": "62713512305", "monto_deuda": 2178257099, "vencimiento_deuda": "2017-12-12",
    "monto_peaje": 3117396883, "vencimiento_peaje": "2018-05-16",
})

# ---------------------------------------------------------------- marcas que no son de una empresa

P = Juego("P")  # público: personas que usan el sitio sin cuenta (firma, revisión gratis, chat, WhatsApp)
P.firma_nombre = P.texto("firma.nombre", "Zqxfirma Zqxpeticion", "Zqxfirma", "Zqxpeticion")
P.firma_rut_norm = "46887171-8"
P.firma_rut = P.rut("firma.rut", P.firma_rut_norm)
P.firma_email = P.correo("firma.email", "zqxcorreofirma@canario.invalid")
P.firma_ref = P.texto("firma.ref", "zqxref-campana-64125")
P.falla_nombre = P.texto("firma_fallida.nombre", "Zqxfalla Zqxrebote", "Zqxfalla", "Zqxrebote")  # su correo no sale
P.falla_rut_norm = "47835216-6"
P.falla_rut = P.rut("firma_fallida.rut", P.falla_rut_norm)
P.falla_email = P.correo("firma_fallida.email", "zqxcorreorebote@canario.invalid")
P.revision_nombre = P.texto("revision.nombre", "Zqxrevisa Zqxgratis", "Zqxrevisa", "Zqxgratis")
P.revision_rut_norm = "49442898-9"
P.revision_rut = P.rut("revision.rut", P.revision_rut_norm)
P.revision_email = P.correo("revision.email", "zqxcorreorevision@canario.invalid")
P.revision_telefono_digitos = "56991804763"
P.revision_telefono = P.telefono("revision.telefono", P.revision_telefono_digitos)
P.revision_que_pasa = P.texto("revision.que_pasa", "Me llegó una citación Zqxquepasa por el IVA de 2019", "Zqxquepasa")
P.revision_origen = P.texto("revision.origen", "zqxorigen12")
P.chat_sesion = P.secreto("chat.sesion", "zqxsesionchat34507934")
P.chat_mensaje = P.texto("chat.mensaje", "Hola, tengo una duda Zqxmensajechat sobre mi F29", "Zqxmensajechat")
P.chat_respuesta = P.texto("chat.respuesta", "Claro: Zqxrespuestaia, tu F29 vence el 20.", "Zqxrespuestaia")
P.chat_clave = P.secreto("chat.clave_escrita_por_error", "ZqxClaveChat97406323")
P.chat_comentario = P.texto("chat.comentario_libre", "Zqxcomentariolibre no me sirvió nada")
P.lead_nombre = P.texto("lead.nombre", "Zqxlead Zqxinteresado", "Zqxlead", "Zqxinteresado")
P.lead_empresa = P.texto("lead.empresa", "ZQXPROSPECTO Ltda", "ZQXPROSPECTO")
P.lead_rut_norm = "44676034-3"
P.lead_rut = P.rut("lead.rut_empresa", P.lead_rut_norm)
P.lead_correo = P.correo("lead.correo", "zqxcorreocontacto@canario.invalid")
P.lead_interes = P.texto("lead.interes", "zqxinteres_rebaja")
P.lead_resumen = P.texto("lead.resumen", "Tiene una multa Zqxresumenlead por F29 atrasado", "Zqxresumenlead")
P.derivacion_motivo = P.texto("derivacion.motivo", "zqxmotivo_multa")
P.derivacion_resumen = P.texto("derivacion.resumen", "Citación Zqxresumenderiva del SII para mañana", "Zqxresumenderiva")
P.derivacion_contacto = P.correo("derivacion.contacto", "zqxderiva.contacto@canario.invalid")
P.wa_telefono_digitos = "56948006016"
P.wa_telefono = P.telefono("whatsapp.telefono", P.wa_telefono_digitos)
P.wa_perfil = P.texto("whatsapp.nombre_perfil", "Zqxperfilwa")
P.wa_mensaje = P.texto("whatsapp.mensaje", "Necesito ayuda Zqxmensajewa con una multa", "Zqxmensajewa")
P.wa_respuesta = P.texto("whatsapp.respuesta", "Te ayudamos: Zqxrespuestawa.", "Zqxrespuestawa")
P.wa_id_mensaje = P.secreto("whatsapp.id_mensaje", "wamid.ZQXCANARIOMENSAJE")

C = Juego("C")  # cuenta creada con el celular (código por WhatsApp), con su empresa
C.nombre = C.texto("cuenta.nombre", "Zqxmovil Zqxcelular", "Zqxmovil", "Zqxcelular")
C.telefono_digitos = "56935218746"
C.telefono_ = C.telefono("cuenta.telefono", C.telefono_digitos)
C.email = C.correo("cuenta.email", "zqxcorreomovil@canario.invalid")
C.empresa_nombre = C.texto("empresa.nombre", "ZQXTELEFONICA Limitada", "ZQXTELEFONICA")
C.empresa_rut_norm = "47521968-6"
C.empresa_rut = C.rut("empresa.rut", C.empresa_rut_norm)

E = Juego("E")  # cuenta creada con un código al correo, con su empresa
E.nombre = E.texto("cuenta.nombre", "Zqxbuzon Zqxcodigo", "Zqxbuzon", "Zqxcodigo")
E.email = E.correo("cuenta.email", "zqxcorreobuzon@canario.invalid")
E.telefono_digitos = "56929461537"
E.telefono_ = E.telefono("cuenta.telefono", E.telefono_digitos)
E.empresa_nombre = E.texto("empresa.nombre", "ZQXCASILLA SpA", "ZQXCASILLA")
E.empresa_rut_norm = "48197352-K"
E.empresa_rut = E.rut("empresa.rut", E.empresa_rut_norm)

K = Juego("K")  # Kickoff: el abogado y quien corre las órdenes de administración
K.abogado_nombre = K.texto("abogado.nombre", "Zqxabogada Zqxkickoff", "Zqxabogada", "Zqxkickoff")
K.abogado_email = K.correo("abogado.email", "zqxletrada.bandeja@kickoff.invalid")
K.abogado_password = K.secreto("abogado.password", "Zqx-abogada-Clave-Kickoff")
K.usuario_computador = K.texto("admin.usuario_del_computador", "zqxusuariopc")

# Lo que delata una contraseña guardada fuera del sobre: el prefijo de su derivado (app/miva/cuentas.py)
DERIVADO_PASSWORD = Marca("derivado_de_contraseña", "pbkdf2_sha256", "texto", "-")

JUEGOS = (A, B, C, E, P, K)
TODAS: list[Marca] = [m for j in JUEGOS for m in j.marcas] + [DERIVADO_PASSWORD]


def de(*letras: str) -> list[Marca]:
    """Marcas de esos juegos («A», «B», «C», «E», «P», «K», «-»)."""
    return [m for m in TODAS if m.de in letras]


def por_nombre(nombre: str) -> Marca:
    return next(m for m in TODAS if m.nombre == nombre)


def nueva(nombre: str, valor, tipo: str = "texto", de_: str = "-") -> Marca:
    """Marca suelta, por ejemplo un valor que el sistema calculó y entregó a su dueño (un líquido a pago)."""
    return Marca(nombre, str(valor), tipo, de_)


def inferir(valores: dict, de_: str = "-") -> list[Marca]:
    """Marcas a partir de valores sueltos, deduciendo el tipo de cada uno: entero → monto; RUT → rut; celular
    chileno → teléfono; con «@» → correo; AAAA-MM-DD → fecha; AAAA-MM → período; lo demás, texto. Para quien
    sembró sus propios datos (por ejemplo la prueba del traspaso) y quiere pasarlos por el buscador."""
    import re

    salida = []
    for nombre, valor in valores.items():
        if isinstance(valor, bool) or valor is None:
            raise ValueError(f"{nombre}: un sí/no o un vacío no sirve de marca")
        if isinstance(valor, int):
            tipo, texto = "monto", str(abs(valor))
        else:
            texto = str(valor).strip()
            compacto = re.sub(r"[\s.()-]", "", texto)
            if re.fullmatch(r"\d{1,2}\.?\d{3}\.?\d{3}-?[\dkK]", texto):
                limpio = texto.replace(".", "").replace("-", "").upper()
                tipo, texto = "rut", f"{int(limpio[:-1])}-{limpio[-1]}"
            elif re.fullmatch(r"\+?(56)?9\d{8}", compacto) and not texto.isdigit():
                tipo, texto = "telefono", "56" + compacto.lstrip("+")[-9:]
            elif "@" in texto:
                tipo = "correo"
            elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", texto):
                tipo = "fecha"
            elif re.fullmatch(r"\d{4}-\d{2}", texto):
                tipo = "periodo"
            else:
                tipo = "texto"
        if len(texto) < 6:
            raise ValueError(f"{nombre}: «{texto}» es demasiado corto para buscarlo sin coincidencias por azar")
        salida.append(Marca(nombre, texto, tipo, de_))
    return salida


def confusiones() -> list[str]:
    """Pares de marcas distintas en que una forma de la primera aparece dentro de una forma de la segunda (también
    en base64 y hexadecimal). Tiene que volver vacía: si no, un hallazgo no diría de quién es el dato y un cruce
    entre titulares no se distinguiría. Lo comprueba tests/test_canario_cifrado.py."""
    from .buscador import Buscador

    todas = Buscador(TODAS)
    salida = set()
    for m in TODAS:
        for f in formas(m):
            for h in todas.en_texto(f.aguja, ""):
                otra = h.marca
                if otra is m or (otra.tipo == "periodo" and m.tipo == "fecha" and otra.de == m.de):
                    continue  # una fecha contiene su mes: es el mismo dato, del mismo titular
                if otra.de == m.de and ("base64" in h.forma or "hexadecimal" in h.forma):
                    continue  # dos textos del mismo titular que parten igual se parecen en base64: el dueño no cambia
                salida.add(f"{otra.nombre} ({h.forma}) aparece dentro de {m.nombre} ({f.nombre})")
    return sorted(salida)
