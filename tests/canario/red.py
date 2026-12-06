"""Red simulada del canario: nada sale de verdad y todo lo que el programa intenta enviar hacia afuera queda
guardado para revisarlo (dirección, cabeceras y cuerpo).

Se engancha en el transporte de las dos bibliotecas de conexión que usa el programa (`httpx` y la del SDK de
Anthropic, `httpx2`), así que captura cualquier llamada, venga de `httpx.post`, de un cliente propio o del SDK, sin
depender de qué módulo la hace. Un destino que no esté en `RESPUESTAS` recibe un error y queda anotado en
`desconocidos`: el canario exige que esa lista quede vacía.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from urllib.parse import urlsplit

RESEND, WHATSAPP, ANTHROPIC, AVISOS = "api.resend.com", "graph.facebook.com", "api.anthropic.com", "avisos.canario.invalid"
URL_AVISOS = f"https://{AVISOS}/contacto-nuevo"


@dataclass
class Salida:
    metodo: str
    url: str
    cabeceras: dict[str, str]
    cuerpo: str
    etapa: str = ""  # qué estaba haciendo el canario (lo fija la prueba)

    @property
    def destino(self) -> str:
        return urlsplit(self.url).hostname or ""

    def json(self):
        try:
            return json.loads(self.cuerpo)
        except ValueError:
            return None

    def texto(self) -> str:
        """Todo lo que ve quien recibe la solicitud. La credencial de la cabecera de autorización no se incluye:
        es de prueba y no es un dato de nadie."""
        cabeceras = "\n".join(f"{k}: {v}" for k, v in self.cabeceras.items()
                              if k.lower() not in ("authorization", "x-api-key"))
        return f"{self.metodo} {self.url}\n{cabeceras}\n\n{self.cuerpo}"


@dataclass
class RedSimulada:
    salidas: list[Salida] = field(default_factory=list)
    desconocidos: list[str] = field(default_factory=list)
    etapa: str = ""
    # respuestas del asistente, en orden: cada una es la lista «content» de un mensaje (texto o uso de herramienta),
    # o una función que la arma a partir de la solicitud recibida
    guion_ia: list = field(default_factory=list)
    # destino -> (código, cuerpo) para simular que un proveedor responde con error
    fallas: dict[str, tuple[int, str]] = field(default_factory=dict)

    def hacia(self, destino: str) -> list[Salida]:
        return [s for s in self.salidas if s.destino == destino]

    def correos(self) -> list[dict]:
        """Los correos entregados al proveedor de correo: {to, subject, text, etapa}."""
        salida = []
        for s in self.hacia(RESEND):
            d = s.json() or {}
            salida.append({"to": (d.get("to") or [""])[0], "subject": d.get("subject", ""), "text": d.get("text", ""),
                           "etapa": s.etapa})
        return salida

    def _responder(self, s: Salida) -> tuple[int, object]:
        if s.destino in self.fallas:
            return self.fallas[s.destino]
        if s.destino == RESEND:
            return 200, {"id": "correo-simulado"}
        if s.destino == WHATSAPP:
            return 200, {"messaging_product": "whatsapp", "messages": [{"id": "wamid.simulado"}]}
        if s.destino == AVISOS:
            return 200, {"ok": True}
        if s.destino == ANTHROPIC:
            contenido = self.guion_ia.pop(0) if self.guion_ia else [{"type": "text", "text": "Listo."}]
            if callable(contenido):  # respuesta que depende de lo que se preguntó
                contenido = contenido(s)
            herramienta = any(b.get("type") == "tool_use" for b in contenido)
            pedido = s.json() or {}
            return 200, {"id": f"msg_canario_{len(self.salidas)}", "type": "message", "role": "assistant",
                         "model": pedido.get("model", "modelo"), "content": contenido,
                         "stop_reason": "tool_use" if herramienta else "end_turn", "stop_sequence": None,
                         "usage": {"input_tokens": 10, "output_tokens": 10}}
        self.desconocidos.append(f"{s.metodo} {s.url}")
        return 599, {"error": "destino no simulado"}

    def instalar(self, monkeypatch) -> "RedSimulada":
        red = self

        def gancho(modulo):
            def handle_request(transporte, request):
                cuerpo = request.read().decode("utf-8", errors="replace")
                s = Salida(request.method, str(request.url), dict(request.headers), cuerpo, red.etapa)
                red.salidas.append(s)
                codigo, respuesta = red._responder(s)
                if isinstance(respuesta, str):
                    return modulo.Response(codigo, text=respuesta, request=request)
                return modulo.Response(codigo, json=respuesta, request=request)

            def asincrono(transporte, request):
                raise AssertionError("El canario no espera llamadas asíncronas hacia afuera: " + str(request.url))

            monkeypatch.setattr(modulo.HTTPTransport, "handle_request", handle_request)
            monkeypatch.setattr(modulo.AsyncHTTPTransport, "handle_async_request", asincrono)

        import httpx

        gancho(httpx)
        try:
            import httpx2
        except ImportError:  # SDK antiguo: usa httpx
            pass
        else:
            gancho(httpx2)
        return self
