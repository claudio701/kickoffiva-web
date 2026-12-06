"""Datos existentes (diseño j.5): una base con filas en la forma antigua (en claro y v1 de verdad, cifrados con el
`cifrar_json` antiguo) pasa por 0014 → «cifrado-total ejecutar» → «verificar» → «limpiar» → 0015, y los modelos
reales leen todo con los valores sembrados. Además: partir desde la 0007 (el caso de producción), corte a medias y
«revertir», fila alterada, repetir «ejecutar», valores que no abren, llaves equivocadas y el asiento con más líneas
que el lote.

Corre siempre en SQLite (Alembic real sobre un archivo temporal). En PostgreSQL corre con tres cuentas, como en
producción: una administradora que crea la base, un migrador dueño de las tablas (sin llaves) y la cuenta
restringida de la aplicación, que es la única que ejecuta el traspaso. Para eso necesita la dirección de la cuenta
administradora: la pone tests/ejecutar_postgresql.py, o la variable KICKOFFIVA_CT_ADMIN_URL.

Todos los datos son inventados."""

from __future__ import annotations

import importlib.util
import json
import os
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.orm import sessionmaker

from app import cifrado, cifrado_total as ct, db, sobre
from app.cifrado import cifrador
from app.miva.modelo_sii import SincronizacionSii
from app.modelos import (Asiento, ConfigRemuneraciones, Contacto, Conversacion, Cuenta, Documento, Empresa,
                         FeedbackChat, Firma, RemuneracionMes, Trabajador, Usuario)
from app.prescripcion.modelo import CausaPrescripcion, DiagnosticoPrescripcion

RAIZ = Path(__file__).resolve().parents[1]
AHORA = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
FRASE_PENDIENTE = "Estamos trayendo tus datos del SII. Toma un par de minutos."
FRASE_DESCONOCIDA = "Frase ZZMARCAFRASE que ya no está en el catálogo."
CTX = {"usuarios": "usuarios.datos", "empresas": "empresas.datos", "firmas": "firmas.datos",
       "contactos": "contactos.datos", "trabajadores": "trabajadores.datos",
       "remuneraciones_mes": "remuneraciones_mes.datos", "diagnosticos_prescripcion": "prescripcion.datos",
       "causas_prescripcion": "prescripcion.causa", "conversaciones": "conversaciones.historial"}
PLAN = (("1.1.03", "Clientes", "activo"), ("1.1.04", "IVA crédito fiscal", "activo"), ("2.1.01", "Proveedores", "pasivo"),
        ("2.1.02", "IVA débito fiscal", "pasivo"), ("2.1.05", "Remuneraciones por pagar", "pasivo"),
        ("4.1.01", "Ventas ZZMARCACUENTA", "ingreso"), ("5.2.01", "Gastos generales", "gasto"),
        ("5.2.02", "Remuneraciones", "gasto"), ("5.2.03", "Arriendos", "gasto"))
# Marcas que no pueden quedar legibles en ninguna columna después de la 0015 (ni salir en lo que imprime una orden)
MARCAS = ("ZZMARCA", "@marca.invalid", "76.543.210-3", "918273641", "174471991", "+56 9 8765 4321",
          "pbkdf2_sha256$600000$", "abogado", "tesoreria", "Maule")


def _url_admin() -> str | None:
    from tests import conftest

    return conftest.QA_ADMIN_URL or os.environ.get("KICKOFFIVA_CT_ADMIN_URL") or None


def _motores():
    sin_pg = pytest.mark.skipif(_url_admin() is None, reason="requiere PostgreSQL (tests/ejecutar_postgresql.py o "
                                                             "KICKOFFIVA_CT_ADMIN_URL)")
    return ["sqlite", pytest.param("postgresql", marks=sin_pg)]


def _migracion(nombre: str):
    ruta = next((RAIZ / "migrations" / "versions").glob(nombre + "_*.py"))
    spec = importlib.util.spec_from_file_location("migracion_" + nombre, ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


# ---------------------------------------------------------------- la base de cada prueba

@dataclass
class BaseDePrueba:
    motor: str  # sqlite | postgresql
    migrador: sa.Engine  # dueño de las tablas; corre las migraciones; sin llaves
    app: sa.Engine  # cuenta de la aplicación: la única que corre el traspaso
    _monkeypatch: pytest.MonkeyPatch
    _cfg: Config

    @property
    def pg(self) -> bool:
        return self.motor == "postgresql"

    def _alembic(self, orden, revision: str) -> None:
        self._monkeypatch.setattr(db, "motor", lambda: self.migrador)
        try:
            orden(self._cfg, revision)
        finally:
            self._monkeypatch.setattr(db, "motor", lambda: self.app)

    def subir(self, revision: str) -> None:
        self._alembic(command.upgrade, revision)

    def bajar(self, revision: str) -> None:
        self._alembic(command.downgrade, revision)

    def revision(self) -> str:
        with self.migrador.connect() as con:
            return con.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()

    def tablas(self) -> dict[str, sa.Table]:
        return ct._reflejar(self.migrador)

    def volcar(self, columnas: dict[str, list[str]] | None = None) -> dict[str, list]:
        """Contenido de las tablas (todas las columnas, o las indicadas), ordenado, para comparar estados."""
        T = self.tablas()
        salida = {}
        with self.migrador.connect() as con:
            for nombre in sorted(columnas or (n for n in T if n != "alembic_version")):
                t = T[nombre]
                cols = [t.c[c] for c in (columnas[nombre] if columnas else sorted(t.c.keys()))]
                salida[nombre] = sorted((repr([_texto(v) for v in f]) for f in con.execute(sa.select(*cols))))
        return salida

    def sesiones(self):
        return sessionmaker(bind=self.app, expire_on_commit=False)


def _texto(v):
    if isinstance(v, datetime):
        v = v if v.tzinfo else v.replace(tzinfo=timezone.utc)
        return v.astimezone(timezone.utc).isoformat()
    if isinstance(v, Decimal):
        return str(v.normalize())
    if isinstance(v, (dict, list)):
        return json.dumps(v, sort_keys=True, ensure_ascii=False)
    return None if v is None else str(v)


def _motor_real(monkeypatch, url: str, limites: tuple[int, int, int]):
    """El mismo motor que arma app/db.py (con sus límites por conexión), apuntando a otra base."""
    monkeypatch.setattr(db, "config", SimpleNamespace(
        cloud_sql_instancia="", database_url=url, db_timeout_consulta_ms=limites[0],
        db_timeout_bloqueo_ms=limites[1], db_timeout_inactiva_ms=limites[2]))
    return db.motor.__wrapped__()


def _roles_sql(migrador: str, app: str) -> list[str]:
    """Las sentencias de deploy/sql/roles.sql que no dependen de Cloud SQL (secciones 1 a 3), con las cuentas de
    la prueba en lugar de las de producción."""
    texto = (RAIZ / "deploy" / "sql" / "roles.sql").read_text(encoding="utf-8")
    texto = texto[:texto.index("-- 4. pgAudit")]
    texto = texto.replace('"kickoffiva-migrador@kickoffiva-prod.iam"', f'"{migrador}"')
    texto = texto.replace('"kickoffiva-app@kickoffiva-prod.iam"', f'"{app}"')
    sin_comentarios = "\n".join(l.split("--")[0] for l in texto.splitlines())
    return [s.strip() for s in sin_comentarios.split(";") if s.strip()]


@pytest.fixture(params=_motores())
def base(request, tmp_path, monkeypatch):
    cfg = Config(str(RAIZ / "alembic.ini"))
    cfg.set_main_option("script_location", str(RAIZ / "migrations"))
    original = db.config
    if request.param == "sqlite":
        motor = _motor_real(monkeypatch, f"sqlite:///{tmp_path / 'traspaso.db'}", (0, 0, 0))
        monkeypatch.setattr(db, "config", original)
        b = BaseDePrueba("sqlite", motor, motor, monkeypatch, cfg)
        monkeypatch.setattr(db, "motor", lambda: b.app)
        monkeypatch.setattr(db, "_fabrica", lambda: sessionmaker(bind=b.app, expire_on_commit=False))
        try:
            yield b
        finally:
            motor.dispose()
        return

    admin_url = sa.make_url(_url_admin())
    rol_app = os.environ.get("APP_DB_ROL") or "kio_qa_app"
    rol_migrador, rol_sii = "ct_migrador", "ct_sii"
    nombre = "ct_" + uuid4().hex[:12]
    admin = sa.create_engine(admin_url, isolation_level="AUTOCOMMIT")
    clave = admin_url.password
    with admin.connect() as con:
        for rol in (rol_migrador, rol_app, rol_sii):
            if not con.execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": rol}).first():
                con.exec_driver_sql(f'CREATE ROLE "{rol}" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE')
            if clave and rol != rol_app:  # misma clave temporal que la cuenta administradora del ejecutor
                con.exec_driver_sql(f'ALTER ROLE "{rol}" PASSWORD ' + "'" + clave.replace("'", "''") + "'")
        con.exec_driver_sql(f'CREATE DATABASE "{nombre}"')
    en_base = sa.create_engine(admin_url.set(database=nombre), isolation_level="AUTOCOMMIT")
    with en_base.connect() as con:
        for sentencia in _roles_sql(rol_migrador, rol_app):
            con.exec_driver_sql(sentencia)
    en_base.dispose()
    monkeypatch.setenv("APP_DB_ROL", rol_app)
    monkeypatch.setenv("SII_DB_ROL", rol_sii)
    migrador = _motor_real(monkeypatch, admin_url.set(username=rol_migrador, database=nombre)
                           .render_as_string(hide_password=False), (0, 0, 0))
    app = _motor_real(monkeypatch, admin_url.set(username=rol_app, database=nombre)
                      .render_as_string(hide_password=False), (15000, 5000, 30000))
    monkeypatch.setattr(db, "config", original)
    b = BaseDePrueba("postgresql", migrador, app, monkeypatch, cfg)
    monkeypatch.setattr(db, "motor", lambda: b.app)
    monkeypatch.setattr(db, "_fabrica", lambda: sessionmaker(bind=b.app, expire_on_commit=False))
    try:
        yield b
    finally:
        migrador.dispose()
        app.dispose()
        with admin.connect() as con:
            con.exec_driver_sql(f'DROP DATABASE IF EXISTS "{nombre}" WITH (FORCE)')
        admin.dispose()


# ---------------------------------------------------------------- siembra en la forma antigua

@dataclass
class Sembrado:
    """Lo que debe decir el sobre de cada fila sembrada: tabla -> {llave primaria: contenido}."""

    esperado: dict[str, dict] = field(default_factory=lambda: defaultdict(dict))
    ids: dict[str, list] = field(default_factory=lambda: defaultdict(list))


def _v1(obj: dict, contexto: str) -> str:
    return cifrador().cifrar_json(obj, contexto)


def sembrar(b: BaseDePrueba, documentos_por_empresa: int = 6, lineas_del_asiento_grande: int = 0) -> Sembrado:
    """Filas en todas las tablas que existan, por SQL, con la forma que escribe el programa antiguo en esa
    revisión: valores v1 cifrados de verdad, montos y textos en claro y líneas de asiento en su tabla."""
    T = b.tablas()
    s = Sembrado()
    c = cifrador()
    with b.migrador.begin() as con:
        def poner(tabla: str, esperado: dict | None = None, **fila):
            t = T[tabla]
            fila = {k: v for k, v in fila.items() if k in t.c}  # columnas que todavía no existen en esta revisión
            pk = con.execute(t.insert().values(**fila)).inserted_primary_key[0]
            s.ids[tabla].append(pk)
            if esperado is not None:
                s.esperado[tabla][pk] = esperado
            return pk

        usuarios = []
        for i, (rol, clave) in enumerate(((None, "pbkdf2_sha256$600000$c2Fs$aGFzaA=="), ("abogado", "!"), (None, "!")), 1):
            # La tercera cuenta entró solo con su celular (sin correo), si esta revisión ya lo permite
            correo = f"persona{i}@marca.invalid" if i < 3 or not T["usuarios"].c.email_hash.nullable else ""
            datos = {"nombre": f"Persona ZZMARCANOMBRE {i}", "email": correo, "telefono": "+56 9 8765 4321"}
            if i == 2:
                datos["email_verificado"] = True
            if i == 3:
                datos["telefono_verificado"] = True
            esperado = {**datos, "password_hash": clave, **({"rol": rol} if rol and "rol" in T["usuarios"].c else {})}
            usuarios.append(poner("usuarios", esperado, email_hash=c.indice(correo, "email") if correo else None,
                                  telefono_hash=c.indice("56987654321", "telefono") if i == 3 else None,
                                  datos_cifrados=_v1(datos, CTX["usuarios"]), password_hash=clave, rol=rol,
                                  intentos_fallidos=0, creado=AHORA))
            poner("sesiones", token_hash=f"{100 + i:064x}", usuario_id=usuarios[-1], creada=AHORA,
                  vence=AHORA + timedelta(days=30))

        empresas = []
        for i, (u, tasa) in enumerate(((usuarios[0], "0.250"), (usuarios[0], "1.500"), (usuarios[1], "0.000")), 1):
            rut = f"76.543.21{i}-3" if i > 1 else "76.543.210-3"
            datos = {"nombre": f"Empresa ZZMARCAEMPRESA {i} SpA", "rut": rut, "giro": "Panadería ZZMARCAGIRO",
                     "regimen": "propyme", "comuna": "Curicó"}
            empresas.append(poner("empresas", {**datos, "tasa_ppm": Decimal(tasa)}, usuario_id=u,
                                  rut_hash=c.indice(rut, "rut_empresa"), datos_cifrados=_v1(datos, CTX["empresas"]),
                                  tasa_ppm=Decimal(tasa), creada=AHORA))
        if "sincronizaciones_sii" in T:
            comunes = dict(via="clave", ultimo_intento=AHORA, solicitada=AHORA, creada=AHORA, actualizada=AHORA)
            situacion = {"f29": [{"periodo": "2026-09", "estado": "ZZMARCASITUACION"}], "avisos": [{"monto": 918273641}]}
            alertas = {"periodo": "2026-10", "pendientes": {"documentos": 2, "iva": 174471991}}
            poner("sincronizaciones_sii", {"documentos": 3, "huellas": {"2026-10:ventas": "ab" * 32}, "alertas": alertas,
                                           "situacion": situacion, "verificado": True},
                  empresa_id=empresas[0], mandatario_avisado=AHORA, mandatario_verificado=AHORA, estado="pendiente",
                  mensaje=FRASE_PENDIENTE, intentos_fallidos=0, documentos=3, huellas={"2026-10:ventas": "ab" * 32},
                  alertas=alertas, situacion=situacion, **comunes)
            # Sin mandato verificado, con una frase fuera del catálogo y con «null» de JSON en una columna opcional
            poner("sincronizaciones_sii", {"documentos": 0, "huellas": {}, "verificado": False},
                  empresa_id=empresas[1], estado="error", mensaje=FRASE_DESCONOCIDA, intentos_fallidos=2,
                  documentos=0, huellas={}, alertas=None, **comunes)

        cuentas = {}
        for e in empresas:
            for codigo, nombre, tipo in PLAN:
                cuentas[(e, codigo)] = poner("cuentas", {"nombre": nombre}, empresa_id=e, codigo=codigo, nombre=nombre,
                                             tipo=tipo)

        def asiento(e, fecha, glosa, origen, lineas, documento_id=None, estado="confirmado"):
            a = poner("asientos", {"fecha": fecha, "periodo": f"{fecha:%Y-%m}", "glosa": glosa, "origen": origen,
                                   "estado": estado, "lineas": [[cod, d, h] for cod, d, h in lineas]},
                      empresa_id=e, fecha=fecha, periodo=f"{fecha:%Y-%m}", glosa=glosa, origen=origen,
                      documento_id=documento_id, estado=estado, creado=AHORA)
            con.execute(T["lineas_asiento"].insert(), [
                {"asiento_id": a, "cuenta_id": cuentas[(e, cod)], "debe": d, "haber": h} for cod, d, h in lineas])
            return a

        n = 0
        for e in empresas[:2]:
            for k in range(documentos_por_empresa):
                n += 1
                libro = "ventas" if k % 3 else "compras"
                periodo = "2026-10" if k < documentos_por_empresa - 1 else "2026-09"
                fecha = date(int(periodo[:4]), int(periodo[5:]), 5 + k % 20) if k != 2 else None
                tipo = 61 if k == 4 else 33  # una nota de crédito, con montos negativos
                signo = -1 if tipo == 61 else 1
                neto, exento = signo * (100000 * n + 918273641 * (n == 1)), signo * 500 * (k == 1)
                iva = signo * (19000 * n + 174471991 * (n == 1))
                cuenta = "5.2.03" if libro == "compras" and k == 0 else None
                contraparte = {"rut": f"1{n:07d}-K", "razon_social": f"Contraparte ZZMARCARAZON {n}"}
                folio = f"ZZMARCAFOLIO{n}" if n == 2 else str(1000 + n)
                doc = poner("documentos", {"periodo": periodo, "libro": libro, "tipo_dte": tipo, "folio": folio,
                                           **({"fecha": fecha} if fecha else {}), **contraparte, "exento": exento,
                                           "neto": neto, "iva": iva, "total": neto + exento + iva,
                                           **({"cuenta_codigo": cuenta} if cuenta else {})},
                            empresa_id=e, periodo=periodo, libro=libro, tipo_dte=tipo, folio=folio, fecha=fecha,
                            contraparte_cifrada=_v1(contraparte, ct.CONTEXTO_CONTRAPARTE), exento=exento, neto=neto,
                            iva=iva, total=neto + exento + iva, origen="sii" if k % 2 else "rcv_csv",
                            cuenta_codigo=cuenta)
                f = fecha or date(int(periodo[:4]), int(periodo[5:]), 1)
                # Como el programa antiguo: los montos negativos cambian de lado y las líneas en cero no se guardan
                if libro == "ventas":
                    crudas = [("1.1.03", neto + exento + iva, 0), ("4.1.01", 0, neto), ("4.1.02", 0, exento),
                              ("2.1.02", 0, iva)]
                    glosa = f"Venta DTE {tipo} N° {folio}"
                else:
                    crudas = [(cuenta or "5.2.01", neto + exento, 0), ("1.1.04", iva, 0), ("2.1.01", 0, neto + exento + iva)]
                    glosa = f"Compra DTE {tipo} N° {folio}"
                lineas = []
                for cod, d, h in crudas:
                    cod = "4.1.01" if cod == "4.1.02" else cod  # el plan de la siembra no trae ventas exentas
                    saldo = d - h
                    if saldo:
                        lineas.append((cod, saldo if saldo > 0 else 0, -saldo if saldo < 0 else 0))
                asiento(e, f, glosa, "rcv", lineas, documento_id=doc)
        e1 = empresas[0]
        asiento(e1, date(2026, 10, 31), "Aporte ZZMARCAGLOSA del dueño", "manual", [("1.1.03", 500000, 0), ("2.1.01", 0, 500000)],
                estado="propuesto")
        asiento(e1, date(2026, 10, 31), "Remuneraciones 2026-10", "remu", [("5.2.02", 918273641, 0), ("2.1.05", 0, 918273641)])
        asiento(e1, date(2026, 10, 15), "Compra DTE 33 N° 77 sin documento", "rcv", [("5.2.01", 1000, 0), ("2.1.01", 0, 1000)])
        if lineas_del_asiento_grande:
            mitad = lineas_del_asiento_grande // 2
            asiento(e1, date(2026, 10, 20), "Asiento grande", "manual",
                    [("1.1.03", 10 + i, 0) for i in range(mitad)] + [("2.1.01", 0, 10 + i) for i in range(mitad)])

        config = {"mutual": "ACHS", "tasa_mutual": 0.93, "sucursal_mutual": "ZZMARCASUCURSAL", "ccaf": "Los Andes"}
        poner("remu_empresas", config, empresa_id=e1, datos=config)
        trabajadores = []
        for i in (1, 2):
            ficha = {"rut": f"1500000{i}-5", "nombre": f"Trabajador ZZMARCATRABAJADOR {i}", "sueldo_base": 918273641,
                     "afp": "Modelo", "domicilio": "Calle ZZMARCADOMICILIO 123"}
            trabajadores.append(poner("trabajadores", ficha, empresa_id=e1, rut_hash=c.indice(ficha["rut"], "rut_trabajador"),
                                      datos_cifrados=_v1(ficha, CTX["trabajadores"]), activo=True, creado=AHORA))
        for trabajador, periodo in ((trabajadores[0], "2026-10"), (trabajadores[1], "2026-10"), (trabajadores[0], "2026-09")):
            mes = {"mes": {"dias": 30, "bono": 174471991}, "liquidacion": {"liquido": 918273641, "nota": "ZZMARCALIQUIDACION"}}
            poner("remuneraciones_mes", {**mes, "periodo": periodo}, empresa_id=e1, trabajador_id=trabajador, periodo=periodo,
                  datos_cifrados=_v1(mes, CTX["remuneraciones_mes"]), actualizado=AHORA)

        if "diagnosticos_prescripcion" in T:
            for i, u in enumerate(usuarios[:2], 1):
                diag = {"categoria": "tesoreria", "persona": {"nombre": f"Deudor ZZMARCADEUDOR {i}", "rut": "76.543.210-3",
                                                             "correo": f"deudor{i}@marca.invalid"},
                        "destino": "TGR", "juzgado": "", "deudas": [{"monto": 918273641, "fecha": "2015-03-01"}]}
                d = poner("diagnosticos_prescripcion", {**diag, "total": 4, "prescritas": 2}, usuario_id=u,
                          categoria="tesoreria", datos_cifrados=_v1(diag, CTX["diagnosticos_prescripcion"]), total=4,
                          prescritas=2, creado=AHORA)
                if "causas_prescripcion" not in T:
                    continue
                pauta = [{"id": "escrito", "texto": "Revisar ZZMARCAPAUTA", "ok": False}]
                historial = [{"fecha": "2026-11-01", "evento": "Creada ZZMARCAHISTORIAL", "actor": "sistema"}]
                # Tres formas de la parte cifrada: con datos, texto vacío y un diccionario vacío cifrado
                privado = {"observaciones": ["Falta ZZMARCAOBSERVACION"], "respuestas": [], "ingreso": "ING-918273641",
                           "correo_destino": "oficina@marca.invalid"}
                for forma, (cifrado_v1, propio) in enumerate(((_v1(privado, CTX["causas_prescripcion"]), privado),
                                                              ("", {}), (_v1({}, CTX["causas_prescripcion"]), {}))):
                    urgente, plazo = forma == 0, date(2026, 12, 1) if forma != 1 else None
                    presentada = date(2026, 10, 30) if forma == 2 else None
                    poner("causas_prescripcion",
                          {**propio, "categoria": "tesoreria", "documento": "carta" if forma else "", "plazo_motivo": "Seguimiento ZZMARCAMOTIVO",
                           "urgente": urgente, "pauta": pauta, "historial": historial,
                           **({"plazo": plazo} if plazo else {}), **({"presentada": presentada} if presentada else {})},
                          diagnostico_id=d, usuario_id=u, categoria="tesoreria", documento="carta" if forma else "",
                          estado="por_revisar", plazo=plazo, plazo_motivo="Seguimiento ZZMARCAMOTIVO", urgente=urgente,
                          pauta=pauta, historial=historial, datos_cifrados=cifrado_v1, presentada=presentada,
                          creada=AHORA, actualizada=AHORA)

        for i in (1, 2, 3):
            firma = {"nombre": f"Firmante ZZMARCAFIRMANTE {i}", "rut": f"1234567{i}-9", "email": f"firma{i}@marca.invalid"}
            ref = "ZZMARCAREF" if i == 1 else None
            poner("firmas", {**firma, "region": "Maule", "revisar_caso": i == 1, "noticias": i == 2, **({"ref": ref} if ref else {})},
                  rut_hash=c.indice(firma["rut"], "rut"), datos_cifrados=_v1(firma, CTX["firmas"]), region="Maule",
                  revisar_caso=i == 1, noticias=i == 2, ref=ref, version_peticion="1", token_hash=None,
                  ip_hash=f"{500 + i:064x}", creada=AHORA, confirmada=AHORA if i == 3 else None,
                  confirmada_dia=AHORA.date() if i == 3 else None)
        lead = {"canal": "web", "interes": "fiscalización", "nombre": "Contacto ZZMARCACONTACTO", "telefono": "+56 9 8765 4321"}
        poner("contactos", lead, id="LEA-00000001", tipo="lead", canal="web", categoria="fiscalización", urgencia=None,
              datos_cifrados=_v1(lead, CTX["contactos"]), estado="nuevo", creado=AHORA)
        derivacion = {"canal": "whatsapp", "motivo": "multa", "urgencia": "alta", "resumen": "Caso ZZMARCARESUMEN"}
        poner("contactos", derivacion, id="DER-00000002", tipo="derivacion", canal="whatsapp", categoria="multa",
              urgencia="alta", datos_cifrados=_v1(derivacion, CTX["contactos"]), estado="nuevo", creado=AHORA)
        for i in (1, 2):
            historial = {"mensajes": [{"role": "user", "content": f"Hola, soy ZZMARCACHAT {i}"},
                                      {"role": "assistant", "content": "Respuesta ficticia"}]}
            poner("conversaciones", historial, canal="web", usuario_hash=f"{600 + i:064x}",
                  historial_cifrado=_v1(historial, CTX["conversaciones"]), version=3, actualizada=AHORA)
        if "feedback_chat" in T:
            poner("feedback_chat", {"motivo": "Comentario ZZMARCAMOTIVOCHAT"}, util=False,
                  motivo="Comentario ZZMARCAMOTIVOCHAT", respuesta_id="a" * 12 + "-1", creado=AHORA)
            poner("feedback_chat", {}, util=True, motivo=None, respuesta_id="a" * 12 + "-2", creado=AHORA)

        # Tablas que el traspaso no toca
        poner("auditoria", evento="exportar_firmas", actor="consola", detalle={"filas": 3}, creado=AHORA)
        poner("consentimientos", titular_hash=f"{700:064x}", tipo="privacidad", otorgado=True, version_texto="1",
              texto_hash="cd" * 32, origen="registro", ip_hash=None, creado=AHORA)
        poner("mensajes_procesados", id_hash=f"{900:064x}", creado=AHORA)
        if "codigos_acceso" in T:
            poner("codigos_acceso", telefono_hash=f"{800:064x}", codigo_hash="ef" * 32, registro_hash=None, intentos=0,
                  usado=False, ip_hash=None, vence=AHORA, creado=AHORA)
    return s


# ---------------------------------------------------------------- comprobaciones compartidas

def _json(valor):
    return json.loads(json.dumps(valor, default=lambda v: v.isoformat() if isinstance(v, date) else str(v)))


def _plano(d: dict) -> dict:
    return {k: v for k, v in _json(d).items() if v is not None}


def sumas_antiguas(b: BaseDePrueba) -> dict:
    """Lo que hoy calcula la base sobre las columnas en claro: IVA, neto y exento por empresa, período y libro, y
    debe y haber por empresa y cuenta (de ahí salen el cierre de IVA y los balances)."""
    with b.migrador.connect() as con:
        docs = {tuple(f[:3]): [int(x) for x in f[3:]] for f in con.execute(sa.text(
            "SELECT empresa_id, periodo, libro, SUM(iva), SUM(neto), SUM(exento), COUNT(*) FROM documentos "
            "GROUP BY empresa_id, periodo, libro"))}
        cuentas = {tuple(f[:2]): [int(x) for x in f[2:]] for f in con.execute(sa.text(
            "SELECT a.empresa_id, c.codigo, SUM(l.debe), SUM(l.haber) FROM lineas_asiento l "
            "JOIN asientos a ON a.id = l.asiento_id JOIN cuentas c ON c.id = l.cuenta_id GROUP BY a.empresa_id, c.codigo"))}
    return {"documentos": docs, "cuentas": cuentas}


def sumas_desde_modelos(b: BaseDePrueba) -> dict:
    """Lo mismo, calculado por los modelos reales después de la 0015 (filtrando por huella, sumando en Python)."""
    docs, cuentas = defaultdict(lambda: [0, 0, 0, 0]), defaultdict(lambda: [0, 0])
    with b.sesiones()() as s:
        for d in s.scalars(sa.select(Documento)):
            assert d.particion_hash == sobre.huella("documentos.particion", d.empresa_id, d.periodo, d.libro)
            g = docs[(d.empresa_id, d.periodo, d.libro)]
            g[0], g[1], g[2], g[3] = g[0] + d.iva, g[1] + d.neto, g[2] + d.exento, g[3] + 1
        for a in s.scalars(sa.select(Asiento)):
            assert a.periodo_hash == sobre.huella("asientos.periodo", a.empresa_id, a.periodo)
            for codigo, debe, haber in a.lineas:
                g = cuentas[(a.empresa_id, codigo)]
                g[0], g[1] = g[0] + debe, g[1] + haber
        assert not s.dirty  # leer no ensucia ni vuelve a sellar
    return {"documentos": dict(docs), "cuentas": dict(cuentas)}


MODELOS = {"usuarios": Usuario, "empresas": Empresa, "sincronizaciones_sii": SincronizacionSii, "documentos": Documento,
           "cuentas": Cuenta, "asientos": Asiento, "remu_empresas": ConfigRemuneraciones, "trabajadores": Trabajador,
           "remuneraciones_mes": RemuneracionMes, "diagnosticos_prescripcion": DiagnosticoPrescripcion,
           "causas_prescripcion": CausaPrescripcion, "firmas": Firma, "contactos": Contacto,
           "conversaciones": Conversacion, "feedback_chat": FeedbackChat}


def modelos_leen_lo_sembrado(b: BaseDePrueba, s: Sembrado) -> None:
    """Los modelos reales, con la cuenta de la aplicación, leen cada fila sembrada con sus valores."""
    with b.sesiones()() as sesion:
        cifrado.autoprueba(sesion)  # la fila testigo que dejó «ejecutar» calza con las llaves cargadas
        for tabla, filas in s.esperado.items():
            for pk, esperado in filas.items():
                obj = sesion.get(MODELOS[tabla], pk)
                assert obj is not None, (tabla, pk)
                if tabla == "conversaciones":
                    abierto = sobre.abrir_suelto(Conversacion, None, obj.sello, obj.historial_cifrado)
                else:
                    abierto = obj.abrir()
                assert _plano(abierto) == _plano(esperado), (tabla, pk)
        # Y por sus campos, con los tipos de Python de siempre
        u1, u2, u3 = (sesion.get(Usuario, i) for i in s.ids["usuarios"])
        assert u1.password_hash.startswith("pbkdf2_sha256$600000$") and (u2.password_hash, u3.password_hash) == ("!", "!")
        assert (u1.email_verificado, u2.email_verificado, u3.telefono_verificado) == (False, True, True)
        e1 = sesion.get(Empresa, s.ids["empresas"][0])
        assert e1.tasa_ppm == Decimal("0.25") and isinstance(e1.tasa_ppm, Decimal)
        doc = sesion.get(Documento, s.ids["documentos"][0])
        assert isinstance(doc.fecha, date) and doc.neto == 100000 + 918273641 and doc.rut == "10000001-K"
        assert doc.cuenta_codigo == "5.2.03" and doc.origen == "rcv_csv"
        sin_fecha = sesion.get(Documento, s.ids["documentos"][2])
        assert sin_fecha.fecha is None and sin_fecha.cuenta_codigo is None and sin_fecha.exento == 0
        a = sesion.get(Asiento, s.ids["asientos"][0])
        assert a.origen == "rcv" and a.estado == "confirmado" and sum(l[1] for l in a.lineas) == sum(l[2] for l in a.lineas)
        assert a.grupo_hash == sobre.huella("asientos.grupo", a.empresa_id, a.periodo, "rcv", "compras")
        manual = next(x for x in (sesion.get(Asiento, i) for i in s.ids["asientos"]) if x.origen == "manual")
        assert manual.estado == "propuesto" and manual.grupo_hash == sobre.huella(
            "asientos.grupo", manual.empresa_id, manual.periodo, "manual", "-")
        sin_doc = next(x for x in (sesion.get(Asiento, i) for i in s.ids["asientos"]) if x.glosa.endswith("sin documento"))
        assert sin_doc.grupo_hash == sobre.huella("asientos.grupo", sin_doc.empresa_id, sin_doc.periodo, "rcv", "compras")
        if s.ids["causas_prescripcion"]:
            c1, c2, c3 = (sesion.get(CausaPrescripcion, i) for i in s.ids["causas_prescripcion"][:3])
            assert (c1.plazo, c2.plazo, c3.presentada) == (date(2026, 12, 1), None, date(2026, 10, 30))
            assert (c1.urgente, c2.urgente, c1.documento, c2.documento) == (True, False, "", "carta")
            assert c1.pauta[0]["id"] == "escrito" and c2.abrir().get("observaciones") is None
        if s.ids["sincronizaciones_sii"]:
            est1, est2 = (sesion.get(SincronizacionSii, i) for i in s.ids["sincronizaciones_sii"])
            assert (est1.verificado, est2.verificado) == (True, False)
            assert (est1.mensaje_codigo, est2.mensaje_codigo) == ("pendiente", None)
            assert est1.documentos == 3 and est2.alertas is None and est1.situacion["avisos"][0]["monto"] == 918273641
        if s.ids["feedback_chat"]:
            con, sin = (sesion.get(FeedbackChat, i) for i in s.ids["feedback_chat"])
            assert con.motivo.startswith("Comentario") and sin.motivo is None
        mes = sesion.get(RemuneracionMes, s.ids["remuneraciones_mes"][0])
        assert mes.periodo == "2026-10" and mes.periodo_hash == sobre.huella("remuneraciones_mes.periodo", mes.empresa_id, "2026-10")
        assert not sesion.dirty and not sesion.new


def buscar_marcas(b: BaseDePrueba, marcas=MARCAS) -> list[str]:
    """Recorre todas las columnas de todas las tablas (cada valor convertido a texto) y devuelve dónde aparece una
    marca. Después de la 0015 no puede aparecer ninguna."""
    hallazgos = []
    T = b.tablas()
    with b.migrador.connect() as con:
        for nombre, t in T.items():
            for fila in con.execute(sa.select(t)).mappings():
                for columna, valor in fila.items():
                    texto = _texto(valor) or ""
                    hallazgos += [f"{nombre}.{columna}: {m}" for m in marcas if m in texto]
    return hallazgos


def lista_para_la_0015(b: BaseDePrueba) -> list[str]:
    """Lo que la propia migración 0015 dice que falta (su función, sin correrla)."""
    with b.migrador.connect() as con:
        T = b.tablas()
        return ct.pendientes_0015(con, T)


def traspasar(b: BaseDePrueba, **opciones) -> None:
    for orden in (ct.ejecutar, ct.verificar, ct.limpiar):
        r = orden(b.app, **opciones)
        assert r.ok, r.lineas()


# ---------------------------------------------------------------- el camino completo

def _camino(b: BaseDePrueba, desde: str, capsys) -> None:
    b.subir(desde)
    s = sembrar(b)
    antes = sumas_antiguas(b)
    assert buscar_marcas(b), "control: en la forma antigua las marcas se leen en la base"
    b.subir("0014")
    assert sumas_antiguas(b) == antes
    with pytest.raises(RuntimeError, match="La 0015 no corre"):
        b.subir("0015")  # con datos sin traspasar se niega
    assert b.revision() == "0014"

    r = ct.ejecutar(b.app)
    assert r.ok, r.lineas()
    for tabla, filas in s.ids.items():
        if tabla in ct._POR_TABLA:
            assert r.tablas[tabla]["convertidas"] == len(filas) == r.tablas[tabla]["filas"], tabla
    assert r.tablas["sesiones"]["borradas"] == 3 and r.tablas["llaves_testigo"]["filas"] == 1
    assert sumas_antiguas(b) == antes, "ejecutar no toca lo antiguo"
    v = ct.verificar(b.app)
    assert v.ok, v.lineas()
    # Todas conformes con lo antiguo; la única sin nada antiguo es el voto sin comentario (cuando hay votos)
    assert v.total("conformes") + v.total("sin_antiguo") == v.total("filas") and v.total("con_problemas") == 0
    assert v.total("sin_antiguo") == len(s.ids["feedback_chat"]) // 2
    assert any("Para la 0015 falta" in n for n in v.notas)
    with pytest.raises(RuntimeError, match="La 0015 no corre"):
        b.subir("0015")  # ejecutada pero sin limpiar: también se niega
    limpia = ct.limpiar(b.app)
    assert limpia.ok, limpia.lineas()
    assert lista_para_la_0015(b) == []
    with b.migrador.connect() as con:
        assert con.execute(sa.text("SELECT count(*) FROM lineas_asiento")).scalar_one() == 0
        # Vaciar es NULL de SQL: una columna JSON con «null» de JSON contaría como valor
        assert con.execute(sa.text("SELECT count(*) FROM sincronizaciones_sii WHERE alertas IS NOT NULL "
                                   "OR situacion IS NOT NULL OR huellas IS NOT NULL")).scalar_one() == 0
        assert con.execute(sa.text("SELECT count(*) FROM causas_prescripcion WHERE pauta IS NOT NULL "
                                   "OR historial IS NOT NULL")).scalar_one() == 0
    despues = ct.verificar(b.app)
    assert despues.ok and despues.total("sin_antiguo") == despues.total("filas"), despues.lineas()
    assert any("cumple todo lo que exige la 0015" in n for n in despues.notas)

    b.subir("0015")
    assert b.revision() == "0015"
    b.subir("head")
    assert b.revision() == "0017"
    b._monkeypatch.setattr(db, "motor", lambda: b.migrador)
    try:
        command.check(b._cfg)  # los modelos y el esquema migrado coinciden
    finally:
        b._monkeypatch.setattr(db, "motor", lambda: b.app)
    assert buscar_marcas(b) == []
    modelos_leen_lo_sembrado(b, s)
    assert sumas_desde_modelos(b) == antes, "el cierre y los balances dan lo mismo que antes"
    contraida = ct.verificar(b.app)
    assert contraida.ok and contraida.total("sin_antiguo") == contraida.total("filas"), contraida.lineas()
    # Con la 0015 aplicada las demás órdenes ya no hacen nada (o se niegan)
    assert ct.ejecutar(b.app).ok and ct.limpiar(b.app).ok
    with pytest.raises(ct.ErrorTraspaso, match="0015"):
        ct.revertir(b.app)
    salida = capsys.readouterr()
    for resultado in (r, v, limpia, despues, contraida):
        texto = "\n".join(resultado.lineas())
        assert not [m for m in MARCAS if m in texto], "una orden nombró contenido"
    assert not [m for m in MARCAS if m in salida.out + salida.err]


def test_desde_la_0013_con_datos_hasta_la_0015(base, capsys):
    _camino(base, "0013", capsys)


def test_desde_la_0007_que_es_el_caso_de_produccion(base, capsys):
    """La base real está en la 0007: las 0008 a 0013 nunca corrieron ahí. Las filas se insertan en esa forma (sin
    teléfono de ingreso, sin rol, sin estado del SII ni comentarios del chat) y suben de una vez hasta la 0014."""
    _camino(base, "0007", capsys)


# ---------------------------------------------------------------- ayudas de los demás casos

def en_la_0014(b: BaseDePrueba, desde: str = "0013", **siembra) -> Sembrado:
    b.subir(desde)
    s = sembrar(b, **siembra)
    b.subir("0014")
    return s


SIN_COMPARAR = ("auditoria", "sesiones", "llaves_testigo", "alembic_version")


def volcado(b: BaseDePrueba, sin=SIN_COMPARAR) -> dict:
    return {t: filas for t, filas in b.volcar().items() if t not in sin}


def lo_antiguo(b: BaseDePrueba) -> dict:
    """Lo que ve el programa antiguo: sus columnas en claro tal cual, sus líneas de asiento y, de cada valor v1, lo
    que descifran las funciones antiguas con su contexto (el texto cifrado cambia en cada cifrado; el contenido no)."""
    T = b.tablas()
    c = cifrador()
    salida = {}
    with b.migrador.connect() as con:
        for esp in ct.ESPECIFICACIONES:
            t = T[esp.tabla]
            filas = []
            for f in con.execute(sa.select(t).order_by(t.c[esp.pk])).mappings():
                fila = {k: _texto(f[k]) for k in esp.antiguas if k != "contraparte_cifrada"}
                if esp.contexto:
                    fila["_v1"] = c.descifrar_json(f[esp.sobre], esp.contexto) if f[esp.sobre] else f[esp.sobre]
                if esp.tabla == "documentos":
                    fila["_contraparte"] = c.descifrar_json(f["contraparte_cifrada"], ct.CONTEXTO_CONTRAPARTE)
                filas.append((f[esp.pk], fila))
            salida[esp.tabla] = filas
        salida["lineas_asiento"] = sorted(tuple(x) for x in con.execute(sa.text(
            "SELECT asiento_id, cuenta_id, debe, haber FROM lineas_asiento")))
    return salida


def eventos(b: BaseDePrueba) -> list[tuple[str, dict]]:
    """Eventos de auditoría del traspaso, en orden: (evento, detalle)."""
    auditoria = b.tablas()["auditoria"]
    with b.migrador.connect() as con:
        return [(f.evento, f.detalle if isinstance(f.detalle, dict) else json.loads(f.detalle))
                for f in con.execute(sa.select(auditoria).order_by(auditoria.c.id))
                if f.evento.startswith("cifrado_total")]


@pytest.fixture
def otras_llaves(monkeypatch):
    """Deja cambiar las llaves cargadas dentro de una prueba y repone el cifrador de la batería al terminar."""
    import dataclasses

    def cambiar(**cambios):
        monkeypatch.setattr(cifrado, "config", dataclasses.replace(cifrado.config, **cambios))
        cifrado.cifrador.cache_clear()

    yield cambiar
    monkeypatch.undo()
    cifrado.cifrador.cache_clear()


# ---------------------------------------------------------------- corte a medias y vuelta atrás

def test_corte_a_medias_y_revertir_deja_todo_como_estaba(base):
    """«ejecutar» interrumpido después del primer lote de cada tabla → «revertir» → las funciones antiguas leen todas
    las filas y cada columna queda idéntica a como estaba recién aplicada la 0014."""
    b = base
    en_la_0014(b)
    recien_migrada, antiguo = volcado(b), lo_antiguo(b)

    r = ct.ejecutar(b.app, lote=2, tope_lotes=1)
    assert r.ok, r.lineas()
    for esp in ct.ESPECIFICACIONES:
        c = r.tablas[esp.tabla]
        assert c["convertidas"] == c["filas"] <= 2, esp.tabla  # solo el primer lote de cada tabla
    assert volcado(b) != recien_migrada
    with pytest.raises(Exception):
        lo_antiguo(b)  # a medias, el programa antiguo ya no puede leer las filas convertidas
    v = ct.verificar(b.app)
    assert not v.ok and v.total("sin_sobre") + v.total("sin_sello") > 0
    medio = volcado(b)
    limpia = ct.limpiar(b.app)
    assert not limpia.ok and "no se limpió nada" in limpia.problemas[0]
    assert volcado(b) == medio, "limpiar se negó y no tocó nada"

    rev = ct.revertir(b.app, lote=3)
    assert rev.ok, rev.lineas()
    assert volcado(b) == recien_migrada, "cada columna de cada fila, igual que recién aplicada la 0014"
    assert lo_antiguo(b) == antiguo
    with b.migrador.connect() as con:
        assert con.execute(sa.text("SELECT count(*) FROM sesiones")).scalar_one() == 0
        testigos = con.execute(sa.text("SELECT count(*) FROM llaves_testigo")).scalar_one()
    # La cuenta de la aplicación no puede borrar la fila testigo en PostgreSQL: queda, y lo dice
    assert testigos == (1 if b.pg else 0)
    assert any("fila testigo" in n for n in rev.notas) is b.pg
    if b.pg:
        with pytest.raises(RuntimeError, match="llaves_testigo tiene filas"):
            b.bajar("0013")
        with b.migrador.begin() as con:
            con.execute(sa.text("DELETE FROM llaves_testigo"))
    b.bajar("0013")  # nada del traspaso estorba para volver a la 0013
    assert b.revision() == "0013"
    b.subir("0014")
    traspasar(b)  # y el traspaso se puede intentar de nuevo completo
    b.subir("0015")


def test_un_lote_que_falla_a_la_mitad_se_deshace_entero(base):
    """Si el proceso muere dentro de un lote, ninguna fila de ese lote queda a medio escribir."""
    b = base
    en_la_0014(b)
    antes = volcado(b)
    escritas = []

    def fallar(conexion, cursor, sentencia, parametros, contexto, muchos):
        if sentencia.startswith("UPDATE documentos"):
            escritas.append(1)
            raise RuntimeError("corte inyectado")

    sa.event.listen(b.app, "after_cursor_execute", fallar)
    try:
        with pytest.raises(RuntimeError, match="corte inyectado"):
            ct.ejecutar(b.app, lote=5)
    finally:
        sa.event.remove(b.app, "after_cursor_execute", fallar)
    assert escritas
    ahora = volcado(b)
    assert ahora["documentos"] == antes["documentos"], "el lote de documentos se deshizo completo"
    assert ahora["usuarios"] != antes["usuarios"], "las tablas anteriores sí quedaron convertidas"
    rev = ct.revertir(b.app)
    assert rev.ok and volcado(b) == antes
    traspasar(b)


def test_revertir_despues_de_limpiar_y_con_filas_del_programa_nuevo(base):
    """Vuelta atrás completa: ya no hay resguardos ni columnas antiguas, y el programa nuevo alcanzó a crear y
    cambiar filas. «revertir» rehace todo desde los sobres y el programa antiguo vuelve a leer."""
    b = base
    s = en_la_0014(b)
    antiguo = lo_antiguo(b)
    traspasar(b)
    with pytest.raises(Exception):
        lo_antiguo(b)

    with b.sesiones()() as sesion:  # el programa nuevo trabaja sobre el esquema de la 0014
        u = Usuario(email_hash="f" * 64)
        u.sellar({"nombre": "Persona Nueva", "email": "nueva@marca.invalid", "telefono": "", "password_hash": "!",
                  "rol": "abogado", "email_verificado": True})
        sesion.add(u)
        sesion.flush()
        e = Empresa(usuario_id=u.id, rut_hash="e" * 64, tasa_ppm=Decimal("1.25"))
        e.sellar(e.abrir() | {"nombre": "Empresa Nueva", "rut": "77.777.777-7"})
        sesion.add(e)
        sesion.flush()
        sesion.add(Cuenta(empresa_id=e.id, codigo="1.1.03", tipo="activo", nombre="Clientes"))
        sesion.add(Cuenta(empresa_id=e.id, codigo="4.1.01", tipo="ingreso", nombre="Ventas"))
        d = Documento(empresa_id=e.id, origen="sii", particion_hash=sobre.huella("documentos.particion", e.id, "2026-11", "ventas"),
                      periodo="2026-11", libro="ventas", tipo_dte=33, folio="9001", fecha=date(2026, 11, 3),
                      rut="11.111.111-1", razon_social="Cliente Nuevo", neto=1000, iva=190, total=1190)
        sesion.add(d)
        sesion.flush()
        a = Asiento(empresa_id=e.id, documento_id=d.id, periodo_hash=sobre.huella("asientos.periodo", e.id, "2026-11"),
                    grupo_hash=sobre.huella("asientos.grupo", e.id, "2026-11", "rcv", "ventas"), fecha=date(2026, 11, 3),
                    periodo="2026-11", glosa="Venta DTE 33 N° 9001", origen="rcv",
                    lineas=[["1.1.03", 1190, 0], ["4.1.01", 0, 1190]])
        sesion.add(a)
        sesion.add(FeedbackChat(util=False, motivo="lento", respuesta_id="b" * 12 + "-1"))
        vieja = sesion.get(Empresa, s.ids["empresas"][0])
        vieja.tasa_ppm = Decimal("2.5")  # una fila antigua cambiada por el programa nuevo
        sesion.commit()
        nuevos = {"usuario": u.id, "empresa": e.id, "documento": d.id, "asiento": a.id}

    rev = ct.revertir(b.app, lote=4)
    assert rev.ok, rev.lineas()
    ahora = lo_antiguo(b)  # las funciones antiguas vuelven a leer todas las filas
    # Lo sembrado quedó como estaba, salvo lo que el programa nuevo cambió y una frase que no era del catálogo
    antiguo_esperado = json.loads(json.dumps(antiguo))
    de_antes = {tabla: [f for f in filas if not isinstance(f, list) or f[0] in set(s.ids[tabla])]
                for tabla, filas in json.loads(json.dumps(ahora)).items() if tabla != "lineas_asiento"}
    for pk, fila in antiguo_esperado["empresas"]:
        if pk == s.ids["empresas"][0]:
            fila["tasa_ppm"] = "2.5"
    for pk, fila in antiguo_esperado["sincronizaciones_sii"]:
        if fila["mensaje"] == FRASE_DESCONOCIDA:
            fila["mensaje"] = None
    for pk, fila in antiguo_esperado["causas_prescripcion"]:
        if fila["_v1"] == "":  # sin resguardo ya no se sabe que era texto vacío: vuelve como un diccionario vacío
            fila["_v1"] = {}   # cifrado, que el programa antiguo lee igual
    antiguo_esperado.pop("lineas_asiento")
    assert de_antes == antiguo_esperado
    lineas_de_antes = [l for l in ahora["lineas_asiento"] if l[0] != nuevos["asiento"]]
    assert lineas_de_antes == antiguo["lineas_asiento"]

    T = b.tablas()
    with b.migrador.connect() as con:
        def fila(tabla, pk):
            return con.execute(sa.select(T[tabla]).where(T[tabla].c.id == pk)).mappings().one()

        c = cifrador()
        u = fila("usuarios", nuevos["usuario"])
        assert (u["rol"], u["password_hash"], u["sello"], u["datos_v1"]) == ("abogado", "!", None, None)
        assert c.descifrar_json(u["datos_cifrados"], "usuarios.datos") == {
            "nombre": "Persona Nueva", "email": "nueva@marca.invalid", "telefono": "", "email_verificado": True}
        e = fila("empresas", nuevos["empresa"])
        assert e["tasa_ppm"] == Decimal("1.25")
        assert c.descifrar_json(e["datos_cifrados"], "empresas.datos") == {"nombre": "Empresa Nueva", "rut": "77.777.777-7"}
        d = fila("documentos", nuevos["documento"])
        assert (d["periodo"], d["libro"], d["folio"], d["neto"], d["exento"], d["fecha"], d["datos_cifrados"],
                d["particion_hash"]) == ("2026-11", "ventas", "9001", 1000, 0, date(2026, 11, 3), None, None)
        assert c.descifrar_json(d["contraparte_cifrada"], ct.CONTEXTO_CONTRAPARTE) == {
            "rut": "11.111.111-1", "razon_social": "Cliente Nuevo"}
        a = fila("asientos", nuevos["asiento"])
        assert (a["periodo"], a["glosa"], a["origen"], a["estado"], a["datos_cifrados"]) == (
            "2026-11", "Venta DTE 33 N° 9001", "rcv", "confirmado", None)
        lineas = con.execute(sa.text(
            "SELECT c.codigo, l.debe, l.haber FROM lineas_asiento l JOIN cuentas c ON c.id = l.cuenta_id "
            "WHERE l.asiento_id = :a ORDER BY l.id"), {"a": nuevos["asiento"]}).all()
        assert [tuple(l) for l in lineas] == [("1.1.03", 1190, 0), ("4.1.01", 0, 1190)]
        assert con.execute(sa.text("SELECT motivo FROM feedback_chat ORDER BY id DESC LIMIT 1")).scalar_one() == "lento"
        assert ct.pendientes_0013(con, T) == ([] if not b.pg else ["llaves_testigo: 1 filas"])
    # Y desde ahí el traspaso vuelve a funcionar completo, con las filas nuevas incluidas
    traspasar(b)
    b.subir("0015")
    with b.sesiones()() as sesion:
        assert sesion.get(Empresa, s.ids["empresas"][0]).tasa_ppm == Decimal("2.5")
        assert sesion.get(Asiento, nuevos["asiento"]).lineas == [["1.1.03", 1190, 0], ["4.1.01", 0, 1190]]
        assert sesion.get(Usuario, nuevos["usuario"]).rol == "abogado"


# ---------------------------------------------------------------- fila alterada

def test_verificar_detecta_cada_fila_alterada_y_limpiar_se_niega(base):
    b = base
    s = en_la_0014(b)
    assert ct.ejecutar(b.app).ok
    T = b.tablas()
    doc, otro_doc = s.ids["documentos"][0], s.ids["documentos"][1]
    asiento_manual = s.ids["asientos"][-3]

    def valor(tabla, pk, columna, llave="id"):
        with b.migrador.connect() as con:
            return con.execute(sa.select(T[tabla].c[columna]).where(T[tabla].c[llave] == pk)).scalar_one()

    def poner(tabla, pk, llave="id", **cambios):
        with b.migrador.begin() as con:
            con.execute(T[tabla].update().where(T[tabla].c[llave] == pk).values(**cambios))

    alteraciones = {
        "un monto antiguo cambiado": ("documentos", doc, {"neto": valor("documentos", doc, "neto") + 1}, "difiere:neto"),
        "el sobre de otra fila": ("documentos", doc, {"datos_cifrados": valor("documentos", otro_doc, "datos_cifrados")},
                                  "no_abre"),
        "una huella cambiada": ("documentos", doc, {"particion_hash": "f" * 64}, "huella:particion_hash"),
        "un sobre borrado": ("asientos", asiento_manual, {"datos_cifrados": None}, "sin_sobre"),
        "un sello borrado": ("cuentas", s.ids["cuentas"][0], {"sello": None}, "sin_sello"),
        "el resguardo v1 de otra cuenta": ("usuarios", s.ids["usuarios"][0],
                                           {"datos_v1": valor("usuarios", s.ids["usuarios"][1], "datos_v1")}, "difiere:nombre"),
        "un rol puesto por fuera": ("usuarios", s.ids["usuarios"][0], {"rol": "abogado"}, "difiere:rol"),
        "una glosa cambiada": ("asientos", asiento_manual, {"glosa": "Otra glosa"}, "difiere:glosa"),
        "la categoría de un contacto": ("contactos", "LEA-00000001", {"categoria": "otra"}, "difiere:categoria"),
        "una fecha de plazo": ("causas_prescripcion", s.ids["causas_prescripcion"][0], {"plazo": date(2027, 1, 1)},
                               "difiere:plazo"),
        "el código de mensaje": ("sincronizaciones_sii", s.ids["sincronizaciones_sii"][0], {"mensaje_codigo": "interno"},
                                 "difiere:mensaje_codigo"),
        "una procedencia fuera del catálogo": None,
        "una línea de asiento cambiada": None,
    }
    for nombre, alteracion in alteraciones.items():
        if nombre == "una línea de asiento cambiada":
            with b.migrador.begin() as con:  # los dos lados, para que el disparador de partida doble lo deje pasar
                con.execute(sa.text("UPDATE lineas_asiento SET debe = debe + 7 WHERE asiento_id = :a AND debe > 0"),
                            {"a": asiento_manual})
                con.execute(sa.text("UPDATE lineas_asiento SET haber = haber + 7 WHERE asiento_id = :a AND haber > 0"),
                            {"a": asiento_manual})
            tabla, pk, esperado = "asientos", asiento_manual, "difiere:lineas"
        elif nombre == "una procedencia fuera del catálogo":
            if b.pg:  # PostgreSQL ya no deja entrar una procedencia desconocida desde la 0014
                with pytest.raises(sa.exc.DBAPIError):  # violación de CHECK (la clase exacta depende del controlador)
                    poner("documentos", doc, origen="manual")
                continue
            anterior = {"origen": valor("documentos", doc, "origen")}
            poner("documentos", doc, origen="manual")
            tabla, pk, esperado = "documentos", doc, "procedencia fuera del catálogo"
        else:
            tabla, pk, cambios, esperado = alteracion
            llave = "id"
            anterior = {k: valor(tabla, pk, k, llave) for k in cambios}
            poner(tabla, pk, llave, **cambios)
        antes = volcado(b)
        v = ct.verificar(b.app)
        texto = "\n".join(v.lineas())
        assert not v.ok, nombre
        assert esperado in texto and tabla in texto, (nombre, texto)
        if "procedencia" not in nombre:
            assert f" {pk} (" in texto, (nombre, texto)  # nombra la fila por su número interno
        assert not [m for m in MARCAS if m in texto], (nombre, "verificar nombró contenido")
        limpia = ct.limpiar(b.app)
        assert not limpia.ok and volcado(b) == antes, (nombre, "limpiar tiene que negarse sin tocar nada")
        # Se repone y vuelve a pasar
        if nombre == "una línea de asiento cambiada":
            with b.migrador.begin() as con:
                con.execute(sa.text("UPDATE lineas_asiento SET debe = debe - 7 WHERE asiento_id = :a AND debe > 0"),
                            {"a": asiento_manual})
                con.execute(sa.text("UPDATE lineas_asiento SET haber = haber - 7 WHERE asiento_id = :a AND haber > 0"),
                            {"a": asiento_manual})
        else:
            poner(tabla, pk, **anterior)
        ok = ct.verificar(b.app)
        assert ok.ok, (nombre, ok.lineas())
    traspasar(b)
    b.subir("0015")


# ---------------------------------------------------------------- repetir «ejecutar»

def test_ejecutar_dos_veces_da_lo_mismo(base):
    b = base
    s = en_la_0014(b)
    primera = ct.ejecutar(b.app)
    despues_de_una = volcado(b)
    with b.migrador.begin() as con:  # alguien entró entre una pasada y otra (el sitio ya abierto)
        con.execute(b.tablas()["sesiones"].insert().values(token_hash="8" * 64, usuario_id=s.ids["usuarios"][0],
                                                           creada=AHORA, vence=AHORA + timedelta(days=30)))
    segunda = ct.ejecutar(b.app, lote=7)
    assert primera.ok and segunda.ok
    assert primera.tablas["sesiones"]["borradas"] == 3 and segunda.tablas["sesiones"]["borradas"] == 0
    with b.migrador.connect() as con:  # repetir sin nada que convertir no saca a nadie de su sesión
        assert con.execute(sa.text("SELECT count(*) FROM sesiones")).scalar_one() == 1
    assert volcado(b) == despues_de_una, "ni un sobre se volvió a sellar"
    for esp in ct.ESPECIFICACIONES:
        c = segunda.tablas[esp.tabla]
        # (el voto sin comentario no tiene nada antiguo: cuenta aparte)
        assert c["iguales"] + c["sin_antiguo"] == c["filas"] == primera.tablas[esp.tabla]["convertidas"], esp.tabla
        assert c["convertidas"] == c["reselladas"] == 0
    with b.migrador.connect() as con:
        assert con.execute(sa.text("SELECT count(*) FROM llaves_testigo")).scalar_one() == 1
    traspasar(b)
    b.subir("0015")
    modelos_leen_lo_sembrado(b, s)


def test_ejecutar_repetido_vuelve_a_sellar_lo_que_cambio_en_lo_antiguo(base):
    """Antes de «limpiar» manda lo antiguo: si el programa antiguo siguió escribiendo después de un primer
    «ejecutar», el segundo vuelve a sellar esas filas (y convierte las nuevas) sin tocar las demás."""
    b = base
    s = en_la_0014(b)
    assert ct.ejecutar(b.app).ok
    T = b.tablas()
    doc, causa, empresa = s.ids["documentos"][3], s.ids["causas_prescripcion"][1], s.ids["empresas"][1]
    asiento_manual, estado_sii = s.ids["asientos"][-3], s.ids["sincronizaciones_sii"][1]
    sellos = {}
    with b.migrador.begin() as con:
        for tabla, pk in (("documentos", doc), ("causas_prescripcion", causa), ("empresas", empresa),
                          ("asientos", asiento_manual), ("sincronizaciones_sii", estado_sii)):
            sellos[tabla] = con.execute(sa.select(T[tabla].c.sello).where(T[tabla].c.id == pk)).scalar_one()
        con.execute(T["documentos"].update().where(T["documentos"].c.id == doc).values(cuenta_codigo="5.2.03"))
        con.execute(T["causas_prescripcion"].update().where(T["causas_prescripcion"].c.id == causa).values(
            plazo=date(2027, 3, 1), historial=[{"fecha": "2026-11-20", "evento": "Otro", "actor": "abogado"}]))
        con.execute(T["empresas"].update().where(T["empresas"].c.id == empresa).values(tasa_ppm=Decimal("3.000")))
        con.execute(sa.text("UPDATE lineas_asiento SET debe = debe + 5 WHERE asiento_id = :a AND debe > 0"), {"a": asiento_manual})
        con.execute(sa.text("UPDATE lineas_asiento SET haber = haber + 5 WHERE asiento_id = :a AND haber > 0"), {"a": asiento_manual})
        con.execute(T["sincronizaciones_sii"].update().where(T["sincronizaciones_sii"].c.id == estado_sii)
                    .values(mensaje=FRASE_PENDIENTE))
        # Y una fila nueva en la forma antigua (sin sello ni sobre)
        nuevo = con.execute(T["documentos"].insert().values(
            empresa_id=s.ids["empresas"][0], periodo="2026-11", libro="compras", tipo_dte=33, folio="5555",
            fecha=date(2026, 11, 2), contraparte_cifrada=_v1({"rut": "9-9", "razon_social": "Tardío"}, ct.CONTEXTO_CONTRAPARTE),
            exento=0, neto=10, iva=2, total=12, origen="sii")).inserted_primary_key[0]
    assert not ct.verificar(b.app).ok  # el sobre ya no dice lo que dice lo antiguo

    r = ct.ejecutar(b.app)
    assert r.ok, r.lineas()
    assert {t: c["reselladas"] for t, c in r.tablas.items() if c["reselladas"]} == {
        "documentos": 1, "causas_prescripcion": 1, "empresas": 1, "asientos": 1, "sincronizaciones_sii": 1}
    assert {t: c["convertidas"] for t, c in r.tablas.items() if c["convertidas"]} == {"documentos": 1}
    with b.migrador.connect() as con:
        for tabla, pk in (("documentos", doc), ("causas_prescripcion", causa), ("empresas", empresa),
                          ("asientos", asiento_manual), ("sincronizaciones_sii", estado_sii)):
            assert con.execute(sa.select(T[tabla].c.sello).where(T[tabla].c.id == pk)).scalar_one() == sellos[tabla], \
                "el sello de una fila no cambia al volver a sellarla"
    traspasar(b)
    b.subir("0015")
    with b.sesiones()() as sesion:
        assert sesion.get(Documento, doc).cuenta_codigo == "5.2.03" and sesion.get(Documento, nuevo).razon_social == "Tardío"
        c = sesion.get(CausaPrescripcion, causa)
        assert c.plazo == date(2027, 3, 1) and c.historial[0]["evento"] == "Otro"
        assert sesion.get(Empresa, empresa).tasa_ppm == Decimal("3")
        assert sesion.get(Asiento, asiento_manual).lineas == [["1.1.03", 500005, 0], ["2.1.01", 0, 500005]]
        assert sesion.get(SincronizacionSii, estado_sii).mensaje_codigo == "pendiente"


# ---------------------------------------------------------------- filas que no se pueden convertir

def test_un_valor_v1_que_no_abre_no_se_salta_y_bloquea_limpiar(base):
    b = base
    s = en_la_0014(b)
    T = b.tablas()
    trabajador, usuario = s.ids["trabajadores"][1], s.ids["usuarios"][2]
    with b.migrador.begin() as con:
        bueno = con.execute(sa.select(T["trabajadores"].c.datos_cifrados).where(T["trabajadores"].c.id == trabajador)).scalar_one()
        # Cifrado de verdad, pero con otro contexto: el descifrador antiguo lo rechaza
        con.execute(T["trabajadores"].update().where(T["trabajadores"].c.id == trabajador)
                    .values(datos_cifrados=_v1({"nombre": "x"}, "otro.contexto")))
        con.execute(T["usuarios"].update().where(T["usuarios"].c.id == usuario)
                    .values(datos_cifrados="v1.00000000." + "QUJD" * 12))  # llave que no está configurada
        # Un asiento cuyo código de cuenta no tiene la forma del plan: la validación del modelo no lo deja sellar
        con.execute(T["cuentas"].update().where(T["cuentas"].c.id == s.ids["cuentas"][0]).values(codigo="1103"))
    antes = volcado(b)

    r = ct.ejecutar(b.app)
    assert not r.ok
    assert r.tablas["trabajadores"]["no_convertidas"] == 1 and r.tablas["usuarios"]["no_convertidas"] == 1
    assert r.tablas["asientos"]["no_convertidas"] >= 1
    assert r.tablas["trabajadores"]["convertidas"] == 1 and r.tablas["documentos"]["no_convertidas"] == 0
    texto = "\n".join(r.lineas())
    assert "v1_no_abre=1" in texto and "no_valida=" in texto and "TERMINÓ CON ERROR" in texto
    ahora = volcado(b)
    with b.migrador.connect() as con:  # las filas que no abrieron quedaron intactas: ni sello, ni resguardo
        for tabla, pk in (("trabajadores", trabajador), ("usuarios", usuario)):
            f = con.execute(sa.select(T[tabla]).where(T[tabla].c.id == pk)).mappings().one()
            assert (f["sello"], f["datos_v1"]) == (None, None) and f["datos_cifrados"].startswith("v1.")
    errores = [d for e, d in eventos(b) if e == "cifrado_total_ejecutar_error"]
    assert errores and errores[-1]["trabajadores"] == 1 and errores[-1]["usuarios"] == 1
    v = ct.verificar(b.app)
    assert not v.ok and v.tablas["trabajadores"]["sin_sello"] == 1
    limpia = ct.limpiar(b.app)
    assert not limpia.ok and volcado(b) == ahora, "limpiar queda bloqueado"
    assert ahora != antes

    # Arreglada la causa, se repite y pasa
    with b.migrador.begin() as con:
        con.execute(T["trabajadores"].update().where(T["trabajadores"].c.id == trabajador).values(datos_cifrados=bueno))
        con.execute(T["usuarios"].update().where(T["usuarios"].c.id == usuario).values(
            datos_cifrados=_v1(s.esperado["usuarios"][usuario] | {}, "usuarios.datos")))
        con.execute(T["cuentas"].update().where(T["cuentas"].c.id == s.ids["cuentas"][0]).values(codigo="1.1.03"))
    traspasar(b)
    b.subir("0015")


def test_con_llaves_que_no_son_las_de_la_base_no_se_escribe_nada(base, otras_llaves):
    import base64

    b = base
    en_la_0014(b)
    antes = b.volcar()
    otras_llaves(llave_datos=base64.b64encode(b"x" * 32).decode())
    with pytest.raises(ct.ErrorTraspaso, match="llave de datos"):
        ct.ejecutar(b.app)
    assert b.volcar() == antes, "ni sesiones borradas, ni fila testigo, ni sobres"
    otras_llaves(llave_datos=base64.b64encode(b"d" * 32).decode(), llave_hmac=base64.b64encode(b"y" * 32).decode())
    with pytest.raises(ct.ErrorTraspaso, match="llave de huellas"):
        ct.ejecutar(b.app)
    assert b.volcar() == antes


def test_revertir_no_necesita_abrir_los_sobres_de_las_filas_que_conservan_lo_antiguo(base, otras_llaves):
    """Si las llaves con que corrió «ejecutar» se perdieran, «revertir» igual devuelve lo antiguo: mientras siga ahí
    no hace falta abrir ningún sobre nuevo. La única fila que sí necesita su sobre es el voto sin comentario (no
    tiene nada antiguo que diga si el comentario está dentro): esa conserva su sobre y la orden termina con error."""
    import base64

    b = base
    en_la_0014(b)
    recien_migrada, antiguo = volcado(b), lo_antiguo(b)
    assert ct.ejecutar(b.app).ok
    otras_llaves(llave_datos=base64.b64encode(b"x" * 32).decode(), llaves_anteriores=[])
    rev = ct.revertir(b.app)  # con una llave de datos que no abre nada de lo sellado
    assert not rev.ok and rev.problemas == [
        "feedback_chat: 1 filas no se pudieron revertir (v2_no_abre=1). Conservan su sobre."], rev.lineas()
    ahora = volcado(b)
    assert {t: f for t, f in ahora.items() if t != "feedback_chat"} == {
        t: f for t, f in recien_migrada.items() if t != "feedback_chat"}
    otras_llaves(llave_datos=base64.b64encode(b"d" * 32).decode())
    assert lo_antiguo(b) == antiguo
    assert ct.revertir(b.app).ok and volcado(b) == recien_migrada  # con las llaves de vuelta, termina lo que faltaba


# ---------------------------------------------------------------- el asiento con más líneas que el lote

def test_limpiar_borra_las_lineas_por_asiento_completo(base):
    """Un asiento con más líneas (1.002) que el tamaño del lote (500, y también con lotes de 2 asientos): sus líneas
    se borran todas juntas. En PostgreSQL corre con el disparador real de partida doble."""
    b = base
    s = en_la_0014(b, lineas_del_asiento_grande=1002)
    with b.migrador.connect() as con:
        grande, lineas = con.execute(sa.text(
            "SELECT asiento_id, count(*) FROM lineas_asiento GROUP BY asiento_id ORDER BY 2 DESC LIMIT 1")).one()
        total = con.execute(sa.text("SELECT count(*) FROM lineas_asiento")).scalar_one()
    assert lineas == 1002 > ct.LOTE
    if b.pg:  # control: el disparador está vivo y rechaza un asiento al que se le borra solo una parte
        with pytest.raises(sa.exc.DBAPIError):
            with b.app.begin() as con:
                con.execute(sa.text("DELETE FROM lineas_asiento WHERE id IN (SELECT id FROM lineas_asiento "
                                    "WHERE asiento_id = :a ORDER BY id LIMIT 500)"), {"a": grande})
        with b.migrador.connect() as con:
            assert con.execute(sa.text("SELECT count(*) FROM lineas_asiento")).scalar_one() == total
    assert ct.ejecutar(b.app).ok and ct.verificar(b.app).ok
    limpia = ct.limpiar(b.app, lote=2)
    assert limpia.ok, limpia.lineas()
    assert limpia.tablas["lineas_asiento"]["borradas"] == total
    assert lista_para_la_0015(b) == []
    b.subir("0015")
    with b.sesiones()() as sesion:
        a = sesion.get(Asiento, grande)
        assert len(a.lineas) == 1002 and sum(l[1] for l in a.lineas) == sum(l[2] for l in a.lineas)
    modelos_leen_lo_sembrado(b, s)


# ---------------------------------------------------------------- el programa antiguo entre la 0014 y el corte

def test_el_programa_antiguo_sigue_escribiendo_sobre_la_0014(base):
    """Entre la 0014 y el corte sigue corriendo la imagen antigua. Sus sentencias (con la cuenta de la aplicación y
    en su forma: sin sello, sin versión, valores v1, columnas en claro) siguen entrando, y «ejecutar» las convierte."""
    b = base
    s = en_la_0014(b)
    T = b.tablas()
    c = cifrador()
    e1, u1 = s.ids["empresas"][0], s.ids["usuarios"][0]
    with b.app.begin() as con:
        def insertar(tabla, **fila):
            return con.execute(T[tabla].insert().values(**fila)).inserted_primary_key[0]

        u = insertar("usuarios", email_hash=c.indice("tardio@marca.invalid", "email"), password_hash="!",
                     datos_cifrados=_v1({"nombre": "Tardío", "email": "tardio@marca.invalid", "telefono": ""}, "usuarios.datos"),
                     intentos_fallidos=0, creado=AHORA)
        insertar("sesiones", token_hash="9" * 64, usuario_id=u, creada=AHORA, vence=AHORA + timedelta(days=30))
        e = insertar("empresas", usuario_id=u, rut_hash="7" * 64, tasa_ppm=Decimal("0.5"), creada=AHORA,
                     datos_cifrados=_v1({"nombre": "Tardía SpA", "rut": "70.000.000-0"}, "empresas.datos"))
        con.execute(T["usuarios"].update().where(T["usuarios"].c.id == u).values(empresa_activa_id=e, intentos_fallidos=1))
        cuentas = {cod: insertar("cuentas", empresa_id=e, codigo=cod, nombre=nombre, tipo=tipo) for cod, nombre, tipo in PLAN}
        d = insertar("documentos", empresa_id=e, periodo="2026-11", libro="compras", tipo_dte=33, folio="42",
                     fecha=date(2026, 11, 5), contraparte_cifrada=_v1({"rut": "1-9", "razon_social": "Proveedor"},
                                                                     ct.CONTEXTO_CONTRAPARTE),
                     exento=0, neto=1000, iva=190, total=1190, origen="sii")
        a = insertar("asientos", empresa_id=e, fecha=date(2026, 11, 5), periodo="2026-11", glosa="Compra DTE 33 N° 42",
                     origen="rcv", documento_id=d, estado="confirmado", creado=AHORA)
        con.execute(T["lineas_asiento"].insert(), [
            {"asiento_id": a, "cuenta_id": cuentas["5.2.01"], "debe": 1000, "haber": 0},
            {"asiento_id": a, "cuenta_id": cuentas["1.1.04"], "debe": 190, "haber": 0},
            {"asiento_id": a, "cuenta_id": cuentas["2.1.01"], "debe": 0, "haber": 1190}])
        con.execute(T["documentos"].update().where(T["documentos"].c.id == d).values(cuenta_codigo="5.2.03"))
        # Recarga de un libro: borra los documentos (y con ellos sus asientos y líneas) y los inserta de nuevo
        viejo = s.ids["documentos"][5]
        con.execute(T["documentos"].delete().where(T["documentos"].c.id == viejo))
        est = insertar("sincronizaciones_sii", empresa_id=e, estado="pendiente", mensaje=FRASE_PENDIENTE,
                       intentos_fallidos=0, documentos=1, huellas={"2026-11:compras": "cd" * 32}, creada=AHORA,
                       actualizada=AHORA)
        con.execute(T["sincronizaciones_sii"].update().where(T["sincronizaciones_sii"].c.id == est)
                    .values(estado="ok", mensaje=None, documentos=2, alertas={"periodo": "2026-11"}))
        dg = insertar("diagnosticos_prescripcion", usuario_id=u, categoria="jpl", total=1, prescritas=1, creado=AHORA,
                      datos_cifrados=_v1({"categoria": "jpl", "persona": {"nombre": "Tardío"}, "deudas": []}, "prescripcion.datos"))
        causa = insertar("causas_prescripcion", diagnostico_id=dg, usuario_id=u, categoria="jpl", documento="", estado="por_revisar",
                         plazo=None, plazo_motivo="", urgente=False, pauta=[], historial=[], datos_cifrados="",
                         creada=AHORA, actualizada=AHORA)
        con.execute(T["causas_prescripcion"].update().where(T["causas_prescripcion"].c.id == causa).values(
            estado="observada", datos_cifrados=_v1({"observaciones": ["Falta algo"]}, "prescripcion.causa"),
            historial=[{"fecha": "2026-11-21", "evento": "Observada", "actor": "abogado"}]))
        t = insertar("trabajadores", empresa_id=e, rut_hash="6" * 64, activo=True, creado=AHORA,
                     datos_cifrados=_v1({"rut": "1-9", "nombre": "Trabajador tardío"}, "trabajadores.datos"))
        insertar("remuneraciones_mes", empresa_id=e, trabajador_id=t, periodo="2026-11", actualizado=AHORA,
                 datos_cifrados=_v1({"mes": {}, "liquidacion": {}}, "remuneraciones_mes.datos"))
        insertar("remu_empresas", empresa_id=e, datos={"mutual": "ISL"})
        insertar("firmas", rut_hash="5" * 64, datos_cifrados=_v1({"nombre": "F", "rut": "2-7", "email": "f@marca.invalid"}, "firmas.datos"),
                 region="Ñuble", revisar_caso=False, noticias=False, version_peticion="1", ip_hash="4" * 64, creada=AHORA)
        insertar("contactos", id="LEA-0000000t", tipo="lead", canal="web", categoria="otro", estado="nuevo", creado=AHORA,
                 datos_cifrados=_v1({"canal": "web", "nombre": "C"}, "contactos.datos"))
        conv = insertar("conversaciones", canal="whatsapp", usuario_hash="3" * 64, version=1, actualizada=AHORA,
                        historial_cifrado=_v1({"mensajes": []}, "conversaciones.historial"))
        con.execute(T["conversaciones"].update().where(T["conversaciones"].c.id == conv, T["conversaciones"].c.version == 1)
                    .values(version=2, historial_cifrado=_v1({"mensajes": [{"role": "user", "content": "hola"}]},
                                                             "conversaciones.historial")))
        insertar("feedback_chat", util=False, motivo="muy_larga", respuesta_id="c" * 12 + "-1", creado=AHORA)
        insertar("auditoria", evento="limpiar", actor="consola", detalle={"sesiones": 0}, creado=AHORA)
        con.execute(T["empresas"].update().where(T["empresas"].c.id == e1).values(tasa_ppm=Decimal("0.750")))
    with b.migrador.connect() as con:
        assert con.execute(sa.text("SELECT count(*) FROM asientos WHERE documento_id = :d"), {"d": viejo}).scalar_one() == 0
        sin_sello = con.execute(sa.text("SELECT count(*) FROM documentos WHERE sello IS NOT NULL")).scalar_one()
        assert sin_sello == 0 and con.execute(sa.text("SELECT version FROM usuarios WHERE id = :u"), {"u": u}).scalar_one() == 1
    traspasar(b)
    b.subir("0015")
    with b.sesiones()() as sesion:
        assert sesion.get(Usuario, u).abrir()["nombre"] == "Tardío" and sesion.get(Empresa, e).tasa_ppm == Decimal("0.5")
        assert sesion.get(Empresa, e1).tasa_ppm == Decimal("0.75")
        doc = sesion.get(Documento, d)
        assert (doc.cuenta_codigo, doc.razon_social, doc.neto) == ("5.2.03", "Proveedor", 1000)
        assert sesion.get(Asiento, a).lineas == [["5.2.01", 1000, 0], ["1.1.04", 190, 0], ["2.1.01", 0, 1190]]
        est = sesion.get(SincronizacionSii, est)
        assert (est.documentos, est.alertas, est.mensaje_codigo, est.verificado) == (2, {"periodo": "2026-11"}, None, False)
        causa = sesion.get(CausaPrescripcion, causa)
        assert causa.abrir()["observaciones"] == ["Falta algo"] and causa.historial[0]["evento"] == "Observada"
        assert sobre.abrir_suelto(Conversacion, None, *sesion.execute(
            sa.select(Conversacion.sello, Conversacion.historial_cifrado).where(Conversacion.id == conv)).one())["mensajes"][0]["content"] == "hola"
        assert sesion.get(Conversacion, conv).version == 2  # la versión propia de la conversación no se toca
        assert sesion.get(ConfigRemuneraciones, e).abrir() == {"mutual": "ISL"}
        assert sesion.get(Documento, viejo) is None


# ---------------------------------------------------------------- auditoría, salida y coherencia con las migraciones

def test_los_eventos_de_auditoria_llevan_solo_conteos_por_tabla(base):
    b = base
    en_la_0014(b)
    traspasar(b)
    assert ct.revertir(b.app).ok
    registrados = eventos(b)
    assert [e for e, _ in registrados] == ["cifrado_total_ejecutar", "cifrado_total_verificar", "cifrado_total_verificar",
                                           "cifrado_total_limpiar", "cifrado_total_revertir"]
    admitidas = set(ct._POR_TABLA) | {"lineas_asiento", "sesiones", "estado", "filas"}
    for evento, detalle in registrados:
        assert set(detalle) <= admitidas, (evento, set(detalle) - admitidas)
        for clave, valor in detalle.items():
            assert (isinstance(valor, int) and valor >= 0) if clave != "estado" else valor == "ok", (evento, clave)
    ejecutar, _, _, limpiar, revertir = (d for _, d in registrados)
    assert ejecutar["documentos"] == 12 and ejecutar["sesiones"] == 3 and limpiar["documentos"] == 12
    assert limpiar["lineas_asiento"] == revertir["lineas_asiento"] > 0 and revertir["asientos"] == 15
    with b.migrador.connect() as con:
        actores = set(con.execute(sa.text("SELECT actor FROM auditoria WHERE evento LIKE 'cifrado_total%'")).scalars())
    assert actores == {"consola"}


def test_las_tablas_y_columnas_del_traspaso_son_las_de_las_migraciones():
    """La lista de lo antiguo no está escrita dos veces por separado: tiene que calzar con la 0014 y la 0015."""
    m14, m15 = _migracion("0014"), _migracion("0015")
    # Las 8 tablas de la base de datos 2.0 (0016) nacieron cifradas: no tienen nada que traspasar
    from app.miva.modelo_registros_sii import TABLAS_2_0
    nacidas_cifradas = {*TABLAS_2_0, "notificaciones_sii"}
    assert {e.tabla for e in ct.ESPECIFICACIONES} == {m.__tablename__ for m in sobre.REGISTRO} - nacidas_cifradas == set(m15.SOBRES)
    assert {e.tabla: e.sobre for e in ct.ESPECIFICACIONES} == m15.SOBRES == m14.SOBRES
    assert {e.tabla: e.resguardo for e in ct.ESPECIFICACIONES if e.resguardo} == m15.RESGUARDOS == m14.RESGUARDOS
    assert {e.tabla: e.huellas for e in ct.ESPECIFICACIONES if e.huellas} == m15.HUELLAS
    assert ({e.tabla: sorted(e.antiguas) for e in ct.ESPECIFICACIONES if e.antiguas}
            == {t: sorted(c.name for c in columnas) for t, columnas in m15._antiguas().items()})
    assert ct.FRASES_ANTIGUAS == m14.FRASES and ct.ORIGENES_DOCUMENTO == m15.ORIGENES
    # Toda columna que fue obligatoria y que la 0014 relajó es marcadora o resguardada: así se sabe si una fila
    # todavía tiene lo antiguo
    for tabla, columnas in m14.RELAJAR.items():
        esp = ct._POR_TABLA[tabla]
        assert set(columnas) <= set(esp.marcadoras), tabla
    assert set(ct.CONTEXTO_CONTRAPARTE.split(".")) == {"documentos", "contraparte"}
    for esp in ct.ESPECIFICACIONES:  # los campos agregados existen como campos del modelo
        assert set(esp.claros) <= set(esp.modelo.__campos__), esp.tabla


def test_las_ordenes_se_niegan_antes_de_la_0014(base):
    b = base
    b.subir("0013")
    sembrar(b)
    antes = b.volcar()
    for orden in (ct.ejecutar, ct.verificar, ct.limpiar, ct.revertir):
        with pytest.raises(ct.ErrorTraspaso, match="0014") as error:
            orden(b.app)
        # recomienda subir solo hasta la 0014: «admin migrar» sube a la 0015, que con datos antiguos se niega
        assert "alembic upgrade 0014" in str(error.value) and "admin migrar" not in str(error.value)
    assert b.volcar() == antes


def test_el_traspaso_llena_el_testigo_antes_y_sella_usuarios_con_el_id_de_su_fila(base):
    """Revisión criptográfica (integración final). Hallazgo 7: el testigo de las llaves queda escrito antes de sellar
    la primera fila (con la tabla vacía y sobres v2 en `usuarios`, la aplicación ya no arranca). Hallazgo 1a: el
    sobre de cada cuenta lleva el id de su fila; llevado a otra fila no abre."""
    en_la_0014(base)
    T = base.tablas()
    # cortada antes del primer lote: el testigo ya está y ninguna cuenta tiene todavía su sobre v2
    ct.ejecutar(base.app, lote=1, tope_lotes=0)
    with base.migrador.connect() as con:
        assert con.execute(sa.select(sa.func.count()).select_from(T["llaves_testigo"])).scalar_one() == 1
        assert not con.execute(sa.select(T["usuarios"].c.id).where(T["usuarios"].c.datos_cifrados.like("v2.%"))).first()
    assert ct.ejecutar(base.app).ok
    with base.migrador.connect() as con:
        filas = con.execute(sa.select(T["usuarios"].c.id, T["usuarios"].c.sello, T["usuarios"].c.datos_cifrados)).all()
        assert con.execute(sa.select(sa.func.count()).select_from(T["llaves_testigo"])).scalar_one() == 1
    assert len(filas) >= 2
    for id_, sello, valor in filas:
        assert sobre.forma_de_sobre(valor)
        assert "_id" not in sobre.abrir_suelto(Usuario, None, sello, valor, fila_id=id_)  # lleva su id (y no lo entrega)
        otro = next(i for i, _, _ in filas if i != id_)
        with pytest.raises(ValueError, match="no corresponde a esta fila"):
            sobre.abrir_suelto(Usuario, None, sello, valor, fila_id=otro)
    # «verificar» cuenta como «no abre» el sobre de una cuenta puesto en otra fila (con su sello)
    (a, sello_a, valor_a), (b, _, _) = filas[0], filas[1]
    with base.app.begin() as con:
        con.execute(T["usuarios"].update().where(T["usuarios"].c.id == a).values(sello="x" * 22))
        con.execute(T["usuarios"].update().where(T["usuarios"].c.id == b).values(sello=sello_a, datos_cifrados=valor_a))
    r = ct.verificar(base.app)
    assert not r.ok and any("usuarios" in p for p in r.problemas), r.problemas


def test_testigo_vacio_con_sobres_v2_lo_repara_ejecutar_despues_de_comprobar_las_llaves(base, otras_llaves):
    """Revisión criptográfica 7 (integración final): con sobres v2 en `usuarios` y el testigo vacío la aplicación no
    arranca, y la salida es «cifrado-total ejecutar»: comprueba las llaves contra los datos guardados y recién
    entonces crea el testigo. Con otra llave de huellas se niega sin escribir nada."""
    import base64

    b = base
    en_la_0014(b)
    assert ct.ejecutar(b.app).ok
    T = b.tablas()
    with b.migrador.begin() as con:
        con.execute(T["llaves_testigo"].delete())
    with b.app.connect() as con, pytest.raises(RuntimeError, match="llaves_testigo está vacía"):
        cifrado.cifrador().autoprueba(ct._SesionMinima(con))
    otras_llaves(llave_hmac=base64.b64encode(b"y" * 32).decode())
    with pytest.raises(ct.ErrorTraspaso, match="llave de huellas"):
        ct.ejecutar(b.app)
    with b.migrador.connect() as con:
        assert con.execute(sa.select(sa.func.count()).select_from(T["llaves_testigo"])).scalar_one() == 0
    otras_llaves(llave_hmac=base64.b64encode(b"h" * 32).decode())
    assert ct.ejecutar(b.app).ok
    with b.app.connect() as con:
        cifrado.cifrador().autoprueba(ct._SesionMinima(con))  # ya arranca


def _marcas_sembradas(s: Sembrado) -> dict:
    """Valores sembrados que no pueden quedar legibles, para el buscador del canario (tests/canario): textos con
    ZZMARCA, correos, RUT, el teléfono y los montos grandes (8 dígitos o más: los chicos coincidirían por azar con
    horas y números internos), más las marcas fijas de esta prueba que miden 6 caracteres o más."""
    import re

    valores: dict = {}

    def recorrer(v):
        if isinstance(v, dict):
            for x in v.values():
                recorrer(x)
        elif isinstance(v, list):
            for x in v:
                recorrer(x)
        elif isinstance(v, bool) or v is None:
            return
        elif isinstance(v, int):
            if len(str(abs(v))) >= 8:
                valores.setdefault(f"monto.{abs(v)}", abs(v))
        elif isinstance(v, str) and ("ZZMARCA" in v or "@marca.invalid" in v or v == "+56 9 8765 4321"
                                     or re.fullmatch(r"\d{1,2}\.\d{3}\.\d{3}-[\dK]", v)):
            valores.setdefault(f"texto.{len(valores)}", v)

    for filas in s.esperado.values():
        for contenido in filas.values():
            recorrer(contenido)
    for i, m in enumerate(MARCAS):
        if len(m) >= 6:
            valores.setdefault(f"fija.{i}", m)
    return valores


def test_canario_completo_sobre_una_base_traspasada_desde_la_0007(base):
    """Integración final (encargo, G.5): 0007 con datos → 0014 → «ejecutar» → «verificar» → «limpiar» → 0015, y
    después el buscador completo del canario (tests.canario.buscador.revisar_completo: todas las tablas y columnas
    por reflexión, el texto del esquema y el volcado pg_dump en PostgreSQL o el archivo en SQLite), con todas las
    formas de cada marca sembrada. No puede quedar ninguna."""
    from tests.canario import buscador
    from tests.canario import marcas as M

    b = base
    b.subir("0007")
    s = sembrar(b)
    ms = M.inferir(_marcas_sembradas(s))
    assert len(ms) >= 20
    assert buscador.revisar_base(b.migrador, ms).hallazgos, "control: en la forma antigua el canario las encuentra"
    b.subir("0014")
    assert ct.ejecutar(b.app).ok
    assert ct.verificar(b.app).ok
    assert ct.limpiar(b.app).ok
    b.subir("0015")
    if not b.pg:  # en SQLite lo borrado sigue en las páginas libres del archivo hasta compactar (tests/canario)
        with b.migrador.connect() as con:
            con.exec_driver_sql("VACUUM")
    url = b.migrador.url.render_as_string(hide_password=False) if b.pg else None
    r = buscador.revisar_completo(b.migrador, ms, url_volcado=url)
    assert not r.ilegibles
    assert not r.hallazgos, r.informe()
    assert ("volcado pg_dump" if b.pg else "archivo de la base") in r.extras
