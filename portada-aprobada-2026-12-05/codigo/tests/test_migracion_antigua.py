"""Migración de cuentas antiguas (deploy/migracion-antigua/migrar.py) con un export ficticio pequeño."""

import base64
import hashlib
import importlib.util
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import func, select

from app import claves_sii
from app.cifrado import cifrador
from app.db import sesion
from app.miva.cuentas import verificar_password
from app.modelos import Auditoria, Consentimiento, Documento, Empresa, Usuario

_RUTA = os.path.join(os.path.dirname(__file__), "..", "deploy", "migracion-antigua", "migrar.py")
_spec = importlib.util.spec_from_file_location("migrar_antigua", _RUTA)
migrar = importlib.util.module_from_spec(_spec)
sys.modules["migrar_antigua"] = migrar  # dataclasses lo necesita
_spec.loader.exec_module(migrar)

SECRETO_ANTIGUO = "secreto-antiguo-de-prueba"


def _utc(fecha):
    # SQLite devuelve naive; PostgreSQL puede devolver un offset de la sesión.
    return fecha.replace(tzinfo=timezone.utc) if fecha.tzinfo is None else fecha.astimezone(timezone.utc)


def _pbkdf2_webcrypto(password: str, iteraciones=100_000) -> str:
    """Formato típico de un backend en Cloudflare (Web Crypto limita a 100.000 iteraciones)."""
    sal = os.urandom(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), sal, iteraciones)
    return f"pbkdf2${iteraciones}${base64.b64encode(sal).decode()}${base64.b64encode(h).decode()}"


def _cifrar_como_antes(texto: str) -> str:
    """Igual que encryptSecret (v2) de api/crypto.ts del código del Drive."""
    sal, iv = os.urandom(16), os.urandom(12)
    llave = hashlib.scrypt(SECRETO_ANTIGUO.encode(), salt=sal, n=16384, r=8, p=1, dklen=32)
    ct = AESGCM(llave).encrypt(iv, texto.encode(), None)
    datos, tag = ct[:-16], ct[-16:]
    b = lambda x: base64.b64encode(x).decode()  # noqa: E731
    return ".".join(["v2", b(sal), b(iv), b(tag), b(datos)])


def _export(correo_a: str, correo_b: str) -> dict:
    return {
        "usuarios": [
            {"id": 1, "email": correo_a.upper(), "nombre": "Ana Pérez", "telefono": "+56 9 1111 2222",
             "passwordHash": _pbkdf2_webcrypto("clave-antigua-1"), "createdAt": "2025-09-28 14:00:00"},
            {"id": 2, "email": correo_b, "nombre": "Beto Soto", "telefono": "",
             "password_hash": "$2b$12$abcdefghijklmnopqrstuuJ6v1m5S0wGQ0t3a1gJ6v1m5S0wGQ0t3", "created_at": "2025-10-01T10:00:00Z"},
            {"id": 3, "email": correo_a, "nombre": "Ana repetida", "password_hash": None},
            {"id": 4, "email": None, "nombre": "Sin correo", "password_hash": None},
        ],
        "empresas": [
            {"id": 10, "usuario_id": 1, "nombre": "Panadería Ana SpA", "rut": "11.111.111-1", "tasaPpm": 0.25,
             "sii_rut": "12345678-5", "sii_clave_cifrada": _cifrar_como_antes("clave-sii-secreta")},
            {"id": 11, "usuario_id": 1, "nombre": "Mala", "rut": "12345678-0"},
            {"id": 12, "usuario_id": 2, "nombre": "Beto Ltda", "rut": "22222222-2"},
        ],
        "documentos": [
            {"id": 100, "empresa_id": 10, "periodo": "2025-09", "libro": "ventas", "tipo_dte": 33, "folio": 1,
             "fecha": "2025-09-05", "rut": "12345678-5", "razon_social": "Cliente Uno", "neto": 10000, "iva": 1900, "total": 11900},
            {"id": 101, "empresa_id": 10, "periodo": "202509", "libro": "compras", "tipoDte": 33, "folio": "77",
             "fecha": "2025-09-06", "rut": "22222222-2", "razonSocial": "Proveedor", "neto": 5000, "iva": 950, "total": 5950},
            {"id": 102, "empresa_id": 10, "periodo": "2025-13", "libro": "ventas", "tipo_dte": 33, "folio": 2},
        ],
        "consentimientos": [
            {"id": 1000, "usuario_id": 1, "tipo": "terminos", "otorgado": True, "fecha": "2025-09-28T14:00:00Z",
             "version": "2025-09", "texto": "Acepto los términos de KickoffIVA."},
            {"id": 1001, "usuario_id": 2, "tipo": "terminos", "otorgado": True, "fecha": None},
        ],
    }


def _correos():
    u = uuid.uuid4().hex[:10]
    return f"ana-{u}@ejemplo.cl", f"beto-{u}@ejemplo.cl"


def _total(modelo):
    with sesion() as s:
        return s.scalar(select(func.count()).select_from(modelo))


def test_convertir_hash():
    nuevo, estado = migrar.convertir_hash(_pbkdf2_webcrypto("x" * 10))
    assert estado == "conservado_iteraciones_bajas" and verificar_password("x" * 10, nuevo)
    # Werkzeug (sal en texto, digesto hex)
    sal = "abcSAL"
    h = hashlib.pbkdf2_hmac("sha256", b"pw-werkzeug", sal.encode(), 600_000).hex()
    nuevo, estado = migrar.convertir_hash(f"pbkdf2:sha256:600000${sal}${h}")
    assert estado == "conservado" and verificar_password("pw-werkzeug", nuevo)
    # sal y digesto en hex
    sal_b = os.urandom(16)
    h = hashlib.pbkdf2_hmac("sha256", b"pw-hex", sal_b, 1000).hex()
    nuevo, _ = migrar.convertir_hash(f"pbkdf2_sha256:1000:{sal_b.hex()}:{h}")
    assert verificar_password("pw-hex", nuevo)
    assert migrar.convertir_hash("$2b$12$xyz")[0] == "!"
    assert migrar.convertir_hash("$argon2id$v=19$...")[1] == "algoritmo_distinto:argon2"
    assert migrar.convertir_hash(None) == ("!", "sin_password")
    assert migrar.convertir_hash("md5:abc")[1] == "algoritmo_desconocido"


def test_ensayo_sin_base_no_escribe_y_reporta(tmp_path):
    a, b = _correos()
    archivo = tmp_path / "export.json"
    archivo.write_text(json.dumps(_export(a, b)), encoding="utf-8")
    antes = _total(Usuario)
    salida = tmp_path / "informe.json"
    assert migrar.main([str(archivo), "--sin-base", "--informe", str(salida)]) == 0
    assert _total(Usuario) == antes
    inf = json.loads(salida.read_text(encoding="utf-8"))
    c = inf["conteos"]
    assert inf["modo"] == "ensayo" and inf["esquema"] == "canonico"
    assert c["usuarios_en_export"] == 4 and c["usuarios_a_migrar"] == 2
    assert c["empresas"] == 2 and c["documentos"] == 2 and c["consentimientos"] == 1
    assert c["password:conservado_iteraciones_bajas"] == 1 and c["password:algoritmo_distinto:bcrypt"] == 1
    assert c["clave_sii_reingresar"] == 1
    tipos = {(x["tipo"], x["id_antiguo"]) for x in inf["conflictos"]}
    assert {("correo_duplicado_en_export", "3"), ("sin_correo", "4"), ("empresa_rut_invalido", "11"),
            ("documento_periodo_invalido", "102"), ("consentimiento_sin_fecha_o_tipo", "1001")} <= tipos
    # el informe no lleva datos personales
    texto = salida.read_text(encoding="utf-8")
    assert a not in texto and "Ana" not in texto and "11.111.111" not in texto


def test_aplicar_escribe_con_modelos_y_es_idempotente():
    a, b = _correos()
    norm = migrar.normalizar(_export(a, b))
    op = migrar.Opciones()
    plan = migrar.planificar(norm, op, migrar.consulta_existencia())
    hechos = migrar.aplicar(plan, op)
    assert hechos["usuarios_migrados"] == 2 and hechos["empresas"] == 2 and hechos["documentos"] == 2
    c = cifrador()
    with sesion() as s:
        u = s.scalar(select(Usuario).where(Usuario.email_hash == c.indice(a, "email")))
        assert verificar_password("clave-antigua-1", u.password_hash)  # entra con su contraseña de siempre
        assert u.telefono_hash is None  # sin --vincular-celular no se habilita entrar por WhatsApp
        assert u.abrir()["email"] == a and u.abrir()["nombre"] == "Ana Pérez"
        assert u.datos_cifrados.startswith("v2.") and u.rol is None
        assert _utc(u.creado) == datetime(2025, 9, 28, 14, tzinfo=timezone.utc)
        e = s.get(Empresa, u.empresa_activa_id)
        assert e.abrir()["rut"] == "11111111-1" and e.datos_cifrados.startswith("v2.")
        assert e.tasa_ppm == Decimal("0.25")  # la tasa va por el campo del sobre
        assert e.sii_clave_cifrada is None  # sin --migrar-claves-sii la persona la vuelve a ingresar
        docs = list(s.scalars(select(Documento).where(Documento.empresa_id == e.id)))
        assert {d.libro for d in docs} == {"ventas", "compras"} and {d.origen for d in docs} == {"migrado"}
        assert {(d.folio, d.razon_social, d.neto) for d in docs} == {("1", "Cliente Uno", 10000), ("77", "Proveedor", 5000)}
        evento = s.scalars(select(Auditoria).where(Auditoria.evento == "migracion_antigua").order_by(Auditoria.id.desc())).first()
        assert evento.detalle == {"formato": "canonico", "filas": 2, "empresas": 2} and evento.actor == "consola"
        cons = list(s.scalars(select(Consentimiento).where(Consentimiento.titular_hash == c.indice(a, "email"))))
        assert len(cons) == 1 and cons[0].origen == "migracion" and cons[0].version_texto == "ant:2025-09"
        assert _utc(cons[0].creado) == datetime(2025, 9, 28, 14, tzinfo=timezone.utc)
        ub = s.scalar(select(Usuario).where(Usuario.email_hash == c.indice(b, "email")))
        assert ub.password_hash == "!"  # bcrypt: restablecer
        assert not list(s.scalars(select(Consentimiento).where(Consentimiento.titular_hash == c.indice(b, "email"))))
    usuarios, docs = _total(Usuario), _total(Documento)
    plan2 = migrar.planificar(migrar.normalizar(_export(a, b)), op, migrar.consulta_existencia())
    assert plan2.conteos["usuarios_ya_migrados_o_existentes"] == 2 and not plan2.usuarios
    assert migrar.aplicar(plan2, op)["usuarios_migrados"] == 0
    assert _total(Usuario) == usuarios and _total(Documento) == docs


def test_migrar_clave_sii_y_vincular_celular():
    a, b = _correos()
    op = migrar.Opciones(migrar_claves_sii=True, vincular_celular=True, antigua_encryption_key=SECRETO_ANTIGUO)
    plan = migrar.planificar(migrar.normalizar(_export(a, b)), op, migrar.consulta_existencia())
    hechos = migrar.aplicar(plan, op)
    assert hechos["claves_sii_migradas"] == 1
    c = cifrador()
    with sesion() as s:
        u = s.scalar(select(Usuario).where(Usuario.email_hash == c.indice(a, "email")))
        assert u.telefono_hash == c.indice("56911112222", "telefono")
        e = s.get(Empresa, u.empresa_activa_id)
        assert claves_sii.descifrar(e.sii_clave_cifrada, e.id, "clave") == "clave-sii-secreta"
        assert claves_sii.descifrar(e.sii_rut_cifrado, e.id, "rut") == "12345678-5"


def test_clave_sii_con_llave_equivocada_no_se_migra():
    a, b = _correos()
    op = migrar.Opciones(migrar_claves_sii=True, antigua_encryption_key="otra")
    hechos = migrar.aplicar(migrar.planificar(migrar.normalizar(_export(a, b)), op, migrar.consulta_existencia()), op)
    assert hechos["claves_sii_no_descifradas_reingresar"] == 1 and hechos["usuarios_migrados"] == 2


def test_esquema_drive_kimi_sin_contrasenas():
    tablas = {
        "users": [{"id": "7", "unionId": "kimi-7", "name": "Carla", "email": "carla@ejemplo.cl", "role": "user",
                   "createdAt": "2025-09-20 12:00:00"},
                  {"id": "8", "unionId": "kimi-8", "name": "Admin", "email": "admin@ejemplo.cl", "role": "admin"}],
        "notif_prefs": [{"userId": "7", "canal": "whatsapp", "whatsapp": "+56933334444"}],
        "sii_credentials": [{"userId": "7", "rut": "12345678-5", "claveCifrada": "v2.a.b.c.d"}],
        "iva_closes": [{"userId": "7", "period": "2025-09", "isDemo": "0"}, {"userId": "7", "period": "2025-08", "isDemo": "1"}],
    }
    plan = migrar.planificar(migrar.normalizar(tablas), migrar.Opciones())
    assert plan.esquema == "drive-kimi"
    assert plan.conteos["password:sin_password:oauth_kimi"] == 1
    assert plan.conteos["usuarios_sin_forma_de_entrar_hasta_restablecer"] == 1
    assert plan.conteos["clave_sii_sin_empresa_reingresar"] == 1
    assert plan.no_migrables == {"iva_closes": 1}
    assert {x["tipo"] for x in plan.conflictos} == {"rol_admin_omitido"}


def test_lectores_pg_dump_y_csv(tmp_path):
    dump = tmp_path / "dump.sql"
    dump.write_text(
        "SET client_encoding = 'UTF8';\n"
        'COPY public.users (id, email, "passwordHash", nombre) FROM stdin;\n'
        "1\tana@ejemplo.cl\tpbkdf2$1$c2Fs$aGFzaA==\tAna\\tPérez\n"
        "2\t\\N\t\\N\tSin correo\n"
        "\\.\n", encoding="utf-8")
    t = migrar.leer_export(dump)
    assert t["users"][0]["nombre"] == "Ana\tPérez" and t["users"][1]["email"] is None
    carpeta = tmp_path / "csv"
    carpeta.mkdir()
    (carpeta / "usuarios.csv").write_text("id,email,nombre\n1,ana@ejemplo.cl,Ana\n2,,Beto\n", encoding="utf-8")
    (carpeta / "notif_prefs.tsv").write_text("userId\twhatsapp\n7\tNULL\n8\t+56933334444\n", encoding="utf-8")
    t = migrar.leer_export(carpeta)
    assert t["usuarios"][1]["email"] is None
    assert t["notif_prefs"][0]["whatsapp"] is None and t["notif_prefs"][1]["whatsapp"] == "+56933334444"
    norm = migrar.normalizar(t)
    assert norm.esquema == "canonico" and len(norm.usuarios) == 2


def test_aplicar_y_sin_base_son_incompatibles(tmp_path):
    archivo = tmp_path / "e.json"
    archivo.write_text("{}", encoding="utf-8")
    assert migrar.main([str(archivo), "--aplicar", "--sin-base"]) == 2


@pytest.mark.parametrize("modo,esperado", [("auto", True), ("texto", False)])
def test_sal_como(modo, esperado):
    sal = os.urandom(8)
    h = hashlib.pbkdf2_hmac("sha256", b"pw", sal, 1000)
    guardado = f"pbkdf2$1000${base64.b64encode(sal).decode()}${base64.b64encode(h).decode()}"
    nuevo, _ = migrar.convertir_hash(guardado, modo)
    assert verificar_password("pw", nuevo) is esperado
