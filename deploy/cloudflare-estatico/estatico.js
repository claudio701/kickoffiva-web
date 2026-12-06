/* KickoffIVA, versión publicada en Cloudflare mientras el servidor completo pasa a Google Cloud.
   La revisión gratis funciona de verdad (worker/index.js). La petición «No más abusos» es voluntaria y está
   abierta, pero esta copia no puede recibir ni confirmar firmas: /firma y /firma/confirmar llevan arriba un aviso
   visible (lo pone armar.py) y, si igual se envía, el Worker responde 503 con el mismo aviso (nunca dice que la
   petición está cerrada).
   Mi IVA y el chat del asistente responden con un aviso claro, sin fingir que guardan nada.
   Cuando el sistema completo esté en Google Cloud, este archivo se elimina. */
(() => {
  'use strict';
  const real = window.fetch.bind(window);
  window.fetch = (entrada, opciones) => {
    const url = new URL(typeof entrada === 'string' ? entrada : entrada.url, location.href);
    if (url.origin === location.origin && (url.pathname === '/api/chat' || url.pathname === '/api/chat/reiniciar')) {
      if (url.pathname === '/api/chat/reiniciar') return Promise.resolve(new Response('{"ok":true}', { headers: { 'Content-Type': 'application/json' } }));
      return new Promise(res => setTimeout(() => res(new Response(JSON.stringify({
        respuesta: 'Hola, soy Kiko, el asistente con IA de Kickoff. Por ahora no puedo responderte aquí. ' +
          'Escríbele al equipo de Kickoff por WhatsApp: https://wa.me/56990014371',
      }), { status: 200, headers: { 'Content-Type': 'application/json' } })), 700));
    }
    return real(entrada, opciones);   // la revisión gratis y lo demás van al servidor (Worker)
  };
})();
