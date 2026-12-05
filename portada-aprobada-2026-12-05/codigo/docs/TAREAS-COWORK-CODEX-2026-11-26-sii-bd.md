# KickoffIVA: encargo para Codex — endurecer la integración SII / base de datos (26-11-2026)

**Quién pidió esto:** Claudio (dueño). **Quién lo escribió:** Claude, tras leer el código real de `app/miva/` antes de
escribir una sola línea de este encargo — nada de lo que sigue es genérico.

**Cómo se usa este documento:** pégaselo completo a Codex como su instrucción de trabajo. Cuando termine, Claude
revisa y pule lo que entregue (por eso cada ítem pide un informe: qué se hizo, qué quedó con duda).

## Antes de tocar nada

1. Lee completo `app/miva/conector_sii.py`, `app/miva/verificacion_sms.py` y `app/miva/claves_sii.py` antes de escribir
   código. Este módulo ya tiene mucho construido y probado — no lo repitas, y no lo rompas.
2. Corre `.\.venv\Scripts\python.exe -m pytest -q` ANTES de empezar. Debe dar **2693 aprobadas, 0 rojas** (49
   saltadas, 6 esperadas-que-fallen son normales). Si no te da eso, para y avisa antes de seguir: algo en tu copia no
   coincide con lo que se asume aquí.
3. Servidor local para probar a mano: `.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8080`.

## Regla más importante: qué está construido y qué es solo preparación

**Ya construido y probado — no lo toques salvo que un ítem de abajo lo pida explícitamente:**
- `ConectorNinguno` y `ConectorSimulado` (para desarrollo y pruebas).
- `ConectorApi` (vía RCV): parsing y validación del resumen y detalle, manejo de errores 401/403/402/429, freno tras
  8 fallos seguidos, reparación de sesión caída, límite de 50 llamadas/minuto. Está verificado contra un caso real.
- `verificacion_sms.py`: `conexion_sii_lista()` = `mandatario_listo() or clave_lista()`. El SMS por `simulado` o
  `whatsapp` ya funciona.
- `claves_sii.py`: el cifrado real de producción. Cloud KMS con HSM; la web **solo puede cifrar** (permiso
  `cloudkms.cryptoKeyEncrypter`); descifrar es exclusivo del Job del SII, nunca de la web. RSA-OAEP 3072/SHA-256.
  **No cambies nada de este archivo ni de ese reparto de permisos.** Si crees que hace falta, anótalo en tu informe
  y no lo implementes.

**Solo preparación especulativa — el proveedor de datos del SII NO está contratado todavía. No "completes" nada de
esto adivinando la forma real de la API; si tocas estas zonas, es solo para dejar el código más claro u ordenado,
nunca para inventar una respuesta o una URL real:**
- Toda la "base de datos 2.0" del conector (f29, giros, anotaciones, cumplimiento, contribuyente,
  empresas_autorizadas, las vistas PENDIENTE/NO_INCLUIR/RECLAMADO).
- El resumen de ventas (sin verificar contra una respuesta real todavía).
- El mapeo de la forma `rcv_csv` hacia los campos `det*`.
- La máquina de proxy propio que el proveedor exige (está marcada "PENDIENTE" en el propio código).

## Los 3 ítems de este encargo

### 1. Flujo asíncrono para más de 1.000 documentos al mes

Hoy, cuando una empresa supera los 1.000 documentos mensuales, el conector simplemente lanza un error
(`conector_sii.py`, función `descargar`, el bloque marcado `# PENDIENTE: flujo asíncrono del proveedor (solicitar,
estado, detalle)`). Diseña e implementa ese flujo de tres pasos (solicitar → consultar estado → traer el detalle
cuando esté listo), reutilizando el mismo patrón de reintentos, freno y manejo de errores que ya usa el resto del
conector. Si el proveedor real para este flujo tampoco está confirmado, dilo en tu informe y deja la interfaz lista
(con un `ConectorSimulado` que lo ejercite en las pruebas) en vez de adivinar el contrato HTTP real.

### 2. Conectar `EnviadorIdentityPlatform`

En `verificacion_sms.py` hay un esqueleto sin conectar (`EnviadorIdentityPlatform`, líneas ~102-113), con los 3 pasos
ya documentados ahí mismo. Impleméntalo siguiendo exactamente esos 3 pasos, con pruebas nuevas al lado de las que ya
existen en `tests/test_conexion_sii_lista.py` (mira cómo están armadas las de `ConectorSimulado` para seguir el mismo
estilo: sin tocar `.env`, cambiando configuración en memoria con `monkeypatch`).

### 3. Reforzar lo que ya existe (sin tocar lo "pendiente de confirmar")

Sobre el código YA construido (la lista de arriba): revisa reintentos, logging y cobertura de pruebas, y repara
cualquier hueco real que encuentres (un caso de error no probado, un reintento que no respeta el freno de 8 fallos,
etc.). No es una lista cerrada: usa tu criterio, pero cada cambio tiene que tener una prueba que lo demuestre.

## Reglas que no se negocian

- **Nunca** un RUT, una clave, un folio o un monto real en un log, un mensaje de error o un commit. El propio código
  ya tiene una lista fija de motivos de error permitidos (`_MOTIVOS_FIJOS` en `conector_sii.py`) y una prueba que lo
  revisa — síguela, no la debilites.
- **Nunca** abras, leas ni edites `.env` ni ningún archivo con credenciales reales.
- **Nunca** HTTP sin cifrar: `ConectorApi` ya lanza `RuntimeError` si la URL no es HTTPS; no lo cambies.
- **Nunca** migraciones, `deploy/`, ni nada de GCP real. Nada de desplegar ni enviar nada.
- No inventes un número, una fecha de API o un contrato que no esté confirmado en el propio código o en este
  documento. "No lo sé, el proveedor no lo confirmó" es una respuesta válida — mejor que adivinar.
- Antes de empezar cada ítem, comprueba si ya está hecho: puede que otra sesión ya lo haya corregido.
- Antes de terminar: `.\.venv\Scripts\python.exe -m pytest -q` tiene que seguir en **0 rojas**.

## Informe final

Para cada uno de los 3 ítems: qué se hizo, qué pruebas se agregaron, y qué quedó con duda o depende del proveedor
(para que Claude lo revise después). Si decides no tocar algo por las reglas de arriba, dilo igual — así no se
pierde en el camino.
