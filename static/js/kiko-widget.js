/*
 * Widget de chat de Kiko, el asistente con IA de Kickoff, para kickoffiva.cl.
 * Uso: <script src="https://TU-SERVIDOR/static/kiko-widget.js" data-api="https://TU-SERVIDOR" defer></script>
 * Opcionales: data-color (acento) y data-fondo (fondo del panel).
 * Sin foto: el asistente se muestra con un dibujo vectorial propio (el Agente K), inline, sin imágenes externas.
 * (Los nombres internos kiko-* y KIDZALITO_CFG se conservan para no romper la vista previa ni el CSS del sitio.)
 */
(function () {
  "use strict";
  var script = document.currentScript;
  // Configuración: atributos data-* del <script> o, si no hay, window.KIDZALITO_CFG (vista previa sin servidor)
  var CFG = window.KIDZALITO_CFG || {};
  function dato(k) { return (script && script.dataset && script.dataset[k]) || CFG[k] || ""; }
  var API = dato("api").replace(/\/$/, "");
  var ACENTO = dato("color") || "#b6f23a";
  var FONDO = dato("fondo") || "#0e1210";
  var WHATSAPP = dato("whatsapp").replace(/\D/g, "");
  var CLAVE = "kiko_sesion";
  var NOMBRE = "Kiko, el asistente con IA de Kickoff"; // 06-12-2026: dueño y cumplimiento (antes «el agente de Kickoff» y «Asistente de KickoffIVA»)
  var SALUDO =
    "Hola, soy Kiko, el asistente con IA de Kickoff.\nTe ayudo con tu IVA, el F29, multas o anotaciones del SII, y con nuestros planes. Detrás está el equipo. ¿En qué te puedo ayudar?";

  function guardado(k, v) {
    try {
      if (v === undefined) return localStorage.getItem(k);
      if (v === null) localStorage.removeItem(k);
      else localStorage.setItem(k, v);
    } catch (e) {}
    return null;
  }
  function nuevaSesion() {
    var a = new Uint8Array(16);
    (window.crypto || {}).getRandomValues ? crypto.getRandomValues(a) : a.forEach(function (_, i) { a[i] = Math.random() * 256; });
    return Array.prototype.map.call(a, function (b) { return ("0" + b.toString(16)).slice(-2); }).join("");
  }
  var sesion = guardado(CLAVE) || nuevaSesion();
  guardado(CLAVE, sesion);

  // El Agente K (12-2026): terno, lentes con reflejo y audífono, dibujado en SVG propio; liviano y sin derechos de terceros
  var RETRATO =
    '<svg viewBox="18 14 84 84" aria-hidden="true" focusable="false">' +
    '<path d="M22 112 Q24 86 42 82 L78 82 Q96 86 98 112 Z" fill="#1A1A1A"></path>' +
    '<path d="M52 82 L60 94 L68 82 Z" fill="#F4F4F0"></path>' +
    '<path d="M57 94 L60 90 L63 94 L61 106 L59 106 Z" fill="' + ACENTO + '"></path>' +
    '<ellipse cx="60" cy="48" rx="25" ry="27" fill="#F4F4F0"></ellipse>' +
    '<path d="M35 42 Q36 20 60 20 Q84 20 85 42 Q74 36 60 36 Q46 36 35 42 Z" fill="#0A0A0A"></path>' +
    '<rect x="38" y="44" width="19" height="13" rx="6" fill="#0A0A0A"></rect>' +
    '<rect x="63" y="44" width="19" height="13" rx="6" fill="#0A0A0A"></rect>' +
    '<rect x="56" y="48" width="8" height="3" rx="1.5" fill="#0A0A0A"></rect>' +
    '<path d="M41 47 L52 52" stroke="' + ACENTO + '" stroke-width="2" stroke-linecap="round"></path>' +
    '<path d="M66 47 L77 52" stroke="' + ACENTO + '" stroke-width="2" stroke-linecap="round"></path>' +
    '<path d="M52 66 Q60 72 68 66" stroke="#0A0A0A" stroke-width="2.6" fill="none" stroke-linecap="round"></path>' +
    '<circle cx="86" cy="56" r="4" fill="' + ACENTO + '"></circle>' +
    '</svg>';

  var css =
    ".kiko-btn{position:fixed;right:20px;bottom:20px;z-index:2147483000;height:56px;padding:0 20px 0 16px;border-radius:28px;border:0;cursor:pointer;background:" + ACENTO + ";color:#0b0d0c;font:600 15px/1 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;box-shadow:0 8px 24px rgba(0,0,0,.25);display:flex;align-items:center;gap:8px}" +
    ".kiko-btn:focus-visible{outline:3px solid #fff;outline-offset:2px}" +
    ".kiko-panel{position:fixed;right:20px;bottom:88px;z-index:2147483000;width:min(380px,calc(100vw - 32px));height:min(580px,calc(100vh - 120px));background:" + FONDO + ";color:#eef1ec;border:1px solid rgba(255,255,255,.1);border-radius:16px;box-shadow:0 16px 48px rgba(0,0,0,.4);display:none;flex-direction:column;overflow:hidden;padding:0;font:16px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}" +
    ".kiko-panel.abierto{display:flex}" +
    ".kiko-cab{display:flex;align-items:center;justify-content:space-between;padding:14px 16px;border-bottom:1px solid rgba(255,255,255,.1)}" +
    ".kiko-cab b{font-size:16px}.kiko-cab small{display:block;opacity:.85;font-size:14px}" +
    ".kiko-cab>div:last-child{display:flex;flex-shrink:0}" +
    ".kiko-cab button{background:none;border:0;color:inherit;opacity:.9;cursor:pointer;font-size:15px;min-height:46px;min-width:46px;padding:6px 10px}" +
    ".kiko-msgs{flex:1;overflow-y:auto;padding:16px;display:flex;flex-direction:column;gap:10px}" +
    ".kiko-m{max-width:85%;padding:10px 12px;border-radius:14px;white-space:pre-wrap;word-wrap:break-word}" +
    ".kiko-m a{color:" + ACENTO + "}" +
    ".kiko-k{align-self:flex-start;background:rgba(255,255,255,.07);border-bottom-left-radius:4px}" +
    ".kiko-u{align-self:flex-end;background:" + ACENTO + ";color:#0b0d0c;border-bottom-right-radius:4px}" +
    ".kiko-u a{color:inherit}" +
    ".kiko-escribiendo{opacity:.6;font-style:italic}" +
    ".kiko-form{display:flex;gap:8px;padding:12px;border-top:1px solid rgba(255,255,255,.1)}" +
    ".kiko-form textarea{flex:1;resize:none;height:44px;max-height:120px;padding:11px 12px;border-radius:12px;border:1px solid rgba(255,255,255,.15);background:rgba(0,0,0,.25);color:inherit;font:inherit}" +
    ".kiko-form button{border:0;border-radius:12px;padding:0 16px;background:" + ACENTO + ";color:#0b0d0c;font-weight:600;cursor:pointer}" +
    ".kiko-form button:disabled{opacity:.5;cursor:default}" +
    ".kiko-pie{font-size:16px;line-height:1.35;opacity:1;color:#fff;text-align:center;padding:0 12px 12px}" +
    /* el Agente K en un círculo: un dibujo SVG propio reemplaza la foto (no depende de ninguna imagen) */
    ".kiko-ini{display:inline-flex;align-items:flex-end;justify-content:center;overflow:hidden;flex-shrink:0;width:40px;height:40px;border-radius:50%;background:#0b0d0c;border:2px solid " + ACENTO + ";box-sizing:border-box}" +
    ".kiko-ini svg{display:block;width:88%;height:88%}" +
    ".kiko-btn .kiko-ini{margin-left:-8px;border-color:#0b0d0c}" +
    ".kiko-cab>div:first-child{display:flex;align-items:center;gap:10px}" +
    ".kiko-fila{display:flex;gap:8px;align-items:flex-end;align-self:flex-start;max-width:92%}" +
    ".kiko-fila .kiko-ini{width:28px;height:28px;border-width:1px}" +
    ".kiko-fila .kiko-m{max-width:none}" +
    ".kiko-pre{white-space:pre}" +
    ".kiko-fb{align-self:flex-start;display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:-4px}" +
    ".kiko-fb button{min-height:44px;min-width:44px;padding:0 14px;border-radius:22px;border:1px solid rgba(255,255,255,.35);background:transparent;color:inherit;font:600 16px/1 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;cursor:pointer}" +
    ".kiko-fb button:hover:not(:disabled){background:rgba(255,255,255,.12)}" +
    ".kiko-fb button:focus-visible{outline:3px solid #fff;outline-offset:2px}" +
    ".kiko-fb button:disabled{opacity:.55;cursor:default}" +
    ".kiko-fb button[aria-pressed=true]{opacity:1;border-color:" + ACENTO + ";color:" + ACENTO + "}" +
    ".kiko-fb .kiko-gracias{font-size:16px;font-weight:600;color:" + ACENTO + "}" +
    ".kiko-wa{color:" + ACENTO + ";font-weight:600}" +
    /* movimiento sobrio: el globo aparece y se va; el botón no salta */
    "@keyframes kiko-globo{0%{opacity:0;transform:translateY(8px) scale(.9)}12%,82%{opacity:1;transform:translateY(0) scale(1)}100%{opacity:0;transform:translateY(-4px) scale(.95)}}" +
    "@keyframes kiko-punto{0%,80%,100%{transform:translateY(0);opacity:.4}40%{transform:translateY(-5px);opacity:1}}" +
    "@keyframes kiko-entra{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}" +
    ".kiko-globo{position:fixed;right:20px;bottom:86px;z-index:2147483000;max-width:230px;background:#fff;color:#0b0d0c;border-radius:16px 16px 4px 16px;padding:10px 14px;font:600 15px/1.35 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;box-shadow:0 8px 24px rgba(0,0,0,.3);pointer-events:none;opacity:0}" +
    ".kiko-globo.visible{animation:kiko-globo 5s ease-in-out forwards}" +
    ".kiko-puntos{display:inline-flex;gap:4px;padding:2px 0}" +
    ".kiko-puntos i{width:7px;height:7px;border-radius:50%;background:currentColor;animation:kiko-punto 1.2s infinite}" +
    ".kiko-puntos i:nth-child(2){animation-delay:.15s}.kiko-puntos i:nth-child(3){animation-delay:.3s}" +
    ".kiko-m,.kiko-fila{animation:kiko-entra .25s ease-out}" +
    "@media (prefers-reduced-motion:reduce){.kiko-btn,.kiko-globo,.kiko-puntos i,.kiko-m,.kiko-fila{animation:none!important}.kiko-globo.visible{opacity:1}}" +
    "@media (max-width:560px){.kiko-pre{display:none}.kiko-globo{display:none!important}.kiko-btn{height:52px;padding:0 16px 0 10px;font-size:14px}" +
    // en el teléfono solo el círculo con el Agente K: así no tapa campos ni mensajes de error
    ".kiko-btn:has(.kiko-ini){width:52px;height:52px;padding:0;justify-content:center;border-radius:50%}.kiko-btn:has(.kiko-ini) .kiko-txt{display:none}.kiko-btn .kiko-ini{margin-left:0;width:44px;height:44px}.kiko-btn.escondido{display:none}}" +
    "@media (max-width:480px){.kiko-panel{right:8px;left:8px;width:auto;bottom:80px;height:calc(100vh - 100px)}.kiko-btn{right:12px;bottom:12px}}";

  var estilo = document.createElement("style");
  estilo.textContent = css;
  document.head.appendChild(estilo);

  var boton = document.createElement("button");
  boton.className = "kiko-btn";
  boton.setAttribute("aria-label", "Abrir el chat con " + NOMBRE);
  function retrato() {
    var s = document.createElement("span");
    s.className = "kiko-ini";
    s.setAttribute("aria-hidden", "true");
    s.innerHTML = RETRATO;
    return s;
  }
  boton.appendChild(retrato());
  var texto = document.createElement("span");
  texto.className = "kiko-txt";
  var pre = document.createElement("span");
  pre.className = "kiko-pre";
  pre.textContent = "Escríbele a ";
  texto.appendChild(pre);
  texto.appendChild(document.createTextNode("Kiko"));
  boton.appendChild(texto);

  var panel = document.createElement("section");
  panel.className = "kiko-panel";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", "Chat con " + NOMBRE);
  panel.innerHTML =
    '<div class="kiko-cab"><div><span class="kiko-ini" aria-hidden="true">' + RETRATO + '</span>' +
    '<div><b>Kiko</b><small>Asistente con IA de Kickoff · Respuestas automáticas · detrás está el equipo</small></div></div>' +
    '<div><button type="button" data-a="nuevo" title="Empezar de nuevo">Nuevo</button><button type="button" data-a="cerrar" aria-label="Cerrar">✕</button></div></div>' +
    '<div class="kiko-msgs" aria-live="polite"></div>' +
    '<form class="kiko-form"><textarea rows="1" placeholder="Escribe tu consulta…" aria-label="Mensaje" maxlength="2000"></textarea><button type="submit">Enviar</button></form>' +
    '<div class="kiko-pie">No compartas tu clave del SII por este chat. Orientación referencial, no asesoría tributaria.</div>';

  document.body.appendChild(panel);
  document.body.appendChild(boton);

  var msgs = panel.querySelector(".kiko-msgs");
  var form = panel.querySelector("form");
  var campo = form.querySelector("textarea");
  var enviar = form.querySelector("button");

  function escapar(t) {
    return t.replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function formatear(t) {
    return escapar(t)
      .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
      .replace(/(https?:\/\/[^\s<]+[^\s<.,;:!?)])/g, '<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>');
  }
  function agregar(texto, quien) {
    var d = document.createElement("div");
    d.className = "kiko-m " + (quien === "u" ? "kiko-u" : "kiko-k");
    d.innerHTML = formatear(texto);
    if (quien !== "u") {
      var fila = document.createElement("div");
      fila.className = "kiko-fila";
      fila.appendChild(retrato());
      fila.appendChild(d);
      msgs.appendChild(fila);
    } else {
      msgs.appendChild(d);
    }
    msgs.scrollTop = msgs.scrollHeight;
    return d;
  }
  // «Me sirvió / No me sirvió» bajo cada respuesta del agente: se manda solo {sesion, util}; se deshabilita tras votar.
  function votar(util, caja, botones) {
    botones.forEach(function (b) { b.disabled = true; });
    botones[util ? 0 : 1].setAttribute("aria-pressed", "true");
    var g = document.createElement("span");
    g.className = "kiko-gracias";
    g.setAttribute("role", "status");
    g.textContent = "Gracias";
    caja.appendChild(g);
    fetch(API + "/api/chat/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sesion: sesion, util: util }),
    }).catch(function () {});
  }
  function agregarFeedback() {
    var caja = document.createElement("div");
    caja.className = "kiko-fb";
    caja.setAttribute("role", "group");
    caja.setAttribute("aria-label", "¿Te sirvió esta respuesta?");
    var si = document.createElement("button");
    si.type = "button"; si.textContent = "Me sirvió";
    si.setAttribute("aria-label", "Me sirvió esta respuesta");
    var no = document.createElement("button");
    no.type = "button"; no.textContent = "No me sirvió";
    no.setAttribute("aria-label", "No me sirvió esta respuesta");
    var botones = [si, no];
    si.addEventListener("click", function () { votar(true, caja, botones); });
    no.addEventListener("click", function () { votar(false, caja, botones); });
    caja.appendChild(si);
    caja.appendChild(no);
    msgs.appendChild(caja);
    msgs.scrollTop = msgs.scrollHeight;
  }
  function saludar() {
    msgs.innerHTML = "";
    agregar(SALUDO, "k");
  }
  saludar();

  // Un globo sobrio que invita a escribir, como máximo tres veces (no molesta si el chat ya se abrió)
  var FRASES = ["Hola, soy Kiko, el asistente con IA de Kickoff. ¿Te ayudo?", "¿Tienes una duda de IVA? Escríbenos.", "¿Te llegó algo del SII? Revisamos tu caso.", "Te explicamos tu IVA del mes en simple."];
  var globo = document.createElement("div");
  globo.className = "kiko-globo";
  globo.setAttribute("aria-hidden", "true");
  document.body.appendChild(globo);
  var usado = false, vueltas = 0;
  function animar() {
    if (usado || panel.classList.contains("abierto") || document.hidden) return;
    if (vueltas < 3) {
      globo.textContent = FRASES[vueltas % FRASES.length];
      globo.classList.remove("visible");
      void globo.offsetWidth;
      globo.classList.add("visible");
    }
    vueltas++;
  }
  setTimeout(animar, 2500);
  setInterval(animar, 12000);

  // Escape cierra el chat; en el celular el botón se esconde mientras se escribe en un campo (así nunca tapa un input)
  function cerrarChat() {
    if (!panel.classList.contains("abierto")) return;
    panel.classList.remove("abierto");
    boton.setAttribute("aria-expanded", "false");
    boton.focus();
  }
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") cerrarChat(); });
  // un toque fuera del panel y del botón también lo cierra (sin devolver el foco: la persona ya tocó otra cosa)
  document.addEventListener("pointerdown", function (e) {
    if (!panel.classList.contains("abierto") || panel.contains(e.target) || boton.contains(e.target)) return;
    panel.classList.remove("abierto");
    boton.setAttribute("aria-expanded", "false");
  });
  function esCampo(el) { return el && /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) && !panel.contains(el); }
  // En el celular el botón también espera a que la persona baje de la primera pantalla: así no tapa el «Regístrate» del hero
  var enCampo = false;
  function movil() { return window.matchMedia("(max-width:560px)").matches; }
  function actualizarBoton() {
    boton.classList.toggle("escondido", movil() && (enCampo || (window.scrollY < 320 && !panel.classList.contains("abierto"))));
  }
  document.addEventListener("focusin", function (e) { if (esCampo(e.target)) { enCampo = true; actualizarBoton(); } });
  document.addEventListener("focusout", function (e) { if (esCampo(e.target)) { enCampo = false; actualizarBoton(); } });
  window.addEventListener("scroll", actualizarBoton, { passive: true });
  window.addEventListener("resize", actualizarBoton);
  actualizarBoton();

  boton.addEventListener("click", function () {
    usado = true;
    globo.classList.remove("visible");
    var abierto = panel.classList.toggle("abierto");
    boton.setAttribute("aria-expanded", abierto);
    if (abierto) campo.focus();
  });
  panel.addEventListener("click", function (e) {
    var a = e.target.getAttribute && e.target.getAttribute("data-a");
    if (a === "cerrar") {
      cerrarChat();
    } else if (a === "nuevo") {
      fetch(API + "/api/chat/reiniciar", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ sesion: sesion }) }).catch(function () {});
      sesion = nuevaSesion();
      guardado(CLAVE, sesion);
      saludar();
    }
  });
  campo.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      form.requestSubmit ? form.requestSubmit() : form.dispatchEvent(new Event("submit"));
    }
  });
  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var texto = campo.value.trim();
    if (!texto || enviar.disabled) return;
    campo.value = "";
    agregar(texto, "u");
    enviar.disabled = true;
    var espera = agregar("", "k");
    espera.classList.add("kiko-escribiendo");
    espera.setAttribute("aria-label", "Kiko está escribiendo");
    espera.innerHTML = '<span class="kiko-puntos" aria-hidden="true"><i></i><i></i><i></i></span>';
    fetch(API + "/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sesion: sesion, mensaje: texto }),
    })
      .then(function (r) {
        return r
          .json()
          .catch(function () {
            return {};
          })
          .then(function (j) {
            var msg = j.error || j.detail;
            if ((r.status === 429 || r.status === 403) && typeof msg === "string") throw new Error(msg);
            if (!r.ok || typeof j.respuesta !== "string") throw new Error("error");
            return j.respuesta;
          });
      })
      .then(function (respuesta) {
        (espera.parentNode.className === "kiko-fila" ? espera.parentNode : espera).remove();
        agregar(respuesta, "k");
        agregarFeedback();
      })
      .catch(function (err) {
        (espera.parentNode.className === "kiko-fila" ? espera.parentNode : espera).remove();
        agregar(err.message && err.message !== "error" && err.message.indexOf("fetch") < 0 ? err.message : "No pude conectarme. Inténtalo de nuevo en un rato.", "k");
      })
      .then(function () {
        enviar.disabled = false;
        campo.focus();
      });
  });
})();
