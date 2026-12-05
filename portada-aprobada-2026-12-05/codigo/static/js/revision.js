/* Revisión tributaria gratis: formulario con revisión campo por campo. El mensaje final depende de si Mi IVA ya se puede
   conectar con el SII (data-sii-conectable, puesto por la plantilla). 03-12-2026: sin la vía del mandato en sii.cl. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const f = $('f-revision');
  if (!f) return;
  const V = window.KickoffValidar;
  const limpio = t => String(t || '').replace(/\s+/g, ' ').trim();
  const reglas = {
    'r-nombre': v => limpio(v).length >= 2 && /[a-záéíóúñü]/i.test(v) && !/\d/.test(v) ? '' : 'Escribe tu nombre (solo letras).',
    'r-rut': v => V.rutValido(v) ? '' : 'Este RUT no existe: revisa los números y el dígito verificador.',
    'r-email': v => /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(limpio(v)) ? '' : 'Revisa tu correo (ej: nombre@gmail.com).',
    'r-tel': v => !limpio(v) || /^(\+?56)?9\d{8}$/.test(String(v).replace(/[\s().-]/g, '')) ? '' : 'Revisa tu WhatsApp (ej: +56 9 1234 5678).',
  };

  f.addEventListener('submit', async e => {
    e.preventDefault();
    $('err-revision').textContent = ''; $('ok-revision').textContent = '';
    const ok = V.campos(reglas);
    const chk = $('r-acepta').closest('.chk');
    chk.classList.toggle('chk-error', !$('r-acepta').checked);
    if (!ok || !$('r-acepta').checked) {
      $('err-revision').textContent = !ok ? 'Hay datos por corregir: están marcados en rojo.' : 'Marca la casilla de autorización para que podamos revisar.';
      return;
    }
    const b = f.querySelector('button[type=submit]'); b.disabled = true;
    try {
      const r = await fetch('/api/revision', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          nombre: limpio($('r-nombre').value), rut: $('r-rut').value, email: limpio($('r-email').value),
          telefono: limpio($('r-tel').value), que_pasa: $('r-que').value, mandato: false,
          acepta: true, origen: 'web',
        }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.error || d.detail || 'No pudimos registrar tu solicitud. Intenta de nuevo.');
      const conectable = f.dataset.siiConectable === '1';
      f.reset();
      const aviso = $('ok-revision'); aviso.replaceChildren();
      if (conectable) {
        aviso.append('✔ Recibimos tu solicitud. Ahora crea tu cuenta en Mi IVA: te llega un código y, con otro código, puedes ingresar tú tu clave del SII. Si tomamos tu caso, te enviamos por correo el nombre y RUT del profesional a cargo. ');
        const a = document.createElement('a'); a.href = '/mi-iva#registro'; a.textContent = 'Crear mi cuenta en Mi IVA';
        aviso.append(a);
      } else {
        aviso.textContent = '✔ Recibimos tu solicitud. Si tomamos tu caso, te enviamos por correo el nombre y RUT del profesional a cargo. Por ahora no necesitas ingresar tu clave del SII.';
      }
      aviso.scrollIntoView({ block: 'center' });
    } catch (x) { $('err-revision').textContent = x.message; } finally { b.disabled = false; }
  });
})();
