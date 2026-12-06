"""Se activa al aportar una respuesta real anonimizada y el crédito oficial del mismo período."""
import json
import re
from pathlib import Path

import pytest

from app.miva import rcv
from tests.test_conector_api_documentado import CRED, RESUMEN, _api, _Respuesta
from tests.test_sincronizacion_sii import P, RUT_EMPRESA


def test_credito_de_factura_anulada_y_su_nota_contra_sii():
    fixture = Path(__file__).parent / 'fixtures' / 'sii_anulados_real.json'
    if not fixture.is_file():
        pytest.skip('Falta respuesta real del SII y crédito oficial del mismo período')
    caso = json.loads(fixture.read_text(encoding='utf-8'))
    detalles = caso['detalles_por_tipo']
    assert any(f.get('detAnulado') == 'A' for respuesta in detalles.values()
               for f in respuesta['data'])
    assert any(int(tipo) in rcv.TIPOS_RESTA for tipo in detalles)
    def responder(url):
        if '/resumen/' in url:
            return _Respuesta(caso['resumen'])
        tipo = re.search(r'/detalle/[^/]+/[^/]+/(\d+)/', url).group(1)
        return _Respuesta(detalles[tipo])
    con, _ = _api(responder, url_resumen=RESUMEN)
    contenido = con.descargar(CRED, RUT_EMPRESA, P, 'compras')
    _, lineas = rcv.leer(contenido)
    assert sum(l.iva for l in lineas) == caso['credito_oficial_entero']


