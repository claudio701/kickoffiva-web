import { Link } from "react-router";

/**
 * TÉRMINOS Y CONDICIONES — página legal estática.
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

export default function Terminos() {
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
          Términos y Condiciones
        </h1>
        <p className="mt-4 max-w-2xl text-[0.95rem] leading-relaxed text-[#F4F1E8]/70">
          Estos Términos y Condiciones regulan el uso de la plataforma KickoffIVA (en adelante, la
          "Plataforma"), operada por <strong className="text-[#F4F1E8]">Consultora Kickoff SpA</strong>, RUT{" "}
          <strong className="text-[#F4F1E8]">[RUT EMPRESA]</strong>, con domicilio en{" "}
          <strong className="text-[#F4F1E8]">Santa Beatriz 111, Of. 607-608, Providencia, Santiago</strong> (en adelante, "KickoffIVA"). Al
          registrarte o usar la Plataforma aceptas íntegramente estos términos.
        </p>

        <Seccion titulo="1. El servicio">
          <p>
            KickoffIVA es una plataforma de apoyo tributario para pymes chilenas que ofrece: (i) el
            cálculo estimado del IVA y del total del formulario 29 de cada mes, publicado el día 28;
            (ii) un orden tributario mensual con tareas y recordatorios; (iii) el monitoreo de
            anotaciones y multas del Servicio de Impuestos Internos ("SII"); y (iv) un catálogo de
            gestiones puntuales a precio fijo (levantamiento de anotaciones, rebaja de multas,
            regularización de F29 atrasados, convenios de pago con Tesorería) y el Plan a Todo
            Evento de suscripción mensual.
          </p>
        </Seccion>

        <Seccion titulo="2. Precios">
          <p>
            Todos los precios publicados en la Plataforma están expresados en pesos chilenos e{" "}
            <strong className="text-[#F4F1E8]">incluyen IVA</strong>. Las gestiones marcadas como
            "desde" corresponden a un precio base: el valor exacto se cotiza según los antecedentes
            de cada caso y se informa al cliente antes de iniciar cualquier trabajo. Ninguna gestión
            se ejecuta sin que el cliente conozca y acepte su precio.
          </p>
        </Seccion>

        <Seccion titulo="3. Gestiones y plazos">
          <p>
            Cada gestión del catálogo indica su plazo estimado en días hábiles. Los plazos comienzan
            a correr desde que el cliente entrega los antecedentes completos y paga el valor
            cotizado. KickoffIVA mantiene al cliente informado del estado de cada gestión
            (Solicitada → En curso → Resuelta) dentro de la misma Plataforma. Los plazos son de
            buena fe y pueden verse afectados por los tiempos de respuesta propios del SII u otros
            organismos públicos.
          </p>
        </Seccion>

        <Seccion titulo="4. Garantía Anti-Multa">
          <p>
            En el servicio de levantamiento de anotaciones, KickoffIVA garantiza contractualmente el{" "}
            <strong className="text-[#F4F1E8]">
              levantamiento de la anotación dentro de 10 días hábiles
            </strong>
            . Si no se cumple este plazo por causas imputables a KickoffIVA, el cliente tendrá
            derecho a la{" "}
            <strong className="text-[#F4F1E8]">devolución del 50% del fee pagado</strong> por esa
            gestión. Esta garantía se formaliza en el contrato de servicios (Cláusula Sexta) y
            constituye la única compensación asociada al plazo de levantamiento. KickoffIVA no paga
            ni reembolsa multas, intereses ni reajustes determinados por el SII.
          </p>
        </Seccion>

        <Seccion titulo="5. Rol auxiliar frente al SII">
          <p>
            KickoffIVA actúa como un auxiliar del contribuyente. Las cifras, proyecciones y
            recordatorios publicados en la Plataforma son{" "}
            <strong className="text-[#F4F1E8]">estimaciones de apoyo</strong> y no reemplazan los
            documentos oficiales. Ante cualquier diferencia,{" "}
            <strong className="text-[#F4F1E8]">
              prevalece siempre la constancia y propuesta oficial del SII
            </strong>
            . La obligación de declarar y pagar impuestos dentro de plazo es y seguirá siendo del
            contribuyente.
          </p>
        </Seccion>

        <Seccion titulo="6. Suspensión por mora">
          <p>
            El incumplimiento de pago de una gestión cotizada o de la suscripción mensual faculta a
            KickoffIVA a suspender la ejecución de los servicios pendientes y el acceso a las
            funciones pagadas de la Plataforma, mientras dure la mora. Los servicios ya ejecutados y
            los pagos ya realizados no se ven afectados.
          </p>
        </Seccion>

        <Seccion titulo="7. Limitación de responsabilidad">
          <p>
            KickoffIVA responderá únicamente por los daños directos causados por dolo o culpa grave
            en la prestación del servicio, hasta un monto máximo equivalente a los fees efectivamente
            pagados por el cliente en los últimos tres meses. KickoffIVA no será responsable por:
            (i) decisiones, resoluciones o demoras del SII, Tesorería u otros organismos públicos;
            (ii) multas o intereses originados en información incompleta o inexacta entregada por el
            cliente; ni (iii) lucro cesante o daños indirectos.
          </p>
        </Seccion>

        <Seccion titulo="8. Ley aplicable y jurisdicción">
          <p>
            Estos Términos y Condiciones se rigen por las leyes de la República de Chile. Cualquier
            controversia derivada de su interpretación o cumplimiento será sometida a los tribunales
            ordinarios de justicia con domicilio en Chile.
          </p>
        </Seccion>

        <p className="mt-10 max-w-2xl text-[0.82rem] leading-relaxed text-[#F4F1E8]/50">
          ¿Dudas sobre estos términos? Escríbenos a{" "}
          <a
            href="mailto:contacto@kickoff.cl"
            className="border-b border-[#F4F1E8]/30 text-[#F4F1E8]/70 hover:text-[#D2FD78]"
          >
            contacto@kickoff.cl
          </a>
          . Última actualización: diciembre de 2026.
        </p>
      </main>

      <footer className="flex flex-wrap items-baseline justify-between gap-3 border-t border-[#F4F1E8]/20 px-5 py-6 font-mono text-[0.7rem] uppercase tracking-[0.12em] text-[#F4F1E8]/40 md:px-12">
        <span>© Kickoff — Consultora integral para pymes, Chile</span>
        <span className="flex flex-wrap gap-x-6 gap-y-2">
          <span className="text-[#D2FD78]">Términos y condiciones</span>
          <Link to="/privacidad" className="border-b border-[#F4F1E8]/30 text-[#F4F1E8]/60 hover:text-[#D2FD78]">
            Política de privacidad
          </Link>
        </span>
      </footer>
    </div>
  );
}
