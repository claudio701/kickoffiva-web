import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useAuth } from "@/hooks/useAuth";
import { trpc } from "@/providers/trpc";
import { clp, diasHasta, fechaLarga, periodoLargo } from "@/lib/format";
import { ConexionSII } from "@/components/ConexionSII";
import { Notificaciones } from "@/components/Notificaciones";
import { Semaforo } from "@/components/Semaforo";
import { BotonLevantar, Gestiones, PlanTodoEvento } from "@/components/Gestiones";
import { UX_RULE } from "@contracts/usabilidad";
import type { Anotacion, IvaClose } from "@contracts/types";

void UX_RULE; // Regla de los 3 clics: ver contracts/usabilidad.ts

/* ---------- utilidades ---------- */

function diasDelMes(period: string): number {
  const [y, m] = period.split("-").map(Number);
  return new Date(y, m, 0).getDate();
}

function propuestaSII(period: string): Date {
  const [y, m] = period.split("-").map(Number);
  return new Date(Date.UTC(y, m, 5, 12, 0, 0)); // día 5 del mes siguiente
}

const STAMP_BASE =
  "inline-block -rotate-3 whitespace-nowrap border-[1.5px] px-2 py-0.5 font-mono text-[0.66rem] uppercase tracking-[0.14em]";

function StampClose({ status }: { status: IvaClose["status"] }) {
  switch (status) {
    case "pagada":
      return <span className={`${STAMP_BASE} border-[#F4F1E8] text-[#F4F1E8]`}>Pagada</span>;
    case "en_curso":
      return <span className={`${STAMP_BASE} border-[#D2FD78] text-[#D2FD78]`}>En curso</span>;
    case "cerrado":
      return <span className={`${STAMP_BASE} border-[#FF3B2F] text-[#FF3B2F]`}>Por declarar</span>;
    case "vencida":
      return <span className={`${STAMP_BASE} border-[#FF3B2F] bg-[#FF3B2F] text-[#F4F1E8]`}>Vencida</span>;
  }
}

function StampAnotacion({ status }: { status: Anotacion["status"] }) {
  switch (status) {
    case "vigente":
      return <span className={`${STAMP_BASE} border-[#FF3B2F] bg-[#FF3B2F] text-[#F4F1E8]`}>Vigente</span>;
    case "en_tramite":
      return <span className={`${STAMP_BASE} border-[#D2FD78] text-[#D2FD78]`}>En trámite</span>;
    case "levantada":
      return <span className={`${STAMP_BASE} border-[#F4F1E8] text-[#F4F1E8]`}>Levantada ✓</span>;
  }
}

function Fila({ rotulo, monto, fuerte }: { rotulo: string; monto: number; fuerte?: boolean }) {
  return (
    <div
      className={`flex items-baseline justify-between gap-4 border-b border-[#F4F1E8]/15 py-2.5 last:border-b-0 ${
        fuerte ? "text-base font-semibold" : "text-sm"
      }`}
    >
      <span className="text-[#F4F1E8]/70">{rotulo}</span>
      <span className="font-mono tabular-nums">{clp(monto)}</span>
    </div>
  );
}

function TituloSeccion({ children }: { children: React.ReactNode }) {
  return (
    <h2 className="flex items-center gap-3 font-mono text-[0.74rem] uppercase tracking-[0.18em] text-[#F4F1E8]/50">
      <span className="h-[1.5px] w-8 bg-[#D2FD78]" />
      {children}
    </h2>
  );
}

/* ---------- página ---------- */

/** Banner de resultado al volver de Webpay (?pago=autorizada|rechazada|abortada|error). */
function AvisoPago() {
  const [params, setParams] = useSearchParams();
  const utils = trpc.useUtils();
  const pagoParam = params.get("pago");
  const [aviso, setAviso] = useState<string | null>(null);

  useEffect(() => {
    if (pagoParam) {
      // Conserva el aviso visible antes de limpiar la URL
      setAviso(pagoParam);
      utils.gestiones.mias.invalidate();
      const limpio = new URLSearchParams(params);
      limpio.delete("pago");
      setParams(limpio, { replace: true });
    }
  }, [pagoParam, params, setParams, utils]);

  if (!aviso) return null;
  const config: Record<string, { texto: string; borde: string; color: string }> = {
    autorizada: { texto: "Pago recibido ✓ Tu gestión ya está en curso — te avisamos cada avance.", borde: "border-[#D2FD78]", color: "text-[#D2FD78]" },
    rechazada: { texto: "El pago fue rechazado por el banco. Puedes intentarlo de nuevo con otra tarjeta.", borde: "border-[#FF3B2F]", color: "text-[#FF3B2F]" },
    abortada: { texto: "El pago quedó a medio camino. Cuando quieras, inténtalo de nuevo.", borde: "border-[#FF3B2F]", color: "text-[#FF3B2F]" },
    invalida: { texto: "No pudimos identificar la transacción. Si pagaste, escríbenos y lo revisamos.", borde: "border-[#FF3B2F]", color: "text-[#FF3B2F]" },
    error: { texto: "Hubo un problema confirmando tu pago. Si te cobraron, escríbenos: lo regularizamos.", borde: "border-[#FF3B2F]", color: "text-[#FF3B2F]" },
  };
  const c = config[aviso];
  if (!c) return null;
  return (
    <p className={`mb-8 border-l-4 ${c.borde} bg-[#F4F1E8]/5 px-5 py-4 text-[0.95rem] font-medium ${c.color}`}>
      {c.texto}
    </p>
  );
}

export default function Cierre() {
  const { user, isLoading: authLoading, logout } = useAuth({
    redirectOnUnauthenticated: true,
  });
  const navigate = useNavigate();
  const utils = trpc.useUtils();
  const panel = trpc.iva.panel.useQuery(undefined, { enabled: !!user, retry: false });
  const toggle = trpc.iva.toggleTarea.useMutation({
    onSuccess: () => utils.iva.panel.invalidate(),
  });

  const closes = useMemo(() => panel.data?.closes ?? [], [panel.data]);
  const tareas = useMemo(() => panel.data?.tareas ?? [], [panel.data]);
  const anots = useMemo(() => panel.data?.anotaciones ?? [], [panel.data]);

  const actual = closes[0];
  const historial = closes.slice(1);
  const hayDemo = closes.some((c) => c.isDemo) || anots.some((a) => a.isDemo);

  const hoy = new Date();
  const cargando = authLoading || (!!user && panel.isLoading);

  const progresoMes = actual
    ? Math.min(100, Math.round((hoy.getDate() / diasDelMes(actual.period)) * 100))
    : 0;
  const cierrePublicado = actual ? hoy >= new Date(actual.closeDate) : false;
  const tareasHechas = tareas.filter((t) => t.done).length;
  const anotVigentes = anots.filter((a) => a.status === "vigente").length;

  return (
    <div className="propuesta-b min-h-screen bg-[#0C0C0A] font-[Archivo] text-[#F4F1E8] antialiased">
      <header className="flex flex-wrap items-baseline justify-between gap-3 border-b border-[#F4F1E8]/20 px-5 py-4 md:px-12">
        <span className="font-[Archivo_Black] text-xl tracking-tight">
          KICKOFF<span className="text-[#D2FD78]">IVA</span>
        </span>
        {user && (
          <div className="flex items-center gap-5">
            <span className="font-mono text-[0.74rem] uppercase tracking-[0.12em] text-[#F4F1E8]/70">
              {user.name ?? user.email ?? "Cliente"}
            </span>
            {user.role === "admin" && (
              <button
                onClick={() => navigate("/admin")}
                className="border-b-2 border-[#D2FD78] pb-0.5 font-mono text-[0.74rem] uppercase tracking-[0.12em] text-[#F4F1E8] hover:text-[#D2FD78]"
              >
                Panel
              </button>
            )}
            <button
              onClick={logout}
              className="border-b-2 border-[#FF3B2F] pb-0.5 font-mono text-[0.74rem] uppercase tracking-[0.12em] text-[#F4F1E8] hover:text-[#FF3B2F]"
            >
              Cerrar sesión
            </button>
          </div>
        )}
      </header>

      <main className="mx-auto max-w-6xl px-5 pb-20 pt-10 md:px-12">
        <AvisoPago />
        {cargando && (
          <p className="py-24 text-center font-mono text-sm uppercase tracking-[0.2em] text-[#F4F1E8]/50">
            Calculando tu cierre…
          </p>
        )}

        {!cargando && panel.error && (
          <div className="mx-auto max-w-xl border-[1.5px] border-[#FF3B2F] p-8 text-center" style={{ boxShadow: "6px 6px 0 #FF3B2F" }}>
            <p className="font-[Archivo_Black] text-xl uppercase tracking-tight">No pudimos calcular tu cierre</p>
            <p className="mt-2 text-sm text-[#F4F1E8]/70">
              Intenta nuevamente en unos segundos. Si persiste, escríbenos a contacto@kickoff.cl.
            </p>
          </div>
        )}

        {/* Si el panel IVA falla, gestiones, conexión SII y avisos siguen disponibles */}
        {!cargando && user && (panel.error || !actual) && (
          <>
            <Gestiones />
            <PlanTodoEvento />
            <ConexionSII />
            <Notificaciones />
          </>
        )}

        {!cargando && !panel.error && actual && (
          <>
            {hayDemo && (
              <p className="mb-8 border-l-2 border-[#FF3B2F] pl-4 font-mono text-[0.74rem] uppercase tracking-[0.1em] text-[#F4F1E8]/70">
                Datos de demostración — tu equipo Kickoff cargará tus cifras reales.
              </p>
            )}

            {/* ============ SEMÁFORO DE RIESGO ============ */}
            <Semaforo closes={closes} tareas={tareas} anotaciones={anots} demo={hayDemo} />

            {/* ============ RESULTADO DEL MES ============ */}
            <section>
              <div className="flex flex-wrap items-baseline justify-between gap-3">
                <h1 className="font-mono text-[0.72rem] uppercase tracking-[0.2em] text-[#F4F1E8]/50">
                  {periodoLargo(actual.period)} · Cierre del mes
                </h1>
                <StampClose status={actual.status} />
              </div>

              <div className="mt-4 grid gap-10 md:grid-cols-[1fr_22rem]">
                {/* Número grande */}
                <div>
                  <p className="font-mono text-[0.7rem] uppercase tracking-[0.18em] text-[#F4F1E8]/50">
                    {cierrePublicado ? "Tu IVA a pagar" : "IVA proyectado (cierre el 28)"}
                  </p>
                  <p className="mt-1 break-words font-[Archivo_Black] text-[clamp(2.2rem,10vw,4.5rem)] leading-none tracking-tight text-[#D2FD78]">
                    {clp(actual.ivaDeterminado)}
                  </p>
                  {actual.remanenteMes > 0 && (
                    <p className="mt-2 text-sm font-medium text-[#F4F1E8]/70">
                      Remanente de crédito fiscal que arrastra: {clp(actual.remanenteMes)}
                    </p>
                  )}
                  <p className="mt-3 max-w-md text-sm leading-relaxed text-[#F4F1E8]/70">
                    Total F29 estimado:{" "}
                    <strong className="text-[#F4F1E8]">{clp(actual.totalF29)}</strong>{" "}
                    (IVA + PPM + retenciones).{" "}
                    {cierrePublicado ? (
                      <>
                        Publicado el {fechaLarga(new Date(actual.closeDate))} — el SII recién
                        mostrará su propuesta el día ~5 del mes siguiente.
                      </>
                    ) : (
                      <>
                        Tu cifra definitiva se publica el{" "}
                        <strong className="text-[#D2FD78]">
                          {fechaLarga(new Date(actual.closeDate))}
                        </strong>{" "}
                        — en {diasHasta(new Date(actual.closeDate))} días.
                      </>
                    )}
                  </p>
                  <p className="mt-4 max-w-md font-mono text-[0.66rem] uppercase leading-relaxed tracking-[0.1em] text-[#F4F1E8]/40">
                    Cifras estimadas por KickoffIVA. Prevalece siempre la constancia y propuesta oficial del SII.
                  </p>

                  {/* Progreso del mes */}
                  <div className="mt-6 max-w-md">
                    <div className="flex justify-between font-mono text-[0.68rem] uppercase tracking-[0.12em] text-[#F4F1E8]/50">
                      <span>Avance del mes</span>
                      <span>{progresoMes}%</span>
                    </div>
                    <div className="mt-1.5 h-2.5 border-[1.5px] border-[#F4F1E8]/40">
                      <div className="h-full bg-[#D2FD78]" style={{ width: `${progresoMes}%` }} />
                    </div>
                  </div>
                </div>

                {/* Desglose */}
                <div className="h-fit border-[1.5px] border-[#F4F1E8] px-5 py-4" style={{ boxShadow: "6px 6px 0 #D2FD78" }}>
                  <p className="mb-2 border-b-[1.5px] border-[#F4F1E8] pb-2 font-mono text-[0.68rem] uppercase tracking-[0.18em]">
                    Desglose rápido
                  </p>
                  <Fila rotulo="Ventas netas" monto={actual.ventasNetas} />
                  <Fila rotulo="Débito fiscal (19%)" monto={actual.debitoFiscal} />
                  <Fila rotulo="Crédito fiscal (compras)" monto={-actual.creditoFiscal} />
                  <Fila rotulo="IVA determinado" monto={actual.ivaDeterminado} fuerte />
                  <Fila rotulo="PPM" monto={actual.ppm} />
                  <Fila rotulo="Retenciones" monto={actual.retenciones} />
                  <Fila rotulo="Total F29" monto={actual.totalF29} fuerte />
                  <p className="mt-3 border-t border-[#F4F1E8]/15 pt-2.5 font-mono text-[0.6rem] uppercase leading-relaxed tracking-[0.1em] text-[#F4F1E8]/40">
                    Estimación KickoffIVA — prevalece la constancia oficial del SII.
                  </p>
                </div>
              </div>
            </section>

            {/* ============ PROGRÁMATE ============ */}
            <section className="mt-14">
              <TituloSeccion>Prográmate</TituloSeccion>
              <div className="mt-5 grid gap-0 border-[1.5px] border-[#F4F1E8] md:grid-cols-3">
                {[
                  {
                    f: new Date(actual.closeDate),
                    t: "28 · Cierre Kickoff",
                    s: "tu resultado IVA publicado",
                  },
                  {
                    f: propuestaSII(actual.period),
                    t: "~5 · Propuesta SII",
                    s: "solo contraste: tú ya sabes",
                  },
                  {
                    f: new Date(actual.dueDate),
                    t: "12/20 · Pago F29",
                    s: "plazo según calendario SII",
                  },
                ].map((p, i) => {
                  const d = diasHasta(p.f);
                  return (
                    <div
                      key={p.t}
                      className={`px-6 py-5 ${
                        i < 2
                          ? "border-b-[1.5px] border-[#F4F1E8] md:border-b-0 md:border-r-[1.5px]"
                          : ""
                      }`}
                    >
                      <p className="font-[Archivo_Black] text-lg uppercase tracking-tight">{p.t}</p>
                      <p className="text-sm text-[#F4F1E8]/60">{p.s}</p>
                      <p className="mt-2 font-mono text-[0.74rem] uppercase tracking-[0.1em]">
                        <span className={d >= 0 ? "text-[#D2FD78]" : "text-[#F4F1E8]/40"}>
                          {d >= 0 ? `faltan ${d} días` : "cumplido"}
                        </span>
                        <span className="text-[#F4F1E8]/40"> · {fechaLarga(p.f)}</span>
                      </p>
                    </div>
                  );
                })}
              </div>
            </section>

            {/* ============ ORDEN TRIBUTARIO ============ */}
            <section className="mt-14">
              <TituloSeccion>
                Orden tributario del mes
                <span className="ml-auto font-mono text-[0.74rem] tracking-[0.1em] text-[#F4F1E8]/70">
                  {tareasHechas}/{tareas.length}
                </span>
              </TituloSeccion>
              <div className="mt-5 border-t-[1.5px] border-[#F4F1E8]">
                {tareas.map((t) => (
                  <button
                    key={t.id}
                    onClick={() => toggle.mutate({ tareaId: t.id, done: !t.done })}
                    disabled={toggle.isPending}
                    className="flex w-full items-baseline gap-4 border-b-[1.5px] border-[#F4F1E8]/30 px-2 py-4 text-left transition-colors hover:bg-[#F4F1E8]/5"
                  >
                    <span
                      className={`grid h-6 w-6 shrink-0 translate-y-0.5 place-items-center border-[1.5px] font-mono text-[0.78rem] ${
                        t.done
                          ? "border-[#D2FD78] bg-[#D2FD78] text-[#0C0C0A]"
                          : "border-[#F4F1E8]/60 text-transparent"
                      }`}
                    >
                      ✓
                    </span>
                    <span
                      className={`text-[0.95rem] ${
                        t.done ? "text-[#F4F1E8]/40 line-through decoration-[#D2FD78]" : "text-[#F4F1E8]"
                      }`}
                    >
                      {t.titulo}
                    </span>
                    {t.done && t.doneAt && (
                      <span className="ml-auto whitespace-nowrap font-mono text-[0.7rem] text-[#F4F1E8]/40">
                        {fechaLarga(new Date(t.doneAt))}
                      </span>
                    )}
                  </button>
                ))}
              </div>
            </section>

            {/* ============ ANOTACIONES ============ */}
            <section className="mt-14">
              <TituloSeccion>
                Levantamiento de anotaciones
                {anotVigentes > 0 && (
                  <span className="ml-auto font-mono text-[0.74rem] tracking-[0.1em] text-[#FF3B2F]">
                    {anotVigentes} vigente{anotVigentes > 1 ? "s" : ""}
                  </span>
                )}
              </TituloSeccion>
              {anots.length === 0 ? (
                <p className="mt-5 border-l-2 border-[#D2FD78] pl-4 text-sm text-[#F4F1E8]/70">
                  Sin anotaciones ni multas registradas. Tu carpeta tributaria está limpia.
                </p>
              ) : (
                <div className="mt-5 border-t-[1.5px] border-[#F4F1E8]">
                  {anots.map((a) => (
                    <div
                      key={a.id}
                      className="grid grid-cols-[1fr_auto] items-baseline gap-4 border-b-[1.5px] border-[#F4F1E8]/30 px-2 py-4 md:grid-cols-[1fr_auto_auto_auto]"
                    >
                      <div>
                        <p className="text-[0.95rem] font-medium">{a.titulo}</p>
                        <p className="mt-0.5 font-mono text-[0.7rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">
                          {a.origen} · {fechaLarga(new Date(a.fechaOrigen))}
                          {a.status === "levantada" && a.levantadaAt && (
                            <> · levantada el {fechaLarga(new Date(a.levantadaAt))}</>
                          )}
                        </p>
                      </div>
                      {a.monto > 0 && (
                        <span className="hidden font-mono text-sm tabular-nums text-[#F4F1E8]/80 md:inline">
                          {clp(a.monto)}
                        </span>
                      )}
                      <span className="flex items-center gap-3">
                        <StampAnotacion status={a.status} />
                        {a.status === "vigente" && <BotonLevantar anotacionId={a.id} isDemo={a.isDemo} />}
                      </span>
                    </div>
                  ))}
                </div>
              )}
              <p className="mt-4 max-w-2xl text-[0.82rem] leading-relaxed text-[#F4F1E8]/50">
                Pulsa <strong className="text-[#F4F1E8]/80">Levantar</strong> y tu equipo Kickoff
                inicia la gestión ante el SII: presenta los antecedentes, regulariza lo pendiente
                y te avisa cuando la anotación quede sin efecto. Precio fijo, seguimiento visible.
              </p>
            </section>

            {/* ============ GESTIONES / PRECIO JUSTO ============ */}
            <Gestiones />

            {/* ============ PLAN A TODO EVENTO ============ */}
            <PlanTodoEvento />

            {/* ============ HISTORIAL ============ */}
            {historial.length > 0 && (
              <section className="mt-14">
                <TituloSeccion>Cierres anteriores</TituloSeccion>
                <div className="mt-5 border-t-[1.5px] border-[#F4F1E8]">
                  {historial.map((c) => (
                    <div
                      key={c.id}
                      className="grid grid-cols-[1fr_auto_auto] items-baseline gap-4 border-b-[1.5px] border-[#F4F1E8]/30 px-2 py-3.5"
                    >
                      <span className="font-[Archivo_Black] text-lg uppercase tracking-tight">
                        {periodoLargo(c.period)}
                      </span>
                      <span className="font-mono text-sm tabular-nums text-[#F4F1E8]/70">
                        IVA {clp(c.ivaDeterminado)}
                      </span>
                      <StampClose status={c.status} />
                    </div>
                  ))}
                </div>
              </section>
            )}

            <ConexionSII />
            <Notificaciones />

            <p className="mt-10 max-w-2xl text-[0.82rem] leading-relaxed text-[#F4F1E8]/50">
              Ritmo KickoffIVA: el <strong className="text-[#F4F1E8]/80">28 de cada mes</strong> conoces tu IVA; el SII publica
              su propuesta el día ~5 del mes siguiente; la declaración y el pago vencen el día 12
              (presencial) o 20 (electrónico) según el calendario mensual del SII. Ante cualquier
              diferencia con tu constancia del SII, prevalece el documento oficial.
            </p>
          </>
        )}
      </main>

      <footer className="flex flex-wrap items-baseline justify-between gap-3 border-t border-[#F4F1E8]/20 px-5 py-6 font-mono text-[0.7rem] uppercase tracking-[0.12em] text-[#F4F1E8]/40 md:px-12">
        <span>© KickoffIVA — Portal de clientes</span>
        <span className="flex flex-wrap gap-x-6 gap-y-2">
          <Link
            to="/terminos"
            className="border-b border-[#F4F1E8]/30 text-[#F4F1E8]/60 hover:text-[#D2FD78]"
          >
            Términos
          </Link>
          <Link
            to="/privacidad"
            className="border-b border-[#F4F1E8]/30 text-[#F4F1E8]/60 hover:text-[#D2FD78]"
          >
            Privacidad
          </Link>
          <span>
            ¿Dudas?{" "}
            <a
              href="mailto:contacto@kickoff.cl"
              className="border-b border-[#F4F1E8]/30 text-[#F4F1E8]/60 hover:text-[#D2FD78]"
            >
              contacto@kickoff.cl
            </a>
          </span>
        </span>
      </footer>
    </div>
  );
}
