"""El equipo de Kickoff que se muestra en la portada (sección «El equipo», id="equipo").

Texto entregado por el dueño (22-11-2026). El 29-11-2026 el dueño sacó a Sandra Martínez. Orden decidido por el dueño
el 03-12-2026, CEO primero («el CEO va arriba de todo»). No agregar datos que él no haya entregado (años de experiencia,
cargos anteriores, etc.).

Fotos: cuando exista static/img/equipo/<archivo>.jpg, la tarjeta la muestra sola; mientras no exista, se ve un
círculo con las iniciales. No hace falta tocar código para agregar una foto: basta con copiar el archivo.
"""

from __future__ import annotations

from .config import RAIZ

CARPETA_FOTOS = RAIZ / "static" / "img" / "equipo"

EQUIPO = [
    {"nombre": "Claudio Carrasco L.", "cargo": "CEO y fundador",
     "estudios": "Ingeniero comercial, magíster en Tributación Internacional",
     "iniciales": "CC", "archivo": "claudio-carrasco.jpg"},
    {"nombre": "Carlos Gutiérrez", "cargo": "Director tributario senior", "estudios": "Contador auditor, MBA en Finanzas",
     "iniciales": "CG", "archivo": "carlos-gutierrez.jpg"},
    {"nombre": "Marcelo Ramírez", "cargo": "Abogado", "estudios": "Magíster en Tributario",
     "iniciales": "MR", "archivo": "marcelo-ramirez.jpg"},
    {"nombre": "Carla Ibarra", "cargo": "Asistente social", "estudios": "Magíster en Recursos Humanos",
     "iniciales": "CI", "archivo": "carla-ibarra.jpg"},
    {"nombre": "Diego Fuentealba", "cargo": "Director de IA",
     "estudios": "Ingeniero civil, magíster en Inteligencia Artificial",
     "iniciales": "DF", "archivo": "diego-fuentealba.jpg"},
    # confirmado por el dueño (22-11-2026): integrante nuevo, sin más credenciales
    {"nombre": "Carlos Pérez de Arce", "cargo": "Periodista", "estudios": "",
     "iniciales": "CP", "archivo": "carlos-perez-de-arce.jpg"},
]


def listar() -> list[dict]:
    """Las tarjetas en orden, con «foto» (ruta pública) solo si el archivo existe."""
    tarjetas = []
    for p in EQUIPO:
        foto = CARPETA_FOTOS / p["archivo"]
        tarjetas.append({**p, "foto": f"/static/img/equipo/{p['archivo']}" if foto.is_file() else ""})
    return tarjetas
