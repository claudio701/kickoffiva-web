/* Verificación por Identity Platform. Esta página nunca pide la clave del SII. */
const $ = id => document.getElementById(id);
const ruta = '/api/sii/verificacion-sms';
const fEnvio = $('f-envio'), fConfirmar = $('f-confirmar');
const numero = $('telefono'), codigo = $('codigo'), aviso = $('error'), estado = $('estado');
const enviar = $('pedir'), confirmar = $('confirmar'), reenviar = $('reenviar');
let firebase, comprobante, idToken, telefonoEscrito;
let enCurso = false, saliendo = false;

async function cargarFirebase() {
  if (!firebase) {
    const [{ initializeApp }, sdk] = await Promise.all([
      import('https://www.gstatic.com/firebasejs/13.4.0/firebase-app.js'),
      import('https://www.gstatic.com/firebasejs/13.4.0/firebase-auth.js'),
    ]);
    const configuracion = JSON.parse($('verificacion').dataset.firebase);
    const app = initializeApp(configuracion);
    const auth = sdk.initializeAuth(app, { persistence: sdk.inMemoryPersistence });
    auth.tenantId = configuracion.tenantId;
    auth.languageCode = 'es';
    firebase = { auth, sdk };
  }
  return firebase;
}

async function post(sufijo, datos) {
  return fetch(ruta + sufijo, {
    method: 'POST',
    credentials: 'same-origin',
    redirect: 'error',
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(datos),
  });
}

async function conBotonesBloqueados(tarea) {
  if (enCurso || saliendo) return;
  enCurso = true;
  enviar.disabled = confirmar.disabled = reenviar.disabled = true;
  aviso.textContent = '';
  try { await tarea(); }
  finally {
    enCurso = false;
    enviar.disabled = confirmar.disabled = reenviar.disabled = false;
  }
}

function volverAlEnvio() {
  comprobante = idToken = telefonoEscrito = undefined;
  codigo.value = '';
  $('campo-codigo').hidden = false;
  confirmar.textContent = 'Confirmar';
  fEnvio.hidden = false;
  fConfirmar.hidden = true;
}

async function pedirCodigo() {
  const escrito = numero ? numero.value.trim() : '';
  if (numero && !/^(56)?9[0-9]{8}$/.test(escrito.replace(/\D/g, ''))) {
    aviso.textContent = 'Escribe un número de celular chileno.';
    numero.focus();
    return;
  }
  let verificador;
  estado.textContent = 'Preparando el envío…';
  try {
    const { auth, sdk } = await cargarFirebase();
    if (saliendo) return;
    const r = await post('', { telefono: escrito, identityPlatform: true });
    if (!r.ok) {
      estado.textContent = '';
      if (r.status === 429) aviso.textContent = 'Espera antes de volver a pedir un código.';
      else if (r.status === 401) aviso.textContent = 'Tu sesión se cerró. Vuelve a Mi IVA e ingresa de nuevo.';
      else aviso.textContent = 'No pudimos preparar el envío. Vuelve a Mi IVA e inténtalo de nuevo.';
      return;
    }
    const datos = await r.json();
    if (saliendo) return;
    if (!datos.identityPlatform || !/^\+569[0-9]{8}$/.test(datos.telefono || '')) {
      estado.textContent = '';
      aviso.textContent = 'Cambió el canal de envío. Vuelve a Mi IVA e inténtalo de nuevo.';
      return;
    }
    volverAlEnvio();
    estado.textContent = 'Completa la verificación de Google si aparece.';
    verificador = new sdk.RecaptchaVerifier(auth, 'recaptcha', {});
    const resultado = await sdk.signInWithPhoneNumber(auth, datos.telefono, verificador);
    if (saliendo) return;
    comprobante = resultado;
    telefonoEscrito = escrito;
    estado.textContent = 'Enviamos un código por mensaje de texto. Escribe el último que recibiste.';
    fEnvio.hidden = true;
    fConfirmar.hidden = false;
    codigo.focus();
  } catch {
    estado.textContent = '';
    aviso.textContent = 'No pudimos enviarte el código. Inténtalo más tarde.';
  } finally {
    if (verificador) {
      try { verificador.clear(); } catch { /* El intento ya terminó. */ }
    }
  }
}

async function confirmarCodigo() {
  if (!comprobante && !idToken) return;
  if (!idToken) {
    if (!/^[0-9]{6}$/.test(codigo.value.trim())) {
      aviso.textContent = 'Escribe los 6 números del código.';
      codigo.focus();
      return;
    }
    const { auth, sdk } = firebase;
    try {
      const resultado = await comprobante.confirm(codigo.value.trim());
      const token = await resultado.user.getIdToken();
      if (saliendo) return;
      idToken = token;
      comprobante = undefined;
      $('campo-codigo').hidden = true;
      confirmar.textContent = 'Reintentar confirmación';
    } catch {
      aviso.textContent = 'No pudimos verificar el código. Revísalo o pide otro.';
      codigo.focus();
      return;
    } finally {
      codigo.value = '';
      await sdk.signOut(auth).catch(() => {});
    }
  }
  if (saliendo) return;
  estado.textContent = 'Confirmando tu celular…';
  try {
    const r = await post('/confirmar', { idToken, telefono: telefonoEscrito }).catch(() => null);
    if (saliendo) return;
    let vigente = false;
    if (!r || r.status === 401) {
      const actual = await fetch(ruta, { credentials: 'same-origin', redirect: 'error', cache: 'no-store' });
      if (!actual.ok) throw new Error();
      const datos = await actual.json();
      if (typeof datos?.vigente !== 'boolean') throw new Error();
      vigente = datos.vigente;
      if (saliendo) return;
    }
    if (r?.ok || vigente) {
      idToken = telefonoEscrito = undefined;
      window.location.replace('/mi-iva#sii-panel');
      return;
    }
    if (!r) throw new Error();
    estado.textContent = '';
    if (r.status === 401) {
      volverAlEnvio();
      aviso.textContent = 'La confirmación ya no sirve. Pide otro código o vuelve a ingresar a Mi IVA.';
      enviar.focus();
      return;
    }
    aviso.textContent = 'No pudimos completar la confirmación. Espera e inténtalo de nuevo.';
  } catch {
    estado.textContent = '';
    aviso.textContent = 'No hay conexión. Reintenta la confirmación cuando vuelva.';
  }
}

fEnvio.addEventListener('submit', e => { e.preventDefault(); conBotonesBloqueados(pedirCodigo); });
fConfirmar.addEventListener('submit', e => { e.preventDefault(); conBotonesBloqueados(confirmarCodigo); });
reenviar.addEventListener('click', () => conBotonesBloqueados(pedirCodigo));
enviar.disabled = false;
window.addEventListener('pagehide', () => {
  saliendo = true;
  volverAlEnvio();
  if (numero) numero.value = '';
});
window.addEventListener('pageshow', e => { if (e.persisted) window.location.reload(); });
