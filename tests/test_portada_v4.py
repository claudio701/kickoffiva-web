"""Vista previa de la portada con el diseño v4 (29-11-2026): mismas reglas que la portada (Kidzalito fuera del
titular y de los temas de impuestos, textos A1-A3), noindex y fuera del sitemap."""


def test_portada_v4(cliente):
    r = cliente.get("/portada-v4")
    assert r.status_code == 200
    assert "noindex" in r.headers["X-Robots-Tag"]
    t = r.text
    hero = t.split('<header class="v4-dark"')[1].split("</header>")[0]
    assert "Kidzalito" not in hero and "kidzalito-grande" not in hero
    assert "Y un equipo que te ayuda a estar al día." in hero
    assert "Si yo entiendo el IVA" not in t and "cofundador" not in t.lower()
    educa = t.split('id="educacion-financiera"')[1].split("</section>")[0]
    for fuera in ("multa", "F29", "SII", "data-abrir"):
        assert fuera not in educa, fuera
    assert 'id="resultado"' in t and 'id="iva"' in t and "/static/js/sitio.js" in t
    assert "/portada-v4" not in cliente.get("/sitemap.xml").text


# decisión del dueño 03-12-2026: guías fuera del código (aquí estaba la prueba de las guías, que solo probaba sus páginas)


def test_equipo_sin_sandra(cliente):
    t = cliente.get("/portada-v4").text
    assert "Sandra Martínez" not in t and "Carlos Gutiérrez" in t
