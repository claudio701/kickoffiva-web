# Versión de la credencial del mandatario

El Job debe recibir `SII_MANDATARIO_SECRET_VERSION` con el nombre completo de una versión numérica fija de Secret
Manager: `projects/NUMERO/secrets/NOMBRE/versions/NUMERO`. Accede al valor mediante esa referencia y usa la misma
referencia para identificar el corte. La cuenta del Job necesita permiso de acceso a esa versión. No se usa `latest`.
En producción no puede mantenerse además el montaje `SII_MANDATARIO_CLAVE`; mientras la configuración no se actualice,
la vía queda cerrada. En pruebas y desarrollo se mantiene la credencial simulada anterior.

Los cortes históricos se conservan sin cambios. Si hay un corte histórico vigente sin identificar, el Job no usa una
versión nueva: el registro antiguo no permite demostrar por sí solo qué versión representa. Claudio debe decidir qué
hacer con cada uno antes de habilitar la vía. No se ha trasladado ni levantado ningún corte real.

Si Claudio acredita con evidencia externa que un evento histórico corresponde a una versión concreta y autoriza su
traslado, la herramienta interna admite esa correspondencia explícita. En una sola transacción agrega un corte con la
huella de la versión y el ID del evento de origen, y levanta ese evento histórico; repetir la misma orden devuelve el
ID del corte correlacionado. La herramienta verifica el ID y la huella del evento, pero **no puede comprobar por sí
sola la correspondencia histórica**. La opción requerida indica que soporte ya la acreditó; no sustituye esa prueba.

```text
python -m app.miva.secreto_mandatario ID_EVENTO HUELLA_ANTERIOR projects/NUMERO/secrets/NOMBRE/versions/NUMERO RUT --correspondencia-acreditada
```

La orden anterior es una propuesta operativa y no se ha ejecutado. Para un corte histórico que no pueda vincularse con
certeza, se requiere la decisión expresa de Claudio; no debe asignársele una versión por suposición.
