# KickoffIVA: por qué es legal y es nuestro

*Resumen para conversar con un abogado o un inversionista. No es un dictamen legal: las normas están citadas para que un abogado confirme el texto vigente antes de lanzar.*

## En una frase

KickoffIVA entra a los datos del SII **solo con permiso del propio contribuyente**, por las vías que el SII creó justamente para eso; la clave del cliente **se cifra de modo que nadie en Kickoff la ve**; y **todo el software lo escribimos nosotros**, sin copiar a ningún competidor.

## 1. Entramos al SII con permiso, por la puerta que el SII abrió

- **Mandatario Digital** — Código Tributario, **art. 9 inc. 3** (Ley 21.713, D.O. 24-10-2024). El contribuyente nombra en sii.cl a una persona natural de Kickoff, que entra con **su propia** clave. Regulado en la **Circular SII N° 37/2025** y la **Res. Ex. SII N° 2/2024** (Plataforma de Mandatarios Digitales). El cliente otorga y revoca el mandato cuando quiere; dura 12 meses como máximo.
- **O con la clave del propio cliente**, que él entrega de forma voluntaria en Mi IVA y puede borrar cuando quiera.
- En ambos casos es **el contribuyente viendo sus propios datos**. No accedemos a datos de terceros.

## 2. No hacemos trampa contra el sitio del SII

- No usamos robots que fuercen la página ni eludimos el reCAPTCHA. Los Términos de uso de sii.cl prohíben los *«mecanismos automáticos que puedan obstaculizar las funcionalidades de la plataforma»* (cláusula 4); los respetamos.
- Los datos se bajan **por la API de un proveedor con contrato**, no raspando el sitio del SII.

## 3. La clave del cliente: nadie en Kickoff la ve

- Se cifra **en el propio navegador del cliente** antes de salir (RSA-OAEP; la llave para abrirla vive en hardware de Google Cloud, KMS). Kickoff guarda solo el sobre cerrado y **no tiene la llave** para abrirlo.
- Esto cumple el deber de seguridad de la **Ley 19.628** y la **Ley 21.719** (protección de datos personales). Cada consentimiento queda registrado con el texto exacto que la persona aceptó.

## 4. El software es nuestro

- Todo el código de KickoffIVA lo escribió Kickoff. **No se copió ni se reconstruyó el software de ningún competidor.** La **Ley 17.336** (propiedad intelectual) protege el software de cada autor: el de ellos es de ellos, el nuestro es nuestro.
- Que un competidor ofrezca algo parecido no lo impide: **las ideas y funciones** (mostrar el IVA del mes, avisar de multas) no se protegen; lo único que no se puede copiar es **su código**, y no lo copiamos.

## Lo que un abogado debe cerrar antes de lanzar

1. Confirmar el texto vigente de las normas citadas (BCN).
2. Firmar el **contrato de encargado de tratamiento** con el proveedor de la API (recibe claves y datos tributarios), conforme a la Ley 19.628 / 21.719.
3. Revisar que los **Términos** y la **Política de Privacidad** reflejen el mandato, la clave cifrada en el navegador y el proveedor.

---

*Fuentes verificadas en la biblioteca local de códigos y en www.bcn.cl / www.sii.cl. El detalle técnico y las fuentes están en [`docs/SINCRONIZACION-SII.md`](SINCRONIZACION-SII.md).*
