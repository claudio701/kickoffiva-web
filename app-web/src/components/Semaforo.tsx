import { useMemo } from "react";

/**
 * SEMÁFORO DE RIESGO SII — score 0-100 calculado con tus datos reales.
 * Reglas transparentes (se muestran al usuario — la confianza es el producto):
 *   · Anotación vigente: +30 c/u  (tu plata está congelada)
 *   · F29 vencido sin declarar: +25 c/u (corren multa 10% + 2%/mes, art. 97 N°11 CT)
 *   · Vencimiento a ≤5 días: +15
 *   · Mes sin cerrar pasado el día 28: +10
 *   · Tareas del mes pendientes: +10
 * 🟢 0-29 tranqui · 🟡 30-59 ojo · 🔴 60-100 actúa ya
 */

type Close = {
  period: string;
  status: string;
  closeDate: Date | string;
  dueDate: Date | string;
};
type Tarea = { done: boolean };
type Anotacion = { status: string };

const CLP = (n: number) => `$${n.toLocaleString("es-CL")}`;

const UPSALES: Record<
  string,
  { slug: string; titulo: string; desde: number; gancho: string }
> = {
  anotacion: {
    slug: "levantamiento-anotacion",
    titulo: "Levantar anotación",
    desde: 500000,
    gancho: "La anotación congela tu devolución. La levantamos nosotros.",
  },
  f29: {
    slug: "regularizacion-f29",
    titulo: "Regularizar F29",
    desde: 129000,
    gancho: "Cada mes que pasa suma 2% de multa. Corta la hemorragia hoy.",
  },
  plan: {
    slug: "plan-todo-evento",
    titulo: "Plan a Todo Evento",
    desde: 500000,
    gancho: "Nunca más llegues al día 11 sin saber cuánto debes.",
  },
};

export function Semaforo({
  closes,
  tareas,
  anotaciones,
  demo,
}: {
  closes: Close[];
  tareas: Tarea[];
  anotaciones: Anotacion[];
  demo: boolean;
}) {
  const calc = useMemo(() => {
    const hoy = new Date();
    const razones: { texto: string; puntos: number }[] = [];
    let score = 0;
    const add = (texto: string, puntos: number) => {
      if (puntos > 0) razones.push({ texto, puntos });
      score += puntos;
    };

    const anotVigentes = anotaciones.filter((a) => a.status === "vigente").length;
    add(
      anotVigentes === 1
        ? "1 anotación vigente (plata congelada)"
        : `${anotVigentes} anotaciones vigentes (plata congelada)`,
      anotVigentes * 30,
    );

    const vencidos = closes.filter((c) => c.status === "vencida").length;
    add(
      vencidos === 1
        ? "1 F29 vencido sin declarar (corre multa e interés)"
        : `${vencidos} F29 vencidos sin declarar (corren multas e intereses)`,
      vencidos * 25,
    );

    const actual = closes[0];
    const diasParaVencer = actual
      ? Math.ceil((new Date(actual.dueDate).getTime() - hoy.getTime()) / 86_400_000)
      : 99;
    if (actual && diasParaVencer >= 0 && diasParaVencer <= 5) {
      add(`Tu F29 vence en ${diasParaVencer} día${diasParaVencer === 1 ? "" : "s"}`, 15);
    }
    if (actual && actual.status === "en_curso" && hoy > new Date(actual.closeDate)) {
      add("Tu mes ya debió estar cerrado (día 28)", 10);
    }

    const pendientes = tareas.filter((t) => !t.done).length;
    add(
      pendientes === 1 ? "1 tarea del mes pendiente" : `${pendientes} tareas del mes pendientes`,
      pendientes > 0 ? 10 : 0,
    );

    score = Math.min(100, score);

    // Upsell contextual: el driver de mayor peso define la oferta
    const upsell =
      anotVigentes > 0
        ? UPSALES.anotacion
        : vencidos > 0
          ? UPSALES.f29
          : score > 0
            ? UPSALES.plan
            : null;

    return { score, razones, upsell, diasParaVencer };
  }, [closes, tareas, anotaciones]);

  const nivel =
    calc.score >= 60
      ? { etiqueta: "ACTÚA YA", color: "#FF3B2F", cara: "🔴" }
      : calc.score >= 30
        ? { etiqueta: "OJO", color: "#F4F1E8", cara: "🟡" }
        : { etiqueta: "TRANQUI", color: "#D2FD78", cara: "🟢" };

  const irAGestiones = () => {
    document.getElementById("gestiones")?.scrollIntoView({ behavior: "smooth" });
  };

  return (
    <section
      className="mb-12 border-[1.5px] p-5 md:p-7"
      style={{ borderColor: nivel.color, boxShadow: `6px 6px 0 ${nivel.color}` }}
      aria-label="Semáforo de riesgo SII"
    >
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <p className="font-mono text-[0.66rem] uppercase tracking-[0.2em] text-[#F4F1E8]/50">
            Semáforo de riesgo SII{demo ? " (demo)" : ""}
          </p>
          <p className="mt-1 flex items-baseline gap-3">
            <span
              className="font-[Archivo_Black] text-5xl leading-none tracking-tight md:text-6xl"
              style={{ color: nivel.color }}
            >
              {calc.score}
            </span>
            <span className="font-[Archivo_Black] text-lg uppercase tracking-tight" style={{ color: nivel.color }}>
              {nivel.cara} {nivel.etiqueta}
            </span>
          </p>
        </div>

        {/* Barra de score */}
        <div className="min-w-40 flex-1 md:max-w-xs">
          <div className="h-3 w-full border border-[#F4F1E8]/30">
            <div
              className="h-full transition-all duration-500"
              style={{ width: `${Math.max(calc.score, 3)}%`, backgroundColor: nivel.color }}
            />
          </div>
          <p className="mt-1.5 flex justify-between font-mono text-[0.6rem] uppercase tracking-[0.12em] text-[#F4F1E8]/40">
            <span>0 tranqui</span>
            <span>100 peligro</span>
          </p>
        </div>
      </div>

      {/* Por qué este puntaje — transparencia total */}
      {calc.razones.length > 0 ? (
        <ul className="mt-5 grid gap-1.5 border-t border-[#F4F1E8]/15 pt-4 md:grid-cols-2">
          {calc.razones.map((r) => (
            <li key={r.texto} className="flex items-baseline justify-between gap-4 text-[0.88rem]">
              <span className="text-[#F4F1E8]/80">{r.texto}</span>
              <span className="shrink-0 font-mono text-[0.72rem]" style={{ color: nivel.color }}>
                +{r.puntos}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-4 border-t border-[#F4F1E8]/15 pt-4 text-[0.88rem] text-[#F4F1E8]/70">
          Sin anotaciones, sin F29 vencidos, tareas al día. Así se vive. ✊
        </p>
      )}

      {/* Upselling contextual — la oferta que resuelve TU riesgo */}
      {calc.upsell && (
        <div className="mt-5 flex flex-wrap items-center gap-4 border-t border-[#F4F1E8]/15 pt-4">
          <p className="max-w-md text-[0.85rem] leading-snug text-[#F4F1E8]/75">
            <strong className="text-[#F4F1E8]">{calc.upsell.titulo}:</strong>{" "}
            {calc.upsell.gancho}
          </p>
          <button
            onClick={irAGestiones}
            className="px-5 py-2.5 font-[Archivo_Black] text-sm uppercase tracking-tight text-[#0C0C0A] transition-transform hover:-translate-y-0.5"
            style={{ backgroundColor: nivel.color }}
          >
            Resolver desde {CLP(calc.upsell.desde)} →
          </button>
        </div>
      )}
    </section>
  );
}
