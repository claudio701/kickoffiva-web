"""Migración de las cuentas antiguas de Mi IVA al sistema nuevo (Cloud SQL).

Por defecto es un ENSAYO (--dry-run): lee el export, cuenta y lista conflictos, y no escribe nada. Con --aplicar
escribe usando los modelos de la app (app.modelos): cada cuenta y cada empresa nace con su sobre sellado (formato
v2, atado a su fila y a su dueño), igual que las que crea la web; los documentos entran por app.miva.carga y la
clave del SII por app.claves_sii. Nada se escribe en el formato antiguo.

Entradas aceptadas (ver LEEME.md):
  - archivo .json: {"tabla": [filas, ...], ...}
  - carpeta con un .csv por tabla (nombre del archivo = nombre de la tabla)
  - archivo .sql de pg_dump en formato plano (bloques COPY ... FROM stdin)

Esquemas reconocidos:
  - «canónico»: tablas usuarios/users, empresas, documentos, consentimientos (con alias de columnas en camelCase).
  - «drive-kimi»: el esquema Drizzle/MySQL del código del Drive (users con unionId, sii_credentials, notif_prefs,
    iva_closes...). Ese sistema entraba con OAuth de Kimi: no hay contraseñas que migrar.

Idempotente: un usuario cuyo índice de correo (HMAC) ya existe en la base nueva se omite completo (con sus empresas,
documentos y consentimientos). Volver a correrlo no duplica nada.

El informe no contiene datos personales: solo conteos y el id antiguo de cada fila con conflicto.

Uso:
  python deploy/migracion-antigua/migrar.py EXPORT [--sin-base] [--informe salida.json]
  python deploy/migracion-antigua/migrar.py EXPORT --aplicar [--vincular-celular] [--migrar-claves-sii]
  python deploy/migracion-antigua/migrar.py EXPORT --probar-hash ID_ANTIGUO   (pide la contraseña, no la guarda)
"""

from __future__ import annotations

import argparse
import base64
import binascii
import csv
import getpass
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

ITERACIONES_MINIMAS_APP = 600_000
ORIGEN_DOCUMENTOS = "migrado"
ORIGEN_CONSENTIMIENTO = "migracion"
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
MAX_EMPRESAS = 20

# ---------------------------------------------------------------- lectura del export


def _nulo(v):
    if v is None:
        return None
    if isinstance(v, str) and v.strip() in ("", "\\N", "NULL"):
        return None
    return v


def _leer_csv(carpeta: Path) -> dict[str, list[dict]]:
    """Un .csv por tabla, o un .tsv por tabla tal como lo deja `mysql --batch` (tabulado, NULL, escapes \\t \\n)."""
    tablas = {}
    for f in sorted(carpeta.glob("*.csv")):
        with f.open(encoding="utf-8-sig", newline="") as fh:
            tablas[f.stem] = [{k: _nulo(v) for k, v in fila.items()} for fila in csv.DictReader(fh)]
    for f in sorted(carpeta.glob("*.tsv")):
        lineas = f.read_text(encoding="utf-8-sig").splitlines()
        if lineas:
            cols = lineas[0].split("\t")
            tablas[f.stem] = [{k: _nulo(_valor_copy(v)) for k, v in zip(cols, l.split("\t"))} for l in lineas[1:] if l]
    return tablas


_ESCAPES_COPY = {"t": "\t", "n": "\n", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "\\": "\\"}


def _valor_copy(campo: str):
    if campo == "\\N":
        return None
    if "\\" not in campo:
        return campo
    out, i = [], 0
    while i < len(campo):
        ch = campo[i]
        if ch == "\\" and i + 1 < len(campo):
            sig = campo[i + 1]
            out.append(_ESCAPES_COPY.get(sig, sig))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


_COPY_RE = re.compile(r'^COPY\s+(?:"?[\w]+"?\.)?"?(\w+)"?\s*\((.*?)\)\s+FROM\s+stdin;\s*$', re.I)


def _leer_pg_dump(archivo: Path) -> dict[str, list[dict]]:
    """Lee los bloques COPY de un pg_dump en formato plano (--format=plain, que es el de por defecto)."""
    tablas: dict[str, list[dict]] = {}
    actual, columnas = None, []
    with archivo.open(encoding="utf-8") as fh:
        for linea in fh:
            linea = linea.rstrip("\n")
            if actual is None:
                m = _COPY_RE.match(linea)
                if m:
                    actual = m.group(1)
                    columnas = [c.strip().strip('"') for c in m.group(2).split(",")]
                    tablas.setdefault(actual, [])
                continue
            if linea == "\\.":
                actual = None
                continue
            tablas[actual].append(dict(zip(columnas, (_valor_copy(c) for c in linea.split("\t")))))
    return tablas


def leer_export(ruta: Path) -> dict[str, list[dict]]:
    if ruta.is_dir():
        return _leer_csv(ruta)
    if ruta.suffix.lower() == ".json":
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        if isinstance(datos, dict) and isinstance(datos.get("tablas"), dict):
            datos = datos["tablas"]
        if not isinstance(datos, dict):
            raise ValueError("El JSON debe ser un objeto {tabla: [filas]}.")
        return {k: [{c: _nulo(v) for c, v in f.items()} for f in filas] for k, filas in datos.items() if isinstance(filas, list)}
    if ruta.suffix.lower() == ".sql":
        return _leer_pg_dump(ruta)
    raise ValueError("Formato no reconocido: usa .json, .sql (pg_dump plano) o una carpeta con .csv.")


# ---------------------------------------------------------------- utilidades


def _campo(fila: dict, *nombres, defecto=None):
    """Primer campo presente (acepta snake_case y camelCase)."""
    for n in nombres:
        if n in fila and _nulo(fila[n]) is not None:
            return fila[n]
    return defecto


def _fecha_hora(v) -> datetime | None:
    v = _nulo(v)
    if v is None:
        return None
    if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()):
        n = float(v)
        return datetime.fromtimestamp(n / 1000 if n > 1e11 else n, tz=timezone.utc)
    try:
        d = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)  # MySQL/Postgres sin zona: se asume UTC


def _fecha(v) -> date | None:
    d = _fecha_hora(v)
    return d.date() if d else None


def _entero(v, defecto=0) -> int:
    v = _nulo(v)
    if v is None:
        return defecto
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return defecto


def _bool(v) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "t", "true", "si", "sí", "yes")


# ---------------------------------------------------------------- contraseñas


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _decodificar_b64(s: str) -> bytes | None:
    s = s.strip()
    for f in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            return f(s + "=" * (-len(s) % 4))
        except (binascii.Error, ValueError):
            continue
    return None


def _es_hex(s: str) -> bool:
    return len(s) % 2 == 0 and bool(re.fullmatch(r"[0-9a-fA-F]+", s))


def _sal(s: str, modo: str) -> bytes | None:
    if modo == "texto":
        return s.encode()
    if modo == "hex":
        return bytes.fromhex(s) if _es_hex(s) else None
    if modo == "base64":
        return _decodificar_b64(s)
    return bytes.fromhex(s) if _es_hex(s) else _decodificar_b64(s)  # auto


def _digesto(s: str) -> bytes | None:
    if re.fullmatch(r"[0-9a-fA-F]{64}", s):
        return bytes.fromhex(s)
    b = _decodificar_b64(s)
    return b if b and len(b) == 32 else None


_PBKDF2_RE = re.compile(r"^pbkdf2(?:[_-]?sha256)?[$:](\d+)[$:]([^$:]+)[$:]([^$:]+)$", re.I)
_WERKZEUG_RE = re.compile(r"^pbkdf2:sha256:(\d+)\$([^$]+)\$([0-9a-f]{64})$")


def convertir_hash(guardado, sal_como: str = "auto") -> tuple[str, str]:
    """Devuelve (password_hash para el sistema nuevo, estado).

    PBKDF2-HMAC-SHA256 se convierte sin perder nada al formato de app.miva.cuentas
    («pbkdf2_sha256$iter$sal_b64$hash_b64»), que lee las iteraciones del propio texto: la persona entra con su
    contraseña de siempre. Cualquier otro algoritmo (bcrypt, argon2, scrypt, desconocido) queda en «!»: la persona
    entra con código por WhatsApp o restablece su contraseña (ver LEEME.md)."""
    guardado = _nulo(guardado)
    if guardado is None:
        return "!", "sin_password"
    g = str(guardado).strip()
    m = _WERKZEUG_RE.match(g)
    if m:  # Werkzeug: la sal es texto y el digesto va en hex
        it, sal, dig = int(m.group(1)), m.group(2).encode(), bytes.fromhex(m.group(3))
    else:
        m = _PBKDF2_RE.match(g)
        if not m:
            if g.startswith(("$2a$", "$2b$", "$2y$")):
                return "!", "algoritmo_distinto:bcrypt"
            if g.startswith("$argon2"):
                return "!", "algoritmo_distinto:argon2"
            if g.startswith(("scrypt", "$scrypt", "$7$")):
                return "!", "algoritmo_distinto:scrypt"
            return "!", "algoritmo_desconocido"
        it, sal, dig = int(m.group(1)), _sal(m.group(2), sal_como), _digesto(m.group(3))
        if not sal or not dig:
            return "!", "pbkdf2_formato_no_reconocido"
    nuevo = f"pbkdf2_sha256${it}${_b64(sal)}${_b64(dig)}"
    return nuevo, ("conservado" if it >= ITERACIONES_MINIMAS_APP else "conservado_iteraciones_bajas")


# ---------------------------------------------------------------- clave del SII del sistema antiguo


def descifrar_clave_antigua(token: str, encryption_key: str | None, app_secret: str | None) -> str:
    """Replica decryptSecret de api/crypto.ts (código del Drive): AES-256-GCM con llave scrypt (N=16384, r=8, p=1,
    los valores por defecto de Node). v2 = «v2.sal.iv.tag.datos» con ENCRYPTION_KEY (o APP_SECRET si faltaba);
    v1 = «v1.iv.tag.datos» con APP_SECRET y sal fija."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    partes = token.split(".")

    def gcm(llave: bytes, iv: str, tag: str, datos: str) -> str:
        return AESGCM(llave).decrypt(base64.b64decode(iv), base64.b64decode(datos) + base64.b64decode(tag), None).decode()

    if partes[0] == "v2" and len(partes) == 5:
        secreto = encryption_key or app_secret
        if not secreto:
            raise ValueError("falta ANTIGUA_ENCRYPTION_KEY")
        llave = hashlib.scrypt(secreto.encode(), salt=base64.b64decode(partes[1]), n=16384, r=8, p=1, dklen=32)
        return gcm(llave, *partes[2:])
    if partes[0] == "v1" and len(partes) == 4:
        if not app_secret:
            raise ValueError("falta ANTIGUA_APP_SECRET")
        llave = hashlib.scrypt(app_secret.encode(), salt=b"kickoff-sii-credentials-v1", n=16384, r=8, p=1, dklen=32)
        return gcm(llave, *partes[1:])
    raise ValueError("formato de clave antigua no reconocido")


# ---------------------------------------------------------------- normalización a un modelo común


@dataclass
class UsuarioAntiguo:
    id: str
    email: str | None
    nombre: str
    telefono: str | None
    password_hash: str | None
    creado: datetime | None
    admin: bool = False
    sii: dict | None = None  # {"rut", "clave_cifrada"} cuando la clave colgaba del usuario y no de una empresa
    origen_auth: str = "password"


@dataclass
class EmpresaAntigua:
    id: str
    usuario_id: str
    nombre: str | None
    rut: str | None
    datos: dict
    tasa_ppm: float
    creada: datetime | None
    sii_rut: str | None = None
    sii_clave_cifrada: str | None = None


@dataclass
class Normalizado:
    esquema: str
    usuarios: list[UsuarioAntiguo] = field(default_factory=list)
    empresas: list[EmpresaAntigua] = field(default_factory=list)
    documentos: list[dict] = field(default_factory=list)
    consentimientos: list[dict] = field(default_factory=list)
    no_migrables: dict[str, int] = field(default_factory=dict)


def _tabla(tablas: dict, *nombres) -> list[dict]:
    for n in nombres:
        if n in tablas:
            return tablas[n]
    return []


def _es_drive_kimi(tablas: dict) -> bool:
    users = tablas.get("users") or []
    return bool(users) and "unionId" in users[0]


TABLAS_DRIVE_SIN_DESTINO = ("iva_closes", "tareas_orden", "anotaciones", "solicitudes_gestion", "solicitud_docs",
                            "sii_certificates", "pagos_webpay", "gestiones_catalogo", "cron_ejecuciones")


def normalizar(tablas: dict) -> Normalizado:
    if _es_drive_kimi(tablas):
        return _normalizar_drive(tablas)
    return _normalizar_canonico(tablas)


def _normalizar_drive(tablas: dict) -> Normalizado:
    n = Normalizado(esquema="drive-kimi")
    whatsapp = {str(_campo(p, "userId")): _campo(p, "whatsapp") for p in tablas.get("notif_prefs", [])}
    sii = {str(_campo(c, "userId")): {"rut": _campo(c, "rut"), "clave_cifrada": _campo(c, "claveCifrada")}
           for c in tablas.get("sii_credentials", [])}
    for u in tablas.get("users", []):
        uid = str(_campo(u, "id"))
        n.usuarios.append(UsuarioAntiguo(
            id=uid, email=_campo(u, "email"), nombre=_campo(u, "name", defecto="") or "",
            telefono=whatsapp.get(uid), password_hash=None, creado=_fecha_hora(_campo(u, "createdAt")),
            admin=_campo(u, "role") == "admin", sii=sii.get(uid), origen_auth="oauth_kimi"))
    for t in TABLAS_DRIVE_SIN_DESTINO:
        filas = [f for f in tablas.get(t, []) if not _bool(f.get("isDemo", False))]
        if filas:
            n.no_migrables[t] = len(filas)
    return n


def _normalizar_canonico(tablas: dict) -> Normalizado:
    n = Normalizado(esquema="canonico")
    for u in _tabla(tablas, "usuarios", "users"):
        n.usuarios.append(UsuarioAntiguo(
            id=str(_campo(u, "id")), email=_campo(u, "email", "correo"),
            nombre=_campo(u, "nombre", "name", defecto="") or "",
            telefono=_campo(u, "telefono", "whatsapp", "phone"),
            password_hash=_campo(u, "password_hash", "passwordHash", "password", "hash"),
            creado=_fecha_hora(_campo(u, "creado", "created_at", "createdAt")),
            admin=_campo(u, "rol", "role") == "admin"))
    for e in _tabla(tablas, "empresas", "companies"):
        n.empresas.append(EmpresaAntigua(
            id=str(_campo(e, "id")), usuario_id=str(_campo(e, "usuario_id", "user_id", "userId", "usuarioId")),
            nombre=_campo(e, "nombre", "razon_social", "razonSocial", "name"), rut=_campo(e, "rut"),
            datos={"giro": _campo(e, "giro", defecto="") or "", "regimen": _campo(e, "regimen", defecto="no_se") or "no_se",
                   "comuna": _campo(e, "comuna", defecto="") or ""},
            tasa_ppm=float(_campo(e, "tasa_ppm", "tasaPpm", defecto=0) or 0),
            creada=_fecha_hora(_campo(e, "creada", "created_at", "createdAt")),
            sii_rut=_campo(e, "sii_rut", "rut_sii", "rutSii"),
            sii_clave_cifrada=_campo(e, "sii_clave_cifrada", "clave_sii_cifrada", "claveSiiCifrada", "claveCifrada")))
    for d in _tabla(tablas, "documentos", "documents", "rcv", "rcv_documentos"):
        n.documentos.append(d)
    for c in _tabla(tablas, "consentimientos", "consents"):
        n.consentimientos.append(c)
    return n


# ---------------------------------------------------------------- plan

TIPOS_CONSENTIMIENTO = {"terminos": "terminos_miva", "terms": "terminos_miva", "tos": "terminos_miva",
                        "terminos_miva": "terminos_miva", "whatsapp": "whatsapp_miva", "whatsapp_miva": "whatsapp_miva",
                        "privacidad": "privacidad_miva", "privacy": "privacidad_miva"}


@dataclass
class Opciones:
    sal_como: str = "auto"
    vincular_celular: bool = False
    migrar_claves_sii: bool = False
    incluir_admins: bool = False
    antigua_encryption_key: str | None = None
    antigua_app_secret: str | None = None


@dataclass
class Plan:
    esquema: str
    usuarios: list[dict] = field(default_factory=list)  # cada uno con sus empresas, documentos y consentimientos
    conteos: Counter = field(default_factory=Counter)
    conflictos: list[dict] = field(default_factory=list)
    no_migrables: dict[str, int] = field(default_factory=dict)

    def conflicto(self, tipo: str, tabla: str, id_antiguo) -> None:
        self.conflictos.append({"tipo": tipo, "tabla": tabla, "id_antiguo": str(id_antiguo)})
        self.conteos[f"conflicto:{tipo}"] += 1

    def informe(self) -> dict:
        return {"esquema": self.esquema, "conteos": dict(sorted(self.conteos.items())),
                "no_migrables": self.no_migrables, "conflictos": self.conflictos}


def _lineas_documentos(plan: Plan, docs: list[dict]) -> dict[tuple[str, str], list]:
    from app.miva import cierre
    from app.miva.rcv import Linea

    grupos: dict[tuple[str, str], list] = defaultdict(list)
    for d in docs:
        did = _campo(d, "id", defecto="?")
        libro = str(_campo(d, "libro", defecto="")).lower()
        try:
            periodo = cierre.normalizar_periodo(str(_campo(d, "periodo", defecto="")))
        except ValueError:
            plan.conflicto("documento_periodo_invalido", "documentos", did)
            continue
        if libro not in ("compras", "ventas"):
            plan.conflicto("documento_libro_invalido", "documentos", did)
            continue
        folio, tipo = _campo(d, "folio"), _entero(_campo(d, "tipo_dte", "tipoDte", "tipo"), 0)
        if folio is None or not tipo:
            plan.conflicto("documento_sin_folio_o_tipo", "documentos", did)
            continue
        grupos[(periodo, libro)].append(Linea(
            tipo_dte=tipo, folio=str(folio), fecha=_fecha(_campo(d, "fecha")),
            rut=str(_campo(d, "rut", "rut_contraparte", "rutContraparte", defecto="")),
            razon_social=str(_campo(d, "razon_social", "razonSocial", defecto="")),
            exento=_entero(_campo(d, "exento")), neto=_entero(_campo(d, "neto")),
            iva=_entero(_campo(d, "iva")), total=_entero(_campo(d, "total"))))
    return grupos


def planificar(norm: Normalizado, opciones: Opciones, existe=None) -> Plan:
    """Arma lo que se haría, sin escribir. `existe(email_norm, telefono_norm) -> (email_existe, telefono_existe)`
    consulta la base nueva (solo lectura); None = no consultar (ensayo sin base)."""
    from app import rut as rutmod
    from app.miva import acceso_celular

    plan = Plan(esquema=norm.esquema, no_migrables=norm.no_migrables)
    empresas_por_usuario: dict[str, list[EmpresaAntigua]] = defaultdict(list)
    for e in norm.empresas:
        empresas_por_usuario[e.usuario_id].append(e)
    docs_por_empresa: dict[str, list[dict]] = defaultdict(list)
    for d in norm.documentos:
        docs_por_empresa[str(_campo(d, "empresa_id", "empresaId", defecto=""))].append(d)
    cons_por_usuario: dict[str, list[dict]] = defaultdict(list)
    for c in norm.consentimientos:
        cons_por_usuario[str(_campo(c, "usuario_id", "user_id", "userId", defecto=""))].append(c)

    vistos_email, vistos_tel = set(), set()
    plan.conteos["usuarios_en_export"] = len(norm.usuarios)
    for u in norm.usuarios:
        email = (u.email or "").strip().lower() or None
        if email and not EMAIL_RE.match(email):
            plan.conflicto("correo_invalido", "usuarios", u.id)
            continue
        telefono = None
        if u.telefono:
            try:
                telefono = acceso_celular.normalizar(str(u.telefono))
            except Exception:
                plan.conteos["telefono_no_celular_chileno"] += 1
        if u.admin and not opciones.incluir_admins:
            plan.conflicto("rol_admin_omitido", "usuarios", u.id)
            continue
        if not email and not (telefono and opciones.vincular_celular):
            plan.conflicto("sin_correo", "usuarios", u.id)
            continue
        if email and email in vistos_email:
            plan.conflicto("correo_duplicado_en_export", "usuarios", u.id)
            continue
        if email:
            vistos_email.add(email)
        email_existe, tel_existe = existe(email, telefono) if existe else (False, False)
        if email_existe or (not email and tel_existe):
            plan.conteos["usuarios_ya_migrados_o_existentes"] += 1
            continue

        nuevo_hash, estado_hash = convertir_hash(u.password_hash, opciones.sal_como)
        if u.origen_auth != "password":
            estado_hash = f"sin_password:{u.origen_auth}"
        plan.conteos[f"password:{estado_hash}"] += 1

        vincular = False
        if telefono and opciones.vincular_celular:
            if tel_existe or telefono in vistos_tel:
                plan.conflicto("celular_ya_usado", "usuarios", u.id)
            else:
                vincular = True
                vistos_tel.add(telefono)
        if nuevo_hash == "!" and not vincular:
            plan.conteos["usuarios_sin_forma_de_entrar_hasta_restablecer"] += 1
        if not u.nombre:
            plan.conteos["usuarios_sin_nombre"] += 1

        # empresas
        empresas, ruts = [], set()
        for e in empresas_por_usuario.get(u.id, []):
            if not e.nombre:
                plan.conflicto("empresa_sin_nombre", "empresas", e.id)
                continue
            if not e.rut or not rutmod.valido(str(e.rut)):
                plan.conflicto("empresa_rut_invalido", "empresas", e.id)
                continue
            r = rutmod.normalizar(str(e.rut))
            if r in ruts:
                plan.conflicto("empresa_duplicada", "empresas", e.id)
                continue
            if len(empresas) >= MAX_EMPRESAS:
                plan.conflicto("empresa_sobre_maximo", "empresas", e.id)
                continue
            ruts.add(r)
            lineas = _lineas_documentos(plan, docs_por_empresa.get(e.id, []))
            empresas.append({"antigua": e, "rut": r, "lineas": lineas})
            plan.conteos["empresas"] += 1
            plan.conteos["documentos"] += sum(len(v) for v in lineas.values())

        # clave del SII (colgada de la empresa, o del usuario en el esquema del Drive)
        if u.sii and u.sii.get("clave_cifrada"):
            if len(empresas) == 1 and not empresas[0]["antigua"].sii_clave_cifrada:
                empresas[0]["antigua"].sii_clave_cifrada = u.sii["clave_cifrada"]
                empresas[0]["antigua"].sii_rut = u.sii.get("rut")
            else:
                plan.conteos["clave_sii_sin_empresa_reingresar"] += 1
        for emp in empresas:
            if emp["antigua"].sii_clave_cifrada:
                plan.conteos["clave_sii_migrar" if opciones.migrar_claves_sii else "clave_sii_reingresar"] += 1

        # consentimientos: solo los que existen, con su fecha original. Nunca se inventan.
        consentimientos = []
        for c in cons_por_usuario.get(u.id, []):
            cid = _campo(c, "id", defecto="?")
            fecha = _fecha_hora(_campo(c, "fecha", "creado", "created_at", "createdAt", "aceptado_en"))
            tipo_ant = str(_campo(c, "tipo", "type", defecto="")).strip().lower()
            if not fecha or not tipo_ant:
                plan.conflicto("consentimiento_sin_fecha_o_tipo", "consentimientos", cid)
                continue
            texto = _campo(c, "texto", "text")
            version = _campo(c, "version_texto", "version", "versionTexto")
            consentimientos.append({
                "tipo": TIPOS_CONSENTIMIENTO.get(tipo_ant, ("antiguo_" + tipo_ant)[:40]),
                "otorgado": _bool(_campo(c, "otorgado", "aceptado", "granted", defecto=True)),
                "version_texto": ("ant:" + str(version or "desconocida"))[:20],
                "texto_hash": hashlib.sha256(str(texto).encode("utf-8")).hexdigest() if texto else "texto_desconocido",
                "creado": fecha,
            })
            plan.conteos["consentimientos"] += 1
        if not any(c["tipo"] == "terminos_miva" and c["otorgado"] for c in consentimientos):
            plan.conteos["usuarios_sin_aceptacion_de_terminos_registrada"] += 1

        plan.usuarios.append({"antiguo": u, "email": email, "telefono": telefono, "vincular": vincular,
                              "password_hash": nuevo_hash, "empresas": empresas, "consentimientos": consentimientos})
        plan.conteos["usuarios_a_migrar"] += 1
    return plan


# ---------------------------------------------------------------- base nueva


def consulta_existencia():
    """Función de solo lectura contra la base nueva (la que indique la configuración de la app)."""
    from sqlalchemy import select

    from app.cifrado import cifrador
    from app.db import sesion
    from app.modelos import Usuario

    c = cifrador()

    def existe(email, telefono):
        with sesion() as s:
            e = bool(email) and s.scalar(select(Usuario.id).where(Usuario.email_hash == c.indice(email, "email"))) is not None
            t = bool(telefono) and s.scalar(select(Usuario.id).where(Usuario.telefono_hash == c.indice(telefono, "telefono"))) is not None
            s.rollback()
        return e, t

    return existe


def aplicar(plan: Plan, opciones: Opciones) -> Counter:
    """Escribe el plan. Una transacción por usuario: si uno falla, los demás siguen y se puede volver a correr."""
    from sqlalchemy import select

    import os

    from app import claves_sii
    from app.cifrado import cifrador
    from app.db import sesion
    from app.miva import carga
    from app.modelos import Auditoria, Consentimiento, Empresa, Usuario
    from app.seguridad import detalle_auditoria

    c = cifrador()
    hechos: Counter = Counter()
    for p in plan.usuarios:
        u: UsuarioAntiguo = p["antiguo"]
        email_hash = c.indice(p["email"], "email") if p["email"] else None
        tel_hash = c.indice(p["telefono"], "telefono") if p["vincular"] else None
        try:
            with sesion() as s:
                if email_hash and s.scalar(select(Usuario.id).where(Usuario.email_hash == email_hash)):
                    hechos["usuarios_omitidos_ya_existian"] += 1  # idempotencia (por si cambió entre ensayo y aplicación)
                    continue
                if tel_hash and s.scalar(select(Usuario.id).where(Usuario.telefono_hash == tel_hash)):
                    tel_hash = None
                    hechos["celular_no_vinculado_ya_usado"] += 1
                datos = {"nombre": u.nombre, "email": p["email"] or "",
                         "telefono": ("+" + p["telefono"]) if p["telefono"] else ""}
                if tel_hash:
                    # --vincular-celular: quien migra afirma que el sistema antiguo verificó ese número. Sin esta
                    # marca el celular es solo un dato de contacto y no abre la cuenta (acceso_celular.celular_verificado)
                    datos["telefono_verificado"] = True
                # La contraseña (o «!» si no hay una migrable) va dentro del sobre de la cuenta, junto con sus datos
                nuevo = Usuario(email_hash=email_hash, telefono_hash=tel_hash)
                nuevo.sellar({**datos, "password_hash": p["password_hash"]})
                if u.creado:
                    nuevo.creado = u.creado
                s.add(nuevo)
                s.flush()  # la cuenta tiene que existir antes de sellar sus empresas: es la dueña de esos sobres
                for emp in p["empresas"]:
                    a: EmpresaAntigua = emp["antigua"]
                    e = Empresa(usuario_id=nuevo.id, rut_hash=c.indice(emp["rut"], "rut_empresa"))
                    e.sellar({"nombre": re.sub(r"\s+", " ", a.nombre).strip(), "rut": emp["rut"], **a.datos})
                    e.tasa_ppm = a.tasa_ppm  # campo del sobre de la empresa
                    if a.creada:
                        e.creada = a.creada
                    s.add(e)
                    s.flush()  # la empresa tiene que existir antes de cargar sus documentos
                    if nuevo.empresa_activa_id is None:
                        nuevo.empresa_activa_id = e.id
                    if a.sii_clave_cifrada and opciones.migrar_claves_sii:
                        try:
                            clave = descifrar_clave_antigua(a.sii_clave_cifrada, opciones.antigua_encryption_key,
                                                            opciones.antigua_app_secret)
                            e.sii_clave_cifrada = claves_sii.cifrar(clave, e.id, "clave")
                            if a.sii_rut:
                                e.sii_rut_cifrado = claves_sii.cifrar(str(a.sii_rut), e.id, "rut")
                            e.sii_actualizada = datetime.now(timezone.utc)
                            hechos["claves_sii_migradas"] += 1
                            del clave
                        except Exception:  # noqa: BLE001 — nunca se registra el detalle: podría incluir el secreto
                            hechos["claves_sii_no_descifradas_reingresar"] += 1
                    for (periodo, libro), lineas in emp["lineas"].items():
                        hechos["documentos"] += carga.cargar(s, e.id, periodo, libro, lineas, origen=ORIGEN_DOCUMENTOS)
                    hechos["empresas"] += 1
                titular = email_hash or tel_hash
                for cons in p["consentimientos"]:
                    if titular is None:
                        break
                    s.add(Consentimiento(titular_hash=titular, tipo=cons["tipo"], otorgado=cons["otorgado"],
                                         version_texto=cons["version_texto"], texto_hash=cons["texto_hash"],
                                         origen=ORIGEN_CONSENTIMIENTO, ip_hash=None, creado=cons["creado"]))
                    hechos["consentimientos"] += 1
                hechos["usuarios_migrados"] += 1
        except Exception as x:  # noqa: BLE001
            hechos["usuarios_con_error"] += 1
            plan.conflicto(f"error_al_escribir:{type(x).__name__}", "usuarios", u.id)
    # Auditoría: solo claves del catálogo (app.seguridad.detalle_auditoria). El detalle completo de conteos queda en
    # el informe; aquí van el esquema reconocido y cuántas cuentas y empresas se escribieron.
    with sesion() as s:
        s.add(Auditoria(evento="migracion_antigua", actor=(os.environ.get("CLOUD_RUN_JOB") or "consola")[:80],
                        detalle=detalle_auditoria("migracion_antigua", formato=plan.esquema,
                                                  filas=hechos["usuarios_migrados"], empresas=hechos["empresas"])))
    return hechos


# ---------------------------------------------------------------- línea de comandos


def probar_hash(norm: Normalizado, id_antiguo: str) -> int:
    """Prueba una contraseña conocida (la de una cuenta de prueba de Kickoff) contra el hash convertido, con cada
    forma posible de leer la sal. Así se sabe qué --sal-como usar antes de aplicar."""
    from app.miva.cuentas import verificar_password

    u = next((x for x in norm.usuarios if x.id == str(id_antiguo)), None)
    if u is None or not u.password_hash:
        print("No hay un usuario con ese id, o no tiene contraseña.")
        return 2
    pw = getpass.getpass("Contraseña de esa cuenta (no se muestra ni se guarda): ")
    ok = False
    for modo in ("auto", "base64", "hex", "texto"):
        h, estado = convertir_hash(u.password_hash, modo)
        coincide = h != "!" and verificar_password(pw, h)
        ok |= coincide
        print(f"--sal-como {modo:7} -> {estado:30} {'COINCIDE' if coincide else 'no coincide'}")
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("export", type=Path, help=".json, .sql (pg_dump plano) o carpeta con .csv")
    modo = ap.add_mutually_exclusive_group()
    modo.add_argument("--dry-run", action="store_true", default=True, help="ensayo (por defecto): no escribe nada")
    modo.add_argument("--aplicar", action="store_true", help="escribe en la base configurada (DATABASE_URL / Cloud SQL)")
    modo.add_argument("--probar-hash", metavar="ID_ANTIGUO", help="prueba una contraseña conocida contra el hash convertido")
    ap.add_argument("--sin-base", action="store_true", help="ensayo sin consultar la base nueva (ni llaves)")
    ap.add_argument("--sal-como", choices=("auto", "base64", "hex", "texto"), default="auto")
    ap.add_argument("--vincular-celular", action="store_true",
                    help="habilita entrar con código por WhatsApp al número antiguo (solo si ese número estaba verificado)")
    ap.add_argument("--migrar-claves-sii", action="store_true",
                    help="descifra la clave antigua (env ANTIGUA_ENCRYPTION_KEY / ANTIGUA_APP_SECRET) y la vuelve a cifrar con claves_sii")
    ap.add_argument("--incluir-admins", action="store_true")
    ap.add_argument("--informe", type=Path, help="guarda el informe (sin datos personales) en este archivo JSON")
    a = ap.parse_args(argv)

    import os

    try:
        norm = normalizar(leer_export(a.export))
    except (OSError, ValueError) as x:
        print(f"No pude leer el export: {x}", file=sys.stderr)
        return 2
    if a.probar_hash:
        return probar_hash(norm, a.probar_hash)
    if a.aplicar and a.sin_base:
        print("--aplicar necesita la base: no se puede combinar con --sin-base.", file=sys.stderr)
        return 2
    opciones = Opciones(sal_como=a.sal_como, vincular_celular=a.vincular_celular, migrar_claves_sii=a.migrar_claves_sii,
                        incluir_admins=a.incluir_admins,
                        antigua_encryption_key=os.environ.get("ANTIGUA_ENCRYPTION_KEY") or None,
                        antigua_app_secret=os.environ.get("ANTIGUA_APP_SECRET") or None)
    if opciones.migrar_claves_sii and not (opciones.antigua_encryption_key or opciones.antigua_app_secret):
        print("--migrar-claves-sii necesita ANTIGUA_ENCRYPTION_KEY (o ANTIGUA_APP_SECRET) en el entorno.", file=sys.stderr)
        return 2
    if not a.sin_base:
        # Con base: la configuración tiene que ser válida y las llaves cargadas tienen que ser las de esa base (fila
        # testigo). Con otra llave de huellas ninguna cuenta «ya existe» y la migración las duplicaría.
        from app import cifrado
        from app.config import config
        from app.db import sesion

        config.validar_trabajo(con_llaves=True)
        with sesion() as s:
            cifrado.autoprueba(s)
    plan = planificar(norm, opciones, None if a.sin_base else consulta_existencia())
    informe = plan.informe()
    informe["modo"] = "aplicar" if a.aplicar else "ensayo"
    if a.aplicar:
        informe["escrito"] = dict(sorted(aplicar(plan, opciones).items()))
        informe["conflictos"] = plan.conflictos
    salida = json.dumps(informe, ensure_ascii=False, indent=2)
    print(salida)
    if a.informe:
        a.informe.write_text(salida, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
