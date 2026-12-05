// Vista previa local de la versión nueva de la portada de KickoffIVA.
// Solo sirve estos archivos estáticos (HTML, CSS, JS, íconos) en este computador.
// No toca la base de datos, el SII ni Google Cloud.
// Uso: node ver-local.mjs [puerto]   (o doble clic en VER-LA-PAGINA.cmd)
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.dirname(fileURLToPath(import.meta.url));
const port = Number(process.argv[2]) || 5180;
const types = {
  '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8', '.svg': 'image/svg+xml', '.png': 'image/png', '.jpg': 'image/jpeg',
  '.json': 'application/json', '.webmanifest': 'application/manifest+json', '.ico': 'image/x-icon',
};

const handler = (req, res) => {
  let p = decodeURIComponent(new URL(req.url, 'http://x').pathname);
  if (p.endsWith('/')) p += 'index.html';
  const file = path.join(root, p);
  if (!file.startsWith(root) || path.basename(file).startsWith('.')) { res.writeHead(403); return res.end(); }
  fs.readFile(file, (err, data) => {
    if (err) { res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' }); return res.end('No existe en la vista previa local: ' + p); }
    res.writeHead(200, { 'Content-Type': types[path.extname(file)] || 'application/octet-stream', 'Cache-Control': 'no-store' });
    res.end(data);
  });
};

// Escucha solo en este computador, en las dos direcciones que usa "localhost".
const url = 'http://127.0.0.1:' + port + '/';
const abrir = process.argv.includes('--abrir');
http.createServer(handler)
  .on('error', (e) => { console.log(e.code === 'EADDRINUSE' ? 'La vista previa ya estaba abierta en ' + url : 'No se pudo abrir la vista previa: ' + e.message); if (abrir) abrirNavegador(); })
  .listen(port, '127.0.0.1', () => {
    console.log('Vista previa en ' + url + '  (cierra esta ventana para apagarla)');
    if (abrir) abrirNavegador();
  });
http.createServer(handler).on('error', () => {}).listen(port, '::1');

// Abre la página en el navegador una vez que la vista previa ya responde.
function abrirNavegador() {
  import('node:child_process').then(({ exec }) => exec('start "" "' + url + '"'));
}
