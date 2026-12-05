import { Link } from "react-router";

/**
 * POLÍTICA DE PRIVACIDAD — página legal estática.
 * Mismo lenguaje visual del sitio: negro #0C0C0A · ácido #D2FD78 · papel #F4F1E8.
 */

function Seccion({ titulo, children }: { titulo: string; children: React.ReactNode }) {
  return (
    <section className="border-t border-[#F4F1E8]/20 py-8">
      <h2 className="flex items-center gap-3 font-mono text-[0.74rem] uppercase tracking-[0.18em] text-[#F4F1E8]/50">
        <span className="h-[1.5px] w-8 bg-[#D2FD78]" />
        {titulo}
      </h2>
      <div className="mt-4 max-w-3xl space-y-3 text-[0.95rem] leading-relaxed text-[#F4F1E8]/80">
        {children}
      </div>
    </section>
  );
}

export default function Privacidad() {
  return (
    <div className="propuesta-b min-h-screen bg-[#0C0C0A] font-[Archivo] text-[#F4F1E8] antialiased">
      <header className="flex items-center justify-between border-b border-[#F4F1E8]/20 px-5 py-4 md:px-12">
        <Link to="/" className="font-[Archivo_Black] text-xl tracking-tight">
          KICKOFF<span className="text-[#D2FD78]">IVA</span>
        </Link>
        <Link
          to="/"
          className="font-mono text-[0.7rem] uppercase tracking-[0.2em] text-[#F4F1E8]/60 hover:text-[#D2FD78]"
        >
          ← Volver
        </Link>
      </header>

      <main className="mx-auto max-w-4xl px-5 pb-20 pt-12 md:px-12">
        <p className="mb-3 font-mono text-[0.72rem] uppercase tracking-[0.2em] text-[#FF3B2F]">
          Documento legal
        </p>
        <h1 className="font-[Archivo_Black] text-4xl uppercase leading-none tracking-tight md:text-6xl">
          Política de Privacidad
        </h1>
        <p className="mt-4 max-w-2xl text-[0.95rem] leading-relaxed text-[#F4F1E8]/70">
          La presente Política de Privacidad describe cómo{" "}
          <strong className="text-[#F4F1E8]">Consultora Kickoff SpA</strong>, RUT{" "}
          <strong className="text-[#F4F1E8]">[RUT EMPRESA]</strong>, con domicilio en{" "}
          <strong className="text-[#F4F1E8]">Santa Beatriz 111, Of. 607-608, Providencia, Santiago</strong> (en adelante, "KickoffIVA"),
          trata los datos personales de los usuarios de la plataforma KickoffIVA (la "Plataforma").
        </p>

        <Seccion titulo="1. Datos que tratamos">
          <p>Para prestar el servicio tratamos las siguientes categorías de datos:</p>
          <ul className="list-none space-y-2">
            {[
              "Identificación: nombre, correo electrónico y RUT del usuario y de su empresa.",
              "Datos tributarios: ventas, compras, débito y crédito fiscal, remanentes, PPM, retenciones, historial de formularios 29, anotaciones y multas.",
              "Credenciales de acceso al SII (clave tributaria o certificado digital), almacenadas exclusivamente cifradas con AES-256-GCM y usadas solo para las gestiones autorizadas.",
              "Documentos que el cliente adjunta a sus solicitudes (antecedentes de empresa, notificaciones del SII, respaldos).",
              "Datos de uso y pago: solicitudes de gestiones, estados de las gestiones y confirmaciones de pago (sin almacenar números de tarjeta).",
            ].map((t) => (
              <li key={t} className="border-b border-[#F4F1E8]/15 pb-2">
                <span className="mr-2 text-[#D2FD78]">▸</span>
                {t}
              </li>
            ))}
          </ul>
        </Seccion>

        <Seccion titulo="2. Finalidades del tratamiento">
          <p>Usamos los datos únicamente para:</p>
          <ul className="list-none space-y-2">
            {[
              "Calcular y publicar el cierre mensual de IVA y el total del F29.",
              "Monitorear anotaciones, multas y plazos tributarios, y enviar recordatorios y avisos de seguimiento.",
              "Ejecutar las gestiones contratadas ante el SII, Tesorería u otros organismos.",
              "Procesar pagos y emitir la documentación tributaria correspondiente.",
              "Responder consultas y cumplir obligaciones legales y contables.",
            ].map((t) => (
              <li key={t} className="border-b border-[#F4F1E8]/15 pb-2">
                <span className="mr-2 text-[#D2FD78]">▸</span>
                {t}
              </li>
            ))}
          </ul>
          <p>
            No vendemos datos personales ni los usamos para fines distintos de los aquí descritos.
          </p>
        </Seccion>

        <Seccion titulo="3. Base del tratamiento: consentimiento">
          <p>
            El tratamiento se funda en el{" "}
            <strong className="text-[#F4F1E8]">consentimiento libre, específico e informado</strong>{" "}
            que el titular otorga al registrarse en la Plataforma, conectar su cuenta del SII o
            adjuntar antecedentes. El consentimiento puede ser revocado en cualquier momento
            escribiendo a{" "}
            <a
              href="mailto:contacto@kickoff.cl"
              className="border-b border-[#F4F1E8]/30 text-[#F4F1E8] hover:text-[#D2FD78]"
            >
              contacto@kickoff.cl
            </a>
            , lo que puede implicar la imposibilidad de seguir prestando el servicio.
          </p>
        </Seccion>

        <Seccion titulo="4. Encargados de tratamiento">
          <p>
            Para operar la Plataforma compartimos datos con encargados que los procesan por cuenta
            nuestra y bajo instrucciones contractuales:
          </p>
          <ul className="list-none space-y-2">
            {[
              "Meta Platforms (WhatsApp Business): envío de avisos y seguimiento de gestiones al número autorizado por el cliente.",
              "Proveedor de correo saliente (SMTP): envío de notificaciones por email.",
              "Transbank (Webpay): procesamiento de pagos con tarjeta; los datos de la tarjeta los procesa Transbank directamente y nunca pasan por nuestros servidores.",
            ].map((t) => (
              <li key={t} className="border-b border-[#F4F1E8]/15 pb-2">
                <span className="mr-2 text-[#D2FD78]">▸</span>
                {t}
              </li>
            ))}
          </ul>
        </Seccion>

        <Seccion titulo="5. Derechos de los titulares (ARCO)">
          <p>
            Puedes ejercer tus derechos de{" "}
            <strong className="text-[#F4F1E8]">acceso, rectificación, cancelación y oposición</strong>{" "}
            (ARCO) sobre tus datos personales escribiendo a{" "}
            <a
              href="mailto:contacto@kickoff.cl"
              className="border-b border-[#F4F1E8]/30 text-[#F4F1E8] hover:text-[#D2FD78]"
            >
              contacto@kickoff.cl
            </a>
            . Responderemos tu solicitud dentro de los plazos legales.
          </p>
        </Seccion>

        <Seccion titulo="6. Marco legal">
          <p>
            El tratamiento de datos personales se rige por la{" "}
            <strong className="text-[#F4F1E8]">Ley N° 19.628</strong> sobre protección de la vida
            privada y, desde su entrada en vigencia el{" "}
            <strong className="text-[#F4F1E8]">1 de diciembre de 2026</strong>, por la{" "}
            <strong className="text-[#F4F1E8]">Ley N° 21.719</strong> de protección de datos
            personales, incluidas las nuevas obligaciones y derechos que esta introduce.
          </p>
        </Seccion>

        <Seccion titulo="7. Retención y eliminación">
          <p>
            Conservamos los datos mientras dure la relación contractual y, después, durante los
            plazos exigidos por la legislación tributaria y contable chilena. Las credenciales del
            SII se eliminan al cierre de la cuenta o cuando el cliente revoca su autorización.
            Cumplidos los plazos de retención, los datos se eliminan o anonimizan de forma segura.
          </p>
        </Seccion>

        <Seccion titulo="8. Contacto">
          <p>
            Para cualquier consulta sobre esta política o sobre el tratamiento de tus datos,
            escríbenos a{" "}
            <a
              href="mailto:contacto@kickoff.cl"
              className="border-b border-[#F4F1E8]/30 text-[#F4F1E8] hover:text-[#D2FD78]"
            >
              contacto@kickoff.cl
            </a>{" "}
            o a nuestro domicilio en Santa Beatriz 111, Of. 607-608, Providencia, Santiago.
          </p>
        </Seccion>

        <p className="mt-10 max-w-2xl text-[0.82rem] leading-relaxed text-[#F4F1E8]/50">
          Última actualización: diciembre de 2026.
        </p>
      </main>

      <footer className="flex flex-wrap items-baseline justify-between gap-3 border-t border-[#F4F1E8]/20 px-5 py-6 font-mono text-[0.7rem] uppercase tracking-[0.12em] text-[#F4F1E8]/40 md:px-12">
        <span>© Kickoff — Consultora integral para pymes, Chile</span>
        <span className="flex flex-wrap gap-x-6 gap-y-2">
          <Link to="/terminos" className="border-b border-[#F4F1E8]/30 text-[#F4F1E8]/60 hover:text-[#D2FD78]">
            Términos y condiciones
          </Link>
          <span className="text-[#D2FD78]">Política de privacidad</span>
        </span>
      </footer>
    </div>
  );
}
