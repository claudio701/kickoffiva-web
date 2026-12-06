"""Cambios del 22-11-2026 (decisión del dueño):

1. Kidzalito queda solo como personaje del curso de educación financiera para niños: no aparece en el titular de
   la portada, no es «cofundador» en ninguna parte y el chat se presenta como «Kiko, el agente de Kickoff»
   (06-12-2026, decisión del dueño: antes «Asistente de KickoffIVA»).
   (25-11-2026, decisión del dueño: en la portada aparece una vez, en la sección del curso, como «gestor de los
   cursos para niños».)
2. Encabezado en dos filas (marca grande; menú por institución con «Servicios» desplegable, «El equipo» y «Regístrate»).
3. Sección «El equipo» (id="equipo") con 6 personas en un orden fijo (7 hasta el 29-11-2026) y, si existe, su foto.
4. Casos de éxito del mes: solo con consentimiento, el mes más reciente, máximo 5; sin casos, fotos referenciales;
   modo maqueta (CASOS_MAQUETA=1) solo fuera de producción.

Los nombres de los casos de estas pruebas son datos de prueba: viven solo aquí, nunca en el sitio publicado.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta

import pytest

from app import equipo as eq
from app import testimonios as tm
from app.config import RAIZ


# ---------- 1. Kidzalito fuera del titular y del chat ----------

def test_portada_sin_kidzalito_en_el_titular(cliente):
    portada = cliente.get("/").text
    hero = portada.split('<header class="hero')[1].split("</header>")[0]
    assert "Kidzalito" not in hero and "kiko-grande" not in hero and "hero-kidz" not in hero
    assert "Si yo entiendo el IVA" not in portada and "cofundador" not in portada.lower()
    assert "Y un equipo que te ayuda a estar al día." in hero
    # la sección del curso es una invitación corta, sin multas, F29 ni SII
    educa = portada.split('id="educacion-financiera"')[1].split("</section>")[0]
    assert 'href="/curso"' in educa
    for fuera in ("multa", "F29", "SII", "data-abrir"):
        assert fuera not in educa, fuera
    # 25-11-2026 (decisión del dueño): Kidzalito es «el gestor de los cursos para niños» y aparece en esta sección,
    # con su dibujo; en ninguna otra parte de la portada
    assert "kiko-grande.jpg" in educa and "gestor de los cursos para niños" in educa
    assert portada.count("kiko-grande") == 1 and "Kidzalito" not in portada.replace(educa, "")
    assert "El sistema calcula. El equipo te acompaña." in portada and "El equipo pelea" not in portada


def test_el_chat_no_se_presenta_como_kidzalito(cliente):
    js = cliente.get("/static/js/kiko-widget.js").text
    assert "Kiko, el agente de Kickoff" in js  # 06-12-2026 (decisión del dueño): antes «Asistente de KickoffIVA»
    assert "Kidzalito" not in js and "cofundador" not in js.lower()
    assert "<img" not in js and "AVATAR" not in js  # sin la cara de un niño: el Agente K es un dibujo SVG propio
    portada = cliente.get("/").text
    assert "data-avatar" not in portada and "kiko.png" not in portada
    from kiko import respaldo
    assert "Kidzalito" not in respaldo.SALUDO and "Kiko, el agente de Kickoff" in respaldo.SALUDO


def test_el_prompt_del_asistente_no_es_kidzalito_y_conserva_sus_reglas():
    from kiko import conocimiento
    p = conocimiento.prompt_sistema()
    assert p.startswith("Eres Kiko, el agente de Kickoff")
    assert "sigue siendo Kiko, el agente de Kickoff" in p and "sigue siendo Kidzalito" not in p
    assert "No eres Kidzalito ni un niño" in p and "personaje del curso" in p
    assert "regla dura" in p and "Nunca pidas, aceptes ni repitas la clave tributaria" in p


def test_kidzalito_solo_en_el_curso_y_el_curso_sin_temas_del_sii(cliente):
    from app.curso import LECCIONES
    curso = cliente.get("/curso").text
    assert "Kidzalito" in curso and "cofundador" not in curso.lower()
    texto = " ".join(" ".join(l.values()) for l in LECCIONES)
    for fuera in ("multa", "SII", "F29", "Mi IVA", "reclam", "tribunal", "art.", "casos gratis", "Kickoff"):
        assert fuera not in texto, fuera
    for ruta in ("/manifest.webmanifest", "/privacidad/", "/offline"):
        assert "Kidzalito" not in cliente.get(ruta).text, ruta


# ---------- 2. Encabezado ----------

def test_encabezado_marca_menu_por_institucion_y_botones(cliente):
    portada = cliente.get("/").text
    nav = portada.split('<nav aria-label="Principal">')[1].split("</nav>")[0]
    assert 'class="cab-marca"' in nav and "KickoffIVA<small class=\"by\">by Consultora Kickoff</small>" in nav
    assert 'aria-controls="menu-servicios"' in nav and 'aria-expanded="false"' in nav and 'id="menu-servicios" hidden' in nav
    lista = nav.split('id="menu-servicios"')[1].split('<li><a href="/#precios">')[0]
    grupos = re.findall(r'class="cab-grupo-t"[^>]*>([^<]+)', lista)
    # decisión del dueño 03-12-2026: fuera de la primera versión. Antes: ["SII", "Tesorería", "Juzgado de Policía Local",
    # "Autopistas"] y el enlace «Sueldos y remuneraciones» al final; ahora solo queda el grupo SII
    assert [g.strip() for g in grupos] == ["SII"]
    assert "Sueldos y remuneraciones" not in lista and "presc=" not in lista
    assert '<a class="btn btn-equipo" href="/#equipo">' in nav and ">Regístrate<" in nav
    # en el celular, el mismo grupo como acordeón (decisión del dueño 03-12-2026: antes eran 4)
    movil = nav.split('id="menu-movil"')[1]
    assert movil.count('<details class="menu-grupo">') == 1
    # la petición «No más abusos» es voluntaria (24-11-2026): un enlace de texto al final de «Servicios» y otro al
    # final del menú del celular; no va entre los botones ni como entrada de primer nivel (más en tests/test_sitio.py)
    peticion = '<a href="/firma">Petición «No más abusos»</a>'
    assert nav.count(peticion) == 2 == nav.count("/firma") == nav.count("No más abusos")
    # decisión del dueño 03-12-2026: fuera de la primera versión. Antes se partía por «Sueldos y remuneraciones» (ya no está)
    assert peticion in lista.split("Multas y anotaciones")[1] and peticion in movil.split('<a href="/mi-iva">Ingresar</a>')[1]
    assert "/firma" not in nav.split('class="nav-acciones"')[1].split('id="menu-movil"')[0]


def test_cada_enlace_del_menu_responde(cliente):
    portada = cliente.get("/").text
    nav = portada.split('<nav aria-label="Principal">')[1].split("</nav>")[0]
    enlaces = set(re.findall(r'<a [^>]*href="(/[^"]*)"', nav))
    # decisión del dueño 03-12-2026: fuera de la primera versión. Antes eran >= 10 (con los 3 enlaces de prescripción y
    # el de sueldos); sin ellos el menú tiene 9 destinos distintos
    assert len(enlaces) >= 9
    for href in enlaces:
        ruta = href.split("#")[0] or "/"
        assert cliente.get(ruta).status_code == 200, href


def test_la_prescripcion_se_abre_con_el_tipo_elegido(cliente):
    miva = cliente.get("/mi-iva?presc=tesoreria").text
    # decisión del dueño 03-12-2026: fuera de la primera versión. Antes la pantalla traía los botones
    # data-presc="tesoreria|jpl|autopista"; la sección salió de Mi IVA y el enlace viejo sigue respondiendo sin ella
    for tipo in ("tesoreria", "jpl", "autopista"):
        assert f'data-presc="{tipo}"' not in miva
    assert 'id="prescripcion"' not in miva
    js = cliente.get("/static/js/prescripcion.js").text
    assert "URLSearchParams(location.search).get('presc')" in js
    # solo se acepta un valor que sea uno de los botones existentes
    assert "find(b => b.dataset.presc === pedido)" in js


# ---------- 3. El equipo ----------

# 29-11-2026: el dueño sacó a Sandra Martínez; quedan 6
# 03-12-2026: orden decidido por el dueño («el CEO va arriba de todo»): Claudio Carrasco L. primero, luego Carlos
# Gutiérrez y Marcelo Ramírez (app/equipo.py)
EQUIPO_ORDEN = ["Claudio Carrasco L.", "Carlos Gutiérrez", "Marcelo Ramírez", "Carla Ibarra",
                "Diego Fuentealba", "Carlos Pérez de Arce"]


def test_seccion_equipo_en_orden_y_con_iniciales(cliente):
    portada = cliente.get("/").text
    sec = portada.split('<section id="equipo"')[1].split("</section>")[0]
    nombres = re.findall(r'<h3 class="persona-nombre">([^<]+)</h3>', sec)
    assert nombres == EQUIPO_ORDEN
    assert sec.count('class="persona-ini"') == 6 and "persona-foto" not in sec
    assert "Periodista" in sec and "Abogado" in sec and "Magíster en Tributario" in sec


def test_la_foto_del_equipo_aparece_sola_si_existe(monkeypatch, tmp_path, cliente):
    monkeypatch.setattr(eq, "CARPETA_FOTOS", tmp_path)
    # 03-12-2026: el dueño puso al CEO primero (app/equipo.py); la foto de prueba es la del primero del orden nuevo
    (tmp_path / "claudio-carrasco.jpg").write_bytes(b"\xff\xd8\xff")
    tarjetas = eq.listar()
    assert tarjetas[0]["nombre"] == "Claudio Carrasco L." and tarjetas[0]["foto"] == "/static/img/equipo/claudio-carrasco.jpg"
    assert all(t["foto"] == "" for t in tarjetas[1:])


# ---------- 4. Casos de éxito ----------

HOY = date.today()


def _caso(mes, nombre, consentimiento=None, **extra):
    c = {"mes": mes, "nombre": nombre, "negocio": "Negocio de prueba", "rubro": "Rubro de prueba", "comuna": "Comuna",
         "problema": "Problema de prueba.", "resultado": "Resultado de prueba.",
         "consentimiento": consentimiento if consentimiento is not None else (HOY - timedelta(days=3)).isoformat()}
    c.update(extra)
    return c


@pytest.fixture
def casos_archivo(monkeypatch, tmp_path):
    archivo = tmp_path / "testimonios.json"
    monkeypatch.setattr(tm, "ARCHIVO", archivo)
    monkeypatch.delenv("CASOS_MAQUETA", raising=False)
    tm._cache["mtime"] = None

    def escribir(datos):
        archivo.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
        tm._cache["mtime"] = None
    yield escribir
    tm._cache["mtime"] = None


def test_portada_muestra_el_mes_mas_reciente_maximo_5_en_orden(casos_archivo, cliente):
    casos_archivo([_caso("2026-10", "Prueba Octubre")]
                  + [_caso("2026-11", f"Prueba Once {i}") for i in range(1, 8)]
                  + [_caso("2026-12", "Prueba Sin Permiso", consentimiento="")])  # sin consentimiento: no cuenta
    assert [c["nombre"] for c in tm.casos_del_mes()] == [f"Prueba Once {i}" for i in range(1, 6)]
    portada = cliente.get("/").text
    assert "Negocios que ya están al día." in portada and "Prueba Once 5" in portada and "Prueba Once 6" not in portada
    assert "Prueba Octubre" not in portada and "Prueba Sin Permiso" not in portada
    assert "Casos reales publicados con autorización de cada persona. Los resultados dependen de cada caso." in portada
    assert "Fotos de referencia" not in portada
    casos = cliente.get("/casos").text
    assert casos.index("Noviembre de 2026") < casos.index("Octubre de 2026") and "Prueba Sin Permiso" not in casos


def test_entrada_sin_consentimiento_o_invalida_no_se_publica(casos_archivo):
    futuro = (HOY + timedelta(days=10)).isoformat()
    casos_archivo([_caso("2026-11", "Sin Fecha", consentimiento=""), _caso("2026-11", "Futura", consentimiento=futuro),
                   _caso("2026-11", "Fecha Mala", consentimiento="ayer"), _caso("2026-13", "Mes Malo"),
                   _caso("2026-11", "Largo", problema="x" * 161), _caso("2026-11", "Sin Comuna", comuna=""),
                   {"mes": "2026-11", "nombre": "Solo Nombre", "consentimiento": HOY.isoformat()}])
    assert tm.casos_por_mes() == [] and tm.casos_del_mes() == []


def test_sin_casos_se_ven_las_fotos_referenciales(casos_archivo, cliente):
    casos_archivo([])
    portada = cliente.get("/").text
    assert "Fotos de referencia: no son clientes de Kickoff" in portada and "Negocios que ya están al día." not in portada
    assert "EJEMPLO" not in portada


def test_modo_maqueta_solo_fuera_de_produccion(casos_archivo, cliente, monkeypatch):
    casos_archivo([])
    monkeypatch.setenv("CASOS_MAQUETA", "1")
    portada = cliente.get("/").text
    sec = portada.split('id="clientes"')[1].split("</section>")[0]
    assert sec.count(">EJEMPLO<") == 5 and sec.count("Nombre del cliente") == 5 and "<img" not in sec
    assert "Casos reales publicados" not in sec  # la maqueta no se presenta como casos reales
    monkeypatch.setenv("ENTORNO", "produccion")
    assert tm.maqueta_activa() is False
    portada = cliente.get("/").text
    assert "EJEMPLO" not in portada and "Fotos de referencia: no son clientes de Kickoff" in portada


def test_el_archivo_publicado_no_trae_casos_inventados():
    """El testimonios.json que se publica no trae casos: los agrega el dueño con datos reales y autorización."""
    datos = json.loads((RAIZ / "static" / "testimonios" / "testimonios.json").read_text(encoding="utf-8"))
    assert [d for d in datos if isinstance(d, dict) and "mes" in d] == []
