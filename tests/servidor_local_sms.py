"""Arranque LOCAL para probar a mano, en el navegador, el código por SMS de la clave del SII.

En desarrollo no se envía ningún SMS: el canal «simulado» deja el código solo en la memoria del proceso, sin
escribirlo en registros, respuestas ni en la base (app/miva/verificacion_sms.py). Este archivo arranca el mismo
servidor de siempre y, además, muestra ese código en ESTA ventana, para poder escribirlo en la pantalla.

Uso, desde la carpeta del código:

    .\\.venv\\Scripts\\python.exe tests\\servidor_local_sms.py

y abrir http://localhost:8080/mi-iva (tiene que ser el puerto 8080: es el origen que el sitio acepta en desarrollo).
El código para entrar con el correo también aparece en esta ventana, como siempre.

Por qué no debilita producción:
- No cambia ni agrega nada dentro de app/: no hay ruta de desarrollo ni respuesta que devuelva el código.
- Vive en tests/, que no entra a la imagen (el Dockerfile no copia tests y .dockerignore lo deja fuera).
- Se niega a partir con ENTORNO=produccion, en Cloud Run (K_SERVICE o CLOUD_RUN_JOB) o si el canal no es «simulado».
- Aunque alguien lo forzara, el canal simulado lanza un error en producción antes de guardar el código.

Mostrar el código en la ventana es una excepción deliberada a «el código nunca queda en registros», acotada a este
archivo y a un computador de desarrollo. El número de celular no se muestra.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
PUERTO = 8080  # el origen http://localhost:8080 es el que seguridad.exigir_origen acepta fuera de producción


def motivo_para_no_partir(entorno=None) -> str | None:
    """Primera revisión, solo con las variables de entorno y antes de cargar nada de la aplicación: ni en Cloud Run
    ni con ENTORNO=produccion. Devuelve el motivo, o None si se puede seguir."""
    e = os.environ if entorno is None else entorno
    if e.get("K_SERVICE") or e.get("CLOUD_RUN_JOB"):
        return "Esto es solo para un computador de desarrollo: no parte en Cloud Run (K_SERVICE o CLOUD_RUN_JOB)."
    if (e.get("ENTORNO") or "").strip().lower() == "produccion":
        return "Esto es solo para un computador de desarrollo: no parte con ENTORNO=produccion."
    return None


def preparar(mostrar=print):
    """Segunda revisión, ya con la configuración cargada (ENTORNO también puede venir del archivo .env), y el cambio
    que hace falta: cada código que el canal simulado «envía» se muestra en la ventana. Devuelve una función que
    deja el canal como estaba (la usan las pruebas)."""
    motivo = motivo_para_no_partir()
    if motivo:
        raise SystemExit(motivo)
    from app.config import en_cloud_run
    from app.miva import verificacion_sms

    config = verificacion_sms.config  # la misma configuración que mira el canal simulado
    if config.produccion or en_cloud_run():
        raise SystemExit("Esto es solo para un computador de desarrollo: no parte en producción.")
    if (config.sms_canal or "").strip().lower() != "simulado":
        raise SystemExit("Solo funciona con SMS_CANAL=simulado (así viene en desarrollo): con otro canal no hay "
                         "código de prueba que mostrar.")
    simulado = verificacion_sms._simulado
    enviar = simulado.enviar

    def enviar_y_mostrar(numero: str, codigo: str) -> None:
        enviar(numero, codigo)  # el simulado de siempre: guarda en memoria y se niega a correr en producción
        mostrar(f"\n   >>> CÓDIGO DE PRUEBA (SMS de la clave del SII): {codigo}   (dura 10 minutos)\n")  # sin el número

    simulado.enviar = enviar_y_mostrar

    def deshacer() -> None:
        simulado.__dict__.pop("enviar", None)

    return deshacer


def main() -> None:
    motivo = motivo_para_no_partir()
    if motivo:
        raise SystemExit(motivo)  # antes de cargar la aplicación
    os.chdir(RAIZ)
    if str(RAIZ) not in sys.path:
        sys.path.insert(0, str(RAIZ))
    preparar(lambda texto: print(texto, flush=True))
    import uvicorn

    from app.main import app

    print(f"\nMi IVA en tu computador: http://localhost:{PUERTO}/mi-iva\n"
          "El código de prueba del SMS va a aparecer en esta ventana. Para detener: Ctrl + C.\n", flush=True)
    # el objeto app y un solo proceso: el mismo proceso que guarda el código en memoria es el que lo muestra
    uvicorn.run(app, host="127.0.0.1", port=PUERTO)


if __name__ == "__main__":
    main()
