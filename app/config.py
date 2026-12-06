"""Configuración leída del entorno. En Google Cloud los secretos llegan desde Secret Manager
como variables de entorno del servicio de Cloud Run (ver deploy/GOOGLE-CLOUD.md)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")


def _env(nombre: str, defecto: str = "") -> str:
    return os.environ.get(nombre, defecto).strip()


REMITENTE_AVISOS_POR_OMISION = "KickoffIVA <avisos@kickoffiva.cl>"


def _remitente_avisos() -> str:
    """REMITENTE_AVISOS; si no está, la variable antigua REMITENTE_FIRMAS, a menos que siga con el nombre de la
    petición «No más abusos» (la petición volvió el 24-11-2026 como voluntaria, pero sus correos salen con el
    remitente de avisos: ninguno sale ya con ese nombre); si no, el valor por omisión."""
    nuevo = _env("REMITENTE_AVISOS")
    if nuevo:
        return nuevo
    antiguo = _env("REMITENTE_FIRMAS")
    if antiguo and "abusos" not in antiguo.lower():
        return antiguo
    return REMITENTE_AVISOS_POR_OMISION


def _lista(nombre: str, defecto: str = "") -> list[str]:
    return [x.strip() for x in _env(nombre, defecto).split(",") if x.strip()]


# Cargas manuales del cliente («el cliente no sube nada»): cada grupo se enciende nombrándolo en CARGAS_CLIENTE.
# Los dos primeros reciben archivos; con ambos apagados el tope por solicitud baja a 256 KB.
GRUPOS_CARGA: tuple[str, ...] = ("rcv", "certificado", "asientos", "prescripcion", "remuneraciones")
GRUPOS_CARGA_CON_ARCHIVO: frozenset[str] = frozenset({"rcv", "certificado"})
CARGAS_POR_OMISION = "prescripcion,remuneraciones"
TOPE_CUERPO_CON_ARCHIVOS = 6 * 1024 * 1024  # RCV y certificados pesan hasta 5 MB
TOPE_CUERPO_SIN_ARCHIVOS = 256 * 1024
# Interruptores que solo admiten 0 o 1: un valor distinto (true, si, on) no enciende nada y por eso no deja arrancar
INTERRUPTORES: tuple[str, ...] = ("CLASIFICADOR_IA", "MANTENIMIENTO")
# Largo mínimo del secreto que comparten el Worker de Cloudflare y la web (PROXY_SECRETO)
LARGO_MINIMO_PROXY_SECRETO = 32


def _cargas_cliente() -> frozenset[str]:
    """CARGAS_CLIENTE sin definir: los grupos por omisión. Definida y vacía: ninguno (todo apagado)."""
    return frozenset(x.lower() for x in _lista("CARGAS_CLIENTE", CARGAS_POR_OMISION))


def _entero_opcional(nombre: str) -> int | None:
    valor = _env(nombre)
    return int(valor) if valor else None


def en_cloud_run() -> bool:
    """Cloud Run define K_SERVICE en los servicios y CLOUD_RUN_JOB en los trabajos."""
    return bool(_env("K_SERVICE") or _env("CLOUD_RUN_JOB"))


def _hay_credenciales_ia(proveedor: str) -> bool:
    """¿Existen las credenciales del proveedor de Claude? (no se comprueba que sirvan, solo que estén)"""
    if proveedor == "anthropic":
        return bool(_env("ANTHROPIC_API_KEY"))
    if proveedor == "google_cloud":
        return all(_env(n) and "COMPLETAR" not in _env(n)
                   for n in ("ANTHROPIC_GOOGLE_CLOUD_PROJECT", "ANTHROPIC_GOOGLE_CLOUD_WORKSPACE_ID"))
    if proveedor == "vertex":
        return bool(_env("VERTEX_PROYECTO"))
    return False


def _ia_activa(proveedor: str) -> bool:
    """KIKO_IA_ACTIVA explícita manda (false/0/no/off apaga; true/1/si/on enciende); si no, decide la credencial."""
    valor = _env("KIKO_IA_ACTIVA").lower()
    if valor in ("0", "false", "no", "off"):
        return False
    if valor in ("1", "true", "si", "sí", "on"):
        return True
    return _hay_credenciales_ia(proveedor)


@dataclass(frozen=True)
class Config:
    entorno: str = field(default_factory=lambda: _env("ENTORNO", "desarrollo"))  # desarrollo | produccion
    sitio: str = field(default_factory=lambda: _env("SITIO", "https://www.kickoffiva.cl").rstrip("/"))
    origenes: list[str] = field(
        default_factory=lambda: _lista("ORIGENES", "https://www.kickoffiva.cl,https://kickoffiva.cl")
    )
    # Saltos de proxy confiables delante de la app: 1 = Cloud Run directo, 2 = balanceador + Cloud Run
    proxies_confiables: int = field(default_factory=lambda: int(_env("PROXIES_CONFIABLES", "1")))
    # Cabecera con la IP real que pone un proxy de confianza delante del balanceador (Cloudflare: cf-connecting-ip).
    # Solo es segura si Cloud Armor deja entrar únicamente las IP de Cloudflare (deploy/GOOGLE-CLOUD.md, paso 8).
    ip_cabecera: str = field(default_factory=lambda: _env("IP_CLIENTE_CABECERA").lower())
    # Secreto compartido con el Worker de Cloudflare (cabecera X-Kio-Proxy, app/seguridad.py SoloPorProxy). Sin él,
    # quien llegue directo a la dirección run.app inventa la cabecera de IP real, o el penúltimo valor de
    # X-Forwarded-For, y se salta todos los límites por IP: por eso en producción IP_CLIENTE_CABECERA y
    # PROXIES_CONFIABLES >= 2 exigen PROXY_SECRETO (auditoría del 21-11-2026, A-01). Solo lo recibe la web.
    proxy_secreto: str = field(default_factory=lambda: _env("PROXY_SECRETO"), repr=False)
    # Tamaño máximo de una solicitud. MAX_CUERPO_BYTES lo fija a mano (0 = sin límite); sin esa variable depende
    # de las cargas encendidas: ver la propiedad max_cuerpo_bytes.
    max_cuerpo_configurado: int | None = field(default_factory=lambda: _entero_opcional("MAX_CUERPO_BYTES"))
    # Cargas manuales del cliente encendidas (CARGAS_CLIENTE, separadas por coma). Lo que no está aquí responde 403.
    cargas_cliente: frozenset[str] = field(default_factory=_cargas_cliente)
    # Filtro de mantención: con MANTENIMIENTO=1 toda ruta /api/ y /webhook/ responde 503 y las páginas siguen.
    mantenimiento: bool = field(default_factory=lambda: _env("MANTENIMIENTO", "0") == "1")
    # Enviar nombres de proveedores a la IA que ordena los gastos. Apagado mientras el dueño no lo apruebe.
    clasificador_ia: bool = field(default_factory=lambda: _env("CLASIFICADOR_IA", "0") == "1")

    # Base de datos: DATABASE_URL (desarrollo, pruebas) o Cloud SQL con IAM (producción)
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", "sqlite:///./kickoffiva-dev.db"))
    cloud_sql_instancia: str = field(default_factory=lambda: _env("CLOUD_SQL_INSTANCIA"))  # proyecto:region:instancia
    cloud_sql_usuario: str = field(default_factory=lambda: _env("CLOUD_SQL_USUARIO"))  # cuenta de servicio sin .gserviceaccount.com
    cloud_sql_base: str = field(default_factory=lambda: _env("CLOUD_SQL_BASE", "kickoffiva"))
    cloud_sql_ip_privada: bool = field(default_factory=lambda: _env("CLOUD_SQL_IP_PRIVADA", "1") == "1")
    # Límites por conexión en PostgreSQL (milisegundos; 0 = sin límite). Los mismos que fija deploy/sql/roles.sql,
    # aplicados también desde la app por si el ALTER ROLE no se pudo ejecutar.
    db_timeout_consulta_ms: int = field(default_factory=lambda: int(_env("DB_TIMEOUT_CONSULTA_MS", "15000")))
    db_timeout_bloqueo_ms: int = field(default_factory=lambda: int(_env("DB_TIMEOUT_BLOQUEO_MS", "5000")))
    db_timeout_inactiva_ms: int = field(default_factory=lambda: int(_env("DB_TIMEOUT_INACTIVA_MS", "30000")))

    # Llaves: "kms" (producción, llaves envueltas por Cloud KMS) o "local" (desarrollo)
    llaves_modo: str = field(default_factory=lambda: _env("LLAVES_MODO", "local"))
    kms_llave: str = field(default_factory=lambda: _env("KMS_LLAVE"))  # projects/.../cryptoKeys/datos
    llave_datos: str = field(default_factory=lambda: _env("LLAVE_DATOS"))  # base64; envuelta por KMS si modo kms
    llave_hmac: str = field(default_factory=lambda: _env("LLAVE_HMAC"))  # base64; envuelta por KMS si modo kms
    # Claves del SII: llave aparte. kms -> KMS_LLAVE_SII (la web solo cifra); local -> LLAVE_SII en base64
    kms_llave_sii: str = field(default_factory=lambda: _env("KMS_LLAVE_SII"))
    llave_sii: str = field(default_factory=lambda: _env("LLAVE_SII"))
    # Clave del SII cifrada en el navegador (Kickoff nunca la ve): llave KMS asimétrica claves-sii-rsa.
    # La web solo lee su llave pública; abrir el sobre lo puede solo el Job. Local: LLAVE_SII_RSA (PEM en base64).
    kms_llave_sii_rsa: str = field(default_factory=lambda: _env("KMS_LLAVE_SII_RSA"))
    kms_llave_sii_rsa_version: str = field(default_factory=lambda: _env("KMS_LLAVE_SII_RSA_VERSION", "1"))
    llave_sii_rsa: str = field(default_factory=lambda: _env("LLAVE_SII_RSA"))
    # Aceptar la clave del SII sin cifrar desde el navegador (solo para la API antigua y desarrollo).
    # En producción queda apagado: la web rechaza la clave en claro, y con SII_CLAVE_EN_CLARO=1 no arranca (validar).
    sii_clave_en_claro: bool = field(default_factory=lambda: _env("SII_CLAVE_EN_CLARO", "0" if _env("ENTORNO") == "produccion" else "1") == "1")
    llaves_anteriores: list[str] = field(default_factory=lambda: _lista("LLAVES_DATOS_ANTERIORES"))
    # Mandatario Digital de Kickoff (art. 9 inc. 3 del Código Tributario): persona natural a quien cada cliente
    # autoriza en sii.cl. La web solo muestra nombre y RUT; su clave (SII_MANDATARIO_CLAVE) va únicamente en el
    # Cloud Run Job que sincroniza (docs/SINCRONIZACION-SII.md).
    sii_mandatario_nombre: str = field(default_factory=lambda: _env("SII_MANDATARIO_NOMBRE", "Tomás, de Kickoff"))
    sii_mandatario_rut: str = field(default_factory=lambda: _env("SII_MANDATARIO_RUT"))
    # Entrar con el celular: código por WhatsApp (WHATSAPP_PLANTILLA_CODIGO, que necesita la aprobación de Meta).
    # «simulado» (solo desarrollo y pruebas) no envía nada: deja el código en el log.
    codigo_canal: str = field(default_factory=lambda: _env("CODIGO_CANAL", "whatsapp" if _env("ENTORNO") == "produccion" else "simulado"))
    # «Entra con tu celular» como ingreso principal de Mi IVA. En producción parte apagado: mientras Meta no
    # apruebe la plantilla del código se entra con correo y contraseña. Se enciende con ACCESO_CELULAR=1.
    acceso_celular: bool = field(default_factory=lambda: _env("ACCESO_CELULAR", "0" if _env("ENTORNO") == "produccion" else "1") == "1")
    # «Entra con tu correo»: el mismo código de 6 números, pero llega por correo (Resend). No depende de Meta ni
    # de WhatsApp, así que parte encendido. Con ACCESO_CORREO=0 queda solo correo y contraseña.
    acceso_correo: bool = field(default_factory=lambda: _env("ACCESO_CORREO", "1") == "1")
    # Verificación por SMS antes de guardar la clave del SII (decisión del 22-11-2026, app/miva/verificacion_sms.py).
    # «simulado» (desarrollo y pruebas) no envía nada ni registra el código; «ninguno» (por omisión en producción,
    # mientras no se contrate un proveedor de SMS) deja la verificación cerrada: sin ella no se puede guardar la clave.
    sms_canal: str = field(default_factory=lambda: _env("SMS_CANAL", "ninguno" if _env("ENTORNO") == "produccion" else "simulado"))
    # Valores públicos de la app web Firebase. Las credenciales de la cuenta de servicio nunca se pasan a la pantalla.
    identity_platform_api_key: str = field(default_factory=lambda: _env("IDENTITY_PLATFORM_API_KEY"))
    identity_platform_auth_domain: str = field(default_factory=lambda: _env("IDENTITY_PLATFORM_AUTH_DOMAIN"))
    identity_platform_project_id: str = field(default_factory=lambda: _env("IDENTITY_PLATFORM_PROJECT_ID"))
    identity_platform_app_id: str = field(default_factory=lambda: _env("IDENTITY_PLATFORM_APP_ID"))
    identity_platform_tenant_id: str = field(default_factory=lambda: _env("IDENTITY_PLATFORM_TENANT_ID"))
    wa_plantilla_codigo: str = field(default_factory=lambda: _env("WHATSAPP_PLANTILLA_CODIGO", "codigo_acceso"))
    wa_plantilla_idioma: str = field(default_factory=lambda: _env("WHATSAPP_PLANTILLA_IDIOMA", "es"))

    # Correo (Resend)
    resend_api_key: str = field(default_factory=lambda: _env("RESEND_API_KEY"))
    # Remitente de los avisos de prescripción, la carta al acreedor y los correos de la petición: REMITENTE_AVISOS.
    # La variable anterior, REMITENTE_FIRMAS, se lee como respaldo, salvo que todavía nombre la petición «No más abusos».
    remitente_avisos: str = field(default_factory=lambda: _remitente_avisos())
    # Remitente del correo con el código para entrar a Mi IVA (cualquier dirección del dominio verificado en Resend)
    remitente_acceso: str = field(default_factory=lambda: _env("REMITENTE_ACCESO", "KickoffIVA <acceso@kickoffiva.cl>"))
    admin_token: str = field(default_factory=lambda: _env("ADMIN_TOKEN"))

    # Analítica (GA4 solo con consentimiento; vacío = sin analítica)
    ga4_id: str = field(default_factory=lambda: _env("GA4_ID"))

    # WhatsApp
    whatsapp_kiko: str = field(default_factory=lambda: _env("WHATSAPP_KIKO", "56999200084"))
    whatsapp_humano: str = field(default_factory=lambda: _env("KICKOFF_WHATSAPP_HUMANO", "56990014371"))
    wa_token: str = field(default_factory=lambda: _env("WHATSAPP_TOKEN"))
    wa_phone_number_id: str = field(default_factory=lambda: _env("WHATSAPP_PHONE_NUMBER_ID"))
    wa_app_secret: str = field(default_factory=lambda: _env("WHATSAPP_APP_SECRET"))
    wa_verify_token: str = field(default_factory=lambda: _env("WHATSAPP_VERIFY_TOKEN"))
    wa_api_version: str = field(default_factory=lambda: _env("WHATSAPP_API_VERSION", "v23.0"))

    # Kiko. Proveedor de Claude:
    #   anthropic    API de Anthropic con ANTHROPIC_API_KEY
    #   google_cloud Claude en Google Cloud operado por Anthropic (cuenta y facturación de Google, sin API key;
    #                usa ANTHROPIC_GOOGLE_CLOUD_PROJECT y ANTHROPIC_GOOGLE_CLOUD_WORKSPACE_ID)
    #   vertex       Claude en Vertex AI operado por Google (VERTEX_PROYECTO, región global)
    kiko_proveedor: str = field(default_factory=lambda: _env("KIKO_PROVEEDOR", "anthropic"))
    vertex_proyecto: str = field(default_factory=lambda: _env("VERTEX_PROYECTO"))
    vertex_region: str = field(default_factory=lambda: _env("VERTEX_REGION", "global"))
    kiko_modelo: str = field(default_factory=lambda: _env("KIKO_MODELO", "claude-sonnet-5-5"))
    # Bandera de la IA de Kidzalito. Sin valor explícito: encendida solo si hay credenciales del proveedor elegido.
    # KIKO_IA_ACTIVA=false apaga la IA: el chat responde con el respaldo local (kiko/respaldo.py) aunque haya credenciales.
    kiko_ia_activa: bool = field(default_factory=lambda: _ia_activa(_env("KIKO_PROVEEDOR", "anthropic")))
    kiko_esfuerzo: str = field(default_factory=lambda: _env("KIKO_ESFUERZO", "medium"))
    kiko_horas_sesion: float = field(default_factory=lambda: float(_env("KIKO_HORAS_SESION", "24")))
    kiko_url_notificacion: str = field(default_factory=lambda: _env("KIKO_URL_NOTIFICACION"))
    feriados: frozenset[date] = field(
        default_factory=lambda: frozenset(date.fromisoformat(f) for f in _lista("KIKO_FERIADOS"))
    )

    @property
    def produccion(self) -> bool:
        return self.entorno == "produccion"

    @property
    def canal_acceso(self) -> str:
        """Ingreso principal de Mi IVA: «celular» (código por WhatsApp), «correo» (código por correo) o «clave»
        (correo y contraseña). Los otros ingresos encendidos quedan a un enlace de distancia."""
        return "celular" if self.acceso_celular else "correo" if self.acceso_correo else "clave"

    @property
    def max_cuerpo_bytes(self) -> int:
        """Tope por solicitud: el de MAX_CUERPO_BYTES si viene; si no, 6 MB cuando hay alguna carga con archivo
        encendida (rcv, certificado) y 256 KB cuando no hay ninguna."""
        if self.max_cuerpo_configurado is not None:
            return self.max_cuerpo_configurado
        return TOPE_CUERPO_CON_ARCHIVOS if self.cargas_cliente & GRUPOS_CARGA_CON_ARCHIVO else TOPE_CUERPO_SIN_ARCHIVOS

    def _revisar_siempre(self) -> None:
        """Lo que no se tolera en ningún entorno."""
        if en_cloud_run() and not self.produccion:
            raise RuntimeError("En Cloud Run (K_SERVICE o CLOUD_RUN_JOB) el proceso solo arranca con ENTORNO=produccion.")
        mal = [n for n in INTERRUPTORES if _env(n) not in ("", "0", "1")]
        if mal:
            raise RuntimeError("Configuración inválida: " + ", ".join(mal) + " solo admite 0 o 1.")
        desconocidos = sorted(self.cargas_cliente - set(GRUPOS_CARGA))
        if desconocidos:
            raise RuntimeError("Configuración inválida: CARGAS_CLIENTE trae grupos desconocidos ("
                               + ", ".join(desconocidos) + "); los válidos son " + ", ".join(GRUPOS_CARGA) + ".")

    def _faltan_comunes(self, con_llaves: bool = True) -> list[str]:
        """Producción, web y trabajos por igual: llaves envueltas por KMS (si el proceso las usa) y base de datos."""
        faltan = []
        if con_llaves:
            if self.llaves_modo != "kms":
                faltan.append("LLAVES_MODO=kms")
            for nombre, valor in [("KMS_LLAVE", self.kms_llave), ("LLAVE_DATOS", self.llave_datos),
                                  ("LLAVE_HMAC", self.llave_hmac)]:
                if not valor:
                    faltan.append(nombre)
        if not (self.cloud_sql_instancia or self.database_url.startswith("postgresql")):
            faltan.append("CLOUD_SQL_INSTANCIA o DATABASE_URL de PostgreSQL")
        if self.cloud_sql_instancia and not self.cloud_sql_usuario:
            faltan.append("CLOUD_SQL_USUARIO")
        return faltan

    def validar_trabajo(self, con_llaves: bool = True) -> None:
        """Validación común a la web y a los trabajos (administración, sincronización del SII, prescripción,
        cifrado total): se llama al comienzo de cada proceso.
        - En Cloud Run no se arranca sin ENTORNO=produccion: fuera de producción no se valida nada más y quedarían
          encendidos los atajos de desarrollo (llaves locales, código de ingreso en el registro).
        - En producción exige la base de datos y, con `con_llaves=True`, las llaves envueltas por KMS
          (LLAVES_MODO=kms, KMS_LLAVE, LLAVE_DATOS, LLAVE_HMAC); esos procesos llaman después a
          cifrado.autoprueba(sesion).
        - `con_llaves=False` es para los procesos que no reciben llaves (el migrador: migrar, respaldar, compactar):
          no exige ninguna y esos procesos no llaman a la autoprueba.
        Lo propio de la web (correo, https, orígenes, claves del SII, Kidzalito) lo agrega validar()."""
        self._revisar_siempre()
        if not self.produccion:
            return
        faltan = self._faltan_comunes(con_llaves)
        if faltan:
            raise RuntimeError("Configuración de producción incompleta: " + ", ".join(faltan))

    def validar(self) -> list[str]:
        """En producción no se arranca con configuración insegura o incompleta. Devuelve los avisos que no
        impiden arrancar (por ejemplo, Kidzalito sin configurar: el resto del sitio funciona igual).
        Incluye todo lo de validar_trabajo() más lo propio de la web."""
        self._revisar_siempre()
        if not self.produccion:
            return []
        faltan = self._faltan_comunes()
        for nombre, valor in [("KMS_LLAVE_SII", self.kms_llave_sii),
                              ("RESEND_API_KEY", self.resend_api_key)]:  # sin correo no se puede confirmar ninguna firma
            if not valor:
                faltan.append(nombre)
        if self.llave_sii:
            faltan.append("LLAVE_SII vacía (en producción las claves del SII se cifran con KMS_LLAVE_SII)")
        if self.codigo_canal != "whatsapp":
            faltan.append("CODIGO_CANAL=whatsapp (el canal «simulado» no envía los códigos de acceso)")
        if self.llave_sii_rsa:
            faltan.append("LLAVE_SII_RSA vacía (en producción el sobre de la clave del SII se abre con KMS)")
        if self.sii_clave_en_claro:  # con 1, PUT /api/empresa/sii aceptaría la clave tributaria sin cifrar
            faltan.append("SII_CLAVE_EN_CLARO=0 (en producción la web solo recibe la clave del SII cifrada en el navegador)")
        if _env("K_SERVICE") and _env("SII_MANDATARIO_CLAVE"):  # K_SERVICE: lo pone Cloud Run en servicios, no en Jobs
            faltan.append("SII_MANDATARIO_CLAVE fuera del servicio web (va solo en el Job kickoffiva-sync-sii)")
        if not self.sitio.startswith("https://"):
            faltan.append("SITIO con https://")
        if not self.origenes or any(not o.startswith("https://") for o in self.origenes):
            faltan.append("ORIGENES solo con https://")
        if self.proxies_confiables < 1:
            faltan.append("PROXIES_CONFIABLES >= 1")
        if (self.ip_cabecera or self.proxies_confiables >= 2) and len(self.proxy_secreto) < LARGO_MINIMO_PROXY_SECRETO:
            # Las dos vías del A-01: la cabecera de IP real y, con un salto de más declarado, el valor de
            # X-Forwarded-For que escribe quien entra directo a run.app. Ambas valen solo si SoloPorProxy rechaza
            # lo que no trae el secreto. Con Cloud Run directo (sin cabecera y PROXIES_CONFIABLES=1) no se exige.
            faltan.append("PROXY_SECRETO de 32 caracteres o más (IP_CLIENTE_CABECERA y PROXIES_CONFIABLES >= 2 solo son "
                          "confiables si la app rechaza lo que no pasa por el Worker de Cloudflare)")
        if self.kiko_proveedor not in ("anthropic", "google_cloud", "vertex"):
            faltan.append("KIKO_PROVEEDOR = anthropic, google_cloud o vertex")
        if faltan:
            raise RuntimeError("Configuración de producción incompleta: " + ", ".join(faltan))
        avisos = []
        # Sin KMS_LLAVE_SII_RSA no hay aviso: GET /api/sii/llave-publica responde 503 y la pantalla ofrece el
        # Mandatario Digital (deploy/env-produccion.yaml lo agrega cuando se cree la llave; docs/SINCRONIZACION-SII.md).
        if self.kiko_proveedor == "anthropic" and not _env("ANTHROPIC_API_KEY"):
            avisos.append("Kidzalito: falta ANTHROPIC_API_KEY")
        if self.kiko_proveedor == "google_cloud":
            for nombre in ("ANTHROPIC_GOOGLE_CLOUD_PROJECT", "ANTHROPIC_GOOGLE_CLOUD_WORKSPACE_ID"):
                if not _env(nombre) or "COMPLETAR" in _env(nombre):
                    avisos.append(f"Kidzalito: falta {nombre}")
        if self.kiko_proveedor == "vertex" and not self.vertex_proyecto:
            avisos.append("Kidzalito: falta VERTEX_PROYECTO")
        if (not self.cargas_cliente & GRUPOS_CARGA_CON_ARCHIVO and self.max_cuerpo_configurado is not None
                and not 0 < self.max_cuerpo_configurado <= TOPE_CUERPO_SIN_ARCHIVOS):
            avisos.append("MAX_CUERPO_BYTES deja el tope por solicitud sobre 256 KB con las subidas de archivos apagadas")
        return avisos


config = Config()
