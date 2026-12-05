/* KickoffIVA: formulario de la petición (voluntaria), diagnóstico, calculadora, menú, app en el teléfono y aviso de cookies.
   Sin dependencias. Cada bloque revisa si su sección existe en la página. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const clp = n => '$' + Math.round(n).toLocaleString('es-CL');
  const WA = 'https://wa.me/56990014371?text=';

  // ---------- formulario de la petición ----------
  const form = $('firma-form');
  if (form) {
    const rutLimpio = raw => raw.replace(/[^0-9kK]/g, '').toUpperCase();
    // misma regla que en Mi IVA y la revisión gratis: se usa KickoffValidar (validar.js) si ya cargó; si no, la copia local
    const rutValido = raw => (window.KickoffValidar && window.KickoffValidar.rutValido ? window.KickoffValidar.rutValido(raw) : rutValidoLocal(raw));
    const rutValidoLocal = raw => {
      const s = rutLimpio(raw);
      if (s.length < 7 || s.length > 9 || /K/.test(s.slice(0, -1))) return false;
      const cuerpo = s.slice(0, -1), dv = s.slice(-1);
      let suma = 0, mul = 2;
      for (let i = cuerpo.length - 1; i >= 0; i--) { suma += +cuerpo[i] * mul; mul = mul === 7 ? 2 : mul + 1; }
      const r = 11 - (suma % 11);
      return dv === (r === 11 ? '0' : r === 10 ? 'K' : String(r));
    };
    const fmtRut = raw => {
      const s = rutLimpio(raw);
      return s.length < 2 ? s : s.slice(0, -1).replace(/\B(?=(\d{3})+(?!\d))/g, '.') + '-' + s.slice(-1);
    };
    const rut = $('f-rut');
    rut.addEventListener('blur', () => { rut.value = fmtRut(rut.value); });
    const reglas = {
      'f-nombre': v => { const s = v.trim().replace(/\s+/g, ' '); return (s.split(' ').length >= 2 && s.length <= 120 && /^[\p{L}' .-]+$/u.test(s)) || 'Escribe tu nombre y apellido (solo letras).'; },
      'f-rut': v => rutValido(v) || 'Revisa tu RUT: el dígito verificador no coincide.',
      'f-region': v => !!v || 'Elige tu región.',
      'f-email': v => /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(v.trim()) || 'Revisa tu correo.'
    };
    const errChk = $('err-chk');
    // marca una casilla (r: true si está bien, o el mensaje). El mensaje queda enlazado a la casilla con
    // aria-describedby: el lector de pantalla lo lee junto con «no válido» cuando llega el foco
    function marcar(el, r) {
      const err = el.parentElement.querySelector('.err');
      if (!err.id) err.id = el.id + '-msj';  // no choca con el «f-rut-err» que crea validar.js
      el.setAttribute('aria-invalid', r !== true);
      err.textContent = r === true ? '' : r;
      if (r === true) el.removeAttribute('aria-describedby'); else el.setAttribute('aria-describedby', err.id);
    }
    // al corregir un dato marcado en rojo, el rojo se va apenas queda bien
    for (const [id, regla] of Object.entries(reglas)) {
      const el = $(id);
      el.addEventListener(el.tagName === 'SELECT' ? 'change' : 'input', () => {
        if (el.getAttribute('aria-invalid') !== 'true') return;
        if (regla(el.value) === true) marcar(el, true);
      });
    }
    for (const nombre of ['adhesion', 'privacidad']) {
      form[nombre].addEventListener('change', () => {
        const c = form[nombre]; if (!c.checked) return;
        c.closest('.chk').classList.remove('chk-error'); c.setAttribute('aria-invalid', 'false');
        if (form.adhesion.checked && form.privacidad.checked) errChk.textContent = '';
      });
    }
    function validar() {
      let ok = true, primero = null;
      for (const [id, regla] of Object.entries(reglas)) {
        const el = $(id), r = regla(el.value);
        marcar(el, r);
        if (r !== true) { ok = false; primero = primero || el; }
      }
      const faltan = !form.adhesion.checked || !form.privacidad.checked;
      // las casillas obligatorias sin marcar quedan con el mismo contorno rojo que en los otros formularios
      for (const nombre of ['adhesion', 'privacidad']) {
        const c = form[nombre], mal = !c.checked;
        c.closest('.chk').classList.toggle('chk-error', mal); c.setAttribute('aria-invalid', mal);
      }
      errChk.textContent = faltan ? 'Para firmar debes aceptar la adhesión y la política de privacidad.' : '';
      if (faltan) ok = false;
      if (primero) primero.focus();
      return ok;
    }
    function mostrarOk(eyebrow, titulo, texto) {
      $('firma-campos').hidden = true; $('firma-ok').hidden = false;
      if (eyebrow) $('ok-eyebrow').textContent = eyebrow;
      if (titulo) $('ok-titulo').textContent = titulo;
      if (texto) $('ok-texto').textContent = texto;
      $('ok-titulo').setAttribute('tabindex', '-1'); $('ok-titulo').focus();
    }
    form.addEventListener('submit', async e => {
      e.preventDefault();
      if (!validar()) return;
      const btn = form.querySelector('button[type=submit]');
      btn.disabled = true; btn.textContent = 'Enviando…';
      // el campo trampa (oculto) viaja tal como esté: aquí no se descarta nada en silencio; si algo lo llenó, decide el servidor
      const trampa = form.elements.comentario;
      const datos = {
        nombre: form.nombre.value.trim(), rut: fmtRut(form.rut.value), region: form.region.value, email: form.email.value.trim(),
        adhesion: form.adhesion.checked, privacidad: form.privacidad.checked,
        revisar_caso: form.revisar_caso.checked, noticias: form.noticias.checked,
        ref: new URLSearchParams(location.search).get('ref') || '', comentario: trampa ? trampa.value : ''
      };
      try {
        const r = await fetch('/api/firmas', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(datos) });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) {
          btn.disabled = false; btn.textContent = 'Firmar la petición';
          // el servidor rechazó una casilla (422 con el mismo mensaje que la regla de esa casilla): se marca ahí
          const casilla = r.status === 422 && d.error ? Object.keys(reglas).find(id => reglas[id]('') === d.error) : null;
          if (casilla) { marcar($(casilla), d.error); errChk.textContent = ''; $(casilla).focus(); return; }
          const det = Array.isArray(d.detail) ? 'Revisa los datos del formulario.' : d.detail;
          errChk.textContent = d.error || det || 'No pudimos registrar tu firma. Intenta de nuevo en unos minutos.';
          return;
        }
        mostrarOk();
        // solo tras firmar (201), nunca con ?estado=confirmada: a quien no le llega el correo le queda a quién escribir
        // (la página trae el párrafo oculto; si faltara, la firma igual se da por registrada)
        const ayuda = $('ok-ayuda'); if (ayuda) ayuda.hidden = false;
      } catch (err) {
        btn.disabled = false; btn.textContent = 'Firmar la petición';
        errChk.textContent = 'No pudimos registrar tu firma. Revisa tu conexión e intenta de nuevo.';
      }
    });
    const params = new URLSearchParams(location.search);
    const estado = params.get('estado');
    if (params.has('estado')) {
      // El resultado no se queda en la dirección: ni la analítica (que arranca más abajo, en este mismo guion) ni la
      // procedencia de la página siguiente lo ven, y recargar o volver atrás no repite el aviso. Se conservan el
      // resto de los parámetros y el #.
      params.delete('estado');
      const q = params.toString();
      try { history.replaceState(null, '', location.pathname + (q ? '?' + q : '') + location.hash); } catch (e) {}
    }
    if (estado === 'confirmada') mostrarOk('Firma confirmada', 'Ya cuentas. Gracias.', 'Tu firma quedó registrada. Ahora ayúdanos a llegar a 50.000:');
    else if (estado === 'invalida') {
      // El formulario queda a la vista para volver a firmar: el aviso va arriba de los campos, no en la caja de
      // «firma-ok» (que esconde el formulario y no deja cómo volver a él)
      const aviso = document.createElement('div');
      aviso.className = 'firma-aviso'; aviso.id = 'firma-aviso'; aviso.setAttribute('role', 'alert'); aviso.tabIndex = -1;
      const ceja = document.createElement('p'); ceja.className = 'eyebrow'; ceja.textContent = 'Enlace no válido';
      const titulo = document.createElement('p'); titulo.className = 'firma-aviso-titulo'; titulo.textContent = 'Ese enlace ya no sirve.';
      const texto = document.createElement('p');
      texto.textContent = 'Si ya confirmaste, tu firma está contada. Si no, vuelve a firmar con el mismo correo y te enviamos un enlace nuevo.';
      aviso.append(ceja, titulo, texto);
      $('firma-campos').prepend(aviso);
      aviso.focus();
    }
  }
  // ---------- diagnóstico ----------
  const resultado = $('resultado');
  if (resultado) {
    const CASOS = {
      anotacion: { u: 3, t: 'Anotación en el SII', law: 'Art. 8º bis del Código Tributario: tienes derecho a que se presuma tu buena fe y a presentar antecedentes.', d: 'Revisamos la causa de la anotación, preparamos los antecedentes y gestionamos su levantamiento. Si no se completa en 10 días hábiles desde tu entrega completa de antecedentes, devolvemos el 50% de lo pagado (cláusula 3 de los términos).', p: 'Levantamiento de anotación, desde $500.000, IVA incluido', url: '/servicios/levantamiento-anotaciones/' },
      multa: { u: 2, t: 'Multa que creo injusta', law: 'Art. 8º bis del Código Tributario: tienes derecho a que se presuma tu buena fe y a reclamar.', d: 'Preparamos y presentamos la solicitud de rebaja o condonación con argumentos tributarios. La decisión es del SII y no podemos asegurar el resultado. Los plazos para reclamar son limitados: revisa la fecha de tu notificación.', p: 'Rebaja de multa, $189.000, IVA incluido', url: '/servicios/rebaja-multas/' },
      f29: { u: 2, t: 'F29 sin declarar o atrasados', law: 'Art. 97 N° 2: la multa aumenta con cada mes de atraso.', d: 'Preparamos y declaramos los F29 pendientes con los antecedentes que nos entregues. Cada mes de atraso la multa aumenta.', p: 'Regularización de F29, $129.000, IVA incluido', url: '/servicios/regularizacion-f29/' },
      tesoreria: { u: 2, t: 'Deuda con Tesorería', law: 'Art. 192: existen convenios de pago en cuotas.', d: 'Solicitamos y tramitamos el convenio de pago ante Tesorería por ti. Tesorería define las cuotas y condiciones según tu caso.', p: 'Convenio con Tesorería, $249.000, IVA incluido', url: '/servicios/convenio-tesoreria/' },
      devolucion: { u: 1, t: 'Devolución retenida', law: 'Art. 8º bis del Código Tributario: derecho a devoluciones oportunas, con reajuste, en los casos que la ley establece.', d: 'Cada devolución retenida se revisa aparte.', p: 'No tenemos precio cerrado para esto. Regístrate para pedir la revisión gratis, o escríbenos por WhatsApp con tu RUT y cuéntanos qué te llegó, y te cotizamos. Si adjuntas una captura del correo del SII, tapa los datos de otras personas.' },
      fiscalizacion: { u: 3, t: 'Citación o notificación del SII', law: 'Art. 8º bis del Código Tributario: derecho a información clara sobre tus plazos.', d: 'Una citación o notificación tiene fechas: revisa las del correo o aviso del SII y escríbenos apenas puedas. Revisamos la notificación, identificamos los plazos que corren y, si nos encargas el caso, preparamos la respuesta.', p: 'No tenemos precio cerrado para esto. Regístrate para pedir la revisión gratis, o escríbenos por WhatsApp con tu RUT y cuéntanos qué te llegó, y te cotizamos. Si adjuntas una captura del correo del SII, tapa los datos de otras personas.' },
      facturas: { u: 3, t: 'No puedo emitir facturas (timbraje restringido)', law: 'Art. 8º bis del Código Tributario: las actuaciones del SII no deben afectar tu actividad, salvo los casos que la ley permite.', d: 'Depende del motivo de la restricción. Identificamos la causa y gestionamos su alzamiento ante el SII. El SII decide si la levanta y cuándo.', p: 'No tenemos precio cerrado para esto. Regístrate para pedir la revisión gratis, o escríbenos por WhatsApp con tu RUT y cuéntanos qué te llegó, y te cotizamos. Si adjuntas una captura del correo del SII, tapa los datos de otras personas.' }
    };
    const NIVEL = [null,
      { c: '#3DDC84', t: 'Urgencia baja: hay tiempo para ordenarlo bien.' },
      { c: '#FFD400', t: 'Urgencia media: conviene actuar esta semana.' },
      { c: '#FF4D4D', t: 'Urgencia alta: puede haber plazos corriendo. Revisa las fechas del correo o la notificación del SII.' }];
    const cajas = [...document.querySelectorAll('.sym input')];
    const el = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt) e.textContent = txt; return e; };
    const VACIO = resultado.querySelector('.empty').cloneNode(true);  // lo que se ve antes de marcar algo
    const render = () => {
      const sel = cajas.filter(b => b.checked).map(b => CASOS[b.value]);
      resultado.replaceChildren();
      if (!sel.length) { resultado.append(VACIO.cloneNode(true)); return; }
      const n = NIVEL[Math.max(...sel.map(s => s.u))];
      const urg = el('div', 'urg'), dot = el('span', 'urg-dot'); dot.style.background = n.c; urg.append(dot, el('b', '', n.t)); resultado.append(urg);
      sel.forEach(s => {
        const c = el('div', 'case'); c.append(el('h4', '', s.t), el('p', 'law', s.law), el('p', 'do', s.d), el('p', 'price', s.p));
        if (s.url) { const a = el('a', '', 'Ver el servicio'); a.href = s.url; a.style.color = 'var(--arrow)'; c.append(a); }
        resultado.append(c);
      });
      const msg = 'Hola, hice el diagnóstico en la web. Mi situación: ' + sel.map(s => s.t).join(', ') + '. Quiero que revisen mi caso.';
      // 03-12-2026: el camino principal es la revisión gratis (con registro); el WhatsApp con la selección queda como secundario
      const rev = el('a', 'btn btn-primary', 'Quiero mi revisión gratis'); rev.href = '/revision-gratis';
      const a = el('a', 'btn btn-ghost', 'Enviar mi diagnóstico por WhatsApp'); a.href = WA + encodeURIComponent(msg); a.rel = 'noopener';
      resultado.append(rev, a);
    };
    cajas.forEach(b => b.addEventListener('change', render));
  }

  // ---------- calculadora (misma fórmula que kiko/calculos.py) ----------
  if ($('iva')) {
    let modo = 'no_pague';
    const multaPct = m => modo === 'no_pague' ? Math.min(30, 10 + 2 * m) : (m <= 5 ? 10 : Math.min(30, 10 + 2 * (m - 5)));
    const calc = () => {
      const iva = +$('iva').value, m = +$('meses').value, tasa = +$('tasa').value;
      const pct = multaPct(m), multa = iva * pct / 100, interes = iva * (tasa / 100) * (m * 30 / 360), total = multa + interes;
      $('o-iva').textContent = clp(iva); $('iva').setAttribute('aria-valuetext', clp(iva));
      const mt = m + (m === 1 ? ' mes' : ' meses'); $('o-meses').textContent = mt; $('meses').setAttribute('aria-valuetext', mt);
      const tt = tasa.toLocaleString('es-CL') + '%'; $('o-tasa').textContent = tt; $('tasa').setAttribute('aria-valuetext', tt);
      $('l-multa').textContent = 'Multa (' + pct + '% del impuesto)';
      $('multa').textContent = clp(multa); $('interes').textContent = clp(interes);
      $('recargo').textContent = clp(total); $('total').textContent = clp(total);
      $('regla').textContent = modo === 'no_pague'
        ? 'Regla aplicada: art. 97 N° 11, retardo en enterar impuestos (10% más 2% por cada mes o fracción, tope 30%).'
        : 'Regla aplicada: art. 97 N° 2, retardo en declarar (10% hasta 5 meses; luego 2% más por cada mes o fracción, tope 30%).';
      $('calc-wa').href = WA + encodeURIComponent('Hola, usé la calculadora: el atraso me cuesta aprox. ' + clp(total) + '. Quiero que revisen mi caso.');
    };
    // solo los botones de modo de la calculadora (las pestañas de Mi IVA también son .seg)
    const modos = document.querySelectorAll('.seg button[data-modo]');
    modos.forEach(b => b.addEventListener('click', () => {
      modo = b.dataset.modo;
      modos.forEach(x => x.setAttribute('aria-pressed', x === b));
      calc();
    }));
    ['iva', 'meses', 'tasa'].forEach(id => $(id).addEventListener('input', calc));
    calc();
  }

  // ---------- menú (celular y escritorio) ----------
  const bMenu = document.querySelector('[data-menu]'), menu = $('menu-movil');
  if (bMenu && menu) {
    bMenu.addEventListener('click', () => {
      const abrir = menu.hidden;
      menu.hidden = !abrir;
      bMenu.setAttribute('aria-expanded', abrir);
      bMenu.textContent = abrir ? '✕ Cerrar' : '☰ Menú';
    });
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape' && !menu.hidden) {
        menu.hidden = true; bMenu.setAttribute('aria-expanded', false); bMenu.textContent = '☰ Menú'; bMenu.focus();
      }
    });
    // un toque fuera del menú y del botón también lo cierra
    document.addEventListener('pointerdown', e => {
      if (menu.hidden || menu.contains(e.target) || bMenu.contains(e.target)) return;
      menu.hidden = true; bMenu.setAttribute('aria-expanded', false); bMenu.textContent = '☰ Menú';
    });
    menu.addEventListener('click', e => { if (e.target.closest('a')) { menu.hidden = true; bMenu.setAttribute('aria-expanded', false); bMenu.textContent = '☰ Menú'; } });
  }

  // ---------- desplegable «Servicios» del encabezado (escritorio) ----------
  // Botón con aria-expanded; se abre con clic, Enter o Espacio; flecha abajo abre y entra al primer enlace;
  // flechas arriba/abajo recorren los enlaces; Escape cierra y devuelve el foco al botón; salir con Tab o tocar fuera cierra.
  document.querySelectorAll('[data-desplegable]').forEach(bDesp => {
    const lista = $(bDesp.getAttribute('aria-controls')), caja = bDesp.parentElement;
    if (!lista) return;
    const enlaces = () => Array.from(lista.querySelectorAll('a'));
    const poner = abrir => { lista.hidden = !abrir; bDesp.setAttribute('aria-expanded', abrir); };
    bDesp.addEventListener('click', () => poner(lista.hidden));
    bDesp.addEventListener('keydown', e => {
      if (e.key === 'ArrowDown') { e.preventDefault(); poner(true); enlaces()[0]?.focus(); }
    });
    lista.addEventListener('keydown', e => {
      const ls = enlaces(), i = ls.indexOf(document.activeElement);
      if (e.key === 'ArrowDown') { e.preventDefault(); ls[(i + 1) % ls.length].focus(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); ls[(i - 1 + ls.length) % ls.length].focus(); }
    });
    caja.addEventListener('keydown', e => {
      if (e.key === 'Escape' && !lista.hidden) { poner(false); bDesp.focus(); }
    });
    // solo cuando el foco se va con el teclado a otro elemento (un clic fuera lo cierra el pointerdown de abajo)
    caja.addEventListener('focusout', e => { if (e.relatedTarget && !caja.contains(e.relatedTarget)) poner(false); });
    document.addEventListener('pointerdown', e => { if (!lista.hidden && !caja.contains(e.target)) poner(false); });
    lista.addEventListener('click', e => { if (e.target.closest('a')) poner(false); });
  });

  // ---------- la app en el teléfono (PWA) ----------
  {  // bloque propio: sus nombres no chocan con los del aviso de cookies
  if ('serviceWorker' in navigator && (location.protocol === 'https:' || location.hostname === 'localhost')) {
    // dentro de un marco protegido el navegador lanza un error al tocar serviceWorker: que no corte el resto
    try { navigator.serviceWorker.register('/sw.js').catch(() => {}); } catch (e) { /* sin app instalable aquí */ }
  }
  const barra = $('instalar-barra'), ios = $('instalar-ios');
  const leer = k => { try { return localStorage.getItem(k); } catch (e) { return null; } };
  const guardar = (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} };
  const instalada = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  const esIOS = /iphone|ipad|ipod/i.test(navigator.userAgent) && !window.MSStream;
  let aviso = null;
  const mostrar = () => {
    document.querySelectorAll('[data-instalar]').forEach(b => { b.hidden = false; });
    if (barra && !leer('kio_instalar_no') && window.innerWidth < 900) barra.hidden = false;
  };
  if (!instalada) {
    window.addEventListener('beforeinstallprompt', e => { e.preventDefault(); aviso = e; mostrar(); });
    if (esIOS) mostrar();
  }
  document.addEventListener('click', async e => {
    const b = e.target.closest('[data-instalar]');
    if (b) {
      e.preventDefault();
      if (aviso) { aviso.prompt(); const r = await aviso.userChoice; aviso = null; if (r.outcome === 'accepted' && barra) barra.hidden = true; }
      else if (esIOS && ios) ios.hidden = false;
      return;
    }
    if (e.target.closest('[data-instalar-cerrar]')) {
      if (ios && !ios.hidden) ios.hidden = true;
      else if (barra) { barra.hidden = true; guardar('kio_instalar_no', '1'); }
    }
  });
  window.addEventListener('appinstalled', () => { if (barra) barra.hidden = true; });
  }

  // ---------- botones que abren el chat del asistente (data-abrir-kidzalito: nombre antiguo, se acepta igual) ----------
  document.querySelectorAll('[data-abrir-asistente],[data-abrir-kidzalito]').forEach(b => b.addEventListener('click', () => {
    const chat = document.querySelector('.kiko-btn');
    if (chat && !document.querySelector('.kiko-panel.abierto')) chat.click();
  }));

  // ---------- Google Analytics solo con consentimiento ----------
  const ga4 = document.body.dataset.ga4, aviso = $('cookies');
  if (ga4 && aviso) {
    const leer = () => { try { return localStorage.getItem('kio_cookies'); } catch (e) { return null; } };
    const guardar = v => { try { localStorage.setItem('kio_cookies', v); } catch (e) {} };
    const cargarGA = () => {
      if (window.gtag) return;
      const s = document.createElement('script'); s.async = true; s.src = 'https://www.googletagmanager.com/gtag/js?id=' + encodeURIComponent(ga4);
      document.head.append(s);
      window.dataLayer = window.dataLayer || [];
      window.gtag = function () { window.dataLayer.push(arguments); };
      window.gtag('js', new Date());
      window.gtag('config', ga4, { anonymize_ip: true });
    };
    const decision = leer();
    if (decision === 'si') cargarGA(); else if (decision !== 'no') aviso.hidden = false;
    aviso.addEventListener('click', e => {
      const b = e.target.closest('[data-cookies]'); if (!b) return;
      guardar(b.dataset.cookies); aviso.hidden = true;
      if (b.dataset.cookies === 'si') cargarGA();
    });
    document.querySelectorAll('[data-cookies-abrir]').forEach(a => a.addEventListener('click', e => { e.preventDefault(); aviso.hidden = false; }));
  }
})();
