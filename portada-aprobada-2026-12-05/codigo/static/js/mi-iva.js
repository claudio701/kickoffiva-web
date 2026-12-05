/* Mi IVA: acceso, empresa, carga del RCV, cierre, libros, PPM y clave del SII. La sesión va en cookie HttpOnly. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const clp = n => (n < 0 ? '-$' : '$') + Math.abs(Math.round(n)).toLocaleString('es-CL');
  const vistas = ['v-acceso', 'v-empresa', 'v-panel'];
  // al cambiar de pantalla se vuelve arriba (solo si de verdad cambia), para que la persona vea dónde quedó
  const ver = v => {
    const cambia = $(v).hidden; vistas.forEach(x => { $(x).hidden = x !== v; });
    // «¿Tu deuda ya prescribió?» se ve sin cuenta y cuando se llega por su enlace; dentro del panel no distrae
    const presc = $('prescripcion'); if (presc) presc.hidden = v !== 'v-acceso' && location.hash !== '#prescripcion';
    if (cambia) window.scrollTo(0, 0);
  };

  // En estas rutas un 401 no quiere decir «sesión cerrada»: el servidor responde 401 cuando lo que la persona escribió
  // no coincide (el código del SMS; la contraseña o la palabra ELIMINAR al borrar la cuenta). Ahí no se la saca de
  // su cuenta por un número mal tecleado: quien llama pregunta con sesionCerrada() si la sesión de verdad se cerró.
  const SIN_SALIR_POR_401 = ['/api/sii/verificacion-sms/confirmar', '/api/cuenta/eliminar'];
  async function api(ruta, opciones = {}) {
    let r;
    try { r = await fetch(ruta, { credentials: 'same-origin', ...opciones }); }
    catch (x) { throw new Error('No hay conexión. Revisa tu internet e inténtalo de nuevo.'); }
    if (r.status === 401 && !ruta.startsWith('/api/auth/') && !SIN_SALIR_POR_401.includes(ruta)) {
      // sesión vencida: se limpia todo, igual que al salir (lo escrito no debe pasar a la siguiente persona)
      if ($('v-acceso').hidden) dejarAcceso('Tu sesión se cerró por seguridad. Vuelve a ingresar.');
      throw new Error('Tu sesión se cerró por seguridad. Vuelve a ingresar.');
    }
    if (!r.ok) {
      const d = (await r.json().catch(() => null)) || {};
      const x = new Error(d.error || 'Algo falló de nuestro lado. Inténtalo en unos minutos; si sigue, escríbenos por WhatsApp.');
      // quien llama distingue por el estado (401, 403, 422, 429) y por lo que diga el servidor, no por el texto
      x.status = r.status; x.datos = d;
      throw x;
    }
    return r;
  }
  // Para las rutas de SIN_SALIR_POR_401: con un 401 se pregunta al servidor si la sesión sigue abierta. Solo si de
  // verdad se cerró, la persona vuelve al ingreso (y devuelve true).
  async function sesionCerrada(x) {
    if (x.status !== 401 || (await V.sesion(true))) return false;
    dejarAcceso('Tu sesión se cerró por seguridad. Vuelve a ingresar.');
    return true;
  }
  // mientras se espera, el botón dice qué está pasando y no se puede apretar dos veces
  async function ocupado(b, texto, tarea) {
    const antes = b.textContent; b.disabled = true; b.textContent = texto;
    try { return await tarea(); } finally { b.disabled = false; b.textContent = antes; }
  }
  const json = (metodo, cuerpo) => ({ method: metodo, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cuerpo) });

  // ---------- datos de la empresa (mismos campos en «Crear cuenta» y en «+ Otra empresa») ----------
  const V = window.KickoffValidar;  // static/js/validar.js: revisa campo por campo y marca en rojo
  const datosEmpresa = V.datosEmpresa;
  const limpiarEmpresa = p => {
    ['-nombre-emp', '-rut', '-giro', '-comuna'].forEach(c => { $(p + c).value = ''; });
    $(p + '-regimen').selectedIndex = 0;
  };

  // ---------- acceso ----------
  let modo = 'login';
  document.querySelectorAll('[data-tab]').forEach(b => b.addEventListener('click', () => {
    modo = b.dataset.tab;
    V.limpiar($('v-acceso')); $('ok-acceso').textContent = '';
    document.querySelectorAll('[data-tab]').forEach(x => x.setAttribute('aria-pressed', x === b));
    document.querySelectorAll('[data-solo="registro"]').forEach(e => { e.hidden = modo !== 'registro'; });
    $('a-pass').autocomplete = modo === 'registro' ? 'new-password' : 'current-password';
    // que nadie escriba aquí su clave del SII: esta contraseña es solo para KickoffIVA
    $('a-pass-l').textContent = modo === 'registro' ? 'Crea una contraseña para KickoffIVA' : 'Tu contraseña de KickoffIVA';
    $('a-pass-ayuda').textContent = modo === 'registro' ? 'Inventa una nueva, de mínimo 8 caracteres. No uses tu clave del SII.' : '';
    $('b-acceso').textContent = modo === 'registro' ? 'Crear mi cuenta gratis →' : 'Ingresar';
    $('chk-wa').hidden = modo !== 'registro' || !$('a-tel').value.trim();
  }));
  $('a-tel').addEventListener('input', () => { $('chk-wa').hidden = modo !== 'registro' || !$('a-tel').value.trim(); });
  $('f-acceso').addEventListener('submit', async e => {
    e.preventDefault();
    const err = $('err-acceso');
    if (!V.acceso(modo)) return;  // nada se envía mientras haya datos malos
    const email = $('a-email').value.trim(), password = $('a-pass').value;
    const b = $('b-acceso'); b.disabled = true;
    try {
      const cuerpo = modo === 'registro'
        ? { nombre: $('a-nombre').value.trim(), email, password, telefono: $('a-tel').value.trim(),
            consentimiento: { terminos: $('a-terminos').checked, whatsapp: $('a-wa').checked },
            empresa: datosEmpresa('ae') }
        : { email, password };
      await api(modo === 'registro' ? '/api/auth/register' : '/api/auth/login', json('POST', cuerpo));
      $('a-pass').value = '';
      if (modo === 'registro') limpiarEmpresa('ae');
      await cargar();
    } catch (x) { err.textContent = x.message; } finally { b.disabled = false; }
  });

  // ---------- entrar con el celular (código por WhatsApp) ----------
  // Paso 1: el número → paso 2: el código → si es nuevo, paso 3: nombre y empresa. Sin contraseñas.
  let pase = null;
  const pasoCel = id => {
    ['f-cel', 'f-codigo', 'f-nuevo'].forEach(x => { $(x).hidden = x !== id; });
    $('err-cel').textContent = '';
    const foco = { 'f-cel': 'c-tel', 'f-codigo': 'c-codigo', 'f-nuevo': 'cn-nombre' }[id];
    setTimeout(() => $(foco).focus(), 30);
  };
  // Tres formas de entrar, cada una en su panel: código por WhatsApp, código al correo o contraseña.
  // El servidor dice cuál se muestra primero (data-canal), según lo que esté encendido.
  const CANAL = $('v-acceso').dataset.canal;
  const PANELES = { celular: 'acc-cel', correo: 'acc-correo', clave: 'acc-clave' };
  const FOCO = { celular: 'c-tel', correo: 'm-email', clave: 'a-email' };
  const verAcceso = cual => {
    Object.keys(PANELES).forEach(c => { $(PANELES[c]).hidden = c !== cual; });
    $('ok-acceso').textContent = ''; V.limpiar($('v-acceso'));
    // el foco va al primer campo del panel, salvo que ya esté en otro campo de ese mismo panel
    setTimeout(() => { if (!$(PANELES[cual]).contains(document.activeElement)) $(FOCO[cual]).focus(); }, 30);
  };
  // vuelve a la forma de entrar principal, en su primer paso
  const irAlPrincipal = () => {
    verAcceso(CANAL);
    if (CANAL === 'celular') pasoCel('f-cel'); else if (CANAL === 'correo') pasoMail('f-mail');
  };
  // desde el celular se pasa al código por correo; si ese ingreso está apagado, a la contraseña (data-ir)
  $('b-con-correo').addEventListener('click', e => {
    if (e.currentTarget.dataset.ir === 'correo') { verAcceso('correo'); pasoMail('f-mail'); } else verAcceso('clave');
  });
  $('b-con-clave').addEventListener('click', () => verAcceso('clave'));
  $('b-principal').addEventListener('click', () => irAlPrincipal());
  // este botón solo existe si el ingreso con el celular está encendido
  if ($('b-mail-a-cel')) $('b-mail-a-cel').addEventListener('click', () => { verAcceso('celular'); pasoCel('f-cel'); });
  async function pedirCodigo(b) {
    const d = await ocupado(b, 'Enviando…', async () => (await api('/api/auth/codigo', json('POST', { telefono: $('c-tel').value.trim() }))).json());
    $('c-enviado').textContent = 'Te enviamos un código por WhatsApp al número terminado en ' + d.terminacion + '. Escríbelo aquí.';
    $('c-codigo').value = ''; pasoCel('f-codigo');
  }
  $('f-cel').addEventListener('submit', async e => {
    e.preventDefault(); $('err-cel').textContent = '';
    if (!$('c-tel').value.trim()) { $('err-cel').textContent = 'Escribe tu celular.'; return; }
    try { await pedirCodigo($('b-cel')); } catch (x) { $('err-cel').textContent = x.message; }
  });
  $('b-reenviar').addEventListener('click', async e => {
    try { await pedirCodigo(e.currentTarget); } catch (x) { $('err-cel').textContent = x.message; }
  });
  $('b-otro-numero').addEventListener('click', () => pasoCel('f-cel'));
  // al completar los 6 números se envía solo (menos pasos para quien no maneja el computador)
  $('c-codigo').addEventListener('input', e => {
    e.target.value = e.target.value.replace(/\D/g, '').slice(0, 6);
    if (e.target.value.length === 6 && !$('b-codigo').disabled) $('f-codigo').requestSubmit();
  });
  $('f-codigo').addEventListener('submit', async e => {
    e.preventDefault(); $('err-cel').textContent = '';
    const codigo = $('c-codigo').value.trim();
    if (codigo.length !== 6) { $('err-cel').textContent = 'El código tiene 6 números.'; return; }
    try {
      const d = await ocupado($('b-codigo'), 'Revisando…', async () =>
        (await api('/api/auth/codigo/verificar', json('POST', { telefono: $('c-tel').value.trim(), codigo }))).json());
      if (d.nuevo) { pase = d.pase; pasoCel('f-nuevo'); return; }
      await cargar();
    } catch (x) { $('err-cel').textContent = x.message; $('c-codigo').value = ''; }
  });
  $('f-nuevo').addEventListener('submit', async e => {
    e.preventDefault(); $('err-cel').textContent = '';
    const nombre = $('cn-nombre').value.trim();
    if (nombre.length < 2) { $('err-cel').textContent = 'Escribe tu nombre.'; return; }
    // pocos datos: solo nombre y RUT de la empresa (giro y comuna se pueden completar después)
    const empresaOk = V.campos({
      'ce-nombre-emp': v => v.trim().length >= 2 && /[A-Za-zÁÉÍÓÚÑÜáéíóúñü]/.test(v) ? '' : 'Escribe el nombre de tu empresa.',
      'ce-rut': v => V.rutValido(v) ? '' : 'Este RUT no existe: revisa los números y el dígito verificador (ej: 76.123.456-0).',
    });
    if (!empresaOk) { $('err-cel').textContent = 'Revisa los datos de tu empresa: están marcados en rojo.'; return; }
    if (!$('cn-terminos').checked) { $('err-cel').textContent = 'Para crear tu cuenta, acepta los Términos y la Política de Privacidad.'; return; }
    try {
      await ocupado($('b-nuevo'), 'Creando tu cuenta…', async () => {
        await api('/api/auth/registro-celular', json('POST', {
          pase, telefono: $('c-tel').value.trim(), nombre, email: $('cn-email').value.trim(),
          consentimiento: { terminos: true, whatsapp: $('cn-wa').checked }, empresa: datosEmpresa('ce') }));
      });
      pase = null; $('f-nuevo').reset(); await cargar();
    } catch (x) { $('err-cel').textContent = x.message; }
  });

  // ---------- entrar con el correo (código por correo) ----------
  // Igual que con el celular: el correo → el código → si es nuevo, nombre y empresa. Sin contraseñas.
  let paseCorreo = null;
  const pasoMail = id => {
    ['f-mail', 'f-mcodigo', 'f-mnuevo'].forEach(x => { $(x).hidden = x !== id; });
    $('err-mail').textContent = '';
    const foco = { 'f-mail': 'm-email', 'f-mcodigo': 'm-codigo', 'f-mnuevo': 'mn-nombre' }[id];
    setTimeout(() => $(foco).focus(), 30);
  };
  const correoEscrito = () => $('m-email').value.trim().toLowerCase();
  async function pedirCodigoCorreo(b) {
    const correo = correoEscrito();
    await ocupado(b, 'Enviando…', () => api('/api/auth/codigo-correo', json('POST', { email: correo })));
    $('m-enviado').textContent = 'Te enviamos un código a ' + correo + '. Revisa tu correo (mira también en spam o correo no deseado) y escríbelo aquí.';
    $('m-codigo').value = ''; pasoMail('f-mcodigo');
  }
  $('f-mail').addEventListener('submit', async e => {
    e.preventDefault(); $('err-mail').textContent = '';
    // el correo mal escrito queda marcado en rojo, con su explicación debajo
    if (!V.campos({ 'm-email': v => /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(v.trim()) ? '' : 'Revisa tu correo (ej: nombre@gmail.com).' })) return;
    try { await pedirCodigoCorreo($('b-mail')); } catch (x) { $('err-mail').textContent = x.message; }
  });
  $('b-mreenviar').addEventListener('click', async e => {
    try { await pedirCodigoCorreo(e.currentTarget); } catch (x) { $('err-mail').textContent = x.message; }
  });
  $('b-otro-correo').addEventListener('click', () => pasoMail('f-mail'));
  // al completar los 6 números se envía solo, igual que con el celular
  $('m-codigo').addEventListener('input', e => {
    e.target.value = e.target.value.replace(/\D/g, '').slice(0, 6);
    if (e.target.value.length === 6 && !$('b-mcodigo').disabled) $('f-mcodigo').requestSubmit();
  });
  $('f-mcodigo').addEventListener('submit', async e => {
    e.preventDefault(); $('err-mail').textContent = '';
    const codigo = $('m-codigo').value.trim();
    if (!/^\d{6}$/.test(codigo)) { $('err-mail').textContent = 'El código tiene 6 números.'; return; }
    try {
      const d = await ocupado($('b-mcodigo'), 'Revisando…', async () =>
        (await api('/api/auth/codigo-correo/verificar', json('POST', { email: correoEscrito(), codigo }))).json());
      if (d.nuevo) { paseCorreo = d.pase; pasoMail('f-mnuevo'); return; }
      await cargar();
    } catch (x) { $('err-mail').textContent = x.message; $('m-codigo').value = ''; }
  });
  // el permiso para escribirle por WhatsApp aparece solo si anota un número, y parte sin marcar
  $('mn-tel').addEventListener('input', () => {
    const sinNumero = !$('mn-tel').value.trim();
    $('mn-chk-wa').hidden = sinNumero; if (sinNumero) $('mn-wa').checked = false;  // sin número no queda un permiso marcado
  });
  $('f-mnuevo').addEventListener('submit', async e => {
    e.preventDefault(); $('err-mail').textContent = '';
    // pocos datos: nombre, empresa y RUT; el WhatsApp es opcional (giro y comuna se pueden completar después)
    const datosOk = V.campos({
      'mn-nombre': v => v.trim().length >= 2 && /[A-Za-zÁÉÍÓÚÑÜáéíóúñü]/.test(v) && !/\d/.test(v) ? '' : 'Escribe tu nombre (solo letras).',
      'me-nombre-emp': v => v.trim().length >= 2 && /[A-Za-zÁÉÍÓÚÑÜáéíóúñü]/.test(v) ? '' : 'Escribe el nombre de tu empresa.',
      'me-rut': v => V.rutValido(v) ? '' : 'Este RUT no existe: revisa los números y el dígito verificador (ej: 76.123.456-0).',
      'mn-tel': v => !v.trim() || /^(\+?56)?9\d{8}$/.test(v.replace(/[\s().-]/g, '')) ? '' : 'Revisa tu WhatsApp: debe ser un celular chileno (ej: +56 9 1234 5678).',
    });
    if (!datosOk) { $('err-mail').textContent = 'Revisa los datos: están marcados en rojo.'; return; }
    if (!$('mn-terminos').checked) { $('err-mail').textContent = 'Para crear tu cuenta, acepta los Términos y la Política de Privacidad.'; return; }
    try {
      await ocupado($('b-mnuevo'), 'Creando tu cuenta…', async () => {
        await api('/api/auth/registro-correo', json('POST', {
          pase: paseCorreo, email: correoEscrito(), nombre: $('mn-nombre').value.trim(), telefono: $('mn-tel').value.trim(),
          consentimiento: { terminos: true, whatsapp: $('mn-wa').checked }, empresa: datosEmpresa('me') }));
      });
      paseCorreo = null; $('f-mnuevo').reset(); $('mn-chk-wa').hidden = true; await cargar();
    } catch (x) { $('err-mail').textContent = x.message; }
  });

  // ---------- empresa ----------
  $('f-empresa').addEventListener('submit', async e => {
    e.preventDefault(); $('err-empresa').textContent = '';
    if (!V.empresa('e')) { $('err-empresa').textContent = 'Hay datos por corregir: están marcados en rojo.'; return; }
    const d = datosEmpresa('e');
    const b = e.submitter || $('f-empresa').querySelector('[type=submit]');
    try { await ocupado(b, 'Guardando…', async () => { await api('/api/empresas', json('POST', d)); limpiarEmpresa('e'); await cargar(); }); }
    catch (x) { $('err-empresa').textContent = x.message; }
  });
  let tieneEmpresas = false, conPassword = true;
  $('b-otra').addEventListener('click', () => { $('err-empresa').textContent = ''; V.limpiar($('v-empresa')); $('b-volver').hidden = !tieneEmpresas; ver('v-empresa'); });
  $('b-volver').addEventListener('click', () => { limpiarEmpresa('e'); V.limpiar($('v-empresa')); ver('v-panel'); });
  let empresaMostrada = '';
  $('sel-empresa').addEventListener('change', async e => {
    const sel = e.target; $('err-panel').textContent = ''; sel.disabled = true;
    try { await api('/api/empresas/' + sel.value + '/activar', { method: 'POST' }); await cargar(); }
    catch (x) { sel.value = empresaMostrada; $('err-panel').textContent = x.message; }  // vuelve a la que se ve
    finally { sel.disabled = false; }
  });

  // Al salir o eliminar la cuenta no queda ningún dato de la persona en pantalla (computadores compartidos)
  function dejarAcceso(mensaje) {
    document.querySelectorAll('#v-acceso form, #v-empresa form, #v-panel form').forEach(f => f.reset());
    V.limpiar(document.querySelector('.miva'));
    $('sel-empresa').replaceChildren(); $('conta-out').replaceChildren(); $('sii-avisos').replaceChildren();
    ['c-total', 'c-debito', 'c-credito', 'c-remanente', 'c-iva', 'c-ppm', 'c-docs', 'c-arrastre', 'hola', 'sii-estado',
     'sii-alerta-txt', 'ok-clasificar'].forEach(i => { const el = $(i); if (el) el.textContent = ''; });
    pintarRemanente({});  // la letra chica del IVA a favor y la nota del cálculo llevan montos y meses de la empresa
    document.querySelector('[data-tab="login"]').click();
    ['f-cel', 'f-codigo', 'f-nuevo', 'f-mail', 'f-mcodigo', 'f-mnuevo'].forEach(x => $(x).reset()); pase = null; paseCorreo = null;
    $('mn-chk-wa').hidden = true; $('m-enviado').textContent = '';  // ese aviso lleva escrito el correo de la persona
    irAlPrincipal();
    $('ok-acceso').textContent = mensaje || '';
    tieneEmpresas = false;
    document.dispatchEvent(new CustomEvent('miva:salir'));
    ver('v-acceso');
  }
  $('b-salir').addEventListener('click', async () => {
    await api('/api/auth/salir', { method: 'POST' }).catch(() => {});
    dejarAcceso('Saliste de tu cuenta.');
  });

  // ---------- panel ----------
  const periodo = $('periodo');
  const MESES = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'];
  const mesDe = p => ({ a: +p.slice(0, 4), m: +p.slice(5, 7) });
  const aPeriodo = (a, m) => a + '-' + String(m).padStart(2, '0');
  const sumarMes = (p, n) => { let { a, m } = mesDe(p); m += n; while (m > 12) { m -= 12; a++; } while (m < 1) { m += 12; a--; } return aPeriodo(a, m); };
  // mes por defecto: hasta el día 20 se muestra el mes anterior (es el que se declara y paga); después, el actual
  const ahora = new Date();
  const mesActual = aPeriodo(ahora.getFullYear(), ahora.getMonth() + 1);
  periodo.value = ahora.getDate() <= 20 ? sumarMes(mesActual, -1) : mesActual;
  function pintarMes() {
    const { a, m } = mesDe(periodo.value), sig = mesDe(sumarMes(periodo.value, 1));
    $('mes-txt').textContent = MESES[m - 1].charAt(0).toUpperCase() + MESES[m - 1].slice(1) + ' ' + a;
    $('c-titulo').textContent = 'IVA de ' + MESES[m - 1] + ', se paga en ' + MESES[sig.m - 1];
    $('mes-sig').disabled = periodo.value >= mesActual;  // el futuro no tiene datos
  }
  const cambiarMes = n => { periodo.value = sumarMes(periodo.value, n); pintarMes(); pintarCierre().catch(x => { $('err-panel').textContent = x.message; }); };
  $('mes-ant').addEventListener('click', () => cambiarMes(-1));
  $('mes-sig').addEventListener('click', () => cambiarMes(1));
  pintarMes();

  async function pintarCierre(datos) {
    const c = datos || await (await api('/api/cierre/actual?periodo=' + encodeURIComponent(periodo.value))).json();
    $('c-total').textContent = clp(c.totalAPagar);
    $('c-debito').textContent = clp(c.debitoFiscal); $('c-credito').textContent = clp(c.creditoFiscal);
    pintarRemanente(c); $('c-iva').textContent = clp(c.ivaAPagar);
    $('c-ppm-l').textContent = 'Pago a cuenta de tu renta (PPM, ' + c.tasaPpm.toLocaleString('es-CL') + '%)'; $('c-ppm').textContent = clp(c.ppm);
    $('c-arrastre').textContent = c.creditoArrastrable != null ? 'Te quedan ' + clp(c.creditoArrastrable) + ' de IVA a favor para los próximos meses.' : '';
    $('c-docs').textContent = c.documentos ? (c.documentos === 1 ? '1 documento traído del SII este mes.' : c.documentos + ' documentos traídos del SII este mes.') : 'Aún no hay documentos de este mes.';
    hayDocumentos = c.documentos > 0; mostrarVacio();
  }
  // IVA a favor del mes pasado (remanente de crédito fiscal): el servidor lo entrega ya actualizado por UTM
  // (remanenteAnterior). Debajo, en letra chica y solo si corresponde: cuánto de ese monto es reajuste y qué meses
  // quedaron sin reajustar por no tener UTM. Solo se usa lo que trae el cierre, y siempre con textContent: nada de
  // lo que manda el servidor se interpreta como HTML.
  const NOTA_CIERRE = $('c-nota').textContent;  // el texto de la plantilla, para cuando no llega nota
  const esMonto = n => typeof n === 'number' && Number.isFinite(n);
  const mesLargo = p => { if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(p)) return String(p); const { a, m } = mesDe(p); return MESES[m - 1] + ' ' + a; };
  function pintarRemanente(c) {
    $('c-remanente').textContent = esMonto(c.remanenteAnterior) ? clp(c.remanenteAnterior) : '';
    const hayReajuste = esMonto(c.reajusteRemanente) && c.reajusteRemanente !== 0 && esMonto(c.remanenteAnteriorSinReajuste);
    $('c-reajuste').textContent = hayReajuste ? 'Incluye ' + clp(c.reajusteRemanente) + ' de reajuste (remanente original '
      + clp(c.remanenteAnteriorSinReajuste) + ', actualizado por UTM según art. 27 DL 825).' : '';
    $('c-reajuste').hidden = !hayReajuste;
    const sinUtm = Array.isArray(c.mesesSinUtm) ? c.mesesSinUtm : [];
    // muchos meses no se listan uno por uno: cuántos son, del primero al último (vienen ordenados)
    const meses = sinUtm.length > 6 ? sinUtm.length + ' meses, de ' + mesLargo(sinUtm[0]) + ' a ' + mesLargo(sinUtm[sinUtm.length - 1])
      : sinUtm.map(mesLargo).join(', ');
    $('c-sin-utm').textContent = sinUtm.length ? 'Sin UTM publicada para ' + meses + ': ese tramo va sin reajuste.' : '';
    $('c-sin-utm').hidden = !sinUtm.length;
    $('c-nota').textContent = typeof c.nota === 'string' && c.nota.trim() ? c.nota : NOTA_CIERRE;
  }
  // Sin conexión y sin documentos, en vez de un «$0» grande (que parece «no debes nada») se dice qué hacer
  let hayDocumentos = false;
  const mostrarVacio = () => {
    const vacio = !hayDocumentos && !(sii && sii.conectado);
    $('c-vacio').hidden = !vacio; $('c-cifras').hidden = vacio;
    document.querySelector('.miva-grid .calc-out').classList.toggle('esperando', vacio);
    // pocos datos: quien aún no conecta ve solo lo que tiene que hacer (libros, PPM y contabilidad aparecen después)
    document.querySelector('.miva').classList.toggle('miva-nuevo', vacio);
  };

  let cargado = false;  // desde la segunda vez (tras ingresar o crear la cuenta) se pregunta de nuevo al servidor
  async function cargar() {
    // la primera vez comparte la consulta de sesión con prescripcion.js (un solo 401 en la consola si no hay sesión)
    const yo = await V.sesion(cargado); cargado = true;
    if (!yo) {
      ver('v-acceso');
      if (location.hash === '#registro') abrirRegistro();
      return;
    }
    // nada de la empresa anterior queda a la vista (mensajes, clave escrita, sondeo en curso)
    clearTimeout(vigilancia); pintarSii.vueltas = 0;
    ['err-panel', 'err-sii', 'ok-clasificar'].forEach(i => { const el = $(i); if (el) el.textContent = ''; });
    PASOS_SMS.forEach(f => $(f).reset()); limpiarClave();
    $('ok-acceso').textContent = '';
    $('hola').textContent = 'Hola, ' + yo.user.nombre.split(' ')[0];
    // quien entra con el celular no tiene contraseña: para borrar su cuenta escribe ELIMINAR
    conPassword = yo.user.conPassword !== false;
    $('del-pass-l').textContent = conPassword ? 'Confirma con tu contraseña' : 'Escribe ELIMINAR para confirmar';
    $('del-pass').type = conPassword ? 'password' : 'text'; $('del-pass').autocomplete = conPassword ? 'current-password' : 'off';
    let empresas;
    try { ({ empresas } = await (await api('/api/empresas')).json()); }
    catch (x) { ver('v-acceso'); $('ok-acceso').textContent = x.message; return; }
    tieneEmpresas = empresas.length > 0;
    if (!empresas.length) { $('b-volver').hidden = true; ver('v-empresa'); return; }
    const sel = $('sel-empresa'); sel.replaceChildren();
    let activa = empresas.find(x => x.activa) || empresas[0];
    empresas.forEach(x => { const o = document.createElement('option'); o.value = x.id; o.textContent = x.nombre + ' · ' + x.rut; o.selected = x.id === activa.id; sel.append(o); });
    $('ppm').value = activa.tasaPpm; empresaMostrada = String(activa.id);
    ver('v-panel');
    document.dispatchEvent(new CustomEvent('miva:panel', { detail: activa }));  // remuneraciones.js
    // si el estado del SII no responde, el cierre igual se muestra (y no se le pide conectar a quien ya conectó)
    await Promise.all([pintarCierre().catch(x => { $('err-panel').textContent = x.message; }), pintarSii().catch(siiSinRespuesta),
      leerSms(yo.user.telefono)]);
    prepararSms();  // la tarjeta de la clave queda en su paso: pedir el código, escribirlo, o RUT y clave
    if (identityPlatform && pasoVigente() && location.hash === '#sii-panel') {
      history.replaceState(null, '', '/mi-iva');
      abrirElegir('sii-clave');
    }
    irASueldos();
  }

  // Enlace del menú «Sueldos, liquidaciones y Previred» (/mi-iva#remuneraciones): abre «Más herramientas» y baja
  // a la sección, también en una cuenta nueva que todavía no conecta con el SII
  function irASueldos() {
    // 03-12-2026: la sección puede no existir (fuera de la primera versión); un enlace viejo con #remuneraciones no debe fallar
    if (location.hash !== '#remuneraciones' || $('v-panel').hidden || !$('remuneraciones') || !$('mas-herramientas')) return;
    const d = $('mas-herramientas'); d.classList.remove('solo-con-datos'); d.open = true;
    setTimeout(() => $('remuneraciones').scrollIntoView({ block: 'start' }), 400);
  }

  // ---------- conexión automática con el SII ----------
  let sii = null, vigilancia = null;
  // cambia la parte visible del panel; si la persona venía apretando algo ahí, el foco pasa al título nuevo
  const verSii = v => {
    const enPanel = document.activeElement && document.activeElement.closest && document.activeElement.closest('#sii-panel');
    ['sii-sin', 'sii-elegir', 'sii-ok'].forEach(x => { $(x).hidden = x !== v; });
    const h = $(v).querySelector('h2');
    if (enPanel && h) h.focus({ preventScroll: true });
  };
  function siiSinRespuesta() {
    verSii('sii-ok');
    $('sii-check').textContent = '⚠ No pudimos revisar tu conexión ahora'; $('sii-check').classList.add('alerta');
    $('sii-titulo').textContent = 'Inténtalo de nuevo en unos minutos.';
    $('sii-estado').textContent = ''; $('sii-alerta').hidden = true; $('sii-avisos').hidden = true;
    $('b-actualizar').hidden = false;
  }
  function cuando(iso) {
    if (!iso) return '';
    const d = new Date(iso), hoy = new Date(), ayer = new Date(Date.now() - 864e5);
    const hora = d.toLocaleTimeString('es-CL', { hour: '2-digit', minute: '2-digit' });
    if (d.toDateString() === hoy.toDateString()) return 'hoy a las ' + hora;
    if (d.toDateString() === ayer.toDateString()) return 'ayer a las ' + hora;
    return 'el ' + d.toLocaleDateString('es-CL', { day: 'numeric', month: 'long' }) + ' a las ' + hora;
  }
  async function pintarSii(datos) {
    const anterior = sii ? sii.ultimaActualizacion : undefined;  // undefined = primera vez que se pinta
    sii = datos || await (await api('/api/sii/estado')).json();
    pintarMandatario(sii.mandatario);
    mostrarVacio();
    clearTimeout(vigilancia);
    if (!sii.conectado) { verSii('sii-sin'); return; }
    verSii('sii-ok');
    const problema = sii.accion === 'reingresar_clave' || sii.accion === 'revisar_mandato';
    const fallo = !problema && sii.estado === 'error';  // el SII no respondió u otra falla nuestra: se reintenta solo
    $('sii-check').textContent = problema ? '⚠ Hay que revisar tu conexión' : fallo ? '⚠ No pudimos actualizar'
      : sii.estado === 'ok' ? '✓ Conectado con el SII' : '✓ Recibimos tu conexión';
    $('sii-check').classList.toggle('alerta', problema || fallo);
    // «se actualizan solos» solo cuando de verdad está funcionando; «conectada» recién cuando ya trajo datos alguna vez
    // (pendiente sin datos: el mandato por verificar, o la clave recién guardada antes de la primera lectura)
    $('sii-titulo').textContent = problema || fallo ? 'Tus datos no se están actualizando.'
      : sii.estado === 'ok' ? 'Tus datos se actualizan solos todos los días.'
      : sii.estado === 'pendiente' && !sii.ultimaActualizacion ? 'Estamos conectando tu empresa con el SII.'
      : 'Tu empresa está conectada con el SII.';
    $('sii-estado').textContent = sii.ultimaActualizacion
      ? ('Última actualización: ' + cuando(sii.ultimaActualizacion) + '.').replace('..', '.') + (problema || fallo ? '' : (sii.mensaje ? ' ' + sii.mensaje : ''))
      : (problema || fallo ? '' : (sii.mensaje || 'Estamos trayendo tus datos.'));
    $('sii-alerta').hidden = !(problema || fallo);
    $('b-sii-arreglar').hidden = !problema;  // un error del SII no lo arregla la persona: solo se le avisa
    if (problema || fallo) {
      $('sii-alerta-txt').textContent = sii.mensaje || (sii.accion === 'reingresar_clave'
        ? 'El SII no aceptó tu clave. Quizás la cambiaste. Escríbela de nuevo.'
        : problema ? 'El SII todavía no muestra que autorizaste a Kickoff. Revisa los pasos.' : 'Lo intentamos de nuevo solos más tarde.');
      $('b-sii-arreglar').textContent = sii.accion === 'reingresar_clave' ? 'Escribir mi clave de nuevo' : 'Ver cómo autorizar';
    }
    pintarAvisos(problema ? {} : (sii.alertas || {}));
    pintarSituacion(sii.situacion || {});
    $('b-actualizar').hidden = problema;  // con un problema, el único botón grande es el que lo arregla
    $('b-borrar-sii').hidden = !empresaConClave;
    if (anterior !== undefined && sii.ultimaActualizacion && anterior !== sii.ultimaActualizacion) {
      try { await pintarCierre(); } catch (x) { $('err-panel').textContent = x.message; }  // llegaron datos nuevos
    }
    // Mientras está pendiente se revisa solo: cada 20 s los primeros 2 minutos, después cada 40 y 60 s (hasta ~20
    // minutos). Con la pestaña escondida no se pregunta. Después se le dice que puede cerrar.
    // Con el mandato por verificar no: lo confirma a mano una persona de Kickoff, y el aviso «Esto está tardando más
    // de lo normal…» taparía el mensaje del mandato (sii.porVerificar lo dice el servidor, _estado_sii).
    if (sii.estado === 'pendiente' && !sii.porVerificar) {
      const v = pintarSii.vueltas = (pintarSii.vueltas || 0) + 1;
      if (v < 30) {
        const empresa = $('sel-empresa').value, espera = Math.min(20000 * (1 + Math.floor(v / 6)), 60000);
        const revisar = async () => {
          if ($('sel-empresa').value !== empresa || $('v-panel').hidden) return;
          // Con la pestaña escondida, o con la persona en «Elige cómo conectarte» (pidiendo el SMS, escribiendo el
          // código o la clave), no se repinta: se vuelve a mirar más tarde. «← Volver», «Guardar y conectar» y
          // «Ya lo autoricé» llaman a pintarSii, que reprograma la revisión.
          if (document.hidden || !$('sii-elegir').hidden) { vigilancia = setTimeout(revisar, espera); return; }
          try {
            const datos = await (await api('/api/sii/estado')).json();
            if ($('sel-empresa').value !== empresa || $('v-panel').hidden) return;
            // abrió «Cambiar conexión» mientras llegaba la respuesta: no se le cierra la tarjeta
            if (!$('sii-elegir').hidden) { vigilancia = setTimeout(revisar, espera); return; }
            await pintarSii(datos);
          } catch (x) { vigilancia = setTimeout(revisar, espera); }
        };
        vigilancia = setTimeout(revisar, espera);
      } else {
        $('sii-estado').textContent = 'Esto está tardando más de lo normal. Puedes cerrar esta página: tus datos aparecerán aquí apenas estén listos.';
      }
    } else pintarSii.vueltas = 0;
  }
  // El mandatario tiene RUT cargado -> se muestran los pasos reales, con botón para copiar el RUT. Si aún no está
  // cargado, autorizar en sii.cl sería un callejón sin salida: se muestra «En preparación» y se ofrece la clave o WhatsApp.
  function pintarMandatario(m) {
    // 03-12-2026 (decisión del dueño): la tarjeta del Mandatario Digital salió de la pantalla. El servidor sigue
    // informando el mandato (m), pero aquí no se pinta nada de él: solo se repinta «Paso 1».
    pintarSinConexion();  // «Paso 1» y esta tarjeta mientras ninguna de las dos vías funcione (más abajo)
  }
  // Situación con el SII: una frase grande y la lista corta de lo que hay que corregir (sin montos)
  function pintarSituacion(s) {
    const panel = $('sii-situacion');
    if (!s.disponible) { panel.hidden = true; return; }
    panel.hidden = false;
    const n = s.problemas || 0, mesTxt = p => { const { a, m } = mesDe(p); return MESES[m - 1] + ' ' + a; };
    $('sit-frase').textContent = n === 0 ? '✓ Estás al día con el SII.' : n === 1 ? '⚠ Tienes 1 cosa por corregir en el SII.' : `⚠ Tienes ${n} cosas por corregir en el SII.`;
    $('sit-frase').classList.toggle('alerta', n > 0);
    $('sit-detalle').textContent = s.meses ? `Revisamos ${s.meses} meses de F29: ${s.alDia} al día.` + (s.actualizada ? ' Actualizado ' + cuando(s.actualizada) + '.' : '') : '';
    const items = [], wa = $('sii-panel').dataset.wa;
    const lista = (arr, uno, varios) => { if (arr.length) items.push((arr.length === 1 ? uno : varios.replace('{n}', arr.length)) + ': ' + arr.map(mesTxt).join(', ') + '.'); };
    lista(s.vencidos || [], 'F29 sin declarar', '{n} F29 sin declarar');
    lista(s.objetados || [], 'F29 objetado por el SII', '{n} F29 objetados por el SII');
    (s.dj || []).forEach(d => items.push(`Declaración jurada ${d.nombre} ${d.anio}: ${d.estado === 'observada' ? 'observada por el SII' : 'sin declarar'}.`));
    // lo que el SII le manda a la empresa: multas y giros, anotaciones, notificaciones e infracciones
    const NOMBRE_AVISO = { multa: 'Multa o giro', anotacion: 'Anotación', notificacion: 'Notificación del SII', infraccion: 'Infracción' };
    (s.avisos || []).forEach(a => items.push((NOMBRE_AVISO[a.tipo] || 'Aviso') + (a.fecha ? ' (' + a.fecha + ')' : '') + ': ' + a.texto + (a.monto ? ' · ' + clp(a.monto) : '') + '.'));
    $('sit-lista').replaceChildren(...items.map(texto => {
      const li = document.createElement('li'); li.className = 'alerta'; li.textContent = texto + ' ';
      if (wa) {
        const a = document.createElement('a'); a.target = '_blank'; a.rel = 'noopener';
        a.href = 'https://wa.me/' + encodeURIComponent(wa) + '?text=' + encodeURIComponent('Hola, Mi IVA me avisa de algo por corregir en el SII: ' + texto + ' ¿Lo vemos?');
        a.textContent = 'Lo arreglamos contigo →'; li.append(a);
      }
      return li;
    }));
    $('sit-lista').hidden = !items.length;
  }
  // Avisos del SII del mes: compras que entran solas al registro y facturas observadas (pueden objetar el F29)
  function pintarAvisos(a) {
    const lista = $('sii-avisos'), items = [];
    const n = x => x === 1 ? 'factura' : 'facturas';
    const pend = a.pendientes && a.pendientes.documentos;
    if (pend) items.push(['', `Tienes ${pend} ${n(pend)} de compra sin revisar` + (a.pendientes.iva ? ` (IVA ${clp(a.pendientes.iva)})` : '') +
      '. Si alguna no es tuya o viene mal, recházala en sii.cl dentro de 8 días desde que llegó; si no, queda aceptada.', false]);
    const obs = a.observados && a.observados.documentos;
    if (obs) items.push(['alerta', (obs === 1 ? '1 factura viene de un proveedor con problemas en el SII. Mejor no la uses'
      : `${obs} facturas vienen de proveedores con problemas en el SII. Mejor no las uses`) + ' para descontar IVA.', true]);
    const wa = $('sii-panel').dataset.wa;
    lista.replaceChildren(...items.map(([clase, texto, conWa]) => {
      const li = document.createElement('li'); li.textContent = texto + ' '; if (clase) li.className = clase;
      if (conWa && wa) {
        const enlace = document.createElement('a'); enlace.target = '_blank'; enlace.rel = 'noopener';
        enlace.href = 'https://wa.me/' + encodeURIComponent(wa) + '?text=' + encodeURIComponent('Hola, Mi IVA me avisa de facturas de proveedores con problemas en el SII. ¿Lo revisamos?');
        enlace.textContent = 'Escríbenos por WhatsApp y lo revisamos.'; li.append(enlace);
      }
      return li;
    }));
    lista.hidden = !items.length;
  }
  let empresaConClave = false;
  document.addEventListener('miva:panel', e => { empresaConClave = !!e.detail.siiConectado; });
  document.addEventListener('miva:salir', () => { clearTimeout(vigilancia); pintarSii.vueltas = 0; sii = null; hayDocumentos = false; });
  const abrirElegir = foco => {
    verSii('sii-elegir');
    prepararSms();  // la tarjeta de la clave parte en su paso: pedir el código, escribirlo, o RUT y clave si ya se confirmó
    // «Escribir mi clave de nuevo»: el foco va al primer campo a la vista de esa tarjeta; si el campo pedido está
    // escondido (falta confirmar el celular, o el paso está «En preparación»), nunca se le pone el foco
    if (foco === 'sii-clave') foco = focoSms();
    const campo = foco && !$(foco).closest('[hidden]') ? $(foco) : null;
    const el = campo || $('sii-elegir').querySelector('h2');
    el.scrollIntoView({ block: campo ? 'center' : 'start', behavior: 'smooth' }); el.focus({ preventScroll: true });
  };
  $('b-conectar').addEventListener('click', () => abrirElegir());
  $('b-cambiar-sii').addEventListener('click', () => abrirElegir());
  $('b-cancelar-sii').addEventListener('click', () => {
    prepararSms();  // al volver no queda escrita la clave ni el código
    pintarSii.vueltas = Math.max(0, (pintarSii.vueltas || 1) - 1);
    // «← Volver» está al final de la lista larga: al achicarse el panel, la pantalla sube a su comienzo (como al
    // guardar la clave). Va después de pintarSii, que cambia la vista (y en computador, las columnas).
    pintarSii(sii).catch(siiSinRespuesta).finally(() => $('sii-panel').scrollIntoView({ block: 'start' }));
  });
  $('b-sii-arreglar').addEventListener('click', () => abrirElegir(sii && sii.accion === 'reingresar_clave' ? 'sii-clave' : null));
  // 03-12-2026 (decisión del dueño): «Ya lo autoricé» (POST /api/sii/mandatario) y «Dejar de usar el mandato» salieron de
  // la pantalla junto con la tarjeta del Mandatario Digital; las rutas siguen en el servidor
  $('b-actualizar').addEventListener('click', async e => {
    try {
      await ocupado(e.currentTarget, 'Pidiendo tus datos…', async () => {
        pintarSii.vueltas = 0; await pintarSii(await (await api('/api/sii/sincronizar', { method: 'POST' })).json());
      });
    } catch (x) { $('sii-estado').textContent = x.message; }
  });
  // «Mostrar» la clave mientras se escribe (para quien no ve bien los puntos)
  document.querySelectorAll('[data-ver]').forEach(b => b.addEventListener('click', () => {
    const campo = $(b.dataset.ver), visible = campo.type === 'password';
    campo.type = visible ? 'text' : 'password'; b.textContent = visible ? 'Ocultar' : 'Mostrar'; b.setAttribute('aria-pressed', visible);
  }));

  document.querySelectorAll('[data-libro]').forEach(b => b.addEventListener('click', async () => {
    try {
      const r = await api('/api/libros/' + b.dataset.libro + '?periodo=' + encodeURIComponent(periodo.value));
      const url = URL.createObjectURL(await r.blob()), a = document.createElement('a');
      a.href = url; a.download = 'libro-' + b.dataset.libro + '-' + periodo.value + '.csv'; document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
    } catch (x) { $('err-panel').textContent = x.message; }
  }));

  $('f-ppm').addEventListener('submit', async e => {
    e.preventDefault();
    try { await api('/api/empresa', json('PUT', { tasaPpm: +$('ppm').value || 0 })); await pintarCierre(); } catch (x) { $('err-panel').textContent = x.message; }
  });

  // La clave se cifra AQUÍ, en el navegador, con la llave pública de Kickoff (RSA-OAEP SHA-256). Al servidor llega
  // solo el sobre cifrado: Kickoff no puede leerlo; únicamente el proceso que se conecta al SII lo abre, dentro de KMS.
  // Va en dos partes para que la clave no espere a la red: primero se pide la llave y recién después se toca la clave.
  async function pedirLlave() {
    if (!(window.crypto && crypto.subtle)) throw new Error('Tu navegador no permite cifrar. Usa la otra opción: autorizar a Kickoff en sii.cl.');
    const empresa = empresaMostrada;
    const llave = await (await api('/api/sii/llave-publica?empresa=' + encodeURIComponent(empresa))).json();
    if (String(llave.empresa) !== empresa || empresa !== empresaMostrada) {
      throw new Error('Cambiaste de empresa en otra pestaña. Recarga esta página y vuelve a escribir tu clave.');
    }
    const spki = Uint8Array.from(atob(llave.spki), c => c.charCodeAt(0));
    const publica = await crypto.subtle.importKey('spki', spki, { name: 'RSA-OAEP', hash: 'SHA-256' }, false, ['encrypt']);
    return { version: llave.version, empresa: llave.empresa, publica };
  }
  async function cifrarClave(llave, rutSii, claveSii) {
    // nunca se arma un sobre sin RUT o sin clave: el servidor no puede revisarlo (va cifrado) y reemplazaría la guardada
    if (!rutSii || !claveSii) throw new Error('Escribe tu RUT y tu clave del SII.');
    const sobre = new TextEncoder().encode(JSON.stringify({ v: 1, empresa: llave.empresa, rut: rutSii, clave: claveSii }));
    try {
      if (sobre.length > 318) throw new Error('Tu clave es demasiado larga. Revisa que esté bien escrita.');  // tope de RSA-OAEP 3072
      const cifrado = new Uint8Array(await crypto.subtle.encrypt({ name: 'RSA-OAEP' }, llave.publica, sobre));
      let bin = ''; cifrado.forEach(b => { bin += String.fromCharCode(b); });
      // la empresa va también afuera: si en otra pestaña se cambió de empresa, el servidor lo rechaza (409)
      return { version: llave.version, cifrado: btoa(bin), empresa: llave.empresa };
    } finally { sobre.fill(0); }  // los bytes sin cifrar se borran apenas se usan
  }

  // ---------- código por SMS antes de guardar la clave del SII ----------
  // El servidor no guarda la clave si esta sesión no confirmó, hace menos de 10 minutos, un código enviado al celular
  // de la cuenta (PUT /api/empresa/sii responde 403). Son tres pasos en la misma tarjeta, igual que el ingreso con
  // código al correo: f-sms (pedir el código) → f-scodigo (escribirlo) → f-sii (RUT y clave). La clave se escribe al
  // final: nunca queda esperando mientras llega el mensaje. Nada de esto se guarda en el navegador: el código y el
  // celular viven solo en sus campos.
  const RUTA_SMS = '/api/sii/verificacion-sms';
  const PASOS_SMS = ['f-sms', 'f-scodigo', 'f-sii'];
  const MARGEN_PASO = 20000;  // la pantalla da por vencida la confirmación 20 segundos antes que el servidor
  const AVISO_OTRA_VEZ = 'Pasó mucho rato. Por seguridad, confirma tu celular de nuevo y vuelve a escribir tu clave.';
  // Lo que dice el servidor (GET /api/sii/verificacion-sms). Mientras no responda: hay canal y no se pide el número
  // (si la cuenta no tiene celular, el servidor lo dice al pedir el código y recién ahí aparece el campo).
  let sinCanal = false, porWhatsApp = false, pideCelular = false, hayCodigo = false, celular4 = '';
  let identityPlatform = false;
  let pasoHasta = 0, relojPaso = null;  // hasta cuándo sirve la confirmación de esta sesión, por el reloj de aquí
  const medioSms = () => (porWhatsApp ? 'WhatsApp' : 'mensaje de texto (SMS)');
  // Misma regla que el servidor (acceso_celular.normalizar): se miran solo los números; 9 dígitos que parten con 9,
  // con o sin el 56 adelante. Si la cuenta YA tiene celular lo decide el servidor (tieneCelular), no esta regla.
  const celularChileno = t => /^(56)?9\d{8}$/.test(String(t || '').replace(/\D/g, ''));
  const celularEscrito = () => (pideCelular ? $('s-tel').value.trim() : '');  // con celular en la cuenta no se manda ninguno
  const destinoSms = () => {
    const n = (pideCelular ? $('s-tel').value : celular4).replace(/\D/g, '').slice(-4);
    return n.length === 4 ? 'al celular terminado en ' + n : 'a tu celular';
  };
  const pasoVigente = () => Date.now() < pasoHasta;
  const pasoInicial = () => (pasoVigente() ? 'f-sii' : hayCodigo ? 'f-scodigo' : 'f-sms');

  // La clave no queda escrita ni a la vista más de lo necesario: campo vacío, de vuelta a puntos y el botón otra vez
  // en «Mostrar» (el reset() del formulario no devuelve el campo a oculto). Cada vez que se borra cambia vueltaClave:
  // así «Guardar y conectar» sabe si algo la borró mientras esperaba la llave.
  let vueltaClave = 0;
  function limpiarClave() {
    vueltaClave += 1;
    const campo = $('sii-clave'), b = document.querySelector('[data-ver="sii-clave"]');
    campo.value = ''; campo.type = 'password';
    b.textContent = 'Mostrar'; b.setAttribute('aria-pressed', 'false');
  }
  // A qué va el foco en el paso que está a la vista (null si hoy no hay paso: «En preparación»)
  function focoSms() {
    if (sinCanal) return null;
    if (!$('f-sii').hidden) return $('sii-rut').value ? 'sii-clave' : 'sii-rut';
    if (!$('f-scodigo').hidden) return 's-codigo';
    return pideCelular && !identityPlatform ? 's-tel' : 'b-sms';
  }
  // El foco nunca va a algo escondido: se revisa justo antes de moverlo. La casilla queda al centro de la pantalla,
  // para que en el celular no haya que buscarla.
  function enfocar(id) {
    setTimeout(() => {
      const el = id ? $(id) : null;
      if (!el || el.closest('[hidden]')) return;
      el.scrollIntoView({ block: 'center', behavior: 'smooth' }); el.focus({ preventScroll: true });
    }, 30);
  }
  function enlaceWa(texto, mensaje) {
    const a = document.createElement('a');
    a.target = '_blank'; a.rel = 'noopener'; a.textContent = texto;
    a.href = 'https://wa.me/' + encodeURIComponent($('sii-panel').dataset.wa) + '?text=' + encodeURIComponent(mensaje);
    return a;
  }
  // Ninguna de las dos vías funciona (sin canal para el código y sin RUT del mandatario): «Paso 1» dice que la conexión
  // está en preparación y esconde «Conectar mi empresa →» (llevaría a dos tarjetas «En preparación»); la tarjeta del
  // mandatario ya no manda a la clave ni ofrece su botón. Un solo botón de WhatsApp a la vista en cada pantalla. Con
  // una vía lista, o al salir de la cuenta (sinCanal vuelve a false), queda lo de siempre. Se pinta con cada paso de
  // la tarjeta de la clave y cada vez que llega el estado del SII (pintarMandatario): así nunca queda a medias.
  function pintarSinConexion() {
    const wa = $('sii-panel').dataset.wa, caja = $('sii-sin-wa');
    const nada = sinCanal;  // 03-12-2026: sin la tarjeta del mandato, la única vía es la clave (antes contaba también el RUT del mandatario)
    $('sii-sin-lead').hidden = nada; $('sii-sin-prep').hidden = !nada; $('b-conectar').hidden = nada;
    caja.replaceChildren();
    if (nada && wa) {
      const a = enlaceWa('Escribir por WhatsApp', 'Hola, quiero conectar mi empresa con el SII. ¿Me ayudan?');
      a.className = 'btn btn-ghost btn-chico'; caja.append(a);
    }
  }
  // Los textos y lo que se ve en cada paso, según lo que dijo el servidor
  function pintarSms(id) {
    const wa = $('sii-panel').dataset.wa;
    $('s-tel-caja').hidden = !pideCelular || identityPlatform; $('b-sotro').hidden = !pideCelular;
    $('b-sms').textContent = identityPlatform ? 'Continuar a la verificación' : 'Enviarme el código';
    $('s-aviso').textContent = identityPlatform ? 'Confirma tu celular con un código por mensaje de texto (SMS).'
      : pideCelular ? 'Escribe tu celular y te mandamos un código de 6 números por ' + medioSms() + '.'
      : 'Te mandamos un código de 6 números por ' + medioSms() + ' ' + destinoSms() + '.';
    // «Ya no tengo ese número»: solo cuando el código va al celular de la cuenta (por seguridad no se cambia desde aquí)
    const sinNumero = $('s-sin-numero');
    sinNumero.hidden = sinCanal || pideCelular || !celular4 || !wa || id === 'f-sii';
    sinNumero.replaceChildren();
    if (!sinNumero.hidden) {
      const a = enlaceWa('Ya no tengo ese número', 'Hola, quiero conectar mi empresa con el SII y ya no tengo el celular de mi cuenta. ¿Me ayudan?');
      a.className = 'link'; sinNumero.append(a);
    }
    // El plazo del paso de la clave, con el reloj de la pantalla (que corta 20 segundos antes que el servidor)
    if (id === 'f-sii') {
      const ms = pasoHasta - Date.now(), n = Math.round(ms / 60000);
      $('s-listo').textContent = ms < 60000
        ? '✓ Celular confirmado. Te queda menos de un minuto para escribir tu RUT y tu clave del SII.'
        : '✓ Celular confirmado. Tienes ' + (n === 1 ? '1 minuto' : n + ' minutos') + ' para escribir tu RUT y tu clave del SII.';
    }
    pintarSinConexion();
    if (!sinCanal) return;
    // «En preparación»: la única vía es la clave (03-12-2026: sin la tarjeta del mandato), así que se ofrece WhatsApp
    const cajaWa = $('sii-clave-prep-wa');
    $('sii-clave-prep-que').textContent = 'Mientras tanto, escríbenos y te avisamos apenas puedas conectar tu empresa.';  // nada que hoy no se pueda cumplir
    cajaWa.replaceChildren();
    if (wa) {
      const a = enlaceWa('Escribir por WhatsApp', 'Hola, quiero conectar mi empresa con el SII. ¿Me ayudan?');
      a.className = 'btn btn-ghost btn-chico'; cajaWa.append(a);
    }
  }
  // Muestra un paso (o «En preparación» si hoy no hay por dónde mandar el código) y borra lo que no debe quedar
  function pasoSms(id, conFoco = true) {
    PASOS_SMS.forEach(x => { $(x).hidden = sinCanal || x !== id; });
    $('sii-clave-prep').hidden = !sinCanal;
    $('err-sii').textContent = '';
    if (id !== 'f-sii') limpiarClave();  // la clave solo existe mientras su paso está a la vista
    if (id !== 'f-scodigo') $('s-codigo').value = '';
    pintarSms(id);
    if (conFoco) enfocar(focoSms());
  }
  const textoYaEnviado = () => 'Ya te enviamos un código por ' + medioSms() + ' ' + destinoSms() + '. Escribe aquí el último que te llegó.';
  function mostrarCodigo(texto) { pasoSms('f-scodigo'); $('s-codigo').value = ''; $('s-enviado').textContent = texto; }
  // Deja la tarjeta en el paso que corresponde, sin mover el foco y sin nada escrito en la clave ni en el código
  function prepararSms() {
    limpiarClave(); $('s-codigo').value = '';
    const id = pasoInicial(); pasoSms(id, false);
    if (id === 'f-scodigo') $('s-enviado').textContent = textoYaEnviado();
  }
  function fijarPaso(segundos) {
    clearTimeout(relojPaso);
    pasoHasta = segundos > 0 ? Date.now() + segundos * 1000 - MARGEN_PASO : 0;
    // a la hora justa, si la persona sigue en el paso de la clave, se borra lo escrito y se le pide confirmar de nuevo
    if (pasoVigente()) relojPaso = setTimeout(vencerPaso, pasoHasta - Date.now());
  }
  function vencerPaso() {
    clearTimeout(relojPaso); pasoHasta = 0;
    if ($('f-sii').hidden) return;  // no estaba en el paso de la clave: no hay nada que borrar ni que avisar
    pasoSms('f-sms', $('f-sii').contains(document.activeElement));  // el foco se mueve solo si estaba escribiendo ahí
    $('err-sii').textContent = AVISO_OTRA_VEZ;
  }
  // Pregunta al servidor cómo está la verificación (solo lectura, no envía nada). Si no responde, queda lo que había.
  async function leerSms(telefonoCuenta) {
    let d;
    try { d = await (await api(RUTA_SMS)).json(); } catch (x) { return false; }
    sinCanal = !d.disponible; porWhatsApp = d.canal === 'whatsapp'; pideCelular = !d.tieneCelular; hayCodigo = !!d.hayCodigo;
    identityPlatform = d.identityPlatform === true;
    // «terminado en 4321»: los números salen de la cuenta (GET /api/auth/yo); las rutas del SMS no repiten el número
    if (!d.tieneCelular) celular4 = '';
    else if (telefonoCuenta !== undefined) celular4 = String(telefonoCuenta || '').replace(/\D/g, '').slice(-4);
    fijarPaso(d.vigente ? d.segundos : 0);
    pintarSinConexion();  // «Paso 1» apenas se sabe si hay canal, sin esperar el cierre
    return true;
  }
  async function pedirSms(b) {
    const err = $('err-sii'); err.textContent = '';
    const enCodigo = !$('f-scodigo').hidden;  // «Enviarme otro código»: la persona ya está frente a la casilla
    try {
      const r = await ocupado(b, identityPlatform ? 'Preparando…' : 'Enviando…', async () => {
        await pedirLlave();  // si hoy no se puede cifrar la clave, se sabe antes de gastar un mensaje
        if (identityPlatform) return { identityPlatform: true };
        return (await api(RUTA_SMS, json('POST', { telefono: celularEscrito() }))).json().catch(() => ({}));
      });
      if (r && r.identityPlatform) {
        window.location.assign('/mi-iva/verificar-celular');
        return;
      }
      // El servidor confirma el canal de envío, incluso si la lectura del estado falló al cargar.
      if (r && r.canal) porWhatsApp = r.canal === 'whatsapp';
    } catch (x) {
      const datos = x.datos || {};
      // 429: el servidor NO mandó otro código (recién mandó uno, tope de la hora o límite de la cuenta). No se insiste
      // a ciegas: el servidor dice si queda un código que todavía sirve. Si queda, la persona escribe ese; si no, se
      // queda (o vuelve) al paso de pedirlo, con el mensaje que dice cuánto esperar.
      if (x.status === 429 && typeof datos.hayCodigo === 'boolean') {
        hayCodigo = datos.hayCodigo;
        if (hayCodigo && !enCodigo) { mostrarCodigo(textoYaEnviado()); return; }
        if (!hayCodigo && enCodigo) pasoSms('f-sms');
      }
      // 422 sin haber pedido el número: la cuenta no tiene un celular que sirva; se pide aquí mismo
      if (x.status === 422 && !pideCelular) { pideCelular = true; celular4 = ''; pasoSms('f-sms'); }
      err.textContent = x.message;
      return;
    }
    hayCodigo = true;
    // con «Enviarme otro código» pueden llegar dos mensajes: se dice cuál vale (el nuevo anula al anterior)
    mostrarCodigo(enCodigo ? 'Te enviamos otro código por ' + medioSms() + ' ' + destinoSms() + '. Usa el último que te llegó.'
      : 'Te enviamos un código por ' + medioSms() + ' ' + destinoSms() + '. Puede tardar un minuto en llegar. Escríbelo aquí.');
  }
  $('f-sms').addEventListener('submit', async e => {
    e.preventDefault(); $('err-sii').textContent = '';
    // el celular mal escrito queda marcado en rojo, con su explicación debajo
    if (pideCelular && !identityPlatform && !V.campos({ 's-tel': v => !v.trim() ? 'Escribe tu celular.'
      : celularChileno(v) ? '' : 'Revisa tu celular: debe ser un número chileno, por ejemplo +56 9 1234 5678.' })) return;
    await pedirSms($('b-sms'));
  });
  $('b-sreenviar').addEventListener('click', e => pedirSms(e.currentTarget));
  $('b-sotro').addEventListener('click', () => { hayCodigo = false; pasoSms('f-sms'); });  // el código era para el número que se va a cambiar
  // al completar los 6 números se envía solo, igual que el código al correo
  $('s-codigo').addEventListener('input', e => {
    e.target.value = e.target.value.replace(/\D/g, '').slice(0, 6);
    if (e.target.value.length === 6 && !$('b-scodigo').disabled) $('f-scodigo').requestSubmit();
  });
  $('f-scodigo').addEventListener('submit', async e => {
    e.preventDefault(); const err = $('err-sii'); err.textContent = '';
    const codigo = $('s-codigo').value.trim();
    if (!/^\d{6}$/.test(codigo)) { err.textContent = 'El código tiene 6 números.'; return; }
    let d;
    try {
      d = await ocupado($('b-scodigo'), 'Revisando…', async () =>
        (await api(RUTA_SMS + '/confirmar', json('POST', { codigo, telefono: celularEscrito() }))).json());
    } catch (x) {
      $('s-codigo').value = '';
      // código equivocado: la persona sigue en su cuenta y en este paso. Solo si la sesión de verdad se cerró, sale.
      if (await sesionCerrada(x)) return;
      const datos = x.datos || {};
      if (datos.hayCodigo === false) {  // vencido o con los intentos agotados: no sirve seguir probando
        hayCodigo = false; err.textContent = 'Ese código ya no sirve. Aprieta «Enviarme otro código» y te mandamos uno nuevo.';
      } else err.textContent = x.message;
      enfocar(focoSms());
      return;
    }
    // si el número se escribió recién, desde ahora es el celular de la cuenta
    if (pideCelular) { celular4 = $('s-tel').value.replace(/\D/g, '').slice(-4); pideCelular = false; }
    hayCodigo = false; $('s-tel').value = '';
    fijarPaso((d.minutos || 10) * 60);
    pasoSms('f-sii');
  });
  $('f-sii').addEventListener('submit', async e => {
    e.preventDefault(); const err = $('err-sii'); err.textContent = '';
    const rutSii = $('sii-rut').value.trim();
    if (!rutSii || !$('sii-clave').value) { err.textContent = 'Escribe tu RUT y tu clave del SII.'; return; }
    if (V.rutValido && !V.rutValido(rutSii)) { err.textContent = 'Revisa el RUT con que entras al SII.'; return; }
    if (!pasoVigente()) { vencerPaso(); return; }  // pasó el plazo: la clave ni siquiera se cifra ni se envía
    const vuelta = vueltaClave;
    try {
      const guardado = await ocupado($('b-guardar-sii'), 'Guardando…', async () => {
        const llave = await pedirLlave();  // antes de tocar la clave
        // Mientras llegaba la llave pudo vencer el plazo, la persona pudo apretar «← Volver», salir de su cuenta o
        // borrar lo escrito. Se revisa de nuevo: si algo cambió, no se cifra ni se envía nada (si no, saldría una
        // clave vacía que el servidor no puede revisar, porque va cifrada, y que reemplazaría la guardada).
        if (vuelta !== vueltaClave || $('f-sii').closest('[hidden]') || !pasoVigente() || !$('sii-clave').value) return false;
        let sobre;
        try { sobre = await cifrarClave(llave, rutSii, $('sii-clave').value); }
        finally { limpiarClave(); }  // cifrada o no, la clave ya no queda en el campo ni a la vista
        await api('/api/empresa/sii', json('PUT', sobre));
        pintarSii.vueltas = 0; await cargar();
        return true;
      });
      if (!guardado) {
        if (!pasoVigente()) vencerPaso();  // venció el plazo: vuelve al primer paso con su aviso
        else if (!$('f-sii').closest('[hidden]')) { limpiarClave(); err.textContent = 'Escribe tu RUT y tu clave del SII.'; }
        // si la persona dejó la tarjeta («← Volver» o salir de su cuenta), no hay nada que mostrar, pero la clave no
        // queda escrita en un campo escondido
        else limpiarClave();
        return;
      }
      $('sii-panel').scrollIntoView({ block: 'start', behavior: 'smooth' }); $('sii-titulo').focus({ preventScroll: true });
    } catch (x) {
      limpiarClave();
      // 403: se le pregunta al servidor si de verdad falta confirmar el celular (venció o se cerró). Si falta, vuelve
      // al primer paso y la persona decide pedir el código. Si no falta, el 403 es por otra cosa (por ejemplo, origen
      // no permitido): se muestra su mensaje y no se manda ningún SMS.
      if (x.status === 403 && (!(await leerSms()) || !pasoVigente())) { fijarPaso(0); pasoSms('f-sms'); err.textContent = AVISO_OTRA_VEZ; return; }
      err.textContent = x.message;
    }
  });
  // al salir de la cuenta no queda nada de esta persona: ni la terminación de su celular en los avisos
  document.addEventListener('miva:salir', () => {
    sinCanal = false; porWhatsApp = false; pideCelular = false; hayCodigo = false; celular4 = '';
    identityPlatform = false; fijarPaso(0);
    $('s-enviado').textContent = ''; prepararSms();
  });
  // al dejar la página (también al volver con la flecha «atrás») no queda escrita la clave ni el código
  window.addEventListener('pagehide', () => { limpiarClave(); $('s-codigo').value = ''; });
  // al volver a esta pestaña (por ejemplo, desde los mensajes del celular) con el plazo ya cumplido, se avisa al tiro:
  // con la página en segundo plano el reloj de arriba puede atrasarse. Si el plazo sigue, el aviso dice lo que queda.
  document.addEventListener('visibilitychange', () => {
    if (document.hidden || !pasoHasta) return;
    if (!pasoVigente()) vencerPaso();
    else if (!$('f-sii').hidden) pintarSms('f-sii');  // al volver, el plazo que de verdad queda
  });

  $('b-borrar-sii').addEventListener('click', async () => {
    if (!confirm('¿Borrar tu clave guardada? Tus datos dejarán de actualizarse solos.')) return;
    try { await api('/api/empresa/sii?empresa=' + encodeURIComponent(empresaMostrada), { method: 'DELETE' }); await cargar(); }
    catch (x) { $('sii-estado').textContent = x.message; }
  });

  $('f-eliminar').addEventListener('submit', async e => {
    e.preventDefault(); $('err-eliminar').textContent = '';
    if (!confirm('¿Eliminar tu cuenta y todos tus datos? No se puede deshacer.')) return;
    const v = $('del-pass').value;
    try { await api('/api/cuenta/eliminar', json('POST', conPassword ? { password: v } : { confirmar: v })); dejarAcceso('Tu cuenta y todos tus datos fueron eliminados.'); }
    catch (x) {
      // contraseña equivocada (el servidor responde 401): la persona sigue en su cuenta y lee el mensaje
      if (await sesionCerrada(x)) return;
      $('err-eliminar').textContent = x.message;
    }
  });

  // ---------- contabilidad ----------
  let reporte = 'resultados';
  const anio = periodo.value.slice(0, 4);
  $('conta-desde').value = anio + '-01'; $('conta-hasta').value = periodo.value;
  const celda = (tag, txt) => { const e = document.createElement(tag); e.textContent = txt; return e; };
  function tabla(cabeza, filas, pie) {
    const t = document.createElement('table'), th = t.createTHead().insertRow(), tb = t.createTBody();
    cabeza.forEach(h => th.append(celda('th', h)));
    filas.forEach(f => { const r = tb.insertRow(); f.forEach(v => r.append(celda('td', v))); });
    if (pie) { const r = t.createTFoot().insertRow(); pie.forEach(v => r.append(celda('td', v))); }
    return t;
  }
  async function pintarConta() {
    const out = $('conta-out'), d = $('conta-desde').value, h = $('conta-hasta').value;
    try {
      if (reporte === 'balance') {
        const b = await (await api(`/api/contabilidad/balance?desde=${d}&hasta=${h}`)).json();
        if (!b.cuentas.length) { out.replaceChildren(celda('p', 'Sin movimientos en este rango. Conecta tu empresa con el SII para traerlos.')); out.firstChild.className = 'vacio'; return; }
        const s = b.sumas, cols = ['debe', 'haber', 'deudor', 'acreedor', 'activo', 'pasivo', 'perdida', 'ganancia'];
        const res = b.resultado, fila = ['', 'Resultado del ejercicio', '', '', '', '', res < 0 ? clp(-res) : '', res > 0 ? clp(res) : '', res > 0 ? clp(res) : '', res < 0 ? clp(-res) : ''];
        const t = tabla(['Código', 'Cuenta', 'Debe', 'Haber', 'Deudor', 'Acreedor', 'Activo', 'Pasivo', 'Pérdida', 'Ganancia'],
          b.cuentas.map(c => [c.codigo, c.cuenta, ...cols.map(k => c[k] ? clp(c[k]) : '')]).concat([fila]),
          ['', 'Sumas iguales', ...cols.map(k => clp(s[k] + (k === 'activo' && res < 0 ? -res : 0) + (k === 'pasivo' && res > 0 ? res : 0) + (k === 'perdida' && res > 0 ? res : 0) + (k === 'ganancia' && res < 0 ? -res : 0)))]);
        out.replaceChildren(t);
      } else if (reporte === 'resultados') {
        const r = await (await api(`/api/contabilidad/resultados?desde=${d}&hasta=${h}`)).json();
        const t = tabla(['Estado de resultados', 'Monto'], [
          ['Ingresos de explotación', clp(r.ingresos)], ['Costo de ventas', clp(-r.costoVentas)], ['Margen bruto', clp(r.margenBruto)],
          ['Gastos de administración y ventas', clp(-r.gastosOperacion)], ['Otros resultados', clp(r.otrosResultados)],
          ['Resultado antes de impuesto', clp(r.resultadoAntesImpuesto)], ['Impuesto a la renta', clp(-r.impuestoRenta)]],
          ['Resultado del período', clp(r.resultadoNeto)]);
        t.className = 'er'; out.replaceChildren(t);
      } else {
        const g = await (await api(`/api/contabilidad/balance-general?hasta=${h}`)).json();
        const t = tabla(['Cuenta', 'Saldo'], g.detalle.map(x => [x.codigo + ' ' + x.cuenta, clp(x.tipo === 'activo' ? x.saldo : -x.saldo)]).concat([
          ['Total activos', clp(g.activos)], ['Total pasivos', clp(g.pasivos)], ['Patrimonio', clp(g.patrimonio)], ['Resultado del ejercicio', clp(g.resultadoEjercicio)]]),
          ['Activos = pasivos + patrimonio + resultado', g.cuadra ? 'Cuadra ✓' : 'No cuadra']);
        t.className = 'er'; out.replaceChildren(t);
      }
    } catch (x) { out.replaceChildren(celda('p', x.message)); out.firstChild.className = 'vacio'; }
  }
  document.querySelectorAll('[data-reporte]').forEach(b => b.addEventListener('click', () => {
    reporte = b.dataset.reporte;
    document.querySelectorAll('[data-reporte]').forEach(x => x.setAttribute('aria-pressed', x === b));
    pintarConta();
  }));
  ['conta-desde', 'conta-hasta'].forEach(id => $(id).addEventListener('change', pintarConta));
  $('b-clasificar').addEventListener('click', async () => {
    const b = $('b-clasificar'), ok = $('ok-clasificar');
    b.disabled = true; ok.textContent = 'Estamos ordenando tus compras…';
    try {
      const d = await (await api('/api/contabilidad/clasificar?periodo=' + encodeURIComponent(periodo.value), { method: 'POST' })).json();
      ok.textContent = d.pendientes ? `Listo: ordené ${d.clasificadas} de ${d.pendientes} compras.`
        : d.total === 0 || d.total == null ? 'Aún no hay compras de este período. Conecta tu empresa con el SII para traerlas.'
        : 'Tus compras ya estaban ordenadas. ✓';
      pintarConta();
    } catch (x) { ok.textContent = x.message; } finally { b.disabled = false; }
  });
  const pintarCierreOriginal = pintarCierre;
  pintarCierre = async datos => { await pintarCierreOriginal(datos); pintarConta(); };

  // «Regístrate» baja al formulario de la forma de entrar principal. También si ya estás en esta página
  // (un enlace al mismo #registro no recarga ni avisa: se maneja el clic directamente).
  // Con código (al celular o al correo) el mismo camino sirve para crear la cuenta; con contraseña se abre «Crear cuenta»
  function abrirRegistro() {
    if ($('v-acceso').hidden) return;
    irAlPrincipal();
    if (CANAL === 'clave') document.querySelector('[data-tab="registro"]').click();
    $(PANELES[CANAL]).closest('.panel').scrollIntoView({ block: 'start' });
    $(CANAL === 'clave' ? 'a-nombre' : FOCO[CANAL]).focus({ preventScroll: true });
  }
  document.addEventListener('click', e => {
    const a = e.target.closest('a[href$="#registro"]');
    if (!a || new URL(a.href, location.href).pathname !== location.pathname) return;
    e.preventDefault();
    const menu = $('menu-movil');
    if (menu && !menu.hidden) document.querySelector('[data-menu]').click();
    try { history.replaceState(null, '', '#registro'); } catch (x) {}
    abrirRegistro();
  });
  window.addEventListener('hashchange', () => { if (location.hash === '#registro') abrirRegistro(); irASueldos(); });
  if (location.hash === '#registro') document.querySelector('[data-tab="registro"]').click();

  cargar().catch(x => { ver('v-acceso'); $('ok-acceso').textContent = x.message; });
})();
