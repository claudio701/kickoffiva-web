import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { useAuth } from "@/hooks/useAuth";
import { trpc } from "@/providers/trpc";
import { clp, fechaLarga } from "@/lib/format";
import type { IvaClose, SolicitudGestion } from "@contracts/types";

const ESTADOS_SOL: SolicitudGestion["status"][] = ["solicitada", "en_curso", "resuelta", "sin_efecto"];
const ESTADOS_CIERRE: IvaClose["status"][] = ["en_curso", "cerrado", "pagada", "vencida"];

function StampSol({ s }: { s: SolicitudGestion["status"] }) {
  const map = {
    solicitada: "border-[#FF3B2F] text-[#FF3B2F]",
    en_curso: "border-[#D2FD78] text-[#D2FD78]",
    resuelta: "border-[#F4F1E8] text-[#F4F1E8]",
    sin_efecto: "border-[#F4F1E8]/40 text-[#F4F1E8]/40",
  } as const;
  const label = { solicitada: "Solicitada", en_curso: "En curso", resuelta: "Resuelta ✓", sin_efecto: "Sin efecto" } as const;
  return <span className={`inline-block -rotate-3 whitespace-nowrap border-[1.5px] px-2 py-0.5 font-mono text-[0.66rem] uppercase tracking-[0.14em] ${map[s]}`}>{label[s]}</span>;
}

const inputCls =
  "w-full border-[1.5px] border-[#F4F1E8]/30 bg-[#0C0C0A] px-3 py-2 font-mono text-sm text-[#F4F1E8] placeholder:text-[#F4F1E8]/40 focus:outline-none focus:ring-2 focus:ring-[#D2FD78]";

type SolicitudAdmin = {
  id: number;
  status: SolicitudGestion["status"];
  detalle: string | null;
  createdAt: Date;
  valorCotizado: number | null;
  pagoUrl: string | null;
  pagadaAt: Date | null;
  gestion: { titulo: string; precio: number } | null;
  cliente: { name: string | null; email: string | null } | null;
  docs: { id: number; nombre: string; tamano: number }[];
};

/** Cotización + link de pago + confirmación de pago para una solicitud. */
function CotizacionAdmin({ s, onCambio }: { s: SolicitudAdmin; onCambio: () => void }) {
  const cotizar = trpc.admin.cotizar.useMutation({ onSuccess: onCambio });
  const pagar = trpc.admin.marcarPagada.useMutation({ onSuccess: onCambio });
  const utils = trpc.useUtils();
  const [valor, setValor] = useState(s.valorCotizado != null ? String(s.valorCotizado) : "");
  const [url, setUrl] = useState(s.pagoUrl ?? "");

  async function descargar(docId: number, nombre: string) {
    const doc = await utils.client.admin.docDescarga.query({ docId });
    if (!doc) return;
    // Blob URL: en iOS Safari las data: URL largas no descargan bien
    const bytes = Uint8Array.from(atob(doc.contenido), (c) => c.charCodeAt(0));
    const blob = new Blob([bytes], { type: doc.tipo });
    const urlBlob = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = urlBlob;
    a.download = doc.nombre || nombre;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(urlBlob), 10_000);
  }

  return (
    <div className="mt-3 border-t border-dashed border-[#F4F1E8]/15 pt-3">
      {s.docs.length > 0 && (
        <p className="mb-3 font-mono text-[0.72rem] text-[#F4F1E8]/70">
          Antecedentes:{" "}
          {s.docs.map((d, i) => (
            <button
              key={d.id}
              onClick={() => void descargar(d.id, d.nombre)}
              className="mr-3 border-b border-[#FF3B2F] text-[#F4F1E8] hover:text-[#FF3B2F]"
            >
              {i + 1}. {d.nombre} ({(d.tamano / 1024).toFixed(0)} KB)
            </button>
          ))}
        </p>
      )}

      {s.pagadaAt ? (
        <p className="font-mono text-[0.72rem] uppercase tracking-[0.1em] text-[#F4F1E8]/70">
          Pagada {s.valorCotizado != null ? clp(s.valorCotizado) : ""} el{" "}
          {fechaLarga(new Date(s.pagadaAt))} ✓
        </p>
      ) : (
        <div className="flex flex-wrap items-end gap-3">
          <label className="block w-40">
            <span className="mb-1 block font-mono text-[0.62rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">
              Valor cotizado $
            </span>
            <input
              value={valor}
              onChange={(e) => setValor(e.target.value.replace(/\D/g, ""))}
              inputMode="numeric"
              placeholder="500000"
              className={inputCls}
            />
          </label>
          <label className="block min-w-64 flex-1">
            <span className="mb-1 block font-mono text-[0.62rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">
              Link de pago con tarjeta (Webpay / Transbank)
            </span>
            <input
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://www.webpay.cl/…"
              className={inputCls}
            />
          </label>
          <button
            disabled={cotizar.isPending || !valor}
            onClick={() =>
              cotizar.mutate({ id: s.id, valorCotizado: Number(valor), pagoUrl: url || undefined })
            }
            className="bg-[#F4F1E8] px-4 py-2 font-mono text-[0.7rem] uppercase tracking-[0.1em] text-[#0C0C0A] hover:bg-[#D2FD78] disabled:opacity-40"
          >
            {cotizar.isPending ? "…" : "Guardar cotización"}
          </button>
          {s.valorCotizado != null && (
            <button
              disabled={pagar.isPending}
              onClick={() => pagar.mutate({ id: s.id })}
              className="border-[1.5px] border-ink px-4 py-2 font-mono text-[0.7rem] uppercase tracking-[0.1em] text-[#F4F1E8] hover:border-[#FF3B2F] hover:text-[#FF3B2F] disabled:opacity-40"
            >
              Marcar pagada
            </button>
          )}
        </div>
      )}
      {cotizar.error && (
        <p className="mt-2 border-l-2 border-[#FF3B2F] pl-3 text-sm text-[#FF3B2F]">
          {cotizar.error.message}
        </p>
      )}
    </div>
  );
}

/** Editor inline del cierre de un cliente. */
function EditorCierre({ userId, onGuardado }: { userId: number; onGuardado: () => void }) {
  const cierres = trpc.admin.cierresCliente.useQuery({ userId });
  const guardar = trpc.admin.guardarCierre.useMutation({ onSuccess: onGuardado });
  const utils = trpc.useUtils();

  const [period, setPeriod] = useState("");
  const [ventas, setVentas] = useState("");
  const [compras, setCompras] = useState("");
  const [ppm, setPpm] = useState("");
  const [ret, setRet] = useState("");
  const [status, setStatus] = useState<IvaClose["status"]>("en_curso");
  const [folio, setFolio] = useState("");

  // Precargar al elegir un período existente
  function cargar(p: string) {
    setPeriod(p);
    const c = cierres.data?.find((x) => x.period === p);
    if (c) {
      setVentas(String(c.ventasNetas));
      setCompras(String(c.comprasNetas));
      setPpm(String(c.ppm));
      setRet(String(c.retenciones));
      setStatus(c.status);
      setFolio(c.folio ?? "");
    }
  }

  const iva = Math.max(
    Math.round((Number(ventas) || 0) * 0.19) - Math.round((Number(compras) || 0) * 0.19),
    0,
  );
  const total = iva + (Number(ppm) || 0) + (Number(ret) || 0);

  return (
    <div className="mt-3 border-t-[1.5px] border-[#F4F1E8]/20 pt-3">
      {cierres.data && cierres.data.length > 0 && (
        <div className="mb-3 flex flex-wrap gap-2">
          {cierres.data.map((c) => (
            <button
              key={c.id}
              onClick={() => cargar(c.period)}
              className={`border-[1.5px] px-2.5 py-1 font-mono text-[0.72rem] ${
                period === c.period ? "border-[#FF3B2F] text-[#FF3B2F]" : "border-[#F4F1E8]/30 text-[#F4F1E8]/70"
              }`}
            >
              {c.period} {c.isDemo ? "(demo)" : ""}
            </button>
          ))}
        </div>
      )}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
        <label className="block">
          <span className="mb-1 block font-mono text-[0.62rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">Período</span>
          <input value={period} onChange={(e) => setPeriod(e.target.value)} placeholder="2026-09" className={inputCls} />
        </label>
        <label className="block">
          <span className="mb-1 block font-mono text-[0.62rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">Ventas netas</span>
          <input value={ventas} onChange={(e) => setVentas(e.target.value.replace(/\D/g, ""))} inputMode="numeric" className={inputCls} />
        </label>
        <label className="block">
          <span className="mb-1 block font-mono text-[0.62rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">Compras netas</span>
          <input value={compras} onChange={(e) => setCompras(e.target.value.replace(/\D/g, ""))} inputMode="numeric" className={inputCls} />
        </label>
        <label className="block">
          <span className="mb-1 block font-mono text-[0.62rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">PPM</span>
          <input value={ppm} onChange={(e) => setPpm(e.target.value.replace(/\D/g, ""))} inputMode="numeric" className={inputCls} />
        </label>
        <label className="block">
          <span className="mb-1 block font-mono text-[0.62rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">Retenciones</span>
          <input value={ret} onChange={(e) => setRet(e.target.value.replace(/\D/g, ""))} inputMode="numeric" className={inputCls} />
        </label>
        <label className="block">
          <span className="mb-1 block font-mono text-[0.62rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">Estado</span>
          <select value={status} onChange={(e) => setStatus(e.target.value as IvaClose["status"])} className={inputCls}>
            {ESTADOS_CIERRE.map((s) => (
              <option key={s} value={s}>{s.replace("_", " ")}</option>
            ))}
          </select>
        </label>
        <label className="block">
          <span className="mb-1 block font-mono text-[0.62rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">Folio (opcional)</span>
          <input value={folio} onChange={(e) => setFolio(e.target.value)} className={inputCls} />
        </label>
      </div>
      <p className="mt-3 font-mono text-sm tabular-nums text-[#F4F1E8]/70">
        IVA calculado: <strong className="text-[#F4F1E8]">{clp(iva)}</strong> · Total F29:{" "}
        <strong className="text-[#FF3B2F]">{clp(total)}</strong>
      </p>
      {guardar.error && (
        <p className="mt-2 border-l-2 border-[#FF3B2F] pl-3 text-sm text-[#FF3B2F]">{guardar.error.message}</p>
      )}
      <button
        disabled={guardar.isPending || !/^\d{4}-\d{2}$/.test(period)}
        onClick={() =>
          guardar.mutate({
            userId,
            period,
            ventasNetas: Number(ventas) || 0,
            comprasNetas: Number(compras) || 0,
            ppm: Number(ppm) || 0,
            retenciones: Number(ret) || 0,
            status,
            folio: folio || undefined,
          })
        }
        className="mt-3 bg-[#F4F1E8] px-5 py-2 text-sm font-semibold text-[#0C0C0A] transition-colors hover:bg-[#D2FD78] disabled:opacity-40"
      >
        {guardar.isPending ? "Guardando…" : "Guardar cifra real"}
      </button>
      <span className="ml-3 font-mono text-[0.68rem] text-[#F4F1E8]/50">
        al guardar, el período deja de mostrarse como demo
      </span>
      <span className="hidden">{void utils}</span>
    </div>
  );
}

/** Nueva anotación para un cliente. */
function NuevaAnotacion({ userId, onCreada }: { userId: number; onCreada: () => void }) {
  const crear = trpc.admin.crearAnotacion.useMutation({ onSuccess: onCreada });
  const [titulo, setTitulo] = useState("");
  const [origen, setOrigen] = useState("SII");
  const [monto, setMonto] = useState("");
  const [fecha, setFecha] = useState("");

  return (
    <div className="mt-3 grid grid-cols-2 gap-3 border-t-[1.5px] border-[#F4F1E8]/20 pt-3 md:grid-cols-5">
      <input value={titulo} onChange={(e) => setTitulo(e.target.value)} placeholder="Multa por…" className={`${inputCls} col-span-2`} />
      <input value={origen} onChange={(e) => setOrigen(e.target.value)} placeholder="Origen" className={inputCls} />
      <input value={monto} onChange={(e) => setMonto(e.target.value.replace(/\D/g, ""))} placeholder="Monto $" inputMode="numeric" className={inputCls} />
      <input value={fecha} onChange={(e) => setFecha(e.target.value)} placeholder="2026-09-01" className={inputCls} />
      <button
        disabled={crear.isPending || titulo.length < 3 || !/^\d{4}-\d{2}-\d{2}$/.test(fecha)}
        onClick={() => {
          crear.mutate({ userId, titulo, origen, monto: Number(monto) || 0, fechaOrigen: fecha });
          setTitulo(""); setMonto(""); setFecha("");
        }}
        className="col-span-2 bg-[#F4F1E8] px-5 py-2 text-sm font-semibold text-[#0C0C0A] transition-colors hover:bg-[#D2FD78] disabled:opacity-40 md:col-span-5 md:w-fit"
      >
        {crear.isPending ? "Agregando…" : "Agregar anotación"}
      </button>
    </div>
  );
}

/** Prueba de notificación por el canal que el cliente eligió (WhatsApp / mail / ambos). */
function ProbarAviso({ userId }: { userId: number }) {
  const canales = trpc.notif.estadoCanales.useQuery(undefined, { retry: false });
  const probar = trpc.notif.probar.useMutation();
  const resultado = probar.data;

  return (
    <div className="mt-4 flex flex-wrap items-center gap-4 border-t border-dashed border-[#F4F1E8]/15 pt-3">
      <span className="font-mono text-[0.68rem] uppercase tracking-[0.14em] text-[#F4F1E8]/50">
        Notificaciones:{" "}
        {canales.data
          ? [canales.data.whatsapp ? "WhatsApp ✓" : null, canales.data.mail ? "correo ✓" : null]
              .filter(Boolean)
              .join(" · ") || "sin canales configurados"
          : "…"}
      </span>
      <button
        onClick={() => probar.mutate({ userId })}
        disabled={probar.isPending}
        className="border-b-2 border-[#D2FD78] pb-0.5 font-mono text-[0.72rem] uppercase tracking-[0.12em] text-[#F4F1E8] hover:text-[#D2FD78] disabled:opacity-50"
      >
        {probar.isPending ? "Enviando…" : "Probar aviso →"}
      </button>
      {probar.error && (
        <span className="text-[0.78rem] text-[#FF3B2F]">{probar.error.message}</span>
      )}
      {resultado && (
        <span className="font-mono text-[0.7rem] text-[#F4F1E8]/70">
          {resultado.map((r) => `${r.ok ? "✓" : "✗"} ${r.canal}`).join("  ")}
        </span>
      )}
    </div>
  );
}

export default function Admin() {
  const { user, isLoading, logout } = useAuth({ redirectOnUnauthenticated: true });
  const navigate = useNavigate();
  const utils = trpc.useUtils();

  const esAdmin = user?.role === "admin";
  const resumen = trpc.admin.resumen.useQuery(undefined, { enabled: esAdmin, retry: false });
  const catalogo = trpc.admin.catalogo.useQuery(undefined, { enabled: esAdmin, retry: false });
  const cambiarSol = trpc.admin.cambiarEstadoSolicitud.useMutation({
    onSuccess: () => utils.admin.resumen.invalidate(),
  });
  const cambiarAnot = trpc.admin.cambiarEstadoAnotacion.useMutation();
  const [clienteSel, setClienteSel] = useState<number | null>(null);
  const anots = trpc.admin.anotacionesCliente.useQuery(
    { userId: clienteSel ?? 0 },
    { enabled: esAdmin && clienteSel !== null },
  );
  const [editPrecio, setEditPrecio] = useState<Record<number, string>>({});
  const guardarPrecio = trpc.admin.actualizarPrecio.useMutation({
    onSuccess: () => utils.admin.catalogo.invalidate(),
  });

  useEffect(() => {
    if (!isLoading && user && !esAdmin) navigate("/app");
  }, [isLoading, user, esAdmin, navigate]);

  if (isLoading || (user && !esAdmin)) {
    return (
      <p className="grid min-h-screen place-items-center font-mono text-sm uppercase tracking-[0.2em] text-[#F4F1E8]/50">
        Verificando permisos…
      </p>
    );
  }

  const clientes = resumen.data?.clientes ?? [];
  const clienteActual = clientes.find((c) => c.id === clienteSel);

  return (
    <div className="propuesta-b min-h-screen bg-[#0C0C0A] font-[Archivo] text-[#F4F1E8] antialiased">
      <div className="relative">
        <header className="flex flex-wrap items-baseline justify-between gap-3 border-b-[1.5px] border-[#F4F1E8]/20 px-6 py-5 md:px-16">
          <span className="font-[Archivo_Black] text-xl tracking-tight">
            Kickoff<span className="text-[#FF3B2F]">IVA</span>
            <span className="ml-3 font-mono text-[0.7rem] uppercase tracking-[0.2em] text-[#F4F1E8]/50">Panel operación</span>
          </span>
          <div className="flex items-center gap-5">
            <button onClick={() => navigate("/app")} className="border-b-2 border-[#FF3B2F] pb-0.5 font-mono text-[0.74rem] uppercase tracking-[0.12em] text-[#F4F1E8] hover:text-[#FF3B2F]">
              Mi cierre
            </button>
            <button onClick={logout} className="font-mono text-[0.74rem] uppercase tracking-[0.12em] text-[#F4F1E8]/50 hover:text-[#FF3B2F]">
              Cerrar sesión
            </button>
          </div>
        </header>

        <main className="mx-auto max-w-6xl px-6 pb-20 pt-10 md:px-16">
          {/* Bandeja de solicitudes */}
          <section>
            <h1 className="flex items-center gap-3 font-mono text-[0.74rem] uppercase tracking-[0.18em] text-[#F4F1E8]/50">
              <span className="h-[1.5px] w-8 bg-[#D2FD78]" />
              Bandeja de solicitudes
              {resumen.data && resumen.data.pendientes > 0 && (
                <span className="font-mono text-[0.74rem] text-[#FF3B2F]">{resumen.data.pendientes} nuevas</span>
              )}
            </h1>
            <div className="mt-5 border-t-[1.5px] border-[#F4F1E8]">
              {(resumen.data?.solicitudes ?? []).length === 0 && (
                <p className="border-b border-dashed border-[#F4F1E8]/15 px-2 py-5 text-sm text-[#F4F1E8]/50">
                  Sin solicitudes todavía — aparecerán aquí cuando un cliente pida una gestión.
                </p>
              )}
              {(resumen.data?.solicitudes ?? []).map((s) => (
                <div key={s.id} className="border-b-[1.5px] border-[#F4F1E8]/30 px-2 py-4">
                  <div className="grid gap-3 md:grid-cols-[1fr_auto_auto] md:items-baseline">
                    <div>
                      <p className="font-medium">{s.gestion?.titulo ?? "Gestión"}</p>
                      <p className="mt-0.5 font-mono text-[0.7rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">
                        {s.cliente?.name ?? s.cliente?.email ?? `Cliente #${s.userId}`} ·{" "}
                        {fechaLarga(new Date(s.createdAt))}
                        {s.gestion && <> · base {clp(s.gestion.precio)}</>}
                        {s.docs.length > 0 && <> · {s.docs.length} antecedente{s.docs.length > 1 ? "s" : ""}</>}
                      </p>
                      {s.detalle && <p className="mt-1 max-w-xl text-sm text-[#F4F1E8]/70">“{s.detalle}”</p>}
                    </div>
                    <StampSol s={s.status} />
                    <select
                      value={s.status}
                      disabled={cambiarSol.isPending}
                      onChange={(e) =>
                        cambiarSol.mutate({ id: s.id, status: e.target.value as SolicitudGestion["status"] })
                      }
                      className="border-[1.5px] border-[#F4F1E8]/40 bg-[#0C0C0A] px-2 py-1.5 font-mono text-[0.72rem] uppercase tracking-[0.08em]"
                    >
                      {ESTADOS_SOL.map((e) => (
                        <option key={e} value={e}>{e.replace("_", " ")}</option>
                      ))}
                    </select>
                  </div>
                  <CotizacionAdmin s={s} onCambio={() => utils.admin.resumen.invalidate()} />
                </div>
              ))}
            </div>
          </section>

          {/* Clientes */}
          <section className="mt-14">
            <h2 className="flex items-center gap-3 font-mono text-[0.74rem] uppercase tracking-[0.18em] text-[#F4F1E8]/50">
              <span className="h-[1.5px] w-8 bg-[#D2FD78]" />
              Clientes
            </h2>
            <div className="mt-5 border-t-[1.5px] border-[#F4F1E8]">
              {clientes.length === 0 && (
                <p className="border-b border-dashed border-[#F4F1E8]/15 px-2 py-5 text-sm text-[#F4F1E8]/50">
                  Sin clientes registrados todavía.
                </p>
              )}
              {clientes.map((c) => (
                <div key={c.id} className="border-b-[1.5px] border-[#F4F1E8]/30 px-2 py-4">
                  <button
                    onClick={() => setClienteSel(clienteSel === c.id ? null : c.id)}
                    className="flex w-full flex-wrap items-baseline justify-between gap-3 text-left"
                  >
                    <span className="font-[Archivo_Black] text-lg tracking-tight">
                      {c.name ?? c.email ?? `Cliente #${c.id}`}
                    </span>
                    <span className="font-mono text-[0.7rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">
                      desde {fechaLarga(new Date(c.createdAt))} {clienteSel === c.id ? "▲" : "▼"}
                    </span>
                  </button>

                  {clienteSel === c.id && (
                    <div className="mt-4 grid gap-6 md:grid-cols-2">
                      <div>
                        <h3 className="font-mono text-[0.68rem] uppercase tracking-[0.16em] text-[#F4F1E8]/50">
                          Cifras reales del cierre (día 28)
                        </h3>
                        <EditorCierre
                          userId={c.id}
                          onGuardado={() => utils.admin.cierresCliente.invalidate()}
                        />
                      </div>
                      <div>
                        <h3 className="font-mono text-[0.68rem] uppercase tracking-[0.16em] text-[#F4F1E8]/50">
                          Anotaciones de {clienteActual?.name ?? "este cliente"}
                        </h3>
                        <div className="mt-3 grid gap-2">
                          {(anots.data ?? []).map((a) => (
                            <div key={a.id} className="flex flex-wrap items-baseline justify-between gap-2 border-b border-dashed border-[#F4F1E8]/15 pb-2 text-sm">
                              <span>
                                {a.titulo}{" "}
                                <span className="font-mono text-[0.66rem] text-[#F4F1E8]/50">
                                  {a.origen} · {a.monto > 0 ? clp(a.monto) : "sin monto"}
                                </span>
                              </span>
                              <select
                                value={a.status}
                                onChange={(e) => {
                                  cambiarAnot.mutate(
                                    { id: a.id, status: e.target.value as typeof a.status },
                                    { onSuccess: () => anots.refetch() },
                                  );
                                }}
                                className="border-[1.5px] border-[#F4F1E8]/40 bg-[#0C0C0A] px-2 py-1 font-mono text-[0.68rem] uppercase"
                              >
                                <option value="vigente">vigente</option>
                                <option value="en_tramite">en trámite</option>
                                <option value="levantada">levantada</option>
                              </select>
                            </div>
                          ))}
                        </div>
                        <NuevaAnotacion userId={c.id} onCreada={() => anots.refetch()} />
                      </div>
                      <div className="md:col-span-2">
                        <ProbarAviso userId={c.id} />
                      </div>
                    </div>
                  )}
                </div>
              ))}
            </div>
          </section>

          {/* Catálogo / precios */}
          <section className="mt-14">
            <h2 className="flex items-center gap-3 font-mono text-[0.74rem] uppercase tracking-[0.18em] text-[#F4F1E8]/50">
              <span className="h-[1.5px] w-8 bg-[#D2FD78]" />
              Catálogo y precios
            </h2>
            <div className="mt-5 border-t-[1.5px] border-[#F4F1E8]">
              {(catalogo.data ?? []).map((g) => (
                <div key={g.id} className="grid grid-cols-[1fr_auto_auto] items-baseline gap-4 border-b-[1.5px] border-[#F4F1E8]/30 px-2 py-3.5">
                  <span className="text-[0.95rem]">{g.titulo}</span>
                  <input
                    value={editPrecio[g.id] ?? String(g.precio)}
                    onChange={(e) => setEditPrecio({ ...editPrecio, [g.id]: e.target.value.replace(/\D/g, "") })}
                    inputMode="numeric"
                    className="w-32 border-[1.5px] border-[#F4F1E8]/40 bg-[#0C0C0A] px-2 py-1 text-right font-mono text-sm tabular-nums"
                  />
                  <button
                    disabled={guardarPrecio.isPending}
                    onClick={() => guardarPrecio.mutate({ gestionId: g.id, precio: Number(editPrecio[g.id] ?? g.precio) })}
                    className="bg-[#F4F1E8] px-4 py-1.5 font-mono text-[0.7rem] uppercase tracking-[0.1em] text-[#0C0C0A] hover:bg-[#D2FD78] disabled:opacity-40"
                  >
                    Guardar
                  </button>
                </div>
              ))}
            </div>
          </section>
        </main>
      </div>
    </div>
  );
}
