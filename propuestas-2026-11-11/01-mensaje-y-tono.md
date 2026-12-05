# 01 · Mensaje y tono (inicio.html)

Base: `kickoffiva-gcp\templates\inicio.html`. Sin cambios de diseño, solo textos. Tuteo, frases cortas, sin humor a costa del cliente.

## 1. Titular principal (3 opciones)

- **A.** Tu IVA listo el día 28. *Y nunca más solo frente al SII.*
- **B.** Sabe cuánto pagas antes que el SII te lo diga. *Y si te cursan algo, no lo enfrentas solo.*
- **C.** Tu IVA claro el día 28. *Y un equipo que te defiende del SII.* (el actual, con "claro")

**Recomiendo A.** Mantiene la promesa concreta del día 28, usa la frase de la campaña como cierre y no necesita explicación. Une servicio y campaña en una sola idea. No dice que algo ya ocurrió.

Ubicación: `<h1>` del hero, línea 13. Cambiar también `{% block titulo %}` (línea 2) a "KickoffIVA — Tu IVA el día 28 y nunca más solo frente al SII".

## 2. Bajada (hero, línea 14)

"Sabes cuánto pagas antes de que llegue la propuesta del SII. Y si te llega una multa, una anotación o una citación, la toman nuestros contadores, tributaristas y abogados, con precios cerrados y publicados. Además, estamos juntando 50.000 firmas para que ninguna pyme enfrente sola al SII."

## 3. Títulos de sección (cambios)

| Sección | Hoy | Propuesta |
|---|---|---|
| Caminos (l. 31) | ¿Qué necesitas hoy? | Elige por dónde partir |
| Diagnóstico (l. 43) | ¿Qué problema tienes con el SII? | Cuéntanos qué te pasó con el SII |
| Mensaje vacío (l. 57) | "Tranquilo: por esto no te vamos a multar." | "Marca lo que te pasa y te mostramos el camino." (el chiste de la multa suena a burla si el cliente ya está angustiado) |
| Calculadora (l. 66) | ¿Cuánto te está costando el atraso? | Calcula cuánto te cuesta el atraso |
| Cómo funciona (l. 110) | El sistema calcula. El equipo pelea. | El sistema calcula. El equipo te defiende. |
| Quiénes (l. 176) | Personas con nombre, no un algoritmo. | Personas reales, con nombre y apellido |
| Final (l. 235) | Deja de pelear solo con el SII. | Nunca más solo frente al SII. |

## 4. Campaña (sección `#campana`, líneas 185-188)

- Eyebrow: "Campaña Los 50.000 · Petición ciudadana «No más abusos»".
- H2 (hoy: "Ahora el pueblo tendrá voz. Y será escuchado."): **"Juntemos las 50.000 firmas."** Subtítulo: "Nunca más solo frente al SII."
- Razón: "será escuchado" promete un resultado que nadie controla. Mejor invitar que prometer.
- Texto: "Cada firma suma. Con 50.000 llevaremos la voz de las pymes al SII, al Ministerio de Hacienda y al Congreso." (condicional, no afirma logro).
- Contador (l. 196): mantener "Sé de los primeros en firmar" mientras el total sea 0; reemplazar la meta visible "Próxima meta: 1.000" por "Meta: 50.000" (hoy contradice el nombre de la campaña).

## 5. Tono: qué evitar y qué usar

- Evitar: "con los pantalones abajo", "pasado a llevar", "el pueblo", "pelea" (usar "defiende").
- Usar: "te defendemos", "precio cerrado", "sin sorpresas", "paso a paso".
- "Defensa", "abusos" y "multas desproporcionadas" se mantienen, pero con hechos y sin adjetivos extra.

## 6. Qué NO tocar

Precios, garantía de 10 días hábiles, aviso de clave del SII, FAQ, calculadora, estructura y colores.

## 7. Dudas para el dueño

1. "+8 años · +5.000 empresas" (l. 19 y 177) y "Como se vio en Diario Financiero / El Mercurio" (l. 178): **sin respaldo en lo que leí**. ¿Hay prueba para mantenerlos?
2. ¿Aprueba cambiar "Ahora el pueblo tendrá voz. Y será escuchado." por "Juntemos las 50.000 firmas."?
3. ¿Mantenemos el globo "Si yo entiendo el IVA, tú también. 😉" del hero, o preferimos un tono más sobrio?
