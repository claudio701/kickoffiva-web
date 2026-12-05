@echo off
rem Abre la vista previa de la version nueva de la portada en tu navegador.
rem Solo muestra archivos de esta carpeta. No toca la base de datos, el SII ni Google Cloud.
rem Deja esta ventana abierta mientras miras la pagina. Para apagarla, cierra la ventana.
title Vista previa KickoffIVA - no cerrar mientras la miras
cd /d "%~dp0"
node ver-local.mjs 5180 --abrir
pause
