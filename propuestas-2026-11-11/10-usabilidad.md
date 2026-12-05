# 10 · Usabilidad (revisión del código, 11 nov 2026)

**Aviso:** la carpeta `kickoffiva-gcp` NO es igual a lo publicado. En vivo hay 5 accesos rápidos y el titular "con los pantalones abajo"; en la carpeta hay 3 accesos y el titular "Tu IVA listo el día 28". Las líneas son de la carpeta. Los píxeles son cálculos sobre el CSS, no mediciones.

## a) Los 7 arreglos, por impacto

**1. Encabezado del celular: de ~147 px a 64 px.** `landing.css` líneas 677–717. Hoy el logo ocupa una fila (letra de 42 px, línea 711) y los botones otra. Borrar esas líneas y poner:
```css
@media (max-width:700px){
  nav .wrap{gap:8px}
  .nav-acciones .btn-registro,.nav-acciones .btn-menu{height:44px;min-height:44px;padding:0 14px}
  nav .logo .by{display:none}
  html{scroll-padding-top:80px}
}
```
Probar en 360 px: si no cabe, ocultar el ícono del logo.

**2. Titular y botones dentro del primer pantallazo.** `landing.css` línea 342 fija el titular en 36,8 px en celular y anula la línea 370 (que nunca se aplica). El primer botón queda a ~685 px. Agregar en el bloque de la línea 368:
```css
.hero{padding-top:28px}
.hero:has(.hero-kidz) h1{font-size:clamp(1.75rem,7.2vw,2.1rem)}
.hero .lead{font-size:1.05rem;margin:14px 0 20px}
```
Junto con el arreglo 1, el botón sube unos 200 px.

**3. Nada inclinado.** `landing.css`:
- Línea 312: borrar `transform:rotate(6deg);` y cambiar `right:-10px` por `right:12px`.
- Línea 335: borrar `transform:rotate(-4deg);`.
- Línea 313: dejar `@keyframes kidz-flota{0%,100%{transform:translateY(0)}50%{transform:translateY(-6px)}}`.
- `kiko-widget.js` líneas 75, 80 y 81: quitar la animación `kiko-saludo` (gira el avatar ±14°).

**4. Avatar flotante que tapa texto.** `kiko-widget.js` línea 252: en celular aparece al bajar 320 px, encima del final de cada renglón. Mostrarlo solo con el chat abierto:
`boton.classList.toggle("escondido", movil() && (enCampo || !panel.classList.contains("abierto")));`
Y agregar en `base.html`, después de la línea 57: `<a href="#" data-abrir-kidzalito>Pregúntale a Kidzalito</a>`. Los botones de `inicio.html` 218 y 239 siguen funcionando. Luego sobran los rellenos de `landing.css` 414, 451 y 874.

**5. Menos caminos al inicio.** Tres accesos llevan al mismo lugar (`/mi-iva#registro`): "Regístrate" (`base.html` 45), "Crear cuenta gratis" (`inicio.html` 17) y "Saber mi IVA" (`inicio.html` 33). Y "Me llegó una multa" (línea 34) repite el botón principal. Borrar la línea 17 y dejar máximo 3 accesos. `landing.css` línea 565 arma 5 columnas: con 3 tarjetas quedan dos huecos; cambiar a `repeat(3,1fr)`. Menú del celular (`base.html` 50–58): bajar de 9 enlaces a 6.

**6. Foco de teclado invisible sobre verde.** `landing.css` línea 25 pinta el foco verde; sobre fondos verdes (`.campana` 228, `.final` 211, `.plan.feat` 170, `.camino.principal` 403) no se ve. Agregar:
`.campana :focus-visible,.final :focus-visible,.plan.feat :focus-visible,.camino.principal:focus-visible{outline:3px solid #000;outline-offset:3px}`

**7. Detalles de accesibilidad y toque.**
- `sitio.js` línea 173: el resultado usa `h4` bajo un `h2`. Cambiar a `'h3'` y `.case h4` por `.case h3` en `landing.css` 129.
- `sitio.js` línea 174: "Ver el servicio →" mide ~30 px de alto. Agregar `.case a{display:inline-flex;align-items:center;min-height:44px}`.
- `landing.css` línea 668: la ✕ de "Instalar" mide 40 px; subir a 44.
- `inicio.html` línea 206: misma foto y mismo texto alternativo que la línea 23; dejar `alt=""`.

## b) Qué NO tocar
- Peso y carga: están bien (auditoría del 8 nov: 267 KB, 1,1 s). Opcional, después: `landing.css` pesa 63 KB porque trae los estilos de Mi IVA.
- Contraste: verde sobre negro y negro sobre verde pasan. Nunca letra verde sobre blanco.
- Etiquetas de formularios, "Saltar al contenido", botones de 52–56 px, letra base de 18,5 px.

## c) Dudas para el dueño
1. ¿Cuál versión manda: la publicada (5 accesos) o la de la carpeta (3)?
2. ¿Aceptas el logo chico en celular? Hoy mide 42 px.
3. ¿Kidzalito puede dejar de flotar en celular y quedar en el menú y en sus botones?
