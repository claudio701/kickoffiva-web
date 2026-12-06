# API de Mi IVA publicada hoy (api.kickoffiva.cl), sacada del sitio en vivo

Fecha: 08-11-2026. Fuente: el JavaScript publicado en www.kickoffiva.cl (`/assets/index-hKKApH0I.js`).

## Resultado de la validación del código del Drive

El código compartido con Nolbert (`Kimi_Agent_KickoffIVA auditoría.zip2.zip` y `KickoffIVA_listo_para_subir.zip`, copiados en `../codigo-drive/`) **no es el que está publicado**:

| | Publicado (api.kickoffiva.cl) | Código del Drive (app-web) |
|---|---|---|
| Estilo de API | REST (`/api/auth/login`, `/api/empresa`…) | tRPC (`/api/trpc/*`) |
| Inicio de sesión | correo + contraseña, token propio | OAuth de Kimi (`/api/oauth/login`) |
| Base de datos | Neon (PostgreSQL), según la política de privacidad | MySQL (Drizzle) |
| Pagos | no aparecen | Webpay |

Conclusión: el backend publicado de Mi IVA (Cloudflare Pages Functions) **no está en el Drive**. Hay que rehacerlo en Python siguiendo este contrato, para que el frontend actual siga funcionando mientras tanto, o junto con un frontend nuevo.

## Contrato

Todas las respuestas de error son `{"error": "mensaje"}`. El frontend manda el token como `Authorization: Bearer <token>` (salvo login y registro). Si responde 401, el frontend muestra «Sesión expirada. Vuelve a ingresar.».

| Método y ruta | Cuerpo | Respuesta |
|---|---|---|
| `POST /api/auth/register` | datos del registro (nombre, correo, contraseña, WhatsApp opcional; ver `arreglos-dia-1/4-registro-consentimiento.jsx`) | `{token, user}` |
| `POST /api/auth/login` | `{email, password}` | `{token, user}` |
| `GET /api/empresas` | — | `{empresas: [...]}` |
| `POST /api/empresas` | `{nombre, rut}` | empresa creada |
| `GET /api/empresa` | — | empresa activa con `tasaPpm` (número); 404 si no hay |
| `PUT /api/empresa/sii` | `{rutSii, claveSii}` | ok. **La clave del SII se cifra con Cloud KMS** (llave aparte, solo la usa el proceso que se conecta al SII) |
| `POST /api/sii/sincronizar` | `{periodo: "AAAAMM"}` | descarga del SII los documentos del período |
| `GET /api/cierre/actual` | — | cierre del mes: débito, `creditoFiscal`, `ppm`, `creditoArrastrable`, total a pagar |
| `GET /api/libros/{tipo}?periodo=AAAA-MM` | — | CSV (`Content-Disposition: attachment; filename="libro-{tipo}-{periodo}.csv"`), tipo = compras o ventas |

## Lo que falta saber para rehacerla

- Cómo se conecta hoy al SII para bajar los libros (scraping con la clave o API de terceros). Preguntar a Nolbert el lunes 9-11.
- Exportar los usuarios y empresas de Neon antes de cambiarse (las contraseñas están con hash PBKDF2: se pueden migrar sin pedirlas de nuevo si se replica el mismo formato).
