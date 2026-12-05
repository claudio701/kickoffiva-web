import { useEffect, useState } from "react";
import { trpc } from "@/providers/trpc";

type Canal = "whatsapp" | "mail" | "ambos";

/** Celular chileno → "569XXXXXXXX". Acepta 912345678, 9 1234 5678, +56912345678. Mismo criterio que api/notif-router.ts. */
function normalizarCelularCL(v: string): string | null {
  const d = v.replace(/\D/g, "");
  if (/^9\d{8}$/.test(d)) return `56${d}`;
  if (/^569\d{8}$/.test(d)) return d;
  return null;
}

/** Preferencias de notificación: WhatsApp o correo, indistintamente. */
export function Notificaciones() {
  const utils = trpc.useUtils();
  const pref = trpc.notif.mia.useQuery(undefined, { retry: false });
  const canales = trpc.notif.estadoCanales.useQuery(undefined, { retry: false });

  const [canal, setCanal] = useState<Canal>("mail");
  const [whatsapp, setWhatsapp] = useState("");
  const [email, setEmail] = useState("");
  const [activa, setActiva] = useState(true);
  const [errorLocal, setErrorLocal] = useState<string | null>(null);
  const [okMsg, setOkMsg] = useState(false);

  useEffect(() => {
    if (pref.data) {
      setCanal(pref.data.canal);
      setWhatsapp(pref.data.whatsapp ?? "");
      setEmail(pref.data.email ?? "");
      setActiva(pref.data.activa);
    }
  }, [pref.data]);

  const guardar = trpc.notif.guardar.useMutation({
    onSuccess: () => {
      setErrorLocal(null);
      setOkMsg(true);
      setTimeout(() => setOkMsg(false), 3000);
      utils.notif.mia.invalidate();
    },
  });

  function onGuardar(e: React.FormEvent) {
    e.preventDefault();
    const usaWsp = canal === "whatsapp" || canal === "ambos";
    const wspCrudo = whatsapp.trim();
    const wsp = usaWsp && wspCrudo ? normalizarCelularCL(wspCrudo) : null;
    const mail = email.trim() || null;
    if (usaWsp && wspCrudo && !wsp) {
      setErrorLocal("Celular chileno: 9 1234 5678 o +56912345678");
      return;
    }
    if ((canal === "mail" || canal === "ambos") && mail && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(mail)) {
      setErrorLocal("Correo inválido.");
      return;
    }
    setErrorLocal(null);
    guardar.mutate({
      canal,
      whatsapp: wsp ?? undefined, // solo si el canal lo usa
      email: mail,
      activa,
    });
  }

  const inputCls =
    "w-full border-[1.5px] border-[#F4F1E8]/30 bg-[#0C0C0A] px-3.5 py-2.5 font-mono text-sm text-[#F4F1E8] placeholder:text-[#F4F1E8]/40 focus:outline-none focus:ring-2 focus:ring-[#D2FD78]";
  const opciones: { id: Canal; label: string; hint: string }[] = [
    { id: "whatsapp", label: "WhatsApp", hint: "llega al celu al tiro" },
    { id: "mail", label: "Correo", hint: "con calma, pero seguro" },
    { id: "ambos", label: "Ambos", hint: "por si las moscas" },
  ];

  return (
    <section className="mt-14">
      <h2 className="flex items-center gap-3 font-mono text-[0.74rem] uppercase tracking-[0.18em] text-[#F4F1E8]/50">
        <span className="h-[1.5px] w-8 bg-[#D2FD78]" />
        Avisos del SII
      </h2>

      <div className="mt-5 max-w-2xl border-[1.5px] border-[#F4F1E8] bg-[#0C0C0A]" style={{ boxShadow: "6px 6px 0 #D2FD78" }}>
        <div className="flex flex-wrap items-baseline justify-between gap-3 border-b-[1.5px] border-[#F4F1E8] px-6 py-4">
          <h3 className="font-mono text-[0.72rem] uppercase tracking-[0.2em]">
            ¿Dónde te avisamos?
          </h3>
          <span className={`inline-block -rotate-3 whitespace-nowrap border-[1.5px] px-2 py-0.5 font-mono text-[0.66rem] uppercase tracking-[0.14em] ${
            activa && pref.data ? "border-[#D2FD78] text-[#D2FD78]" : "border-[#F4F1E8]/40 text-[#F4F1E8]/60"
          }`}>
            {activa && pref.data ? "Avisos activos" : "Sin avisos"}
          </span>
        </div>

        <div className="px-6 py-6">
          <p className="max-w-xl text-[0.92rem] leading-relaxed text-[#F4F1E8]/70">
            Tu IVA listo el día 28, el F29 por vencer, tu cotización lista — te avisamos por{" "}
            <strong className="text-[#F4F1E8]">WhatsApp o correo, lo que tú elijas</strong>. Sin spam: solo lo que te salva de multas.
          </p>

          <form onSubmit={onGuardar} className="mt-6">
            <div className="grid gap-3 sm:grid-cols-3">
              {opciones.map((o) => (
                <button
                  key={o.id}
                  type="button"
                  onClick={() => setCanal(o.id)}
                  aria-pressed={canal === o.id}
                  className={`border-[1.5px] px-4 py-3 text-left transition-colors ${
                    canal === o.id
                      ? "border-[#D2FD78] bg-[#D2FD78] text-[#0C0C0A]"
                      : "border-[#F4F1E8]/30 text-[#F4F1E8] hover:border-[#D2FD78]"
                  }`}
                >
                  <span className="block font-[Archivo_Black] text-sm uppercase tracking-tight">{o.label}</span>
                  <span className={`block font-mono text-[0.64rem] ${canal === o.id ? "text-[#0C0C0A]/70" : "text-[#F4F1E8]/50"}`}>
                    {o.hint}
                  </span>
                </button>
              ))}
            </div>

            <div className="mt-4 grid gap-4 sm:grid-cols-2">
              {(canal === "whatsapp" || canal === "ambos") && (
                <label className="block">
                  <span className="mb-1.5 block font-mono text-[0.66rem] uppercase tracking-[0.12em] text-[#F4F1E8]/70">
                    WhatsApp
                  </span>
                  <input
                    value={whatsapp}
                    onChange={(e) => setWhatsapp(e.target.value)}
                    placeholder="9 1234 5678"
                    inputMode="tel"
                    autoComplete="tel"
                    enterKeyHint="done"
                    className={inputCls}
                  />
                </label>
              )}
              {(canal === "mail" || canal === "ambos") && (
                <label className="block">
                  <span className="mb-1.5 block font-mono text-[0.66rem] uppercase tracking-[0.12em] text-[#F4F1E8]/70">
                    Correo
                  </span>
                  <input
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="tu@empresa.cl"
                    inputMode="email"
                    autoComplete="email"
                    enterKeyHint="done"
                    className={inputCls}
                  />
                </label>
              )}
            </div>

            <label className="mt-4 flex cursor-pointer items-center gap-3">
              <input
                type="checkbox"
                checked={activa}
                onChange={(e) => setActiva(e.target.checked)}
                className="h-4 w-4 accent-[#D2FD78]"
              />
              <span className="font-mono text-[0.7rem] uppercase tracking-[0.12em] text-[#F4F1E8]/70">
                Recibir avisos (puedes apagarlos cuando quieras)
              </span>
            </label>

            {(errorLocal || guardar.error) && (
              <p className="mt-3 border-l-2 border-[#FF3B2F] pl-3 text-sm text-[#FF3B2F]">
                {errorLocal ?? guardar.error?.message}
              </p>
            )}
            {okMsg && (
              <p className="mt-3 border-l-2 border-[#D2FD78] pl-3 font-mono text-[0.72rem] uppercase tracking-[0.12em] text-[#D2FD78]">
                Guardado ✓
              </p>
            )}

            <button
              type="submit"
              disabled={guardar.isPending}
              className="mt-5 bg-[#F4F1E8] px-6 py-3 font-semibold text-[#0C0C0A] transition-colors hover:bg-[#D2FD78] disabled:opacity-50"
            >
              {guardar.isPending ? "Guardando…" : "Guardar avisos"}
            </button>
          </form>

          <p className="mt-6 max-w-xl text-[0.82rem] leading-relaxed text-[#F4F1E8]/50">
            {canales.data?.whatsapp || canales.data?.mail
              ? "Tus datos de contacto solo se usan para estos avisos. Nada de terceros ni publicidad."
              : "Los canales de envío se activan cuando Kickoff configura su cuenta de WhatsApp Business o su correo SMTP — mientras tanto, guarda tu preferencia y quedas listo."}
          </p>
        </div>
      </div>
    </section>
  );
}
