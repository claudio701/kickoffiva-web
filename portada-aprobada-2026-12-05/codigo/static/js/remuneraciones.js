/* Mi IVA · Sueldos y Previred: ficha de trabajadores, mes a pagar, liquidación y archivo de 105 campos.
   La validación campo por campo está en validar.js (KickoffValidar); el servidor revisa todo de nuevo.
   Si el servidor tiene la función en pausa (grupo «remuneraciones» apagado en CARGAS_CLIENTE) la pantalla no ofrece
   los formularios: quedan la lista, los sueldos ya calculados y las descargas. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const V = window.KickoffValidar;
  const clp = n => (n < 0 ? '-$' : '$') + Math.abs(Math.round(n || 0)).toLocaleString('es-CL');
  const miles = n => n ? (+n).toLocaleString('es-CL') : '';
  const json = (metodo, cuerpo) => ({ method: metodo, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cuerpo) });
  const el = (tag, props = {}, ...hijos) => { const e = Object.assign(document.createElement(tag), props); e.append(...hijos); return e; };
  // campo del servidor -> id en pantalla: «emp_x» datos de la empresa, «f_x» finiquito, lo demás la ficha
  const idCampo = c => /^(emp|f)_/.test(c) ? c.replace(/_/g, '-') : 't-' + c.replace(/_/g, '-');
  async function descargar(r, porDefecto) {
    const nombre = (/filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') || '') || [])[1] || porDefecto;
    const url = URL.createObjectURL(await r.blob()), a = el('a', { href: url, download: nombre });
    document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
  }

  // ---------- función en pausa ----------
  // `pausa` es el mensaje del servidor (viene en /opciones); vacío = la función está encendida.
  let pausa = '';
  const enPausa = () => !!pausa;
  function aplicarPausa() {
    const seccion = $('remuneraciones');
    let aviso = $('remu-pausa');
    if (enPausa() && !aviso && seccion) {
      aviso = el('p', { id: 'remu-pausa', className: 'remu-aviso' }); aviso.setAttribute('role', 'status');
      const lead = seccion.querySelector('.remu-lead');
      if (lead) lead.after(aviso); else seccion.prepend(aviso);
    }
    if (aviso) { aviso.textContent = pausa; aviso.hidden = !enPausa(); }
    // lo que escribe no se ofrece: agregar o editar trabajadores, calcular el mes, finiquito y datos de la empresa
    $('b-remu-nuevo').hidden = enPausa() || !$('f-trab').hidden;
    $('b-calcular').hidden = enPausa();
    if (enPausa()) { $('f-trab').hidden = true; $('f-fin').hidden = true; }
    document.querySelectorAll('#f-empleador input, #f-empleador button, #f-remu-config input, #f-remu-config select, #f-remu-config button, #remu-mes fieldset')
      .forEach(x => { x.disabled = enPausa(); });
    pintarLista();
  }
  // Un 403 al escribir puede ser que la función quedó en pausa después de abrir la página: se vuelve a preguntar.
  async function revisarPausa() {
    try {
      const r = await fetch('/api/remuneraciones/opciones', { credentials: 'same-origin' });
      if (!r.ok) return;
      pausa = (await r.json()).pausa || '';
      // el formulario que se estaba usando se cierra: el aviso queda a la vista
      if (enPausa()) { aplicarPausa(); $('remu-pausa').scrollIntoView({ block: 'center', behavior: 'smooth' }); }
    } catch { /* sin conexión: queda el mensaje por omisión */ }
  }

  async function api(ruta, opciones = {}) {
    let r;
    try { r = await fetch(ruta, { credentials: 'same-origin', ...opciones }); }
    catch { throw new Error('No hay conexión con KickoffIVA. Revisa tu internet y vuelve a intentar.'); }
    if (!r.ok) {
      const d = await r.json().catch(() => ({}));
      if (r.status === 403 && !enPausa()) await revisarPausa();
      const porDefecto = r.status === 401 ? 'Tu sesión se cerró. Vuelve a entrar con tu correo y contraseña.'
        : r.status === 403 ? (pausa || 'No pudimos guardar. Recarga la página y vuelve a intentar.')
        : r.status >= 500 ? 'Algo falló de nuestro lado. Espera un minuto y vuelve a intentar.'
        : 'No se pudo hacer. Revisa los datos y vuelve a intentar.';
      const e = new Error(r.status === 401 || r.status === 403 ? porDefecto : (d.error || porDefecto)); e.campo = d.campo; e.trabajador = d.trabajador;
      throw e;
    }
    return r;
  }
  // mensaje verde grande que se va solo; los errores quedan en rojo en el .remu-msg de cada paso
  const timers = {};
  function ok(id, texto) {
    const p = $(id); if (!p) return;
    p.textContent = '✓ ' + texto; p.hidden = false;
    clearTimeout(timers[id]); timers[id] = setTimeout(() => { p.hidden = true; }, 9000);
  }

  let opciones = null, trabajadores = [], editando = null;

  // ---------- opciones (AFP, salud, mutual, caja) ----------
  function llenar(select, mapa, primero) {
    const actual = select.value;
    select.replaceChildren(...(primero ? [el('option', { value: '', textContent: primero })] : []),
      ...Object.entries(mapa).map(([v, t]) => el('option', { value: v, textContent: t })));
    if (actual) select.value = actual;
  }
  async function cargarOpciones() {
    if (opciones) return;
    opciones = await (await api('/api/remuneraciones/opciones')).json();
    llenar($('t-afp'), opciones.afp, 'Elige…');
    // Fonasa primero: es lo más común
    const salud = { '07': opciones.salud['07'], ...Object.fromEntries(Object.entries(opciones.salud).filter(([k]) => k !== '07')) };
    llenar($('t-salud'), salud, 'Elige…');
    llenar($('c-mutual'), opciones.mutual); llenar($('c-ccaf'), opciones.ccaf);
    llenar($('t-apv-institucion'), opciones.apv, 'No');
    if (!$('remu-periodo').value && opciones.periodos.length) $('remu-periodo').value = opciones.periodos[0];
    pausa = opciones.pausa || '';
  }

  // ---------- paso 1: trabajadores ----------
  function pintarLista() {
    const lista = $('remu-lista');
    if (!trabajadores.length) { lista.replaceChildren(el('p', { className: 'vacio', textContent: 'Aún no registras trabajadores. Agrega el primero.' })); return; }
    const boton = (texto, accion) => el('button', { type: 'button', className: 'btn btn-ghost btn-chico', textContent: texto, onclick: accion });
    // en pausa solo quedan las descargas: editar, finiquito y dar de baja escriben y el servidor los rechaza
    lista.replaceChildren(...trabajadores.map(t => el('div', { className: 'remu-tarjeta' },
      el('div', {}, el('b', { textContent: t.nombres + ' ' + t.apellido_paterno + ' ' + (t.apellido_materno || '') }),
        el('span', { className: 'fine', textContent: t.rut + ' · ' + t.afp_nombre + ' · ' + t.salud_nombre + ' · ' + clp(t.sueldo_base) })),
      el('div', { className: 'remu-acciones' },
        ...(enPausa() ? [] : [boton('Editar', () => abrirFicha(t))]),
        boton('Contrato PDF', e => contrato(t, 'pdf', e.target)),
        boton('Contrato Word', e => contrato(t, 'docx', e.target)),
        ...(enPausa() ? [] : [boton('Finiquito', () => abrirFiniquito(t)), boton('Dar de baja', () => darDeBaja(t))])),
      el('small', { className: 'err', id: 'err-doc-' + t.id, role: 'alert' }))));
  }

  // ---------- contrato ----------
  async function contrato(t, formato, boton) {
    const err = $('err-doc-' + t.id); err.textContent = ''; boton.disabled = true;
    try {
      await descargar(await api('/api/remuneraciones/trabajadores/' + t.id + '/contrato?formato=' + formato), 'contrato.' + formato);
    } catch (x) {
      // falta un dato del art. 10: se abre donde hay que completarlo y queda marcado en rojo
      if (enPausa()) err.textContent = x.message;  // en pausa no se pueden completar datos: solo se avisa
      else if (x.campo && x.campo.startsWith('emp_')) {
        $('remu-empleador').open = true;
        const c = $(idCampo(x.campo)); V.marcar(c, x.message); c.scrollIntoView({ block: 'center', behavior: 'smooth' }); c.focus({ preventScroll: true });
      } else if (x.campo) {
        abrirFicha(t);
        const c = $(idCampo(x.campo));
        if (c) { V.marcar(c, x.message); c.scrollIntoView({ block: 'center', behavior: 'smooth' }); c.focus({ preventScroll: true }); }
        $('err-trab').textContent = 'Para el contrato falta este dato: ' + x.message;
      } else err.textContent = x.message;
    } finally { boton.disabled = false; }
  }
  async function cargarTrabajadores() {
    trabajadores = (await (await api('/api/remuneraciones/trabajadores')).json()).trabajadores;
    pintarLista();
  }

  const CAMPOS = ['rut', 'nombres', 'apellido_paterno', 'apellido_materno', 'sexo', 'nacionalidad', 'fecha_ingreso', 'fecha_termino',
    'contrato', 'tipo_trabajador', 'afp', 'salud', 'plan_moneda', 'plan_monto', 'fun', 'jornada', 'horas_semanales', 'sueldo_base',
    'gratificacion', 'colacion', 'movilizacion', 'cargas_simples', 'cargas_maternales', 'cargas_invalidas', 'tramo',
    'fecha_nacimiento', 'domicilio', 'email', 'cargo', 'funciones', 'lugar_trabajo', 'distribucion_jornada', 'forma_pago',
    'obra', 'otros_pactos', 'apv_institucion', 'apv_regimen', 'apv_monto', 'apv_contrato'];
  function verContrato() {
    document.querySelectorAll('[data-obra]').forEach(x => { x.hidden = $('t-contrato').value !== 'obra'; });
    document.querySelectorAll('[data-plazo]').forEach(x => { x.hidden = $('t-contrato').value !== 'plazo_fijo'; });
  }
  $('t-contrato').addEventListener('change', verContrato);
  const PESOS = ['sueldo_base', 'colacion', 'movilizacion', 'apv_monto'];
  function verApv() { document.querySelectorAll('[data-apv]').forEach(x => { x.hidden = !$('t-apv-institucion').value; }); }
  $('t-apv-institucion').addEventListener('change', verApv);

  function verIsapre() {
    const isapre = $('t-salud').value && $('t-salud').value !== '07';
    document.querySelectorAll('[data-isapre]').forEach(x => { x.hidden = !isapre; });
  }
  $('t-salud').addEventListener('change', verIsapre);
  $('t-jornada').addEventListener('change', () => {
    if ($('t-jornada').value === '1' && opciones && opciones.jornadaSemanal) $('t-horas-semanales').value = opciones.jornadaSemanal;
  });

  function abrirFicha(t) {
    if (enPausa()) return;
    editando = t ? t.id : null;
    const f = $('f-trab'); f.reset(); V.limpiar(f);
    $('trab-titulo').textContent = t ? 'Editar a ' + t.nombres : 'Nuevo trabajador';
    CAMPOS.forEach(c => {
      const e = $(idCampo(c)); if (!e) return;
      let v = t ? t[c] : '';
      if (t && PESOS.includes(c)) v = miles(v);
      if (t && c === 'plan_monto' && t.plan_moneda === '2') v = String(v).replace('.', ',');
      if (v !== undefined && v !== null && v !== '') e.value = v;
    });
    if (!t) { $('t-horas-semanales').value = (opciones && opciones.jornadaSemanal) || 42; $('t-fecha-ingreso').value = new Date().toISOString().slice(0, 10); }
    $('t-profesional').checked = !!(t && t.profesional);
    verIsapre(); verContrato(); verApv(); $('f-fin').hidden = true;
    f.hidden = false; $('b-remu-nuevo').hidden = true;
    f.scrollIntoView({ block: 'start', behavior: 'smooth' });
    $('t-rut').focus({ preventScroll: true });
  }
  function cerrarFicha() { $('f-trab').hidden = true; $('b-remu-nuevo').hidden = enPausa(); editando = null; }
  $('b-remu-nuevo').addEventListener('click', () => abrirFicha(null));
  $('b-trab-cancelar').addEventListener('click', cerrarFicha);

  function datosFicha() {
    const d = {};
    CAMPOS.forEach(c => { const e = $(idCampo(c)); if (e) d[c] = e.value.trim(); });
    PESOS.forEach(c => { d[c] = +V.pesos(d[c]) || 0; });
    ['horas_semanales', 'cargas_simples', 'cargas_maternales', 'cargas_invalidas'].forEach(c => { d[c] = +d[c] || 0; });
    if (d.salud !== '07' && d.plan_moneda === '1') d.plan_monto = V.pesos(d.plan_monto);
    d.profesional = $('t-profesional').checked;
    return d;
  }

  $('f-trab').addEventListener('submit', async e => {
    e.preventDefault();
    const err = $('err-trab'); err.textContent = '';
    if (!V.trabajador(opciones && opciones.ingresoMinimo)) { err.textContent = 'Hay datos por corregir: están marcados en rojo.'; return; }
    const b = $('b-trab-guardar'); b.disabled = true; b.textContent = 'Guardando…';
    try {
      const nuevo = !editando;
      const t = await (await api('/api/remuneraciones/trabajadores' + (editando ? '/' + editando : ''), json(editando ? 'PUT' : 'POST', datosFicha()))).json();
      cerrarFicha(); await cargarTrabajadores(); await cargarMes();
      ok('ok-trab', (nuevo ? 'Agregamos a ' : 'Guardamos los cambios de ') + t.nombres + ' ' + t.apellido_paterno + '.');
      $('ok-trab').scrollIntoView({ block: 'center', behavior: 'smooth' });
    } catch (x) {
      const campo = x.campo && $(idCampo(x.campo));
      if (campo) { V.marcar(campo, x.message); campo.focus(); err.textContent = 'Hay datos por corregir: están marcados en rojo.'; }
      else err.textContent = x.message;
    } finally { b.disabled = false; b.textContent = 'Guardar trabajador'; }
  });

  async function darDeBaja(t) {
    if (!confirm('¿Dar de baja a ' + t.nombres + '? Dejará de aparecer en los meses siguientes. Sus sueldos pasados se conservan.')) return;
    try {
      await api('/api/remuneraciones/trabajadores/' + t.id, { method: 'DELETE' }); await cargarTrabajadores(); await cargarMes();
      ok('ok-trab', t.nombres + ' quedó dado de baja. Sus sueldos pasados se conservan.');
    } catch (x) { const e = $('err-doc-' + t.id); if (e) e.textContent = x.message; else $('err-mes').textContent = x.message; }
  }

  // ---------- paso 2: el mes ----------
  const AUSENCIAS = { '': 'No, trabajó todo lo indicado', licencia: 'Licencia médica', permiso: 'Permiso sin goce de sueldo', ausentismo: 'Faltó sin aviso (ausentismo)' };
  let filas = [];

  function campoMes(id, c, etiqueta, valor, extra = {}) {
    const input = el('input', { id: 'm-' + id + '-' + c, value: valor ?? '', autocomplete: 'off', ...extra });
    return el('div', { className: 'f' }, el('label', { htmlFor: input.id, textContent: etiqueta }), input);
  }
  // Haberes o descuentos con nombre (bono de producción, cuota sindical, préstamo…). ids: m-<id>-haber-<i>-nombre
  const conCaja = () => $('c-ccaf').value && $('c-ccaf').value !== '00';
  function listaItems(id, tipo, items) {
    const haber = tipo === 'haber';
    const filasEl = el('div', { className: 'remu-items' });
    const renumerar = () => [...filasEl.children].forEach((fila, i) => {
      fila.querySelectorAll('[data-k]').forEach(x => {
        x.id = 'm-' + id + '-' + tipo + '-' + i + '-' + x.dataset.k;
        const lab = x.closest('.f') && x.closest('.f').querySelector('label'); if (lab) lab.htmlFor = x.id;
      });
    });
    const agregar = (it = {}) => {
      const nombre = el('input', { value: it.nombre || '', maxLength: 40, autocomplete: 'off', placeholder: haber ? 'Bono de producción' : 'Cuota sindical' });
      nombre.dataset.k = 'nombre';
      const monto = el('input', { value: miles(it.monto), className: 'pesos', inputMode: 'numeric', autocomplete: 'off', placeholder: '0' });
      monto.dataset.k = 'monto';
      const fila = el('div', { className: 'remu-item' },
        el('div', { className: 'f' }, el('label', { textContent: haber ? 'Nombre del pago' : 'Nombre del descuento' }), nombre),
        el('div', { className: 'f' }, el('label', { textContent: 'Monto ($)' }), monto));
      if (haber) {
        const imp = el('input', { type: 'checkbox', checked: it.imponible !== false });
        imp.dataset.k = 'imponible';
        fila.append(el('label', { className: 'chk' }, imp, el('span', { textContent: 'Imponible (paga cotizaciones)' })));
      }
      fila.append(el('button', { type: 'button', className: 'btn btn-ghost btn-chico', textContent: 'Quitar',
        onclick: () => { fila.remove(); renumerar(); } }));
      filasEl.append(fila); renumerar();
      return nombre;
    };
    (items || []).forEach(agregar);
    const boton = el('button', { type: 'button', className: 'btn btn-ghost btn-chico remu-agregar',
      textContent: haber ? '+ Agregar otro pago (bono, comisión, viático…)' : '+ Agregar descuento (cuota sindical, préstamo, seguro…)',
      onclick: () => { if (filasEl.children.length >= 10) return; agregar().focus(); } });
    return el('div', { className: 'remu-lista-items' }, filasEl, boton);
  }
  function leerItems(id, tipo) {
    const salida = [];
    for (let i = 0; $('m-' + id + '-' + tipo + '-' + i + '-nombre'); i++) {
      const v = k => $('m-' + id + '-' + tipo + '-' + i + '-' + k);
      const it = { nombre: v('nombre').value.trim(), monto: +V.pesos(v('monto').value) || 0 };
      if (tipo === 'haber') it.imponible = v('imponible').checked;
      salida.push(it);
    }
    return salida;
  }

  function tarjetaMes(f) {
    const t = f.trabajador, m = f.mes, id = t.id;
    const sel = el('select', { id: 'm-' + id + '-ausencia' }, ...Object.entries(AUSENCIAS).map(([v, txt]) => el('option', { value: v, textContent: txt })));
    sel.value = m.ausencia || '';
    const fechas = el('div', { className: 'remu-campos', hidden: !m.ausencia },
      campoMes(id, 'ausencia-desde', 'Desde', m.ausencia_desde, { type: 'date' }),
      campoMes(id, 'ausencia-hasta', 'Hasta', m.ausencia_hasta, { type: 'date' }));
    const rima = campoMes(id, 'rima', 'Sueldo imponible del mes anterior ($)', miles(m.rima), { className: 'pesos', inputMode: 'numeric' });
    rima.hidden = m.ausencia !== 'licencia';
    fechas.append(rima);
    sel.addEventListener('change', () => { fechas.hidden = !sel.value; rima.hidden = sel.value !== 'licencia'; });
    return el('fieldset', { className: 'remu-mes-t' },
      el('legend', { textContent: t.nombres + ' ' + t.apellido_paterno }),
      el('div', { className: 'remu-campos' },
        campoMes(id, 'dias', 'Días trabajados', m.dias, { inputMode: 'numeric', maxLength: 2 }),
        campoMes(id, 'horas-extra', 'Horas extra', m.horas_extra || '', { inputMode: 'decimal', placeholder: '0' }),
        campoMes(id, 'bonos', 'Bonos o comisiones ($)', miles(m.bonos), { className: 'pesos', inputMode: 'numeric', placeholder: '0' }),
        campoMes(id, 'anticipo', 'Anticipo ya pagado ($)', miles(m.anticipo), { className: 'pesos', inputMode: 'numeric', placeholder: '0' }),
        campoMes(id, 'otros-no-imponibles', 'Otros pagos no imponibles ($)', miles(m.otros_no_imponibles), { className: 'pesos', inputMode: 'numeric', placeholder: '0' }),
        el('div', { className: 'f' }, el('label', { htmlFor: sel.id, textContent: '¿Faltó algún día?' }), sel)),
      fechas,
      listaItems(id, 'haber', m.haberes_extra),
      el('div', { className: 'remu-campos' }, Object.assign(
        campoMes(id, 'credito-ccaf', 'Cuota crédito caja de compensación ($)', miles(m.credito_ccaf), { className: 'pesos', inputMode: 'numeric', placeholder: '0' }),
        { hidden: !conCaja() })),
      listaItems(id, 'descuento', m.descuentos_extra));
  }
  function verCredito() { document.querySelectorAll('[id$="-credito-ccaf"]').forEach(x => { x.closest('.f').hidden = !conCaja(); }); }

  async function cargarMes() {
    const periodo = $('remu-periodo').value; if (!periodo) return;
    $('err-mes').textContent = '';
    const d = await (await api('/api/remuneraciones/mes?periodo=' + encodeURIComponent(periodo))).json();
    filas = d.filas;
    const p = d.parametros;
    $('remu-param').textContent = p.error ? '⚠ ' + p.error
      : 'Indicadores del mes: UF ' + p.uf.toLocaleString('es-CL') + ' · UTM ' + clp(p.utm) + '. Fuente: Previred.';
    $('b-calcular').disabled = !!p.error || !filas.length;
    $('b-calcular').hidden = enPausa();
    $('remu-mes').replaceChildren(...(filas.length ? filas.map(f => Object.assign(tarjetaMes(f), { disabled: enPausa() }))
      : [el('p', { className: 'vacio', textContent: 'No hay trabajadores con contrato vigente en este mes.' })]));
    pintarResultado(d);
  }
  $('remu-periodo').addEventListener('change', () => cargarMes().catch(x => { $('err-mes').textContent = x.message; }));

  function datosMes(f) {
    const id = f.trabajador.id, v = c => ($('m-' + id + '-' + c) || {}).value || '';
    return {
      trabajador_id: id, dias: +v('dias'), horas_extra: +v('horas-extra').replace(',', '.') || 0,
      bonos: +V.pesos(v('bonos')) || 0, anticipo: +V.pesos(v('anticipo')) || 0, otros_no_imponibles: +V.pesos(v('otros-no-imponibles')) || 0,
      ausencia: v('ausencia'), ausencia_desde: v('ausencia-desde'), ausencia_hasta: v('ausencia-hasta'), rima: +V.pesos(v('rima')) || 0,
      credito_ccaf: conCaja() ? +V.pesos(v('credito-ccaf')) || 0 : 0,
      haberes_extra: leerItems(id, 'haber'), descuentos_extra: leerItems(id, 'descuento'),
    };
  }

  $('f-mes').addEventListener('submit', async e => {
    e.preventDefault();
    if (enPausa()) return;
    const err = $('err-mes'), periodo = $('remu-periodo').value; err.textContent = ''; $('ok-mes').hidden = true;
    for (const f of filas) if (!V.mes(f.trabajador.id, periodo)) { err.textContent = 'Hay datos por corregir: están marcados en rojo.'; return; }
    const b = $('b-calcular'); b.disabled = true; b.textContent = 'Calculando…';
    try {
      const r = await (await api('/api/remuneraciones/mes?periodo=' + encodeURIComponent(periodo), json('PUT', { items: filas.map(datosMes) }))).json();
      await cargarMes();
      ok('ok-mes', 'Listo: calculamos ' + r.trabajadores + (r.trabajadores === 1 ? ' sueldo' : ' sueldos') + '. Abajo están el total a pagar y las descargas.');
      $('remu-res').scrollIntoView({ block: 'start', behavior: 'smooth' });
    } catch (x) {
      const campo = x.trabajador && $('m-' + x.trabajador + '-' + String(x.campo || '').replace(/_/g, '-'));
      if (campo) { V.marcar(campo, x.message); campo.focus(); err.textContent = 'Hay datos por corregir: están marcados en rojo.'; }
      else err.textContent = x.message;
    } finally { b.disabled = false; b.textContent = 'Calcular sueldos'; }
  });

  // ---------- paso 3: resultado ----------
  function pintarResultado(d) {
    const calculadas = d.filas.filter(f => f.liquidacion);
    $('remu-res').hidden = !calculadas.length;
    if (!calculadas.length) return;
    const t = d.resumen.totales;
    $('r-previred').textContent = clp(t.total_previred);
    $('r-liquido').textContent = clp(t.liquido); $('r-impuesto').textContent = clp(t.impuesto_unico); $('r-costo').textContent = clp(t.costo_empleador);
    const tabla = el('table'), cab = tabla.createTHead().insertRow(), cuerpo = tabla.createTBody();
    ['Trabajador', 'Haberes', 'AFP', 'Salud', 'Cesantía', 'Impuesto', 'Otros descuentos', 'Líquido', 'Liquidación'].forEach(h => cab.append(el('th', { textContent: h })));
    calculadas.forEach(f => {
      const l = f.liquidacion, r = cuerpo.insertRow();
      const otros = (l.apv || 0) + (l.credito_ccaf || 0) + (l.otros_descuentos || 0) + l.anticipo;
      [f.trabajador.nombres + ' ' + f.trabajador.apellido_paterno, clp(l.total_haberes), clp(l.afp_trabajador), clp(l.salud_legal + l.salud_adicional),
        clp(l.cesantia_trabajador), clp(l.impuesto_unico), clp(otros), clp(l.liquido)].forEach(v => r.append(el('td', { textContent: v })));
      const b = el('button', { type: 'button', className: 'btn btn-ghost btn-chico', textContent: 'PDF' });
      b.setAttribute('aria-label', 'Liquidación de ' + f.trabajador.nombres + ' en PDF');
      b.addEventListener('click', async () => {
        b.disabled = true;
        try { await descargar(await api('/api/remuneraciones/liquidacion/' + f.trabajador.id + '?periodo=' + encodeURIComponent($('remu-periodo').value)), 'liquidacion.pdf'); }
        catch (x) { $('err-previred').textContent = x.message; } finally { b.disabled = false; }
      });
      r.append(el('td', {}, b));
    });
    $('r-detalle').replaceChildren(tabla);
  }

  // todas las liquidaciones del mes y libro de remuneraciones
  const RUTAS_DOC = { liquidaciones: '/api/remuneraciones/liquidaciones?periodo=', 'libro-pdf': '/api/remuneraciones/libro?formato=pdf&periodo=',
    'libro-csv': '/api/remuneraciones/libro?formato=csv&periodo=' };
  // botón ocupado mientras se prepara el archivo, y aviso verde al terminar
  async function bajar(b, ruta, porDefecto, aviso) {
    $('err-previred').textContent = ''; $('ok-previred').hidden = true;
    const texto = b.textContent; b.disabled = true; b.textContent = 'Preparando…';
    try { await descargar(await api(ruta), porDefecto); ok('ok-previred', aviso); }
    catch (x) { $('err-previred').textContent = x.message; }
    finally { b.disabled = false; b.textContent = texto; }
  }
  const EXT = { liquidaciones: 'pdf', 'libro-pdf': 'pdf', 'libro-csv': 'csv' };
  document.querySelectorAll('[data-remu-doc]').forEach(b => b.addEventListener('click', () =>
    bajar(b, RUTAS_DOC[b.dataset.remuDoc] + encodeURIComponent($('remu-periodo').value), b.dataset.remuDoc + '.' + EXT[b.dataset.remuDoc],
      'Descargado. Lo encuentras en tu carpeta Descargas.')));

  $('b-previred').addEventListener('click', () => {
    const periodo = $('remu-periodo').value;
    bajar($('b-previred'), '/api/remuneraciones/previred?periodo=' + encodeURIComponent(periodo), 'previred-' + periodo + '.txt',
      'Archivo descargado. Ahora súbelo en previred.com (pasos de abajo).');
  });

  // ---------- finiquito ----------
  let finTrab = null;
  const verAviso = () => { document.querySelectorAll('[data-aviso]').forEach(x => { x.hidden = !$('f-causal').value.startsWith('161'); }); };
  $('f-causal').addEventListener('change', verAviso);
  function abrirFiniquito(t) {
    if (enPausa()) return;
    finTrab = t; cerrarFicha();
    const f = $('f-fin'); f.reset(); V.limpiar(f); $('fin-res').hidden = true;
    $('fin-titulo').textContent = 'Finiquito de ' + t.nombres + ' ' + t.apellido_paterno;
    $('f-fecha-termino').value = t.fecha_termino || new Date().toISOString().slice(0, 10);
    if (t.contrato === 'plazo_fijo') $('f-causal').value = '159-4';
    if (t.contrato === 'obra') $('f-causal').value = '159-5';
    verAviso();
    f.hidden = false; f.scrollIntoView({ block: 'start', behavior: 'smooth' });
  }
  $('b-fin-cerrar').addEventListener('click', () => { $('f-fin').hidden = true; finTrab = null; });
  const datosFin = () => ({
    fecha_termino: $('f-fecha-termino').value, causal: $('f-causal').value, aviso_dado: $('f-aviso-dado').value === '1',
    feriado_pendiente: $('f-feriado-pendiente').value.trim() || '0', festivos: +$('f-festivos').value || 0,
    base_172: +V.pesos($('f-base-172').value) || 0, remuneraciones_pendientes: +V.pesos($('f-remuneraciones-pendientes').value) || 0,
    descuento_afc: +V.pesos($('f-descuento-afc').value) || 0, otros_descuentos: +V.pesos($('f-otros-descuentos').value) || 0,
  });
  function errorFin(x) {
    const c = x.campo && $(idCampo(x.campo));
    if (c) { V.marcar(c, x.message); c.focus(); $('err-fin').textContent = 'Hay datos por corregir: están marcados en rojo.'; }
    else $('err-fin').textContent = x.message;
  }
  $('f-fin').addEventListener('submit', async e => {
    e.preventDefault(); $('err-fin').textContent = '';
    if (!finTrab || !V.finiquito(finTrab.fecha_ingreso)) { $('err-fin').textContent = 'Hay datos por corregir: están marcados en rojo.'; return; }
    try {
      const r = await (await api('/api/remuneraciones/trabajadores/' + finTrab.id + '/finiquito', json('POST', datosFin()))).json();
      $('fin-total').textContent = clp(r.total);
      const filas = [['Años de servicio', r.indemnizacion_anios], ['Aviso previo', r.aviso_previo], ['Obra o faena', r.indemnizacion_obra],
        ['Vacaciones (feriado)', r.feriado], ['Sueldo pendiente', r.remuneraciones_pendientes],
        ['Descuento AFC', -r.descuento_afc], ['Otros descuentos', -r.otros_descuentos]].filter(x => x[1]);
      $('fin-dl').replaceChildren(...filas.flatMap(([k, v]) => [el('dt', { textContent: k }), el('dd', { textContent: clp(v) })]));
      $('fin-detalle').replaceChildren(...r.detalle.map(x => el('li', { textContent: x })));
      $('fin-res').hidden = false; $('fin-res').scrollIntoView({ block: 'start', behavior: 'smooth' });
    } catch (x) { errorFin(x); }
  });
  document.querySelectorAll('[data-fin-doc]').forEach(b => b.addEventListener('click', async () => {
    $('err-fin').textContent = ''; b.disabled = true;
    try { await descargar(await api('/api/remuneraciones/trabajadores/' + finTrab.id + '/finiquito/documento?formato=' + b.dataset.finDoc, json('POST', datosFin())), 'finiquito.' + b.dataset.finDoc); }
    catch (x) { errorFin(x); } finally { b.disabled = false; }
  }));

  // ---------- representante legal y domicilio (para contratos y finiquitos) ----------
  async function cargarEmpleador() {
    const d = await (await api('/api/remuneraciones/empleador')).json();
    ['domicilio', 'representante_nombre', 'representante_rut', 'email'].forEach(k => { $(idCampo('emp_' + k)).value = d[k] || ''; });
  }
  $('f-empleador').addEventListener('submit', async e => {
    e.preventDefault(); $('err-empleador').textContent = ''; $('ok-empleador').textContent = '';
    if (!V.empleador()) { $('err-empleador').textContent = 'Hay datos por corregir: están marcados en rojo.'; return; }
    try {
      await api('/api/remuneraciones/empleador', json('PUT', { domicilio: $('emp-domicilio').value.trim(), representante_nombre: $('emp-representante-nombre').value.trim(),
        representante_rut: $('emp-representante-rut').value.trim(), email: $('emp-email').value.trim() }));
      $('ok-empleador').textContent = 'Guardado ✓';
    } catch (x) {
      const c = x.campo && $(idCampo(x.campo)); if (c) V.marcar(c, x.message);
      $('err-empleador').textContent = x.message;
    }
  });

  // ---------- datos del empleador ----------
  function verMutual() { document.querySelectorAll('[data-mutual]').forEach(x => { x.hidden = $('c-mutual').value === '00'; }); }
  $('c-mutual').addEventListener('change', verMutual);
  async function cargarConfig() {
    const c = await (await api('/api/remuneraciones/config')).json();
    $('c-mutual').value = c.mutual; $('c-ccaf').value = c.ccaf;
    $('c-tasa-mutual').value = c.tasa_mutual ? String(c.tasa_mutual).replace('.', ',') : '';
    $('c-sucursal-mutual').value = c.sucursal_mutual || '0';
    verMutual(); verCredito();
  }
  $('f-remu-config').addEventListener('submit', async e => {
    e.preventDefault(); $('err-config').textContent = ''; $('ok-config').textContent = '';
    const tasa = +$('c-tasa-mutual').value.replace(',', '.') || null;
    try {
      await api('/api/remuneraciones/config', json('PUT', { mutual: $('c-mutual').value, ccaf: $('c-ccaf').value, tasa_mutual: tasa,
        sucursal_mutual: $('c-sucursal-mutual').value.trim() || '0' }));
      $('ok-config').textContent = 'Guardado ✓'; verCredito();
      if (filas.some(f => f.liquidacion)) $('err-mes').textContent = 'Vuelve a calcular los sueldos para aplicar el cambio.';
    } catch (x) {
      const campo = x.campo && $('c-' + x.campo.replace(/_/g, '-'));
      if (campo) V.marcar(campo, x.message);
      $('err-config').textContent = x.message;
    }
  });

  // ---------- conexión con Mi IVA ----------
  document.addEventListener('miva:panel', async () => {
    try {
      await cargarOpciones(); aplicarPausa();
      await Promise.all([cargarTrabajadores(), cargarConfig(), cargarEmpleador()]);
      cerrarFicha(); $('f-fin').hidden = true; await cargarMes();
    }
    catch (x) { $('err-mes').textContent = x.message; }
  });
  document.addEventListener('miva:salir', () => {
    trabajadores = []; filas = [];
    $('remu-lista').replaceChildren(); $('remu-mes').replaceChildren(); $('r-detalle').replaceChildren();
    $('remu-res').hidden = true; cerrarFicha(); $('f-fin').hidden = true; finTrab = null;
    $('f-empleador').reset(); $('fin-detalle').replaceChildren();
    ['ok-trab', 'ok-mes', 'ok-previred'].forEach(id => { $(id).hidden = true; });
  });
})();
