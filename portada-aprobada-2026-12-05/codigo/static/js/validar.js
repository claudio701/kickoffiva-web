/* KickoffIVA: revisión de los formularios de cuenta y empresa, campo por campo.
   Cada dato malo queda marcado en rojo con su explicación debajo; no se envía nada hasta que todo esté bien.
   La usan mi-iva.js y la vista previa. El servidor vuelve a revisar todo (esto es solo para ayudar a la persona). */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const limpio = t => String(t || '').replace(/\s+/g, ' ').trim();
  const conLetras = t => /[a-záéíóúñü]/i.test(t);

  function rutValido(t) {
    const s = String(t).replace(/[^0-9kK]/g, '').toUpperCase();
    if (s.length < 2 || s.length > 9) return false;
    const cuerpo = s.slice(0, -1), dv = s.slice(-1);
    if (+cuerpo < 1000000) return false;
    let suma = 0, m = 2;
    for (let i = cuerpo.length - 1; i >= 0; i--) { suma += +cuerpo[i] * m; m = m === 7 ? 2 : m + 1; }
    const r = 11 - (suma % 11);
    return dv === (r === 11 ? '0' : r === 10 ? 'K' : String(r));
  }
  const celularValido = t => /^(\+?56)?9\d{8}$/.test(String(t).replace(/[\s().-]/g, ''));
  const correoValido = t => /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(limpio(t));

  // reglas: id del campo -> función que devuelve '' si está bien o el mensaje de error
  const reglasPersona = {
    'a-nombre': v => limpio(v).length >= 2 && conLetras(v) && !/\d/.test(v) ? '' : 'Escribe tu nombre (solo letras).',
    'a-email': v => correoValido(v) ? '' : 'Revisa tu correo (ej: nombre@gmail.com).',
    'a-pass': v => v.length >= 8 ? '' : 'La contraseña debe tener mínimo 8 caracteres.',
    'a-tel': v => !limpio(v) || celularValido(v) ? '' : 'Revisa tu WhatsApp: debe ser un celular chileno (ej: +56 9 1234 5678).',
  };
  const reglasEmpresa = p => ({
    [p + '-nombre-emp']: v => limpio(v).length >= 2 && conLetras(v) ? '' : 'Escribe el nombre o razón social de la empresa.',
    [p + '-rut']: v => rutValido(v) ? '' : 'Este RUT no existe: revisa los números y el dígito verificador (ej: 76.123.456-0).',
    [p + '-giro']: v => limpio(v).length >= 3 && conLetras(v) ? '' : 'Cuéntanos a qué se dedica la empresa (ej: venta de pan).',
    [p + '-comuna']: v => limpio(v).length >= 3 && conLetras(v) && !/\d/.test(v) ? '' : 'Escribe la comuna (solo letras, ej: Providencia).',
  });

  function marcar(el, mensaje) {
    const caja = el.closest('.f') || el.parentElement;
    let err = caja.querySelector(':scope > .err-campo');
    if (!err) {
      err = document.createElement('small');
      err.className = 'err err-campo'; err.id = el.id + '-err'; err.setAttribute('role', 'alert');
      el.insertAdjacentElement('afterend', err);
    }
    err.textContent = mensaje;
    el.setAttribute('aria-invalid', mensaje ? 'true' : 'false');
    if (mensaje) el.setAttribute('aria-describedby', err.id); else el.removeAttribute('aria-describedby');
  }

  function revisar(reglas) {
    let primero = null;
    for (const [id, regla] of Object.entries(reglas)) {
      const el = $(id);
      if (!el) continue;
      const m = regla(el.value);
      marcar(el, m);
      if (m && !primero) primero = el;
      // al corregir, el rojo se va apenas el dato queda bien
      if (!el.dataset.revisando) {
        el.dataset.revisando = '1';
        el.addEventListener('input', () => { if (el.getAttribute('aria-invalid') === 'true') marcar(el, regla(el.value)); });
      }
    }
    if (primero) { primero.focus({ preventScroll: true }); primero.scrollIntoView({ block: 'center', behavior: 'smooth' }); }
    return !primero;
  }

  // El RUT solo acepta números y K, y se escribe solo con puntos y guion: 789888484 -> 78.988.848-4
  function formatearRut(t) {
    let s = String(t).replace(/[^0-9kK]/g, '').toUpperCase().slice(0, 9);
    s = s.replace(/K(?=.)/g, '');  // la K solo puede ir al final
    if (s.length < 2) return s;
    const cuerpo = s.slice(0, -1).replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return cuerpo + '-' + s.slice(-1);
  }
  document.addEventListener('input', e => {
    const el = e.target;
    if (!(el instanceof HTMLInputElement) || !/-rut$/.test(el.id)) return;
    const sucio = /[^0-9kK.\-\s]/.test(el.value);
    const nuevo = formatearRut(el.value);
    if (nuevo !== el.value) { el.value = nuevo; el.setSelectionRange(nuevo.length, nuevo.length); }
    // si escribió letras u otros signos, se le explica por qué desaparecieron
    if (sucio) { marcar(el, 'El RUT solo lleva números y la K al final. Borramos lo demás: revisa que esté completo.'); el.dataset.sucio = '1'; }
    else if (el.dataset.sucio) { delete el.dataset.sucio; marcar(el, ''); }
  });

  // ---------- remuneraciones ----------
  // Montos en pesos: solo números, con puntos de miles mientras se escribe (800000 -> 800.000)
  const pesos = t => String(t || '').replace(/\D/g, '');
  document.addEventListener('input', e => {
    const el = e.target;
    if (!(el instanceof HTMLInputElement) || !el.classList.contains('pesos')) return;
    const n = pesos(el.value).replace(/^0+(?=\d)/, '').slice(0, 11);
    const nuevo = n ? (+n).toLocaleString('es-CL') : '';
    if (nuevo !== el.value) el.value = nuevo;
  });
  const fechaOk = v => /^\d{4}-\d{2}-\d{2}$/.test(v) && !isNaN(new Date(v + 'T12:00'));
  const nombreOk = v => limpio(v).length >= 2 && limpio(v).length <= 30 && /^[a-záéíóúñü' .-]+$/i.test(limpio(v)) && conLetras(v);
  const entre = (v, a, b) => /^\d+$/.test(String(v).trim()) && +v >= a && +v <= b;
  const clp = n => '$' + Math.round(n).toLocaleString('es-CL');

  /** Reglas de la ficha del trabajador (ids t-*). El servidor revisa lo mismo. */
  const reglasTrabajador = minimo => ({
    't-rut': v => rutValido(v) ? '' : 'Este RUT no existe: revisa los números y el dígito verificador (ej: 12.345.678-5).',
    't-nombres': v => nombreOk(v) ? '' : 'Escribe los nombres (solo letras).',
    't-apellido-paterno': v => nombreOk(v) ? '' : 'Escribe el primer apellido (solo letras).',
    't-apellido-materno': v => !limpio(v) || nombreOk(v) ? '' : 'Revisa el segundo apellido (solo letras).',
    't-sexo': v => v ? '' : 'Elige el sexo que figura en su carnet.',
    't-fecha-ingreso': v => fechaOk(v) ? '' : 'Escribe la fecha en que entró a trabajar.',
    't-fecha-termino': v => !v || (fechaOk(v) && v >= $('t-fecha-ingreso').value) ? '' : 'La fecha de término no puede ser anterior a la de ingreso.',
    't-contrato': v => v ? '' : 'Elige el tipo de contrato.',
    't-afp': v => v ? '' : 'Elige la AFP del trabajador.',
    't-salud': v => v ? '' : 'Elige Fonasa o la isapre del trabajador.',
    't-plan-moneda': v => $('t-salud').value === '07' || v ? '' : 'Elige si el plan de la isapre está en UF o en pesos.',
    't-plan-monto': v => {
      if ($('t-salud').value === '07') return '';
      const uf = $('t-plan-moneda').value === '2', n = +String(v).replace(/\./g, uf ? '.' : '').replace(',', '.');
      return n > 0 && (!uf || n <= 100) && (uf || Number.isInteger(n)) ? '' : 'Escribe el valor del plan: en UF con decimales (ej: 3,75) o en pesos.';
    },
    't-horas-semanales': v => !entre(v, 1, 45) ? 'Escribe las horas semanales del contrato (entre 1 y 45).'
      : $('t-jornada').value === '2' && +v > 30 ? 'La jornada parcial es de hasta 30 horas a la semana (art. 40 bis).' : '',
    't-fecha-nacimiento': v => !v || (fechaOk(v) && v < $('t-fecha-ingreso').value) ? '' : 'Revisa la fecha de nacimiento (debe ser anterior al ingreso).',
    't-email': v => !limpio(v) || correoValido(v) ? '' : 'Revisa el correo (ej: nombre@gmail.com).',
    't-sueldo-base': v => {
      const n = +pesos(v);
      if (!n) return 'Escribe el sueldo base mensual.';
      if (minimo && $('t-jornada').value === '1' && n < minimo) return 'Con jornada completa el sueldo base no puede ser menor al ingreso mínimo (' + clp(minimo) + ').';
      return '';
    },
    't-cargas-simples': v => entre(v || 0, 0, 13) ? '' : 'Cargas simples: entre 0 y 13.',
    't-cargas-maternales': v => entre(v || 0, 0, 1) ? '' : 'Cargas maternales: 0 o 1.',
    't-cargas-invalidas': v => entre(v || 0, 0, 1) ? '' : 'Cargas por invalidez: 0 o 1.',
    't-apv-regimen': v => !$('t-apv-institucion').value || v ? '' : 'Elige el régimen del APV: A o B (lo dice el contrato de ahorro).',
    't-apv-monto': v => !$('t-apv-institucion').value || +pesos(v) > 0 ? '' : 'Escribe cuánto ahorra al mes.',
  });
  const itemOk = v => limpio(v).length >= 2 && limpio(v).length <= 40 && /^[0-9a-záéíóúñü%°.,()\/ -]+$/i.test(limpio(v));

  /** Reglas de lo variable del mes de un trabajador (ids m-<id>-*). */
  const reglasMes = (id, periodo) => {
    const p = c => 'm-' + id + '-' + c, aus = () => ($(p('ausencia')) || {}).value;
    const ultimo = new Date(+periodo.slice(0, 4), +periodo.slice(5, 7), 0).getDate();
    const dentro = v => v >= periodo + '-01' && v <= periodo + '-' + String(ultimo).padStart(2, '0');
    // haberes y descuentos con nombre: si la fila tiene algo escrito, nombre y monto son obligatorios
    const items = {};
    document.querySelectorAll('[id^="' + p('haber-') + '"][id$="-nombre"], [id^="' + p('descuento-') + '"][id$="-nombre"]').forEach(n => {
      const base = n.id.slice(0, -'-nombre'.length), monto = () => ($(base + '-monto') || {}).value || '';
      const vacia = () => !limpio(n.value) && !pesos(monto());
      items[n.id] = v => vacia() || itemOk(v) ? '' : 'Escribe el nombre (hasta 40 letras).';
      items[base + '-monto'] = v => vacia() || +pesos(v) > 0 ? '' : 'Escribe el monto en pesos.';
    });
    return {
      ...items,
      [p('dias')]: v => !entre(v, 0, 30) ? 'Los días trabajados van de 0 a 30.'
        : +v === 0 && !aus() ? 'Si no trabajó ningún día, abajo indica el motivo.' : '',
      [p('horas-extra')]: v => { const n = +String(v || 0).replace(',', '.'); return n >= 0 && n <= 100 ? '' : 'Las horas extra van de 0 a 100.'; },
      [p('ausencia-desde')]: v => !aus() || (fechaOk(v) && dentro(v)) ? '' : 'Escribe desde qué día faltó (dentro del mes).',
      [p('ausencia-hasta')]: v => !aus() || (fechaOk(v) && v >= $(p('ausencia-desde')).value) ? '' : 'Escribe hasta qué día faltó.',
      [p('rima')]: v => aus() !== 'licencia' || +pesos(v) > 0 ? '' : 'Escribe el sueldo imponible del mes anterior a la licencia.',
    };
  };

  // ---------- revisión al salir de cada campo (blur) en «Crear cuenta» / «Ingresar» ----------
  // Mismas reglas y mismos mensajes que al enviar. Un campo que la persona no tocó y sigue vacío no se marca al pasar
  // por encima con Tab; eso queda para el botón.
  const modoAcceso = () => { const t = $('a-terminos'); return t && t.closest('.chk') && !t.closest('.chk').hidden ? 'registro' : 'login'; };
  const reglasAcceso = modo => modo === 'registro' ? { ...reglasPersona, ...reglasEmpresa('ae') }
    : { 'a-email': reglasPersona['a-email'], 'a-pass': v => v ? '' : 'Escribe tu contraseña.' };
  if ($('f-acceso')) {
    const todos = new Set([...Object.keys(reglasPersona), ...Object.keys(reglasEmpresa('ae'))]);
    todos.forEach(id => {
      const el = $(id);
      if (!el) return;
      el.addEventListener('input', () => { el.dataset.tocado = '1'; });
      el.addEventListener('blur', () => {
        const regla = reglasAcceso(modoAcceso())[id];
        if (!regla || (!el.dataset.tocado && !el.value)) return;
        marcar(el, regla(el.value));
      });
    });
  }

  // ---------- sesión: una sola consulta compartida (mi-iva.js y prescripcion.js) ----------
  // Sin sesión el servidor contesta 401 y el navegador lo anota en la consola; con una sola consulta queda una línea, no varias.
  let sesionEn = 0, sesionPromesa = null;
  /** Devuelve {user:…} o null. Dentro de 3 s se reutiliza la respuesta; con fresco = true se vuelve a preguntar (tras ingresar o salir). */
  function sesion(fresco) {
    if (!sesionPromesa || fresco || Date.now() - sesionEn > 3000) {
      sesionEn = Date.now();
      sesionPromesa = fetch('/api/auth/yo', { credentials: 'same-origin', cache: 'no-store' })
        .then(r => (r.ok ? r.json() : null)).then(d => (d && d.user ? d : null)).catch(() => null);
    }
    return sesionPromesa;
  }

  window.KickoffValidar = {
    sesion,
    rutValido,
    marcar,
    pesos,
    /** Revisa un conjunto de reglas {id: valor => '' | mensaje}; lo usa prescripcion.js. */
    campos: reglas => revisar(reglas),
    trabajador: minimo => revisar(reglasTrabajador(minimo)),
    mes: (id, periodo) => revisar(reglasMes(id, periodo)),
    /** Finiquito (ids f-*): ingreso = fecha de ingreso del trabajador. */
    finiquito: ingreso => revisar({
      'f-fecha-termino': v => fechaOk(v) && v >= ingreso ? '' : 'Escribe el último día trabajado (no antes del ingreso).',
      'f-causal': v => v ? '' : 'Elige por qué termina el contrato.',
      'f-feriado-pendiente': v => { const n = +String(v || 0).replace(',', '.'); return n >= 0 && n <= 200 ? '' : 'Días pendientes: entre 0 y 200.'; },
      'f-festivos': v => entre(v || 0, 0, 30) ? '' : 'Festivos: entre 0 y 30.',
    }),
    /** Representante legal y domicilio de la empresa (ids emp-*). */
    empleador: () => revisar({
      'emp-domicilio': v => limpio(v).length >= 5 ? '' : 'Escribe el domicilio de la empresa (calle, número y comuna).',
      'emp-representante-nombre': v => nombreOk(v.slice(0, 30)) && limpio(v).length >= 3 ? '' : 'Escribe el nombre del representante legal (solo letras).',
      'emp-representante-rut': v => rutValido(v) ? '' : 'Este RUT no existe: revisa los números y el dígito verificador.',
      'emp-email': v => !limpio(v) || correoValido(v) ? '' : 'Revisa el correo de la empresa.',
    }),
    /** modo 'registro' o 'login'. Devuelve true si todo está bien; si no, marca los campos malos. */
    acceso(modo) {
      const reglas = modo === 'registro' ? { ...reglasPersona, ...reglasEmpresa('ae') }
        : { 'a-email': reglasPersona['a-email'], 'a-pass': v => v ? '' : 'Escribe tu contraseña.' };
      const camposOk = revisar(reglas);
      const faltanTerminos = modo === 'registro' && !$('a-terminos').checked;
      const chk = $('a-terminos').closest('.chk');
      chk.classList.toggle('chk-error', faltanTerminos);
      $('a-terminos').setAttribute('aria-invalid', faltanTerminos ? 'true' : 'false');
      if (!$('a-terminos').dataset.revisando) {
        $('a-terminos').dataset.revisando = '1';
        $('a-terminos').addEventListener('change', () => { if ($('a-terminos').checked) { chk.classList.remove('chk-error'); $('a-terminos').setAttribute('aria-invalid', 'false'); } });
      }
      const avisos = [];
      if (!camposOk) avisos.push('Hay datos por corregir: están marcados en rojo.');
      if (faltanTerminos) avisos.push('Debes aceptar los Términos y la Política de Privacidad.');
      const err = $('err-acceso');
      if (err) err.textContent = avisos.join(' ');
      if (camposOk && faltanTerminos) $('a-terminos').focus();
      return camposOk && !faltanTerminos;
    },
    empresa(p) { return revisar(reglasEmpresa(p)); },
    /** Quita todos los rojos y avisos dentro de un contenedor (al cambiar de pestaña o salir). */
    limpiar(contenedor) {
      contenedor.querySelectorAll('[aria-invalid="true"]').forEach(x => x.setAttribute('aria-invalid', 'false'));
      contenedor.querySelectorAll('.err-campo, .err').forEach(x => { x.textContent = ''; });
      contenedor.querySelectorAll('.chk-error').forEach(x => x.classList.remove('chk-error'));
    },
    datosEmpresa: p => ({
      nombre: limpio($(p + '-nombre-emp').value), rut: limpio($(p + '-rut').value), giro: limpio($(p + '-giro').value),
      regimen: $(p + '-regimen').value, comuna: limpio($(p + '-comuna').value),
    }),
  };
})();
