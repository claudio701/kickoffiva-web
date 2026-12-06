/* KickoffIVA: bandeja del abogado. Revisa la pauta, aprueba, pide antecedentes, registra la presentación y el resultado.
   Cada campo se revisa con static/js/validar.js (en rojo, con su explicación). El servidor vuelve a revisar todo. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const V = window.KickoffValidar;
  const el = (tag, props = {}, ...hijos) => { const e = Object.assign(document.createElement(tag), props); hijos.forEach(h => e.append(h)); return e; };
  const fmt = iso => iso ? iso.slice(8, 10) + '-' + iso.slice(5, 7) + '-' + iso.slice(0, 4) : '—';
  const hoyISO = (() => { const d = new Date(); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 10); })();

  async function api(ruta, opciones = {}) {
    const r = await fetch(ruta, { credentials: 'same-origin', cache: 'no-store', ...opciones });
    if (!r.ok) { const d = await r.json().catch(() => ({})); const e = new Error(d.error || 'Error del servidor (' + r.status + ')'); e.status = r.status; throw e; }
    return r;
  }
  const json = (metodo, cuerpo) => ({ method: metodo, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cuerpo || {}) });

  let filtro = 'abiertas', actual = null;
  const ver = v => { ['ab-bandeja', 'ab-ficha', 'ab-sin-acceso'].forEach(x => { $(x).hidden = x !== v; }); window.scrollTo(0, 0); };

  // ---------- bandeja ----------
  async function cargarBandeja() {
    const d = await (await api('/api/abogado/causas?filtro=' + filtro)).json();
    const k = d.conteo;
    $('ab-contadores').replaceChildren(...[
      ['Por revisar', k.por_revisar + k.observada, ''], ['Urgentes', d.urgentes, d.urgentes ? 'rojo' : ''],
      ['Vencidas', d.vencidas, d.vencidas ? 'rojo' : ''], ['Aprobadas sin presentar', k.aprobada, ''], ['Presentadas', k.presentada, ''],
    ].map(([t, n, c]) => el('div', { className: 'ab-contador ' + c }, el('b', { textContent: n }), el('span', { textContent: t }))));
    const lista = $('ab-lista');
    if (!d.causas.length) { lista.replaceChildren(el('p', { className: 'vacio', textContent: 'No hay causas en esta vista. 🎉' })); return; }
    lista.replaceChildren(...d.causas.map(c => {
      const b = el('button', { type: 'button', className: 'ab-fila' + (c.urgente ? ' urgente' : '') + (c.vencido ? ' vencida' : '') });
      b.append(
        el('span', { className: 'ab-fila-estado', textContent: (c.urgente ? '⚠ URGENTE · ' : '') + c.estadoTexto }),
        el('b', { textContent: c.cliente + ' · ' + c.rut }),
        el('span', { textContent: 'N° ' + c.id + ' · ' + c.nombre }),
        el('span', { className: 'ab-fila-plazo', textContent: c.plazo ? (c.vencido ? 'VENCIDO el ' : 'Plazo: ') + fmt(c.plazo) + ' · ' + c.plazoMotivo : 'Sin plazo' }),
        el('span', { className: 'fine', textContent: `Pauta ${c.pautaOk}/${c.pautaTotal} · ${c.diasEnCola} día(s) en la bandeja` }));
      b.addEventListener('click', () => abrir(c.id));
      return b;
    }));
  }
  document.querySelectorAll('[data-filtro]').forEach(b => b.addEventListener('click', () => {
    filtro = b.dataset.filtro;
    document.querySelectorAll('[data-filtro]').forEach(x => x.setAttribute('aria-pressed', x === b));
    cargarBandeja().catch(e => { $('ab-lista').replaceChildren(el('p', { className: 'err', textContent: e.message })); });
  }));

  // ---------- ficha ----------
  async function abrir(id) {
    actual = await (await api('/api/abogado/causas/' + id)).json();
    pintar(); ver('ab-ficha');
  }
  function pintar() {
    const c = actual;
    V.limpiar($('ab-ficha')); $('ab-ok').textContent = '';
    $('ab-estado').textContent = (c.urgente ? '⚠ URGENTE · ' : '') + c.estadoTexto;
    $('ab-titulo').textContent = 'N° ' + c.id + ' · ' + c.nombre;
    const p = c.persona;
    $('ab-cliente').textContent = `${p.nombre} · RUT ${p.rut}` + (p.correo ? ' · ' + p.correo : '') + (p.domicilio ? ' · ' + p.domicilio + ', ' + p.comuna : '')
      + (c.destino ? ' · Destino: ' + c.destino : '') + (c.juzgado ? ' · Juzgado: ' + c.juzgado : '');
    $('ab-plazo').textContent = c.plazo ? (c.vencido ? '⚠ VENCIDO el ' : 'Plazo: ') + fmt(c.plazo) + ' · ' + c.plazoMotivo
      : c.presentada ? 'Presentada el ' + fmt(c.presentada) + (c.ingreso ? ' · ' + c.ingreso : '') : '';
    // pauta
    const enRevision = ['por_revisar', 'observada'].includes(c.estado);
    $('ab-pauta').replaceChildren(...c.pauta.map(item => {
      const chk = el('input', { type: 'checkbox', checked: item.ok, disabled: !enRevision });
      chk.addEventListener('change', async () => {
        try { actual = await (await api(`/api/abogado/causas/${c.id}/pauta`, json('PUT', { item: item.id, ok: chk.checked }))).json(); pintar(); }
        catch (e) { $('ab-err').textContent = e.message; chk.checked = !chk.checked; }
      });
      return el('label', { className: 'chk presc-chk ab-item' + (item.ok ? ' ok' : '') }, chk, el('span', { textContent: item.texto }));
    }));
    const faltan = c.pauta.filter(x => !x.ok).length;
    $('ab-aprobar').disabled = faltan > 0;
    $('ab-aprobar-ayuda').textContent = faltan ? `Faltan ${faltan} punto(s) de la pauta para poder aprobar.` : 'Todo revisado: puedes aprobar.';
    // conversación con el cliente
    const msgs = [...c.observaciones.map(o => ({ ...o, quien: 'Tú pediste' })), ...c.respuestas.map(r => ({ ...r, quien: 'El cliente respondió' }))]
      .sort((a, b) => a.fecha.localeCompare(b.fecha));
    $('ab-mensajes-paso').hidden = !msgs.length;
    $('ab-mensajes').replaceChildren(...msgs.map(m => el('li', {}, el('b', { textContent: fmt(m.fecha) + ' · ' + m.quien + ': ' }), m.texto)));
    // acciones según el estado
    document.querySelectorAll('[data-ab-estado]').forEach(x => { x.hidden = !x.dataset.abEstado.split(' ').includes(c.estado); });
    $('ab-f-carta').hidden = c.estado !== 'aprobada' || !c.puedeEnviarCarta;
    if (c.correoDestino) $('ab-correo').value = c.correoDestino;
    $('ab-cerrar').hidden = c.estado === 'cerrada';
    $('ab-fecha').value = hoyISO; $('ab-fecha').max = hoyISO;
    // cálculo
    $('ab-tarjetas').replaceChildren(...c.resultados.map(r => {
      const t = el('article', { className: 'presc-tarjeta ' + (r.prescrita ? 'presc-si' : '') });
      t.append(el('p', { className: 'presc-estado', textContent: r.prescrita ? 'PRESCRITA' : r.estado === 'en_juicio' ? 'EN JUICIO' : 'NO PRESCRITA' }),
        el('p', { className: 'presc-nombre', textContent: r.titulo }),
        el('p', { className: 'presc-sub', textContent: 'Plazo cumplido el ' + fmt(r.fechaPrescripcion) + (r.prescritaDesde ? ' · prescrita desde ' + fmt(r.prescritaDesde) : '') }));
      const ol = el('ol'); r.pasos.forEach(x => ol.append(el('li', { textContent: x })));
      const adv = r.advertencias.length ? el('ul', { className: 'presc-advertencia' }, ...r.advertencias.map(a => el('li', { textContent: a }))) : '';
      t.append(el('details', { className: 'presc-mas' }, el('summary', { textContent: 'Ver el cálculo paso a paso' }), ol), adv || '');
      return t;
    }));
    $('ab-historial').replaceChildren(...(c.historial || []).map(e => el('li', { textContent: fmt(e.fecha) + ' · ' + e.evento + ' (' + e.actor + ')' })));
  }

  async function accion(ruta, cuerpo, ok) {
    $('ab-err').textContent = ''; $('ab-ok').textContent = '';
    try {
      actual = await (await api(`/api/abogado/causas/${actual.id}/${ruta}`, json('POST', cuerpo))).json();
      pintar(); $('ab-ok').textContent = ok;
      $('ab-ok').scrollIntoView({ block: 'center', behavior: 'smooth' });
    } catch (e) { $('ab-err').textContent = e.message; }
  }
  $('ab-aprobar').addEventListener('click', () => accion('aprobar', {}, '✓ Aprobada. Le avisamos al cliente por correo.'));
  $('ab-f-observar').addEventListener('submit', e => {
    e.preventDefault();
    if (!V.campos({ 'ab-obs': v => v.trim().length >= 5 ? '' : 'Escribe qué necesitas del cliente (mínimo una frase).' })) return;
    accion('observar', { texto: $('ab-obs').value.trim() }, '✓ Pedido enviado al cliente.').then(() => { $('ab-obs').value = ''; });
  });
  $('ab-f-presentar').addEventListener('submit', e => {
    e.preventDefault();
    if (!V.campos({ 'ab-fecha': v => /^\d{4}-\d{2}-\d{2}$/.test(v) && v <= hoyISO ? '' : 'Escribe la fecha en que lo presentaste (no puede ser futura).' })) return;
    accion('presentar', { fecha: $('ab-fecha').value, ingreso: $('ab-ingreso').value.trim() }, '✓ Marcada como presentada. Le avisamos al cliente.');
  });
  $('ab-f-carta').addEventListener('submit', e => {
    e.preventDefault();
    if (!V.campos({ 'ab-correo': v => /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(v.trim()) ? '' : 'Revisa el correo (ej: cobranza@empresa.cl).' })) return;
    if (!confirm('¿Enviar la carta a ' + $('ab-correo').value.trim() + '?')) return;
    accion('enviar-carta', { correo: $('ab-correo').value.trim() }, '✓ Carta enviada y causa presentada.');
  });
  document.querySelectorAll('[data-ab-resultado]').forEach(b => b.addEventListener('click', () => {
    const acogida = b.dataset.abResultado === '1';
    if (!confirm(acogida ? '¿Marcar como ACOGIDA?' : '¿Marcar como RECHAZADA?')) return;
    accion('resultado', { acogida }, acogida ? '✓ ¡Acogida! Le avisamos al cliente.' : 'Registrada como rechazada. Si corresponde, ya se abrió el siguiente paso en la bandeja.');
  }));
  $('ab-cerrar').addEventListener('click', () => { if (confirm('¿Cerrar esta causa?')) accion('cerrar', {}, 'Causa cerrada.'); });
  document.querySelectorAll('[data-ab-bajar]').forEach(b => b.addEventListener('click', async () => {
    try {
      const r = await api(`/api/abogado/causas/${actual.id}/escrito.${b.dataset.abBajar}`);
      const url = URL.createObjectURL(await r.blob()), a = el('a', { href: url, download: `causa-${actual.id}.${b.dataset.abBajar}` });
      document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { $('ab-err').textContent = e.message; }
  }));
  $('ab-volver').addEventListener('click', () => { actual = null; ver('ab-bandeja'); cargarBandeja(); });

  // ---------- acceso ----------
  (async () => {
    try {
      const yo = await (await api('/api/abogado/yo')).json();
      $('ab-hola').textContent = 'Hola, ' + yo.nombre.split(' ')[0] + '. Primero lo urgente, después por fecha de plazo.';
      ver('ab-bandeja'); await cargarBandeja();
    } catch (e) {
      $('ab-sin-acceso-t').textContent = e.status === 403 ? e.message : 'Entra con tu cuenta de abogado de Kickoff.';
      ver('ab-sin-acceso');
    }
  })();
})();
