"""Hallazgo 6: la «lista cerrada» de orígenes no incluye uno que el programa escribe hoy.

`deploy/migracion-antigua/migrar.py` agrega consentimientos directamente (sin `consentimientos.registrar`) con
`origen="migracion"`, que no está en `consentimientos.ORIGENES`. La prueba de P6
(`test_registrar_rechaza_un_origen_fuera_de_la_lista`) afirma «todo origen que usa hoy el programa está en la lista».
Si P7 valida la columna contra ORIGENES (o se agrega un CHECK), las filas migradas quedan fuera de formato.

Integración final (21-11-2026): copiada de /home/claude/rev/f-p6/ENTREGA/pruebas/test_hallazgo_6.py; con la corrección 6 aplicada, pasa."""

import re
from pathlib import Path

from app import consentimientos

RAIZ = Path(__file__).resolve().parent.parent


def test_todo_origen_que_escribe_el_programa_esta_en_la_lista():
    fuente = (RAIZ / "deploy" / "migracion-antigua" / "migrar.py").read_text(encoding="utf-8")
    (origen,) = re.findall(r'^ORIGEN_CONSENTIMIENTO\s*=\s*"([^"]+)"', fuente, re.M)
    assert "Consentimiento(" in fuente and "origen=ORIGEN_CONSENTIMIENTO" in fuente
    assert origen in consentimientos.ORIGENES, f"{origen!r} se escribe en consentimientos.origen y no está en ORIGENES"
