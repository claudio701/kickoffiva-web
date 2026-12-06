/* KickoffIVA: ¿tu deuda ya prescribió? Cálculo gratis (sin cuenta) y escrito en PDF/Word (con cuenta, datos cifrados).
   Cada campo se revisa con static/js/validar.js y queda en rojo con su explicación; el servidor vuelve a revisar todo. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const V = window.KickoffValidar;
  if (!$('prescripcion') || !V) return;

  const hoyISO = (() => { const d = new Date(); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 10); })();
  const fmt = iso => iso ? iso.slice(8, 10) + '-' + iso.slice(5, 7) + '-' + iso.slice(0, 4) : '—';
  const clp = n => '$' + Math.round(n).toLocaleString('es-CL');
  const el = (tag, props = {}, ...hijos) => { const e = Object.assign(document.createElement(tag), props); hijos.forEach(h => e.append(h)); return e; };

  async function api(ruta, opciones = {}) {
    // sin caché: el estado del caso cambia cuando el abogado avanza
    const r = await fetch(ruta, { credentials: 'same-origin', cache: 'no-store', ...opciones });
    if (!r.ok) { const d = await r.json().catch(() => ({})); const e = new Error(d.error || 'Error del servidor (' + r.status + ')'); e.status = r.status; throw e; }
    return r;
  }
  const json = (metodo, cuerpo) => ({ method: metodo, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cuerpo) });

  // ---------- campos por tipo de deuda ----------
  // t: date | text | select | check | money ; mas: va dentro de «¿Pasó algo de esto?» ; req: obligatorio
  const CAMPOS = {
    tesoreria: [
      { k: 'periodo', t: 'text', label: 'Período de la deuda (mes y año)', ph: '2021-03', req: true },
      { k: 'tipoImpuesto', t: 'select', label: 'Tipo de impuesto', op: [['IVA (F29)', 'IVA (formulario 29)'], ['Renta (F22)', 'Renta (formulario 22)'], ['Contribuciones', 'Contribuciones de bienes raíces'], ['Giro o liquidación del SII', 'Giro o liquidación del SII'], ['Impuesto', 'Otro impuesto']] },
      { k: 'fechaVencimiento', t: 'date', label: 'Último día que tenías para pagarlo (vencimiento)', req: true, ayuda: 'Está en el certificado de deuda. IVA: día 20 (o 12) del mes siguiente.' },
      { k: 'folio', t: 'text', label: 'Folio o número de giro (opcional)' },
      { k: 'monto', t: 'money', label: 'Monto (opcional)' },
      { k: 'sinDeclaracion', t: 'check', mas: true, label: 'No presenté la declaración de ese impuesto' },
      { k: 'notificacionGiro', t: 'date', mas: true, label: 'Me notificaron un giro o una liquidación del SII el' },
      { k: 'reconocimiento', t: 'date', mas: true, label: 'Firmé un convenio de pago, pagué una parte o reconocí la deuda por escrito el (el último)' },
      { k: 'requerimientoJudicial', t: 'date', mas: true, label: 'Un recaudador de Tesorería me notificó un requerimiento de pago el' },
      { k: 'citacion', t: 'date', mas: true, label: 'El SII me citó (art. 63) el' },
      { k: 'suspDesde', t: 'date', mas: true, label: 'Reclamé ante el Tribunal Tributario: desde' },
      { k: 'suspHasta', t: 'date', mas: true, label: 'Reclamé ante el Tribunal Tributario: hasta' },
    ],
    jpl: [
      { k: 'tipoMulta', t: 'select', label: 'Tipo de multa', op: [['transito', 'Multa de tránsito (parte, cámara)'], ['tag', 'Circular sin TAG o pase diario'], ['otra', 'Otra multa de Policía Local']] },
      { k: 'fechaInfraccion', t: 'date', label: 'Fecha de la infracción', req: true },
      { k: 'fechaAnotacion', t: 'date', label: 'Fecha en que la anotaron en el Registro de Multas No Pagadas (si sabes)', ayuda: 'Sale en el certificado de multas impagas del Registro Civil.' },
      { k: 'rol', t: 'text', label: 'Rol de la causa (opcional)', ph: '12345-2022' },
      { k: 'patente', t: 'text', label: 'Patente (opcional)', ph: 'ABCD12' },
      { k: 'fechaSentenciaFirme', t: 'date', mas: true, label: 'El juzgado me condenó y la sentencia quedó firme el' },
      { k: 'fechaDenuncia', t: 'date', mas: true, label: 'La denuncia llegó al juzgado el' },
      { k: 'fechaUltimaActuacion', t: 'date', mas: true, label: 'Última resolución o trámite en la causa' },
      { k: 'fechaReinscripcion', t: 'date', mas: true, label: 'La volvieron a anotar por un convenio municipal que no pagué el' },
    ],
    consumo: [
      { k: 'tipoTitulo', t: 'select', label: '¿Qué firmaste?', op: [['mercantil', 'Tarjeta o crédito de tienda o banco'], ['ejecutivo', 'Pagaré firmado ante notario o hay una sentencia'], ['pagare_letra', 'Pagaré, letra o cheque (cobro del documento)'], ['ordinaria', 'Nada firmado: préstamo, servicio, cuenta impaga']] },
      { k: 'acreedor', t: 'text', label: '¿A quién le debes? (banco, tienda o empresa de cobranza)', req: true },
      { k: 'fechaExigibilidad', t: 'date', label: 'Fecha de la primera cuota que no pagaste', req: true, ayuda: 'Si te cobraron todo de una vez (aceleración), la fecha de ese cobro.' },
      { k: 'monto', t: 'money', label: 'Monto (opcional)' },
      { k: 'reconocimiento', t: 'date', mas: true, label: 'Mi último pago, abono o repactación fue el' },
      { k: 'fechaNotificacionDemanda', t: 'date', mas: true, label: 'Me notificaron una demanda por esta deuda el' },
      { k: 'demandaSinEfecto', t: 'check', mas: true, label: 'Esa demanda se abandonó, se desistió o la gané' },
      { k: 'suspDesde', t: 'date', mas: true, label: 'Era menor de edad o estaba bajo interdicción: desde' },
      { k: 'suspHasta', t: 'date', mas: true, label: 'Era menor de edad o estaba bajo interdicción: hasta' },
    ],
    // solo: el campo aparece sólo para un peaje impago o sólo para una multa (según «¿Qué te cobran?»)
    autopista: [
      { k: 'tipoAutopista', t: 'select', label: '¿Qué te cobran?', op: [['peaje', 'Peajes o tarifas impagas (la autopista o una cobranza)'], ['multa_tag', 'Multa por circular sin TAG o con TAG inhabilitado'], ['multa_peaje', 'Multa del juzgado por no pagar peajes']] },
      { k: 'concesionaria', t: 'text', solo: 'peaje', label: 'Autopista (ej: Costanera Norte, Vespucio Sur)' },
      { k: 'cobranza', t: 'text', solo: 'peaje', label: 'Empresa de cobranza que te cobra (si hay)' },
      { k: 'fechaVencimiento', t: 'date', solo: 'peaje', req: true, label: 'Vencimiento de la boleta impaga más antigua', ayuda: 'Sale en la boleta o en el detalle de deuda. Si te cobran varias, agrega una por cada boleta.' },
      { k: 'monto', t: 'money', solo: 'peaje', label: 'Monto (opcional)' },
      { k: 'fechaInfraccion', t: 'date', solo: 'multa', req: true, label: 'Fecha de la infracción' },
      { k: 'fechaAnotacion', t: 'date', solo: 'multa', label: 'Fecha en que la anotaron en el Registro de Multas No Pagadas (si sabes)', ayuda: 'Sale en el certificado de multas impagas del Registro Civil.' },
      { k: 'patente', t: 'text', solo: 'multa', label: 'Patente (opcional)', ph: 'ABCD12' },
      { k: 'reconocimiento', t: 'date', mas: true, solo: 'peaje', label: 'Mi último pago, abono o convenio con la autopista o la cobranza fue el' },
      { k: 'fechaNotificacionDemanda', t: 'date', mas: true, solo: 'peaje', label: 'Me notificaron una demanda por estos peajes en un Juzgado de Policía Local el' },
      { k: 'demandaSinEfecto', t: 'check', mas: true, solo: 'peaje', label: 'Esa demanda se abandonó, se desistió o la gané' },
      { k: 'rol', t: 'text', mas: true, solo: 'multa', label: 'Rol de la causa (opcional)', ph: '12345-2022' },
      { k: 'fechaSentenciaFirme', t: 'date', mas: true, solo: 'multa', label: 'El juzgado me condenó y la sentencia quedó firme el' },
      { k: 'fechaReinscripcion', t: 'date', mas: true, solo: 'multa', label: 'La volvieron a anotar por un convenio municipal que no pagué el' },
    ],
  };
  const NOMBRES = { tesoreria: 'Deuda', jpl: 'Multa', consumo: 'Deuda', autopista: 'Deuda' };
  const DESTINO = {
    tesoreria: ['Oficina de Tesorería', 'Ej: Tesorería Regional Metropolitana Santiago Oriente. La encuentras en tu certificado de deuda.'],
    jpl: ['Juzgado de Policía Local', 'Ej: Primer Juzgado de Policía Local de Ñuñoa (el que puso la multa).'],
    consumo: ['Tribunal (opcional)', 'Ej: Juzgado de Letras en lo Civil de Santiago. El abogado lo confirma.'],
    autopista: ['Autopista o empresa de cobranza a la que le escribes', 'Ej: Cobranzas X, por encargo de Autopista Central. Va en la carta y en el reclamo al Sernac.'],
  };

  let categoria = '', n = 0, ultimo = null;

  function campo(id, c) {
    if (c.t === 'check') {
      return el('label', { className: 'chk presc-chk' }, el('input', { type: 'checkbox', id }), el('span', { textContent: c.label }));
    }
    const caja = el('div', { className: 'f' }, el('label', { htmlFor: id, textContent: c.label }));
    let input;
    if (c.t === 'select') {
      input = el('select', { id });
      c.op.forEach(([v, t]) => input.append(el('option', { value: v, textContent: t })));
    } else {
      input = el('input', { id, type: c.t === 'date' ? 'date' : 'text', maxLength: 120 });
      if (c.t === 'date') { input.max = hoyISO; input.min = '1970-01-01'; }
      if (c.t === 'money') {
        input.inputMode = 'numeric';
        // mismas reglas de la validación: solo dígitos, punto, $ y espacio; las letras se descartan al escribir
        input.addEventListener('input', () => {
          const limpio = input.value.replace(/[^\d.$\s]/g, '');
          if (limpio !== input.value) input.value = limpio;
        });
      }
      if (c.ph) input.placeholder = c.ph;
    }
    caja.append(input);
    if (c.ayuda) caja.append(el('small', { className: 'fine', textContent: c.ayuda }));
    return caja;
  }

  // autopistas: se muestran sólo los campos del caso elegido (peaje impago o multa)
  const caso = i => { const s = $(`pd-${i}-tipoAutopista`); return s ? (s.value === 'peaje' ? 'peaje' : 'multa') : ''; };
  const visible = (i, c) => !c.solo || c.solo === caso(i);
  function mostrarCaso(i) {
    CAMPOS[categoria].forEach(c => {
      const x = $(`pd-${i}-${c.k}`); if (!x || !c.solo) return;
      const caja = x.closest('.f') || x.closest('.chk');
      caja.hidden = !visible(i, c);
      if (caja.hidden) V.marcar(x, '');
    });
  }

  function agregarDeuda(valores = {}) {
    const i = n++;
    const cont = el('fieldset', { className: 'presc-deuda' });
    cont.dataset.i = i;
    const titulo = el('legend', { textContent: NOMBRES[categoria] + ' ' + ($('pr-deudas').children.length + 1) });
    const quitar = el('button', { type: 'button', className: 'btn btn-ghost btn-chico presc-quitar', textContent: 'Quitar' });
    quitar.addEventListener('click', () => { cont.remove(); renumerar(); });
    const principal = el('div', { className: 'presc-campos' });
    const extra = el('div', { className: 'presc-campos' });
    CAMPOS[categoria].forEach(c => (c.mas ? extra : principal).append(campo(`pd-${i}-${c.k}`, c)));
    const mas = el('details', { className: 'presc-mas' }, el('summary', { textContent: '¿Pasó algo de esto? (si no sabes, déjalo en blanco)' }), extra);
    cont.append(titulo, quitar, principal, mas);
    $('pr-deudas').append(cont);
    Object.entries(valores).forEach(([k, v]) => { const x = $(`pd-${i}-${k}`); if (x) x.value = v; });
    const sel = $(`pd-${i}-tipoAutopista`);
    if (sel) { sel.addEventListener('change', () => mostrarCaso(i)); mostrarCaso(i); }
    renumerar();
    return cont;
  }
  function renumerar() {
    [...$('pr-deudas').children].forEach((f, j) => {
      f.querySelector('legend').textContent = NOMBRES[categoria] + ' ' + (j + 1);
      f.querySelector('.presc-quitar').hidden = $('pr-deudas').children.length === 1;
    });
  }

  // ---------- revisión campo por campo ----------
  const fechaOk = v => /^\d{4}-\d{2}-\d{2}$/.test(v) && v >= '1970-01-01' && v <= hoyISO;
  const fechaOpc = (v, nombre) => !v || fechaOk(v) ? '' : `Revisa la fecha${nombre ? ' de ' + nombre : ''}: no puede ser futura ni anterior a 1970.`;
  const periodoNorm = v => { const s = String(v).trim(); let m = s.match(/^(\d{4})[-/]?(\d{1,2})$/); if (m) return m[1] + '-' + m[2].padStart(2, '0'); m = s.match(/^(\d{1,2})[-/](\d{4})$/); return m ? m[2] + '-' + m[1].padStart(2, '0') : ''; };

  function reglasDeuda(i) {
    const v = k => ($(`pd-${i}-${k}`) || {}).value || '';
    const id = k => `pd-${i}-${k}`;
    const r = {};
    const despues = (k, base, nombreBase) => x => fechaOpc(x) || (x && v(base) && x < v(base) ? `No puede ser anterior a ${nombreBase}.` : '');
    const susp = {
      [id('suspDesde')]: x => fechaOpc(x) || (!x && v('suspHasta') ? 'Falta desde cuándo.' : ''),
      [id('suspHasta')]: x => fechaOpc(x) || (!x && v('suspDesde') ? 'Falta hasta cuándo.' : '') || (x && v('suspDesde') && x < v('suspDesde') ? 'Termina antes de empezar: revisa las fechas.' : ''),
    };
    if (categoria === 'tesoreria') {
      Object.assign(r, {
        [id('periodo')]: x => periodoNorm(x) && periodoNorm(x).slice(5) <= '12' && periodoNorm(x).slice(5) >= '01' ? '' : 'Escribe el mes y año de la deuda (ej: 2021-03).',
        [id('fechaVencimiento')]: x => !x ? 'Falta la fecha de vencimiento: sin ella no se puede calcular.' : fechaOpc(x),
        [id('monto')]: x => !x || /^[\d.$\s]+$/.test(x) ? '' : 'El monto va solo con números (ej: 150.000).',
        [id('notificacionGiro')]: despues('notificacionGiro', 'fechaVencimiento', 'la fecha de vencimiento'),
        [id('reconocimiento')]: despues('reconocimiento', 'fechaVencimiento', 'la fecha de vencimiento'),
        [id('requerimientoJudicial')]: despues('requerimientoJudicial', 'fechaVencimiento', 'la fecha de vencimiento'),
        [id('citacion')]: x => fechaOpc(x, 'la citación'),
        ...susp,
      });
    } else if (categoria === 'jpl') {
      Object.assign(r, {
        [id('fechaInfraccion')]: x => !x ? 'Falta la fecha de la infracción.' : fechaOpc(x),
        [id('fechaAnotacion')]: despues('fechaAnotacion', 'fechaInfraccion', 'la infracción'),
        [id('patente')]: x => !x || /^[A-Za-z]{2,4}[-\s·]?\d{2,4}$/.test(x.trim()) ? '' : 'Revisa la patente (ej: ABCD12 o AB1234).',
        [id('fechaSentenciaFirme')]: despues('fechaSentenciaFirme', 'fechaInfraccion', 'la infracción'),
        [id('fechaDenuncia')]: despues('fechaDenuncia', 'fechaInfraccion', 'la infracción'),
        [id('fechaUltimaActuacion')]: despues('fechaUltimaActuacion', 'fechaInfraccion', 'la infracción'),
        [id('fechaReinscripcion')]: despues('fechaReinscripcion', 'fechaInfraccion', 'la infracción'),
      });
    } else if (categoria === 'autopista') {
      if (caso(i) === 'peaje') {
        Object.assign(r, {
          [id('fechaVencimiento')]: x => !x ? 'Falta el vencimiento de la boleta: sin él no se puede calcular.' : fechaOpc(x),
          [id('monto')]: x => !x || /^[\d.$\s]+$/.test(x) ? '' : 'El monto va solo con números (ej: 150.000).',
          [id('reconocimiento')]: despues('reconocimiento', 'fechaVencimiento', 'el vencimiento de la boleta'),
          [id('fechaNotificacionDemanda')]: despues('fechaNotificacionDemanda', 'fechaVencimiento', 'el vencimiento de la boleta'),
        });
      } else {
        Object.assign(r, {
          [id('fechaInfraccion')]: x => !x ? 'Falta la fecha de la infracción.' : fechaOpc(x),
          [id('fechaAnotacion')]: despues('fechaAnotacion', 'fechaInfraccion', 'la infracción'),
          [id('patente')]: x => !x || /^[A-Za-z]{2,4}[-\s·]?\d{2,4}$/.test(x.trim()) ? '' : 'Revisa la patente (ej: ABCD12 o AB1234).',
          [id('fechaSentenciaFirme')]: despues('fechaSentenciaFirme', 'fechaInfraccion', 'la infracción'),
          [id('fechaReinscripcion')]: despues('fechaReinscripcion', 'fechaInfraccion', 'la infracción'),
        });
      }
    } else {
      Object.assign(r, {
        [id('acreedor')]: x => x.trim().length >= 2 ? '' : 'Escribe a quién le debes (ej: Banco Estado, Ripley, Cobranzas X).',
        [id('fechaExigibilidad')]: x => !x ? 'Falta la fecha de la primera cuota que no pagaste.' : fechaOpc(x),
        [id('monto')]: x => !x || /^[\d.$\s]+$/.test(x) ? '' : 'El monto va solo con números (ej: 150.000).',
        [id('reconocimiento')]: despues('reconocimiento', 'fechaExigibilidad', 'la primera cuota impaga'),
        [id('fechaNotificacionDemanda')]: despues('fechaNotificacionDemanda', 'fechaExigibilidad', 'la primera cuota impaga'),
        ...susp,
      });
    }
    return r;
  }

  function datosDeuda(i) {
    const v = k => { const x = $(`pd-${i}-${k}`); return x ? (x.type === 'checkbox' ? x.checked : x.value.trim()) : ''; };
    const d = {};
    CAMPOS[categoria].forEach(c => {
      if (!visible(i, c)) return;
      const x = v(c.k);
      if (['reconocimiento', 'suspDesde', 'suspHasta'].includes(c.k)) return;
      if (c.t === 'money') { if (x) d[c.k] = +String(x).replace(/\D/g, ''); return; }
      if (c.t === 'check') { d[c.k] = x; return; }
      if (x !== '') d[c.k] = c.k === 'periodo' ? periodoNorm(x) : x;
    });
    const rec = CAMPOS[categoria].find(c => c.k === 'reconocimiento');
    d.reconocimientos = rec && visible(i, rec) && v('reconocimiento') ? [v('reconocimiento')] : [];
    d.suspensiones = v('suspDesde') && v('suspHasta') ? [{ desde: v('suspDesde'), hasta: v('suspHasta') }] : [];
    return d;
  }
  const indices = () => [...$('pr-deudas').children].map(f => f.dataset.i);

  // ---------- paso 1: tipo ----------
  document.querySelectorAll('[data-presc]').forEach(b => b.addEventListener('click', () => {
    categoria = b.dataset.presc;
    document.querySelectorAll('[data-presc]').forEach(x => x.setAttribute('aria-pressed', x === b));
    $('pr-deudas').replaceChildren(); n = 0;
    document.querySelectorAll('[data-solo-presc]').forEach(x => { x.hidden = x.dataset.soloPresc !== categoria; });
    $('err-presc').textContent = ''; if ($('err-pr-cert')) $('err-pr-cert').textContent = '';
    $('b-pr-otra').textContent = '+ Agregar otra ' + (categoria === 'jpl' ? 'multa' : 'deuda');
    agregarDeuda();
    $('f-presc').hidden = false; $('pr-resultado').hidden = true; $('f-pr-escrito').hidden = true;
    $('f-presc').scrollIntoView({ block: 'start', behavior: 'smooth' });
  }));
  $('b-pr-otra').addEventListener('click', () => {
    if ($('pr-deudas').children.length >= 40) { $('err-presc').textContent = 'Máximo 40 deudas por revisión.'; return; }
    const f = agregarDeuda(); f.querySelector('input,select').focus();
  });

  // certificado de la Tesorería (el bloque solo existe con la carga «certificado» encendida; sin él no hay nada que enlazar)
  $('b-pr-cert')?.addEventListener('click', async () => {
    const err = $('err-pr-cert'); err.textContent = '';
    const f = $('pr-cert').files[0];
    if (!f) { V.marcar($('pr-cert'), 'Elige el archivo PDF del certificado.'); return; }
    V.marcar($('pr-cert'), '');
    const fd = new FormData(); fd.append('archivo', f);
    try {
      const d = await (await api('/api/prescripcion/certificado', { method: 'POST', body: fd })).json();
      $('pr-deudas').replaceChildren();
      d.deudas.forEach(x => agregarDeuda({ periodo: x.periodo, tipoImpuesto: x.tipoImpuesto, folio: x.folio, fechaVencimiento: x.fechaVencimiento, monto: x.monto ? x.monto.toLocaleString('es-CL') : '' }));
      err.textContent = '';
      $('err-presc').textContent = `Leímos ${d.deudas.length} deuda(s). Revisa que los datos coincidan con tu certificado.`;
    } catch (x) { err.textContent = x.message; }
  });

  // ---------- paso 2 -> 3: calcular ----------
  $('f-presc').addEventListener('submit', async e => {
    e.preventDefault();
    const err = $('err-presc'); err.textContent = '';
    const reglas = Object.assign({}, ...indices().map(reglasDeuda));
    if (!V.campos(reglas)) {
      err.textContent = 'Hay datos por corregir: están marcados en rojo.';
      // si el error está dentro de «¿Pasó algo de esto?», se abre para que se vea
      document.querySelectorAll('#pr-deudas [aria-invalid="true"]').forEach(x => { const d = x.closest('details'); if (d) d.open = true; });
      return;
    }
    const b = e.submitter || $('f-presc').querySelector('[type=submit]'); b.disabled = true;
    try {
      const deudas = indices().map(datosDeuda);
      const d = await (await api('/api/prescripcion/calcular', json('POST', { categoria, deudas }))).json();
      ultimo = { categoria, deudas, resultados: d.resultados };
      pintarResultados(d.resultados);
      await prepararEscrito(d.puedeEscrito);
      $('pr-resultado').scrollIntoView({ block: 'start', behavior: 'smooth' });
    } catch (x) { err.textContent = x.message; } finally { b.disabled = false; }
  });

  const ESTADOS = {
    prescrita: ['PRESCRITA', 'presc-si'], no_prescrita: ['AÚN NO PRESCRIBE', 'presc-no'],
    en_juicio: ['HAY UN JUICIO EN CURSO', 'presc-juicio'], parcial: ['PRESCRITA EN PARTE', 'presc-parcial'],
  };
  function lista(tag, titulo, items, clase) {
    if (!items || !items.length) return '';
    const l = el(tag); items.forEach(t => l.append(el('li', { textContent: t })));
    return el('div', { className: clase || '' }, el('h4', { textContent: titulo }), l);
  }
  function pintarResultados(resultados) {
    const cont = $('pr-tarjetas'); cont.replaceChildren();
    resultados.forEach(r => {
      const [txt, clase] = ESTADOS[r.estado] || ESTADOS.no_prescrita;
      const t = el('article', { className: 'presc-tarjeta ' + clase });
      t.append(el('p', { className: 'presc-estado', textContent: txt }), el('p', { className: 'presc-nombre', textContent: r.titulo }));
      if (r.fechaPrescripcion) {
        const frase = r.estado === 'prescrita' ? 'Prescrita desde el' : r.estado === 'parcial' ? 'Prescribe del todo el' : 'Prescribe el';
        t.append(el('p', { className: 'presc-fecha' }, el('span', { textContent: frase }), el('b', { textContent: fmt(r.prescritaDesde) })),
          el('p', { className: 'presc-sub', textContent: `El plazo ${r.estado === 'prescrita' ? 'terminó' : 'termina'} el ${fmt(r.fechaPrescripcion)} a medianoche.` + (r.estado === 'prescrita' ? '' : ' Esto vale si antes no pasa nada de lo que dice «Esto podría cambiar el resultado».') }));
      } else {
        t.append(el('p', { className: 'presc-sub', textContent: 'Mientras el juicio siga, el plazo no corre. El abogado de Kickoff debe revisar la causa.' }));
      }
      if (r.fechaSecundaria) t.append(el('p', { className: 'presc-sub', textContent: `${r.etiquetaSecundaria}: ${fmt(r.fechaSecundaria)}.` }));
      const avisos = lista('ul', '⚠ Atención', r.advertencias, 'presc-advertencia');
      const pasos = lista('ol', 'Cómo lo calculamos, paso a paso', r.pasos, 'presc-pasos');
      const causas = lista('ul', 'Esto podría cambiar el resultado', r.causales, 'presc-causales');
      [avisos, pasos, causas].forEach(x => x && t.append(x));
      t.append(el('p', { className: 'fine', textContent: 'Normas: ' + r.normas.join(' · ') }));
      cont.append(t);
    });
    $('pr-resultado').hidden = false;
  }

  // ---------- paso 4: escrito ----------
  let yo = null;
  async function sesionActiva() {
    // una sola consulta de sesión compartida con mi-iva.js (validar.js)
    const d = await V.sesion(); yo = d ? d.user : null;
    return yo;
  }
  async function prepararEscrito(puede) {
    const f = $('f-pr-escrito');
    f.hidden = !puede;
    $('pr-descargas').hidden = true;
    if (!puede) return;
    const [lab, ayuda] = DESTINO[categoria];
    $('pr-destino-l').textContent = lab; $('pr-destino-ayuda').textContent = ayuda;
    const u = await sesionActiva();
    $('pr-necesita-cuenta').hidden = !!u; $('pr-campos-escrito').hidden = !u;
    if (u && !$('pr-nombre').value) $('pr-nombre').value = u.nombre;
    if (u && !$('pr-correo').value) $('pr-correo').value = u.email;
  }
  const reglasPersona = () => ({
    'pr-nombre': v => v.trim().length >= 3 && /[a-záéíóúñü]/i.test(v) && !/\d/.test(v) && v.trim().includes(' ') ? '' : 'Escribe tu nombre y apellido (solo letras).',
    'pr-rut': v => V.rutValido(v) ? '' : 'Este RUT no existe: revisa los números y el dígito verificador (ej: 12.345.678-5).',
    'pr-domicilio': v => v.trim().length >= 5 && /\d/.test(v) ? '' : 'Escribe tu domicilio con número (ej: Av. Grecia 1234, depto. 5).',
    'pr-comuna': v => v.trim().length >= 3 && !/\d/.test(v) ? '' : 'Escribe la comuna (solo letras, ej: Ñuñoa).',
    'pr-correo': v => /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(v.trim()) ? '' : 'Revisa tu correo (ej: nombre@gmail.com).',
    'pr-profesion': v => !v.trim() || (/[a-záéíóúñü]/i.test(v) && !/\d/.test(v)) ? '' : 'Escribe tu profesión u oficio con letras (ej: comerciante).',
    'pr-destino': v => categoria !== 'jpl' || v.trim().length >= 8 ? '' : 'Escribe el juzgado que puso la multa (ej: Primer Juzgado de Policía Local de Ñuñoa).',
  });
  let diagnostico = null;
  $('f-pr-escrito').addEventListener('submit', async e => {
    e.preventDefault();
    const err = $('err-pr-escrito'); err.textContent = '';
    if (!V.campos(reglasPersona())) { err.textContent = 'Hay datos por corregir: están marcados en rojo.'; return; }
    const b = e.submitter || $('f-pr-escrito').querySelector('[type=submit]'); b.disabled = true;
    try {
      const persona = { nombre: $('pr-nombre').value.trim(), rut: $('pr-rut').value.trim(), domicilio: $('pr-domicilio').value.trim(),
        comuna: $('pr-comuna').value.trim(), correo: $('pr-correo').value.trim(), profesion: $('pr-profesion').value.trim() };
      diagnostico = await (await api('/api/prescripcion/diagnosticos', json('POST', { categoria: ultimo.categoria, deudas: ultimo.deudas, persona, destino: $('pr-destino').value.trim(), juzgado: $('pr-juzgado').value.trim() }))).json();
      $('pr-campos-escrito').hidden = true; $('pr-descargas').hidden = false;
      $('b-pr-judicial').hidden = ultimo.categoria !== 'tesoreria' || !diagnostico.resultados.some(r => r.prescrita && r.via !== 'excepcion');
      // autopistas: un par de botones (PDF y Word) por cada documento disponible
      const docs = diagnostico.documentos || [];
      document.querySelectorAll('#pr-descargas > [data-pr-bajar]:not(#b-pr-judicial)').forEach(x => { x.hidden = docs.length > 0; });
      $('pr-docs').replaceChildren(...docs.map(doc => {
        const fila = el('div', { className: 'presc-doc' }, el('b', { textContent: doc.nombre }));
        ['pdf', 'docx'].forEach(f => {
          const b = el('button', { type: 'button', className: 'btn ' + (f === 'pdf' ? 'btn-primary' : 'btn-ghost') + ' btn-grande', textContent: f === 'pdf' ? 'PDF' : 'Word' });
          b.addEventListener('click', () => bajar(diagnostico.id, f, doc.id).catch(x => { $('err-pr-escrito').textContent = x.message; }));
          fila.append(b);
        });
        return fila;
      }));
      cargarMios();
    } catch (x) {
      if (x.status === 401) { $('pr-necesita-cuenta').hidden = false; $('pr-campos-escrito').hidden = true; }
      err.textContent = x.message;
    } finally { b.disabled = false; }
  });

  async function bajar(id, formato, via) {
    const r = await api(`/api/prescripcion/diagnosticos/${id}/escrito.${formato}` + (via ? '?via=' + via : ''));
    const nombre = (r.headers.get('Content-Disposition') || '').match(/filename="([^"]+)"/);
    const url = URL.createObjectURL(await r.blob()), a = el('a', { href: url, download: nombre ? nombre[1] : 'escrito.' + formato });
    document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  document.querySelectorAll('[data-pr-bajar]').forEach(b => b.addEventListener('click', async () => {
    try { await bajar(diagnostico.id, b.dataset.prBajar, b.dataset.prVia); } catch (x) { $('err-pr-escrito').textContent = x.message; }
  }));

  // ---------- mis diagnósticos ----------
  const NOMBRE_CAT = { tesoreria: 'Tesorería', jpl: 'Multa de Policía Local', consumo: 'Banco, tienda o cobranza', autopista: 'Autopista' };
  async function cargarMios() {
    if (!(await sesionActiva())) { $('pr-mios').hidden = true; return; }
    let lista;
    try { lista = (await (await api('/api/prescripcion/diagnosticos')).json()).diagnosticos; } catch (e) { return; }
    $('pr-mios').hidden = !lista.length;
    const cont = $('pr-lista'); cont.replaceChildren();
    lista.forEach(x => {
      const fila = el('div', { className: 'presc-fila' },
        el('div', {}, el('b', { textContent: NOMBRE_CAT[x.categoria] || x.categoria }),
          el('span', { className: 'fine', textContent: ` ${fmt(x.creado.slice(0, 10))} · ${x.prescritas} de ${x.total} prescrita(s) al crearlo` })));
      const acciones = el('div', { className: 'presc-acciones' });
      if (x.prescritas) {
        ['pdf', 'docx'].forEach(f => {
          const b = el('button', { type: 'button', className: 'btn btn-ghost btn-chico', textContent: f === 'pdf' ? 'Borrador PDF' : 'Borrador Word' });
          b.addEventListener('click', () => bajar(x.id, f).catch(e => alert(e.message)));
          acciones.append(b);
        });
      }
      const borrar = el('button', { type: 'button', className: 'btn btn-ghost btn-chico presc-borrar', textContent: 'Borrar' });
      borrar.addEventListener('click', async () => {
        if (!confirm('¿Borrar este diagnóstico y sus datos? No se puede deshacer.')) return;
        await api('/api/prescripcion/diagnosticos/' + x.id, { method: 'DELETE' }).catch(e => alert(e.message));
        cargarMios();
      });
      acciones.append(borrar); fila.append(acciones); cont.append(fila);
      (x.causas || []).forEach(c => cont.append(tarjetaCausa(c)));
    });
  }

  // ---------- último paso de Tesorería: lo presenta el cliente en línea con SU clave (nosotros nunca la pedimos) ----------
  function pasoFinalTgr(c) {
    const caja = el('div', { className: 'presc-tgr' });
    const err = el('small', { className: 'err', role: 'alert' });
    const ok = el('p', { className: 'presc-sub', role: 'status' });
    const boton = (txt, clase, fn) => { const b = el('button', { type: 'button', className: 'btn ' + clase + ' btn-grande', textContent: txt }); b.addEventListener('click', fn); return b; };
    const paso = (n, titulo, ...cosas) => el('li', {}, el('b', { textContent: n + '. ' + titulo }), ...cosas);
    const abrir = el('a', { className: 'btn btn-primary btn-grande', href: c.tramiteUrl, target: '_blank', rel: 'noopener', textContent: 'Abrir el trámite de la Tesorería ↗' });
    const copiar = boton('Copiar el texto de mi solicitud', 'btn-primary', async () => {
      err.textContent = ''; ok.textContent = '';
      try {
        const { texto } = await (await api('/api/prescripcion/causas/' + c.id + '/texto')).json();
        try { await navigator.clipboard.writeText(texto); ok.textContent = '✓ Copiado. Pégalo en el formulario de la Tesorería.'; }
        catch (e) {  // sin permiso de portapapeles: se muestra para copiar a mano
          const ta = el('textarea', { rows: 8, readOnly: true, value: texto, className: 'presc-copia' }); copiar.after(ta); ta.select();
          ok.textContent = 'Selecciona el texto y cópialo (Ctrl+C).';
        }
      } catch (x) { err.textContent = x.message; }
    });
    const pdf = boton('Bajar el PDF para adjuntar', 'btn-ghost', async () => {
      try {
        const r = await api('/api/prescripcion/causas/' + c.id + '/escrito.pdf');
        const url = URL.createObjectURL(await r.blob()), a = el('a', { href: url, download: 'solicitud-prescripcion.pdf' });
        document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
      } catch (x) { err.textContent = x.message; }
    });
    const idF = 'pr-tgr-fecha-' + c.id, idN = 'pr-tgr-num-' + c.id;
    const fecha = el('div', { className: 'f' }, el('label', { htmlFor: idF, textContent: '¿Qué día la enviaste?' }), el('input', { id: idF, type: 'date', value: hoyISO, max: hoyISO }));
    const numero = el('div', { className: 'f' }, el('label', { htmlFor: idN, textContent: 'N° de solicitud que te dio la Tesorería (opcional)' }), el('input', { id: idN, maxLength: 40 }));
    const listo = boton('Ya la presenté ✓', 'btn-primary', async () => {
      if (!V.campos({ [idF]: v => /^\d{4}-\d{2}-\d{2}$/.test(v) && v <= hoyISO ? '' : 'Escribe el día en que enviaste la solicitud (no puede ser futuro).' })) return;
      listo.disabled = true; err.textContent = '';
      try { await api('/api/prescripcion/causas/' + c.id + '/presentada', json('POST', { fecha: $(idF).value, numero: $(idN).value.trim() })); cargarMios(); }
      catch (x) { err.textContent = x.message; listo.disabled = false; }
    });
    caja.append(
      el('h4', { textContent: '¡Aprobada! Último paso: preséntala tú en línea (gratis, 5 minutos)' }),
      el('p', { textContent: 'La Tesorería pide entrar con tu Clave Única o tu clave tributaria. Esa clave es tuya: KickoffIVA nunca te la va a pedir.' }),
      el('ol', { className: 'presc-tgr-pasos' },
        paso(1, 'Abre el trámite y presiona «Ingresar al Trámite».', abrir),
        paso(2, 'Entra con tu Clave Única o tu clave tributaria.'),
        paso(3, 'Copia tu solicitud, pégala en el formulario y adjunta el PDF.', copiar, pdf),
        paso(4, 'Cuando la envíes, avísanos aquí. Desde ese día la Tesorería tiene 120 días para responder.', fecha, numero, listo)),
      ok, err);
    return caja;
  }

  // ---------- en qué va mi caso ----------
  const PASOS = ['por_revisar', 'aprobada', 'presentada', 'acogida'];
  const PASO_TXT = { por_revisar: 'Revisión del abogado', aprobada: 'Aprobado', presentada: 'Presentado', acogida: 'Prescripción declarada' };
  function tarjetaCausa(c) {
    const t = el('article', { className: 'presc-causa presc-causa-' + c.estado });
    t.append(el('p', { className: 'presc-causa-t', textContent: c.nombre }),
      el('p', { className: 'presc-causa-estado', textContent: c.estadoTexto }));
    // barra de avance simple: en qué paso va
    const actual = c.estado === 'observada' ? 0 : c.estado === 'rechazada' || c.estado === 'cerrada' ? 2 : PASOS.indexOf(c.estado);
    const barra = el('ol', { className: 'presc-avance' });
    PASOS.forEach((p, i) => barra.append(el('li', { className: i < actual ? 'hecho' : i === actual ? 'ahora' : '', textContent: PASO_TXT[p] })));
    t.append(barra);
    if (c.presentada) t.append(el('p', { className: 'presc-sub', textContent: 'Presentado el ' + fmt(c.presentada) + (c.ingreso ? ' · N° ' + c.ingreso : '') }));
    if (c.estado === 'observada' && c.pide) {
      const caja = el('div', { className: 'presc-pide' }, el('h4', { textContent: 'El abogado te pide:' }), el('p', { textContent: c.pide }));
      const id = 'pr-resp-' + c.id;
      const f = el('div', { className: 'f' }, el('label', { htmlFor: id, textContent: 'Tu respuesta' }), el('textarea', { id, rows: 4, maxLength: 1000 }));
      const err = el('small', { className: 'err', role: 'alert' });
      const b = el('button', { type: 'button', className: 'btn btn-primary btn-grande', textContent: 'Enviar respuesta al abogado' });
      b.addEventListener('click', async () => {
        const v = $(id).value.trim();
        if (V.campos({ [id]: x => x.trim().length >= 3 ? '' : 'Escribe tu respuesta (por ejemplo, la fecha o el dato que te piden).' }) === false) return;
        b.disabled = true; err.textContent = '';
        try { await api('/api/prescripcion/causas/' + c.id + '/responder', json('POST', { texto: v })); cargarMios(); }
        catch (x) { err.textContent = x.message; b.disabled = false; }
      });
      caja.append(f, err, b); t.append(caja);
    }
    if (c.esperaHasta) t.append(el('p', { className: 'presc-espera', textContent:
      `La Tesorería tiene hasta el ${fmt(c.esperaHasta)} para responder. Ojo: si no responde, la ley lo cuenta como un «no» `
      + '(la deuda NO se borra sola). En ese caso el abogado de Kickoff presenta la demanda y te avisamos.' }));
    if (c.presentaTu) t.append(pasoFinalTgr(c));
    if (c.historial && c.historial.length) {
      const h = el('details', { className: 'presc-mas' }, el('summary', { textContent: 'Ver todo lo que ha pasado' }));
      const l = el('ul'); c.historial.forEach(e => l.append(el('li', { textContent: fmt(e.fecha) + ' · ' + e.evento }))); h.append(l);
      t.append(h);
    }
    return t;
  }

  // al salir o eliminar la cuenta no queda nada de esta sección en pantalla (computadores compartidos)
  function limpiarTodo() {
    ['f-presc', 'f-pr-escrito'].forEach(id => $(id).reset());
    $('pr-deudas').replaceChildren(); $('pr-tarjetas').replaceChildren(); $('pr-lista').replaceChildren();
    ['f-presc', 'pr-resultado', 'f-pr-escrito', 'pr-mios'].forEach(id => { $(id).hidden = true; });
    document.querySelectorAll('[data-presc]').forEach(x => x.setAttribute('aria-pressed', 'false'));
    V.limpiar($('prescripcion')); ultimo = diagnostico = yo = null; categoria = '';
  }
  // mi-iva.js avisa con «miva:salir» solo cuando la salida o el borrado de la cuenta salieron bien (y también si la
  // sesión venció); con «miva:panel», cuando alguien entra en esta misma página, para mostrar sus casos.
  document.addEventListener('miva:salir', limpiarTodo);
  document.addEventListener('miva:panel', () => { cargarMios(); });

  // enlace directo desde la portada: /mi-iva#prescripcion (mi-iva.js vuelve arriba al cargar; se baja después)
  const irAqui = () => { if (location.hash === '#prescripcion') setTimeout(() => $('prescripcion').scrollIntoView({ block: 'start' }), 500); };
  window.addEventListener('hashchange', irAqui);
  irAqui();
  // enlace del menú con el tipo ya elegido: /mi-iva?presc=tesoreria#prescripcion (también jpl, autopista, consumo).
  // Solo se acepta un valor que sea uno de los botones existentes; se usa el mismo clic del botón (aria-pressed incluido).
  const pedido = new URLSearchParams(location.search).get('presc');
  const botonPedido = pedido && Array.from(document.querySelectorAll('[data-presc]')).find(b => b.dataset.presc === pedido);
  if (botonPedido) setTimeout(() => { botonPedido.click(); botonPedido.focus({ preventScroll: true }); }, 650);
  cargarMios();
})();
