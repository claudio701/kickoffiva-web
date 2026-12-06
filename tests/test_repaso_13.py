from app.miva.conector_sii import _origen

def test_puerto_cero_no_es_el_puerto_predeterminado():
    assert _origen('https://proveedor.invalid:0/x') != _origen('https://proveedor.invalid/x')
