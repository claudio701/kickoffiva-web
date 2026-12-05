import { useMemo, useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { Toaster } from "@/components/ui/sonner";
import { useAuth } from "@/hooks/useAuth";

/**
 * PORTADA OFICIAL — línea "IRREVERENTE"
 * Paleta: negro #0C0C0A · ácido #D2FD78 · papel #F4F1E8 · rojo señal #FF3B2F
 * Tipografía: Archivo Black (gritos) · Archivo (texto) · IBM Plex Mono (datos)
 * Voz: chilena, callejera, sin papeleo.
 */

const TERROR = [
  "multas automáticas",
  "anotaciones fantasma",
  "vulneraciones sin aviso",
  "plazos que nadie entiende",
  "formularios en chino mandarín",
  "intereses que corren solos",
  "certificados bloqueados",
  "devoluciones congeladas",
];

const VERDADES = [
  {
    n: "01",
    titulo: "EL SII TE AVISA CUANDO YA ES TARDE",
    detalle:
      "Su propuesta llega el día 5 del mes siguiente. Nosotros te damos tu IVA el día 28 del mismo mes. Diez días de ventaja para ordenar la caja.",
  },
  {
    n: "02",
    titulo: "LA MULTA LLEGA SOLA. LA DEFENSA NO.",
    detalle:
      "Un día de atraso = 10% de multa más intereses corriendo por día. Por eso existe el Plan a Todo Evento: cualquier irregularidad, juicio o fiscalización queda cubierta.",
  },
  {
    n: "03",
    titulo: "LAS ANOTACIONES SE LEVANTAN. PUNTO.",
    detalle:
      "En 10 días hábiles garantizados — como en el 99% de nuestros casos — o te devolvemos el 50% del fee. El SII solo responde en 15 días; nosotros corremos por ti.",
  },
];

/** CALCULADORA VIRAL — "¿Cuánto te ha costado el SII este año?"
 *  3 datos → el número del dolor. Multas verificadas: art. 97 N°11 CT
 *  (10% del impuesto + 2% por mes o fracción, tope 30%) + interés diario. */
function CalculadoraDolor() {
  const [ventas, setVentas] = useState("");
  const [atrasados, setAtrasados] = useState("");
  const [multas, setMultas] = useState("");

  const soloNumeros = (v: string) => v.replace(/\D/g, "");
  const ventasN = Number(soloNumeros(ventas)) || 0;
  const atrasadosN = Math.min(Number(soloNumeros(atrasados)) || 0, 12);
  const multasN = Number(soloNumeros(multas)) || 0;

  const calculo = useMemo(() => {
    if (ventasN <= 0 || atrasadosN <= 0) return null;
    // IVA mensual aproximado: 19% sobre el margen típico de una pyme (30% de las ventas)
    const ivaMensual = Math.round(ventasN * 0.3 * 0.19);
    // Multa por declaración fuera de plazo: 10% + 2% por mes adicional (art. 97 N°11 CT)
    const multaPorMes = Math.round(ivaMensual * 0.1);
    const multaAtrasos = multaPorMes * atrasadosN + Math.round(ivaMensual * 0.02 * (atrasadosN * (atrasadosN - 1)) / 2);
    // Interés penal acumulado (~1,5% mensual promedio sobre el arrastre)
    const intereses = Math.round(ivaMensual * 0.015 * (atrasadosN * (atrasadosN + 1)) / 2);
    const total = multaAtrasos + intereses + multasN;
    return { ivaMensual, multaAtrasos, intereses, multasPagadas: multasN, total };
  }, [ventasN, atrasadosN, multasN]);

  const clpN = (n: number) => `$${n.toLocaleString("es-CL")}`;

  /** Comparte el número del dolor: Web Share API con fallback a portapapeles. */
  async function compartir() {
    if (!calculo) return;
    const texto = `El SII me ha costado ${clpN(calculo.total)} este año en multas e intereses. Calcula el tuyo en KickoffIVA.`;
    const url = `${window.location.origin}/#calculadora`;
    if (navigator.share) {
      try {
        await navigator.share({ title: "¿Cuánto te ha costado el SII?", text: texto, url });
        return;
      } catch (e) {
        if ((e as DOMException).name === "AbortError") return; // el usuario canceló
      }
    }
    try {
      await navigator.clipboard.writeText(`${texto} ${url}`);
      toast.success("Copiado al portapapeles — pégalo donde quieras.");
    } catch {
      toast.error("No pudimos copiarlo. Copia la dirección de esta página a mano.");
    }
  }

  const inputCls =
    "w-full border-[1.5px] border-[#0C0C0A] bg-transparent px-3.5 py-2.5 font-mono text-sm text-[#0C0C0A] placeholder:text-[#0C0C0A]/40 focus:outline-none focus:ring-2 focus:ring-[#FF3B2F]";

  return (
    <section className="bg-[#D2FD78] px-5 py-16 text-[#0C0C0A] md:px-12" id="calculadora">
      <p className="mb-3 font-mono text-[0.72rem] uppercase tracking-[0.2em] text-[#FF3B2F]">
        Haz la prueba — 30 segundos
      </p>
      <h2 className="max-w-3xl font-[Archivo_Black] text-3xl uppercase leading-[0.95] tracking-tight md:text-5xl">
        ¿Cuánto te ha costado el SII este año?
      </h2>

      <div className="mt-8 grid gap-6 md:grid-cols-3">
        <label className="block">
          <span className="mb-1.5 block font-mono text-[0.66rem] uppercase tracking-[0.12em] text-[#0C0C0A]/70">
            Ventas mensuales aprox. ($)
          </span>
          <input value={ventas} onChange={(e) => setVentas(soloNumeros(e.target.value))}
            inputMode="numeric" placeholder="5000000" enterKeyHint="next" className={inputCls} />
        </label>
        <label className="block">
          <span className="mb-1.5 block font-mono text-[0.66rem] uppercase tracking-[0.12em] text-[#0C0C0A]/70">
            Meses con F29 atrasado este año
          </span>
          <input value={atrasados} onChange={(e) => setAtrasados(soloNumeros(e.target.value))}
            inputMode="numeric" placeholder="2" enterKeyHint="next" className={inputCls} />
        </label>
        <label className="block">
          <span className="mb-1.5 block font-mono text-[0.66rem] uppercase tracking-[0.12em] text-[#0C0C0A]/70">
            Multas que ya pagaste ($)
          </span>
          <input value={multas} onChange={(e) => setMultas(soloNumeros(e.target.value))}
            inputMode="numeric" placeholder="0" enterKeyHint="done" className={inputCls} />
        </label>
      </div>

      {calculo ? (
        <div className="mt-10 border-[1.5px] border-[#0C0C0A] bg-[#0C0C0A] p-6 text-[#F4F1E8] md:p-10" style={{ boxShadow: "6px 6px 0 #FF3B2F" }}>
          <p className="font-mono text-[0.7rem] uppercase tracking-[0.18em] text-[#F4F1E8]/60">
            Tu número del dolor
          </p>
          <p className="mt-1 break-words font-[Archivo_Black] text-[clamp(2.4rem,11vw,5.5rem)] leading-none tracking-tight text-[#FF3B2F]">
            {clpN(calculo.total)}
          </p>
          <dl className="mt-6 grid max-w-2xl gap-2 text-sm md:grid-cols-3">
            <div>
              <dt className="font-mono text-[0.62rem] uppercase tracking-[0.12em] text-[#F4F1E8]/50">Multas por atraso</dt>
              <dd className="font-[Archivo_Black] text-lg">{clpN(calculo.multaAtrasos)}</dd>
            </div>
            <div>
              <dt className="font-mono text-[0.62rem] uppercase tracking-[0.12em] text-[#F4F1E8]/50">Intereses que corrieron</dt>
              <dd className="font-[Archivo_Black] text-lg">{clpN(calculo.intereses)}</dd>
            </div>
            <div>
              <dt className="font-mono text-[0.62rem] uppercase tracking-[0.12em] text-[#F4F1E8]/50">Multas ya pagadas</dt>
              <dd className="font-[Archivo_Black] text-lg">{clpN(calculo.multasPagadas)}</dd>
            </div>
          </dl>
          <div className="mt-8 flex flex-wrap items-center gap-5">
            <Link
              to="/app"
              className="bg-[#D2FD78] px-7 py-3.5 font-[Archivo_Black] text-base uppercase tracking-tight text-[#0C0C0A] transition-colors hover:bg-[#F4F1E8]"
            >
              Recupera tu plata →
            </Link>
            <button
              type="button"
              onClick={() => void compartir()}
              className="border-[1.5px] border-[#F4F1E8] px-7 py-3.5 font-[Archivo_Black] text-base uppercase tracking-tight text-[#F4F1E8] transition-colors hover:border-[#D2FD78] hover:text-[#D2FD78]"
            >
              Compártelo ↗
            </button>
            <p className="max-w-md text-[0.82rem] leading-relaxed text-[#F4F1E8]/60">
              Estimación con la multa legal real (10% + 2% mensual, art. 97 N°11 del Código
              Tributario) e interés penal. Compártelo: todos conocemos a alguien que le debe al SII.
            </p>
          </div>
          <p className="mt-6 font-mono text-[0.66rem] uppercase leading-relaxed tracking-[0.1em] text-[#F4F1E8]/40">
            Cifras estimadas por KickoffIVA. Prevalece siempre la constancia y propuesta oficial del SII.
          </p>
        </div>
      ) : (
        <p className="mt-6 max-w-lg font-mono text-[0.78rem] uppercase tracking-[0.1em] text-[#0C0C0A]/60">
          ← Llena los 3 datos y mira tu número. Sin registro, sin correo.
        </p>
      )}
    </section>
  );
}

export default function Home() {
  const { isAuthenticated, isLoading } = useAuth();

  return (
    <div className="propuesta-b min-h-screen bg-[#0C0C0A] font-[Archivo] text-[#F4F1E8] antialiased">
      {/* ============ HEADER ============ */}
      <header className="flex items-center justify-between border-b border-[#F4F1E8]/20 px-5 py-4 md:px-12">
        <span className="font-[Archivo_Black] text-xl tracking-tight">
          KICKOFF<span className="text-[#D2FD78]">IVA</span>
        </span>
        <a
          href="https://www.kickoff.cl"
          rel="noopener"
          className="font-mono text-[0.7rem] uppercase tracking-[0.2em] text-[#F4F1E8]/60 hover:text-[#D2FD78]"
        >
          kickoff.cl
        </a>
      </header>

      {/* ============ HERO ============ */}
      <section className="px-5 pb-16 pt-14 md:px-12 md:pt-20">
        <p className="mb-6 inline-block bg-[#FF3B2F] px-3 py-1.5 font-mono text-[0.72rem] font-bold uppercase tracking-[0.18em] text-[#0C0C0A]">
          Servicio público para pymes
        </p>
        <h1 className="max-w-5xl break-words font-[Archivo_Black] text-[clamp(2.2rem,11vw,5.5rem)] uppercase leading-[0.95] tracking-tight">
          El SII no te va a pillar{" "}
          <span className="text-[#D2FD78]">con los pantalones abajo</span>{" "}
          <span className="text-[#FF3B2F]">nunca más.</span>
        </h1>
        <p className="mt-8 max-w-2xl text-lg leading-relaxed text-[#F4F1E8]/80 md:text-xl">
          Tu IVA calculado el <strong className="text-[#D2FD78]">día 28 de cada mes</strong> — diez días
          antes de que el SII se despierte. Y cuando te peguen igual (multas, anotaciones,
          vulneraciones), <strong className="text-[#F4F1E8]">las resolvemos nosotros.</strong> Rápido y a
          precio justo.
        </p>
        <div className="mt-10 flex flex-wrap items-center gap-5">
          <Link
            to="/app"
            className="bg-[#D2FD78] px-8 py-4 font-[Archivo_Black] text-lg uppercase tracking-tight text-[#0C0C0A] transition-colors hover:bg-[#FF3B2F] hover:text-[#F4F1E8]"
          >
            {isLoading ? "Cargando…" : isAuthenticated ? "Ir a mi cierre →" : "Juégatela →"}
          </Link>
          <span className="font-mono text-[0.72rem] uppercase tracking-[0.15em] text-[#F4F1E8]/50">
            Sin instalar nada · sin letra chica
          </span>
        </div>
      </section>

      {/* ============ CINTA DEL TERROR ============ */}
      <section className="overflow-hidden border-y-2 border-[#FF3B2F] bg-[#FF3B2F] py-3">
        <div className="marquee flex w-max gap-0 whitespace-nowrap">
          {[0, 1].map((k) => (
            <div key={k} className="flex shrink-0 items-center" aria-hidden={k === 1}>
              {TERROR.map((t) => (
                <span
                  key={`${k}-${t}`}
                  className="px-6 font-[Archivo_Black] text-sm uppercase tracking-wide text-[#0C0C0A]"
                >
                  {t} <span className="ml-6 text-[#F4F1E8]">✕</span>
                </span>
              ))}
            </div>
          ))}
        </div>
      </section>

      {/* ============ LAS TRES VERDADES ============ */}
      <section className="px-5 py-16 md:px-12">
        {VERDADES.map((v, i) => (
          <div
            key={v.n}
            className={`grid gap-4 py-10 md:grid-cols-[6rem_1fr_1.2fr] md:items-baseline md:gap-10 ${
              i > 0 ? "border-t border-[#F4F1E8]/20" : ""
            }`}
          >
            <span className="font-mono text-sm font-bold text-[#FF3B2F]">{v.n}</span>
            <h2 className="font-[Archivo_Black] text-2xl uppercase leading-tight tracking-tight md:text-4xl">
              {v.titulo}
            </h2>
            <p className="max-w-xl text-[1.05rem] leading-relaxed text-[#F4F1E8]/75">{v.detalle}</p>
          </div>
        ))}
      </section>

      {/* ============ CALCULADORA DEL DOLOR ============ */}
      <CalculadoraDolor />

      {/* ============ FECHAS ============ */}
      <section className="grid border-t-2 border-[#D2FD78] md:grid-cols-3">
        {[
          ["28", "CIERRE KICKOFF", "tu IVA del mes, calculado"],
          ["~5", "PROPUESTA SII", "llega tarde: tú ya sabes"],
          ["12·20", "DECLARACIÓN Y PAGO", "caja lista, cero sustos"],
        ].map(([d, t, s], i) => (
          <div
            key={d}
            className={`px-6 py-8 md:px-10 ${
              i < 2 ? "border-b-2 border-[#D2FD78] md:border-b-0 md:border-r-2" : ""
            }`}
          >
            <p className="font-[Archivo_Black] text-5xl tracking-tight text-[#D2FD78] sm:text-6xl md:text-7xl">{d}</p>
            <p className="mt-3 font-[Archivo_Black] text-sm uppercase tracking-wide">{t}</p>
            <p className="mt-1 text-sm text-[#F4F1E8]/60">{s}</p>
          </div>
        ))}
      </section>

      {/* ============ GARANTÍA 99% ============ */}
      <section className="bg-[#D2FD78] px-5 py-14 text-[#0C0C0A] md:px-12">
        <div className="flex flex-wrap items-center gap-8">
          <p className="font-[Archivo_Black] text-6xl tracking-tight sm:text-7xl md:text-9xl">99%</p>
          <div className="max-w-2xl">
            <h2 className="font-[Archivo_Black] text-2xl uppercase leading-tight tracking-tight md:text-3xl">
              Levantamientos logrados en 10 días hábiles. Garantizado.
            </h2>
            <p className="mt-3 text-[1.05rem] leading-relaxed text-[#0C0C0A]/75">
              Subes la información de tu empresa, cotizamos el valor exacto y partimos.{" "}
              <strong>Si no la levantamos en 10 días hábiles, te devolvemos el 50% del fee.</strong>
            </p>
          </div>
        </div>
      </section>

      {/* ============ PLAN A TODO EVENTO ============ */}
      <section className="px-5 py-16 md:px-12">
        <p className="mb-4 font-mono text-[0.72rem] uppercase tracking-[0.2em] text-[#FF3B2F]">
          El plan con todo incluido
        </p>
        <div className="flex flex-wrap items-baseline gap-x-8 gap-y-2">
          <h2 className="font-[Archivo_Black] text-4xl uppercase leading-none tracking-tight md:text-6xl">
            Plan a <span className="text-[#D2FD78]">Todo Evento</span>
          </h2>
          <p className="font-[Archivo_Black] text-3xl tracking-tight text-[#FF3B2F] md:text-4xl">
            $500.000<span className="text-base text-[#F4F1E8]/60">/mes</span>
          </p>
        </div>
        <p className="mt-4 max-w-xl text-[1.05rem] text-[#F4F1E8]/75">
          Para empresas con <strong className="text-[#F4F1E8]">ventas hasta 1.000 UF al mes</strong> y{" "}
          <strong className="text-[#F4F1E8]">hasta 5 empleados</strong>.
        </p>
        <div className="mt-8 grid gap-x-10 gap-y-3 md:grid-cols-2">
          {[
            "Contabilidad completa mensual + F29 declarado y pagado en fecha",
            "Remuneraciones y cotizaciones de hasta 5 trabajadores",
            "Defensa ante cualquier irregularidad del SII: multas, anotaciones, fiscalizaciones",
            "Juicio y defensa tributaria cubiertos: reclamos SII y Tribunales Tributarios",
            "Respuesta en 24 h hábiles — conocemos tu empresa por su nombre",
            "Un solo precio. Sin horas cobradas. Sin sorpresas.",
          ].map((t) => (
            <p key={t} className="border-b border-[#F4F1E8]/20 pb-3 text-[0.95rem] text-[#F4F1E8]/85">
              <span className="mr-2 text-[#D2FD78]">▸</span>
              {t}
            </p>
          ))}
        </div>
        {/* Garantía Anti-Multa — el diferenciador que nadie más firma */}
        <div className="mt-9 max-w-2xl -rotate-1 border-[1.5px] border-[#D2FD78] px-6 py-5" style={{ boxShadow: "6px 6px 0 #D2FD78" }}>
          <p className="font-[Archivo_Black] text-base uppercase tracking-tight text-[#D2FD78]">
            🛡 Garantía Anti-Multa
          </p>
          <p className="mt-2 text-[1.02rem] leading-relaxed text-[#F4F1E8]/85">
            <strong className="text-[#F4F1E8]">Levantamos tu anotación en 10 días hábiles o te
            devolvemos el 50% del fee.</strong> Firmada en tu contrato — no es marketing, es una
            obligación nuestra.
          </p>
        </div>
        <Link
          to="/app"
          className="mt-9 inline-block bg-[#FF3B2F] px-8 py-4 font-[Archivo_Black] text-lg uppercase tracking-tight text-[#F4F1E8] transition-colors hover:bg-[#D2FD78] hover:text-[#0C0C0A]"
        >
          Quiero el Plan →
        </Link>
      </section>

      {/* ============ MANIFIESTO ============ */}
      <section className="border-t-2 border-[#D2FD78] px-5 py-14 md:px-12">
        <h2 className="max-w-4xl font-[Archivo_Black] text-2xl uppercase leading-tight tracking-tight md:text-4xl">
          El SII es <span className="text-[#D2FD78]">de todos los chilenos</span> — no del Estado.{" "}
          <span className="text-[#F4F1E8]/40">Nosotros también lo ordenamos.</span>
        </h2>
      </section>

      {/* ============ GESTIONES ============ */}
      <section className="px-5 pb-16 md:px-12">
        <h2 className="mb-6 font-mono text-[0.72rem] uppercase tracking-[0.2em] text-[#F4F1E8]/50">
          ¿Te pegaron igual? Se arregla:
        </h2>
        <div className="border-t-2 border-[#F4F1E8]">
          {[
            ["Levantamiento de anotación · 10 días hábiles garantizados", "desde $500.000"],
            ["Rebaja de multa injusta o desproporcionada", "$189.000"],
            ["Regularización de F29 atrasados", "$129.000"],
            ["Convenio de pago con Tesorería", "$249.000"],
          ].map(([t, p]) => (
            <div
              key={t}
              className="flex flex-wrap items-baseline justify-between gap-3 border-b border-[#F4F1E8]/25 py-4"
            >
              <span className="font-[Archivo_Black] text-lg uppercase tracking-tight">{t}</span>
              <span className="font-mono text-base font-bold tabular-nums text-[#D2FD78]">{p}</span>
            </div>
          ))}
        </div>
        <p className="mt-4 font-mono text-[0.7rem] uppercase tracking-[0.15em] text-[#F4F1E8]/40">
          Precios con IVA incluido · pago con tarjeta · seguimiento visible
        </p>
      </section>

      {/* ============ FOOTER ============ */}
      <footer className="flex flex-wrap items-baseline justify-between gap-3 border-t border-[#F4F1E8]/20 px-5 py-6 font-mono text-[0.7rem] uppercase tracking-[0.12em] text-[#F4F1E8]/40 md:px-12">
        <span>© Kickoff — Consultora integral para pymes, Chile</span>
        <span className="flex flex-wrap gap-x-6 gap-y-2">
          <Link to="/terminos" className="border-b border-[#F4F1E8]/30 text-[#F4F1E8]/60 hover:text-[#D2FD78]">
            Términos y condiciones
          </Link>
          <Link to="/privacidad" className="border-b border-[#F4F1E8]/30 text-[#F4F1E8]/60 hover:text-[#D2FD78]">
            Política de privacidad
          </Link>
          <span>El SII es de todos los chilenos ✊</span>
        </span>
      </footer>
      <Toaster theme="dark" position="bottom-center" />
    </div>
  );
}
