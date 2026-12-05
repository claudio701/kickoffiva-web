/* KickoffIVA: contador de firmas, formulario de la petición, diagnóstico, calculadora y aviso de cookies.
   Sin dependencias. Cada bloque revisa si su sección existe en la página. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const clp = n => '$' + Math.round(n).toLocaleString('es-CL');
  const WA = 'https://wa.me/56990014371?text=';

  // ---------- contador de la campaña (solo firmas confirmadas) ----------
  const HITOS = [1000, 5000, 10000, 25000, 50000];
  const contadores = [...document.querySelectorAll('[data-contador]')];
  let actual = null;
  function pintar(n, hoy) {
    const meta = HITOS.find(h => h > n) || HITOS[HITOS.length - 1];
    const previa = [0, ...HITOS].filter(h => h <= n).pop() || 0;
    const desde = actual == null ? n : actual; actual = n;
    contadores.forEach(c => {
      const big = c.querySelector('[data-total]'), barra = c.querySelector('[data-barra]');
      const t0 = performance.now();
      const paso = t => {
        const k = Math.min(1, (t - t0) / 1000);
        big.textContent = Math.round(desde + (n - desde) * (1 - Math.pow(1 - k, 3))).toLocaleString('es-CL');
        if (k < 1) requestAnimationFrame(paso);
      };
      requestAnimationFrame(paso);
      barra.style.width = Math.min(100, (n - previa) / (meta - previa) * 100) + '%';
      const pb = barra.parentElement; pb.setAttribute('aria-valuenow', n); pb.setAttribute('aria-valuemax', meta);
      c.querySelector('[data-meta]').textContent = 'Próxima meta: ' + meta.toLocaleString('es-CL');
      if (hoy != null) c.querySelector('[data-hoy]').textContent = 'Hoy: +' + (+hoy).toLocaleString('es-CL');
    });
  }
  if (contadores.length) {
    const inicial = +contadores[0].querySelector('[data-total]').textContent.replace(/\D/g, '') || 0;
    pintar(inicial, null);
    const refrescar = () => fetch('/api/firmas/total').then(r => r.json()).then(d => pintar(+d.total || 0, +d.hoy || 0)).catch(() => {});
    setInterval(() => { if (!document.hidden) refrescar(); }, 60000);
  }

  // ---------- formulario de la petición ----------
  const form = $('firma-form');
  if (form) {
    const rutLimpio = raw => raw.replace(/[^0-9kK]/g, '').toUpperCase();
    const rutValido = raw => {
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
    // al corregir un dato marcado en rojo, el rojo se va apenas queda bien
    for (const [id, regla] of Object.entries(reglas)) {
      const el = $(id);
      el.addEventListener(el.tagName === 'SELECT' ? 'change' : 'input', () => {
        if (el.getAttribute('aria-invalid') !== 'true') return;
        const r = regla(el.value);
        if (r === true) { el.setAttribute('aria-invalid', 'false'); el.parentElement.querySelector('.err').textContent = ''; }
      });
    }
    function validar() {
      let ok = true, primero = null;
      for (const [id, regla] of Object.entries(reglas)) {
        const el = $(id), r = regla(el.value), err = el.parentElement.querySelector('.err');
        el.setAttribute('aria-invalid', r !== true);
        err.textContent = r === true ? '' : r;
        if (r !== true) { ok = false; primero = primero || el; }
      }
      const faltan = !form.adhesion.checked || !form.privacidad.checked;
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
      if (form.empresa_web.value) return;
      if (!validar()) return;
      const btn = form.querySelector('button[type=submit]');
      btn.disabled = true; btn.textContent = 'Enviando…';
      const datos = {
        nombre: form.nombre.value.trim(), rut: fmtRut(form.rut.value), region: form.region.value, email: form.email.value.trim(),
        adhesion: form.adhesion.checked, privacidad: form.privacidad.checked,
        revisar_caso: form.revisar_caso.checked, noticias: form.noticias.checked,
        ref: new URLSearchParams(location.search).get('ref') || '', empresa_web: ''
      };
      try {
        const r = await fetch('/api/firmas', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(datos) });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) {
          btn.disabled = false; btn.textContent = 'Firmar la petición';
          const det = Array.isArray(d.detail) ? 'Revisa los datos del formulario.' : d.detail;
          errChk.textContent = d.error || det || 'No pudimos registrar tu firma. Intenta de nuevo en unos minutos.';
          return;
        }
        if (d.total != null && contadores.length) pintar(+d.total, d.hoy);
        mostrarOk();
      } catch (err) {
        btn.disabled = false; btn.textContent = 'Firmar la petición';
        errChk.textContent = 'No pudimos registrar tu firma. Revisa tu conexión e intenta de nuevo.';
      }
    });
    const estado = new URLSearchParams(location.search).get('estado');
    if (estado === 'confirmada') mostrarOk('Firma confirmada', 'Ya cuentas. Gracias.', 'Tu firma ya suma en el contador. Ahora ayúdanos a llegar a 50.000:');
    else if (estado === 'invalida') mostrarOk('Enlace vencido', 'Ese enlace ya se usó o venció.', 'Si ya confirmaste, tu firma está contada. Si no, vuelve a firmar y te enviamos un correo nuevo.');
  }

  // ---------- diagnóstico ----------
  const resultado = $('resultado');
  if (resultado) {
    const CASOS = {
      anotacion: { u: 3, t: 'Anotación en el SII', law: 'Art. 8º bis N° 4 a) y N° 11: actuación fundada y derecho a presentar antecedentes', d: 'Revisamos la causa de la anotación, preparamos los antecedentes y la gestionamos hasta levantarla.', p: 'Desde $500.000 · garantía: 10 días hábiles o te devolvemos el 50% del fee', url: '/servicios/levantamiento-anotaciones/' },
      multa: { u: 2, t: 'Multa injusta', law: 'Art. 8º bis N° 19 y N° 11: presunción de buena fe y derecho a reclamar', d: 'Pedimos la rebaja o condonación con argumentos tributarios, no con plantillas. Los plazos para reclamar son cortos: conviene revisarlo hoy.', p: '$189.000', url: '/servicios/rebaja-multas/' },
      f29: { u: 2, t: 'F29 atrasados', law: 'Art. 97 N° 2: la multa sube con cada mes de atraso', d: 'Declaramos todos los meses pendientes y te dejamos en regla. Cada mes que pasa, la multa aumenta.', p: '$129.000', url: '/servicios/regularizacion-f29/' },
      tesoreria: { u: 2, t: 'Deuda con Tesorería', law: 'Art. 192: convenios de pago en cuotas', d: 'Negociamos el convenio y las cuotas por ti.', p: '$249.000', url: '/servicios/convenio-tesoreria/' },
      devolucion: { u: 1, t: 'Devolución retenida', law: 'Art. 8º bis N° 3: devoluciones completas, oportunas y reajustadas', d: 'Revisamos por qué está detenida y exigimos la devolución con los antecedentes correctos.', p: 'Cotización en 24 h hábiles' },
      fiscalizacion: { u: 3, t: 'Citación o notificación del SII', law: 'Art. 8º bis N° 4: información clara y plazos', d: 'Un tributarista lee la notificación, calcula tus plazos y prepara la respuesta antes de que venzan.', p: 'Incluido en el Plan a Todo Evento · o cotización en 24 h hábiles' },
      facturas: { u: 3, t: 'Restricción para emitir facturas', law: 'Art. 8º bis N° 14: no afectar tu actividad salvo casos legales, con aviso previo de las razones', d: 'Identificamos la causa de la restricción y gestionamos el alzamiento para que vuelvas a facturar.', p: 'Cotización en 24 h hábiles' }
    };
    const NIVEL = [null,
      { c: '#3DDC84', t: 'Urgencia baja: hay tiempo para ordenarlo bien.' },
      { c: '#FFD400', t: 'Urgencia media: conviene actuar esta semana.' },
      { c: '#FF4D4D', t: 'Urgencia alta: hay plazos corriendo. Escríbenos hoy.' }];
    const cajas = [...document.querySelectorAll('.sym input')];
    const el = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt) e.textContent = txt; return e; };
    const render = () => {
      const sel = cajas.filter(b => b.checked).map(b => CASOS[b.value]);
      resultado.replaceChildren();
      if (!sel.length) { const v = el('div', 'empty'); v.append(el('p', '', 'Marca algo. Tranquilo: por esto no te vamos a multar.')); resultado.append(v); return; }
      const n = NIVEL[Math.max(...sel.map(s => s.u))];
      const urg = el('div', 'urg'), dot = el('span', 'urg-dot'); dot.style.background = n.c; urg.append(dot, el('b', '', n.t)); resultado.append(urg);
      sel.forEach(s => {
        const c = el('div', 'case'); c.append(el('h4', '', s.t), el('p', 'law', s.law), el('p', 'do', s.d), el('p', 'price', s.p));
        if (s.url) { const a = el('a', '', 'Ver el servicio →'); a.href = s.url; a.style.color = 'var(--arrow)'; c.append(a); }
        resultado.append(c);
      });
      const msg = 'Hola, hice el diagnóstico en la web. Mi situación: ' + sel.map(s => s.t).join(', ') + '. Quiero que revisen mi caso.';
      const a = el('a', 'btn btn-primary', 'Enviar mi diagnóstico por WhatsApp →'); a.href = WA + encodeURIComponent(msg); a.rel = 'noopener';
      resultado.append(a);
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
      $('calc-wa').href = WA + encodeURIComponent('Hola, usé la calculadora: el atraso me cuesta aprox. ' + clp(total) + '. Quiero rebajarlo.');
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

  // ---------- menú del celular ----------
  const bMenu = document.querySelector('[data-menu]'), menu = $('menu-movil');
  if (bMenu && menu) {
    bMenu.addEventListener('click', () => {
      const abrir = menu.hidden;
      menu.hidden = !abrir;
      bMenu.setAttribute('aria-expanded', abrir);
      bMenu.textContent = abrir ? '✕ Cerrar' : '☰ Menú';
    });
    menu.addEventListener('click', e => { if (e.target.closest('a')) { menu.hidden = true; bMenu.setAttribute('aria-expanded', false); bMenu.textContent = '☰ Menú'; } });
  }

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

  // ---------- botones que abren el chat de Kidzalito ----------
  document.querySelectorAll('[data-abrir-kidzalito]').forEach(b => b.addEventListener('click', () => {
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
