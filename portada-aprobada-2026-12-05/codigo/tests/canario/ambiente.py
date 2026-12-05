"""Ambiente del canario: la aplicación trabajando sobre una base aparte, con la red simulada, los registros
capturados y las salidas configuradas como en producción (los correos y los códigos «salen» de verdad hacia el
proveedor simulado, en vez de quedar en el registro como en desarrollo).

Cada recorrido del canario se ejecuta dentro de `amb.recorrido(nombre)`. Al salir, termine bien o mal, se busca
todo lo nuevo: la base completa, los registros, lo impreso por las órdenes, lo enviado hacia afuera y lo
respondido a quien no era dueño de los datos. Si aparece una marca se lanza `HallazgoCanario`, que dice dónde.
Si el recorrido no pudo terminar se lanza `RecorridoIncompleto`."""

from __future__ import annotations

import contextlib
import io
import json
import logging
from datetime import timedelta
from types import SimpleNamespace

import pytest

from . import declaradas
from . import marcas as M
from .base import BaseAparte, base_aparte
from .buscador import Buscador, Hallazgo, informe, revisar_base
from .red import ANTHROPIC, RESEND, URL_AVISOS, WHATSAPP, RedSimulada, Salida


class RecorridoIncompleto(Exception):
    """El recorrido no pudo llegar al final: una ruta o una orden del sistema falló antes."""


class HallazgoCanario(AssertionError):
    """Apareció una marca donde no puede estar (o una clave prohibida en la auditoría)."""


# ---------------------------------------------------------------- lo que puede salir hacia afuera (lista corta)

def _correos_conocidos() -> dict[str, tuple[set[str], set[str], str]]:
    """Dirección -> (marcas permitidas en el texto, marcas permitidas en el asunto, quién es). Diseño, sección h:
    al titular le llega su primer nombre y lo que el abogado le pide; al abogado, nada del cliente; a la autopista
    o cobranza, la carta del deudor (con su nombre y RUT en el cuerpo, nunca el RUT en el asunto)."""
    conocidos = {}
    for j in (M.A, M.B, M.C, M.E):
        letra = j.de.lower()
        conocidos[j.email] = ({f"{letra}.cuenta.nombre.1"}, set(), f"cuenta {j.de}")
    for j in (M.A, M.B):
        letra = j.de.lower()
        suyas = {m.nombre for m in j.marcas if m.nombre.startswith(f"{letra}.prescripcion.")}
        conocidos[j.presc_correo] = ({f"{letra}.prescripcion.nombre.1", f"{letra}.prescripcion.observacion",
                                      f"{letra}.prescripcion.ingreso"}, set(), f"deudor {j.de}")
        conocidos[j.presc_correo_destino] = (suyas, {f"{letra}.prescripcion.nombre.1", f"{letra}.prescripcion.nombre.2"},
                                             f"autopista o cobranza del caso {j.de}")
    # petición «No más abusos» (voluntaria): al firmante le llega un saludo sin nombre y el enlace para confirmar o
    # el aviso de que ya había firmado. Nada de lo que escribió en el formulario (ni su nombre: el correo puede ir a
    # parar a otra persona), ni su RUT, su región o de dónde llegó, y nada en el asunto
    conocidos[M.P.firma_email] = (set(), set(), "firmante de la petición")
    conocidos[M.P.falla_email] = (set(), set(), "persona que firma o pide un código de acceso y su correo rebota")
    conocidos[M.K.abogado_email] = (set(), set(), "abogado de Kickoff")
    return conocidos


# Lo que puede ir al proveedor del asistente, según lo que el canario estaba haciendo: la conversación de la propia
# persona (es el producto) y, solo con CLASIFICADOR_IA encendido, nombres de proveedores. Nunca RUT, folios, montos
# ni una clave escrita por error.
A_LA_IA = {
    "chat": ("p.chat.mensaje", "p.chat.respuesta", "p.lead.", "p.derivacion."),
    "whatsapp": ("p.whatsapp.mensaje", "p.whatsapp.nombre_perfil", "p.whatsapp.respuesta"),
    "proveedores con error": ("p.whatsapp.mensaje", "p.whatsapp.nombre_perfil", "p.whatsapp.respuesta"),
    "clasificar con IA": ("a.compra1.razon_social", "a.compra2.razon_social", "b.compra1.razon_social",
                          "b.compra2.razon_social"),
}


def revisar_salida(b: Buscador, s: Salida) -> list[Hallazgo]:
    """Marcas que van en una solicitud hacia afuera y que no están en la lista corta de lo permitido."""
    lugar = f"salida hacia {s.destino}"
    cuerpo = s.json()
    if s.destino == RESEND and isinstance(cuerpo, dict):
        para = str((cuerpo.get("to") or [""])[0])
        texto_ok, asunto_ok, quien = _correos_conocidos().get(para.lower(), (set(), set(), "DESTINATARIO DESCONOCIDO"))
        salida = []
        for clave, valor in cuerpo.items():
            permitidas = {"text": texto_ok, "subject": asunto_ok}.get(clave, set())
            for h in b.en_texto(valor if isinstance(valor, str) else json.dumps(valor, ensure_ascii=False), lugar,
                                f"{s.etapa}: correo a {quien}, campo «{clave}»"):
                propia_direccion = h.marca.tipo == "correo" and h.marca.valor.lower() == para.lower()
                if h.marca.nombre not in permitidas and not propia_direccion:
                    salida.append(h)
        salida += b.en_texto(s.url, lugar, f"{s.etapa}: dirección")
        return salida
    todo = b.en_texto(s.texto(), lugar, s.etapa)
    if s.destino == WHATSAPP and isinstance(cuerpo, dict):
        # a WhatsApp va el número de quien recibe, el texto de la respuesta a esa persona y, al marcar un mensaje
        # como leído, el identificador que el propio WhatsApp le puso a ese mensaje
        para = str(cuerpo.get("to") or "")
        permitidas = {"p.whatsapp.respuesta"} if para == M.P.wa_telefono_digitos else set()
        if cuerpo.get("status") == "read":
            permitidas = {"p.whatsapp.id_mensaje"}
        return [h for h in todo if not (h.marca.nombre in permitidas or (h.marca.tipo == "telefono" and h.marca.valor == para))]
    if s.destino == ANTHROPIC:
        prefijos = A_LA_IA.get(s.etapa, ())
        return [h for h in todo if not h.marca.nombre.startswith(prefijos)]
    return todo  # aviso de contacto nuevo y cualquier otro destino: nada


# ---------------------------------------------------------------- ambiente

class _Captura(logging.Handler):
    """Guarda cada registro como lo vería quien lee Cloud Logging: mensaje ya armado y la traza si la hay."""

    def __init__(self, amb: "Ambiente"):
        super().__init__(logging.INFO)
        self.amb, self._formato = amb, logging.Formatter()

    def emit(self, r: logging.LogRecord) -> None:
        try:
            texto = f"{r.name} {r.levelname} {r.getMessage()}"
        except Exception:  # noqa: BLE001 - un mensaje mal armado igual se revisa
            texto = f"{r.name} {r.levelname} {r.msg!r} {r.args!r}"
        if r.exc_info:
            texto += "\n" + self._formato.formatException(r.exc_info)
        elif r.exc_text:
            texto += "\n" + r.exc_text
        if r.stack_info:
            texto += "\n" + r.stack_info
        self.amb.registros.append((self.amb.red.etapa, texto))


class Ambiente:
    def __init__(self, base: BaseAparte, red: RedSimulada, app):
        self.base, self.red, self.app = base, red, app
        self.marcas = list(M.TODAS)
        self.buscador = Buscador(self.marcas)
        self.registros: list[tuple[str, str]] = []  # (etapa, texto)
        self.impresos: list[tuple[str, str]] = []  # lo que imprimen las órdenes de administración
        self.ajenas: list[tuple] = []  # (etapa, qué, de quién no puede traer, texto, marcas que sí pueden venir)
        self.estado: dict[str, str] = {}  # recorrido -> «completo», «incompleto: …» o «N hallazgos»
        self.hallazgos: list[Hallazgo] = []  # todo lo encontrado en la sesión
        self.problemas: list[str] = []  # auditoría con claves prohibidas, destinos sin simular
        # Lo que hoy se sabe que falta y de quién es (lo fija la prueba; en la integración queda vacío):
        self.hallazgos_en_espera: dict[tuple[str, str], tuple[str, str]] = {}  # (lugar, marca) -> (paquete, motivo)
        self.problemas_en_espera: dict[str, tuple[str, str]] = {}  # trozo del problema -> (paquete, motivo)
        self.tolerados: dict[str, int] = {}  # lo encontrado que está en espera, con cuántas veces
        self.actores: dict[str, SimpleNamespace] = {}
        self.libros_por: dict[str, str] = {}  # titular -> cómo llegaron sus libros («sii» o «subida»)
        self._vistos = {"registros": 0, "impresos": 0, "salidas": 0, "ajenas": 0, "auditoria": 0, "desconocidos": 0}
        self._informados: set[tuple] = set()

    # ---- pedir cosas al sistema

    def cliente(self):
        """Un navegador nuevo, sin sesión. Los errores del servidor llegan como respuesta 500 (igual que en
        producción) y su traza queda en los registros, que también se revisan."""
        from fastapi.testclient import TestClient

        return TestClient(self.app, headers={"Origin": "http://testserver"}, raise_server_exceptions=False)

    def pedir(self, c, metodo: str, ruta: str, espera=200, **kw):
        """Una solicitud que el recorrido necesita que resulte. Si responde otra cosa, el recorrido queda incompleto."""
        r = c.request(metodo, ruta, **kw)
        esperados = (espera,) if isinstance(espera, int) else tuple(espera)
        if r.status_code not in esperados:
            raise RecorridoIncompleto(f"{metodo} {ruta.split('?')[0]} respondió {r.status_code} (se esperaba "
                                      f"{' o '.join(map(str, esperados))}): {r.text[:160]}")
        return r

    @staticmethod
    def exigir(condicion, que: str) -> None:
        """Algo que el recorrido necesita para seguir (que el dueño vea lo suyo, que una respuesta traiga lo
        pedido). Si no se cumple, el recorrido queda incompleto: no es un hallazgo del canario."""
        if not condicion:
            raise RecorridoIncompleto(que)

    @contextlib.contextmanager
    def directo(self, que: str):
        """Una llamada directa a una función del sistema (el trabajo del SII, una orden de administración). Si
        lanza, el recorrido queda incompleto; lo que imprima se guarda para revisarlo."""
        salida = io.StringIO()
        try:
            with contextlib.redirect_stdout(salida), contextlib.redirect_stderr(salida):
                yield
        except RecorridoIncompleto:
            raise
        except (Exception, SystemExit) as x:  # noqa: BLE001
            raise RecorridoIncompleto(f"{que} falló: {type(x).__name__}: {str(x)[:160]}") from x
        finally:
            if salida.getvalue():
                self.impresos.append((f"{self.red.etapa}: {que}", salida.getvalue()))

    def ajena(self, que: str, respuesta, *letras: str, salvo: tuple[str, ...] = ()) -> None:
        """Anota una respuesta entregada a quien no es dueño de los datos: no puede traer marcas de `letras`.
        `salvo`: finales de nombres de marcas que sí pueden venir porque iban en la propia pregunta (quien pide
        el cierre de un mes recibe de vuelta ese mes)."""
        texto = respuesta if isinstance(respuesta, str) else f"{respuesta.status_code}\n{respuesta.headers}\n{respuesta.text}"
        self.ajenas.append((self.red.etapa, que, letras, texto, salvo))

    def revisar_ajena(self, etapa: str, que: str, letras: tuple, texto: str, salvo: tuple = ()) -> list[Hallazgo]:
        """Las marcas de `letras` que vienen en una respuesta entregada a quien no es su dueño."""
        ajeno = Buscador([m for m in self.marcas if m.de in letras and not (salvo and m.nombre.endswith(salvo))])
        return ajeno.en_texto(texto, f"respuesta a quien no corresponde ({que})", etapa)

    def agregar_marca(self, nombre: str, valor, tipo: str, de: str) -> None:
        """Agrega como marca un valor que el sistema calculó y entregó a su dueño (un líquido a pago, un total).
        No se agrega si ya es una marca o si se confundiría con una."""
        nueva = M.nueva(nombre, valor, tipo, de)
        if len(nueva.valor) < 7 or self.buscador.en_texto(nueva.valor, "") or \
                Buscador([nueva]).en_texto(" ".join(m.valor for m in self.marcas), ""):
            return
        self.marcas.append(nueva)
        self.buscador = Buscador(self.marcas)

    # ---- actores

    def titular(self, j) -> SimpleNamespace:
        """La cuenta del titular `j` (A o B), con su empresa, creada por la ruta de registro la primera vez."""
        if j.de not in self.actores:
            c = self.cliente()
            r = self.pedir(c, "POST", "/api/auth/register", 201, json={
                "nombre": j.nombre, "email": j.email, "password": j.password, "telefono": j.telefono_,
                "consentimiento": {"terminos": True, "whatsapp": True},
                "empresa": {"nombre": j.empresa_nombre, "rut": j.empresa_rut, "giro": j.empresa_giro,
                            "regimen": "propyme_general", "comuna": j.empresa_comuna}}).json()
            self.actores[j.de] = SimpleNamespace(c=c, j=j, usuario_id=r["user"]["id"], empresa_id=r["empresa"]["id"])
        return self.actores[j.de]

    def abogado(self) -> SimpleNamespace:
        if "K" not in self.actores:
            from app import admin

            c = self.cliente()
            r = self.pedir(c, "POST", "/api/auth/register", 201, json={
                "nombre": M.K.abogado_nombre, "email": M.K.abogado_email, "password": M.K.abogado_password,
                "consentimiento": {"terminos": True}}).json()
            with self.directo("orden «abogado»"):
                from sqlalchemy import select as _select
                from app.cifrado import cifrador
                from app.db import sesion as _sesion
                from app.modelos import Usuario
                with _sesion() as s:  # la abogada verificó su correo con el código
                    s.scalar(_select(Usuario).where(Usuario.email_hash == cifrador().indice(
                        M.K.abogado_email.strip().lower(), "email"))).email_verificado = True
                assert admin.rol_abogado(M.K.abogado_email)
            self.actores["K"] = SimpleNamespace(c=c, usuario_id=r["user"]["id"])
        return self.actores["K"]

    # ---- revisar

    def _auditoria_nueva(self) -> list[str]:
        """Filas de auditoría escritas desde la última revisión cuyo detalle no pasa el validador central
        (seguridad.detalle_auditoria): claves fuera de la lista cerrada o valores con otra forma."""
        from sqlalchemy import text

        from app import seguridad

        problemas = []
        with self.base.motor_lectura.connect() as con:
            filas = con.execute(text("SELECT id, evento, detalle FROM auditoria WHERE id > :desde ORDER BY id"),
                                {"desde": self._vistos["auditoria"]}).all()
        for id_, evento, detalle in filas:
            self._vistos["auditoria"] = id_
            if not self.base.limpia:
                continue  # en una base compartida esas filas pueden ser de otras pruebas
            d = json.loads(detalle) if isinstance(detalle, str) else (detalle or {})
            try:
                seguridad.detalle_auditoria(evento, **d)
            except (ValueError, TypeError) as x:
                problemas.append(f"auditoria.detalle del evento «{evento}» (claves: {', '.join(sorted(d))}): {x}")
        return problemas

    def nuevo(self) -> tuple[list[Hallazgo], list[str]]:
        """Todo lo que apareció desde la última revisión: (marcas encontradas, otros problemas)."""
        hs: list[Hallazgo] = []
        r = revisar_base(self.base.motor_lectura, self.buscador)
        for h in r.hallazgos:
            columna = h.donde.removeprefix("base: ")
            if any(columna == c and h.marca.nombre.startswith(p) for c, p in declaradas.MARCAS_PERMITIDAS):
                continue
            clave = (h.donde, h.detalle, h.marca.nombre, h.forma)
            if clave not in self._informados:
                self._informados.add(clave)
                hs.append(h)
        for etapa, texto in self.registros[self._vistos["registros"]:]:
            hs += self.buscador.en_texto(texto, "registro", etapa)
        for etapa, texto in self.impresos[self._vistos["impresos"]:]:
            hs += self.buscador.en_texto(texto, "impreso por una orden", etapa)
        for s in self.red.salidas[self._vistos["salidas"]:]:
            hs += revisar_salida(self.buscador, s)
        for etapa, que, letras, texto, salvo in self.ajenas[self._vistos["ajenas"]:]:
            hs += self.revisar_ajena(etapa, que, letras, texto, salvo)
        problemas = self._auditoria_nueva()
        problemas += [f"solicitud hacia un destino sin simular: {d}"
                      for d in self.red.desconocidos[self._vistos["desconocidos"]:]]
        self._vistos.update(registros=len(self.registros), impresos=len(self.impresos), salidas=len(self.red.salidas),
                            ajenas=len(self.ajenas), desconocidos=len(self.red.desconocidos))
        hs, problemas = self.separar(hs), self.separar_problemas(problemas)
        self.hallazgos += hs
        self.problemas += problemas
        return hs, problemas

    def separar(self, hallazgos: list[Hallazgo], anotar: bool = True) -> list[Hallazgo]:
        """Quita los hallazgos que están en espera de otro paquete (y los anota en `tolerados`)."""
        reales = []
        for h in hallazgos:
            clave = next(((lugar, marca) for lugar, marca in self.hallazgos_en_espera
                          if h.donde == lugar and h.marca.nombre.startswith(marca)), None)
            if clave is None:
                reales.append(h)
            elif anotar:
                paquete, motivo = self.hallazgos_en_espera[clave]
                texto = f"{clave[0]}: {clave[1]} (espera {paquete}: {motivo})"
                self.tolerados[texto] = self.tolerados.get(texto, 0) + 1
        return reales

    def separar_problemas(self, problemas: list[str]) -> list[str]:
        reales = []
        for problema in problemas:
            clave = next((trozo for trozo in self.problemas_en_espera if trozo in problema), None)
            if clave is None:
                reales.append(problema)
            else:
                paquete, motivo = self.problemas_en_espera[clave]
                texto = f"{clave} (espera {paquete}: {motivo})"
                self.tolerados[texto] = self.tolerados.get(texto, 0) + 1
        return reales

    @contextlib.contextmanager
    def recorrido(self, nombre: str):
        """Ejecuta un recorrido y, termine como termine, revisa lo nuevo. Un hallazgo manda sobre lo demás."""
        self.red.etapa = nombre
        error = None
        try:
            yield
        except Exception as x:  # noqa: BLE001 - se revisa igual lo que haya alcanzado a escribir
            error = x
        finally:
            self.red.etapa = ""
        hs, problemas = self.nuevo()
        if hs or problemas:
            self.estado[nombre] = f"{len(hs)} apariciones de marcas, {len(problemas)} otros problemas"
            resto = f"\n(además el recorrido no terminó: {type(error).__name__}: {error})" if error else ""
            raise HallazgoCanario(f"Recorrido «{nombre}»:\n" + "\n".join(problemas) + ("\n" if problemas else "")
                                  + informe(hs) + resto) from error
        if error is not None:
            incompleto = isinstance(error, RecorridoIncompleto)
            self.estado[nombre] = f"{'incompleto' if incompleto else 'falló'}: {str(error)[:300]}"
            raise error
        self.estado[nombre] = "completo"


def _sin_limites(mp: pytest.MonkeyPatch) -> None:
    """Todos los límites por dirección de las rutas quedan holgados: el canario hace decenas de solicitudes desde
    la misma dirección. Se descubren solos (cualquier `LimiteMemoria` de un módulo de rutas)."""
    import importlib
    import pkgutil

    import app.rutas
    from app.miva import acceso_celular
    from app.seguridad import LimiteMemoria

    for info in pkgutil.iter_modules(app.rutas.__path__):
        modulo = importlib.import_module(f"app.rutas.{info.name}")
        for nombre, valor in list(vars(modulo).items()):
            if isinstance(valor, LimiteMemoria):
                mp.setattr(modulo, nombre, LimiteMemoria(maximo=100_000, ventana_seg=60))
    mp.setattr(acceso_celular, "ESPERA_REENVIO", timedelta(0))


@contextlib.contextmanager
def montar():
    """Deja todo listo y entrega el `Ambiente`. Al salir repone la base, la configuración y los registros."""
    from app.config import config
    from app.main import app
    from app.miva import cuentas
    from kiko import agente
    from kiko import config as kcfg

    mp = pytest.MonkeyPatch()
    # Como en producción: el correo y los códigos salen hacia su proveedor (aquí, la red simulada) en vez de
    # quedar en el registro; la clave del SII se acepta como en desarrollo (el navegador de la prueba no cifra)
    cambios = {"resend_api_key": "re_canario_clave_de_prueba", "codigo_canal": "whatsapp", "acceso_celular": True,
               "acceso_correo": True, "sii_clave_en_claro": True}
    previos = {k: getattr(config, k) for k in cambios}
    raiz = logging.getLogger()
    nivel_previo, captura = raiz.level, None
    try:
        with base_aparte() as base:
            amb = Ambiente(base, RedSimulada().instalar(mp), app)
            for k, v in cambios.items():
                object.__setattr__(config, k, v)
            mp.setattr(kcfg, "URL_NOTIFICACION", URL_AVISOS)
            mp.setattr(kcfg, "WA_TOKEN", "token-de-prueba")
            mp.setattr(kcfg, "WA_PHONE_NUMBER_ID", "100200300400")
            mp.setattr(kcfg, "IA_ACTIVA", True)
            mp.setattr(agente, "_cliente", None)
            mp.setattr(cuentas, "ITERACIONES", 1000)
            mp.setenv("AVISAR_ABOGADOS", "1")
            mp.setenv("ABOGADOS_KICKOFF", M.K.abogado_email)
            mp.setenv("RESPONSABLES_TESORERIA", M.K.abogado_email)
            mp.setenv("USER", M.K.usuario_computador)  # no puede terminar en auditoria.actor
            mp.setenv("LOGNAME", M.K.usuario_computador)
            mp.delenv("CLOUD_RUN_JOB", raising=False)
            _sin_limites(mp)
            captura = _Captura(amb)
            raiz.addHandler(captura)
            if raiz.level > logging.INFO or raiz.level == logging.NOTSET:
                raiz.setLevel(logging.INFO)  # el nivel con que corre producción
            yield amb
    finally:
        raiz.setLevel(nivel_previo)
        if captura is not None:
            raiz.removeHandler(captura)
        for k, v in previos.items():
            object.__setattr__(config, k, v)
        mp.undo()
