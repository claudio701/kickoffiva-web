import { useState } from "react";
import { trpc } from "@/providers/trpc";
import { clp, fechaLarga } from "@/lib/format";
import type { SolicitudGestion } from "@contracts/types";

interface DocLocal {
  nombre: string;
  tipo: string;
  tamano: number;
  contenido: string;
}

const MAX_DOC_BYTES = 1_500_000;

function leerArchivo(file: File): Promise<DocLocal> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = String(reader.result);
      resolve({
        nombre: file.name,
        tipo: file.type || "application/octet-stream",
        tamano: file.size,
        contenido: dataUrl.slice(dataUrl.indexOf(",") + 1),
      });
    };
    reader.onerror = () => reject(new Error("No se pudo leer el archivo"));
    reader.readAsDataURL(file);
  });
}

/** Pago con tarjeta integrado: crea la transacción Webpay y redirige (POST con token_ws). */
function BotonPagar({ solicitudId }: { solicitudId: number }) {
  const ambiente = trpc.pagos.ambiente.useQuery(undefined, { retry: false });
  const iniciar = trpc.pagos.iniciar.useMutation({
    onSuccess: ({ url, token }) => {
      // Webpay exige llegar con un POST de formulario que lleve token_ws
      const form = document.createElement("form");
      form.method = "POST";
      form.action = url;
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = "token_ws";
      input.value = token;
      form.appendChild(input);
      document.body.appendChild(form);
      form.submit();
    },
  });

  return (
    <span className="inline-flex flex-wrap items-center gap-3">
      <button
        onClick={() => iniciar.mutate({ solicitudId })}
        disabled={iniciar.isPending}
        className="bg-[#FF3B2F] px-5 py-2 font-[Archivo_Black] text-sm uppercase tracking-tight text-[#F4F1E8] transition-colors hover:bg-[#D2FD78] hover:text-[#0C0C0A] disabled:opacity-50"
      >
        {iniciar.isPending ? "Conectando con Webpay…" : "Pagar con tarjeta →"}
      </button>
      {ambiente.data?.ambiente === "integration" && (
        <span className="font-mono text-[0.62rem] uppercase tracking-[0.1em] text-[#F4F1E8]/40">
          ambiente de pruebas
        </span>
      )}
      {iniciar.error && (
        <span className="text-[0.8rem] text-[#FF3B2F]">{iniciar.error.message}</span>
      )}
    </span>
  );
}

function StampSolicitud({ status }: { status: SolicitudGestion["status"] }) {
  const base =
    "inline-block -rotate-3 whitespace-nowrap border-[1.5px] px-2 py-0.5 font-mono text-[0.66rem] uppercase tracking-[0.14em]";
  switch (status) {
    case "solicitada":
      return <span className={`${base} border-[#FF3B2F] text-[#FF3B2F]`}>Solicitada</span>;
    case "en_curso":
      return <span className={`${base} border-[#D2FD78] text-[#D2FD78]`}>En curso</span>;
    case "resuelta":
      return <span className={`${base} border-[#F4F1E8] text-[#F4F1E8]`}>Resuelta ✓</span>;
    case "sin_efecto":
      return <span className={`${base} border-[#F4F1E8]/40 text-[#F4F1E8]/40`}>Sin efecto</span>;
  }
}

/** Formulario inline para solicitar una gestión del catálogo. */
function Solicitar({
  slug,
  precio,
  precioDesde,
  anotacionId,
  onHecho,
}: {
  slug: string;
  precio: number;
  precioDesde: boolean;
  anotacionId?: number;
  onHecho: () => void;
}) {
  const [detalle, setDetalle] = useState("");
  const [docs, setDocs] = useState<DocLocal[]>([]);
  const [errorDocs, setErrorDocs] = useState<string | null>(null);
  const solicitar = trpc.gestiones.solicitar.useMutation({
    onSuccess: () => {
      setDetalle("");
      setDocs([]);
      onHecho();
    },
  });

  async function agregarArchivos(files: FileList | null) {
    if (!files) return;
    setErrorDocs(null);
    const nuevos: DocLocal[] = [];
    for (const file of Array.from(files)) {
      if (docs.length + nuevos.length >= 3) {
        setErrorDocs("Máximo 3 archivos por solicitud.");
        break;
      }
      if (file.size > MAX_DOC_BYTES) {
        setErrorDocs(`"${file.name}" supera el máximo de 1,5 MB.`);
        continue;
      }
      nuevos.push(await leerArchivo(file));
    }
    setDocs([...docs, ...nuevos]);
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        solicitar.mutate({
          slug,
          detalle: detalle || undefined,
          anotacionId,
          docs: docs.length ? docs : undefined,
        });
      }}
      className="mt-4 border-t-[1.5px] border-[#F4F1E8]/20 pt-4"
    >
      <textarea
        value={detalle}
        onChange={(e) => setDetalle(e.target.value)}
        rows={2}
        placeholder="Cuéntanos brevemente tu caso (opcional): período afectado, qué te notificó el SII…"
        className="w-full border-[1.5px] border-[#F4F1E8]/30 bg-[#0C0C0A] px-3.5 py-2.5 text-sm text-[#F4F1E8] placeholder:text-[#F4F1E8]/40 focus:outline-none focus:ring-2 focus:ring-[#D2FD78]"
      />

      {/* Antecedentes de la empresa */}
      <div className="mt-3">
        <label className="inline-block cursor-pointer border-[1.5px] border-dashed border-[#F4F1E8]/40 px-4 py-2.5 font-mono text-[0.72rem] uppercase tracking-[0.1em] text-[#F4F1E8]/70 hover:border-[#D2FD78] hover:text-[#D2FD78]">
          Adjuntar antecedentes de tu empresa (PDF, JPG, PNG · máx. 1,5 MB c/u)
          <input
            type="file"
            multiple
            accept=".pdf,.jpg,.jpeg,.png"
            className="hidden"
            onChange={(e) => {
              void agregarArchivos(e.target.files);
              e.target.value = "";
            }}
          />
        </label>
        {docs.length > 0 && (
          <ul className="mt-2 grid gap-1">
            {docs.map((d, i) => (
              <li key={i} className="flex items-baseline gap-3 font-mono text-[0.74rem] text-[#F4F1E8]/70">
                <span className="truncate">{d.nombre}</span>
                <span className="text-[#F4F1E8]/40">{(d.tamano / 1024).toFixed(0)} KB</span>
                <button
                  type="button"
                  onClick={() => setDocs(docs.filter((_, j) => j !== i))}
                  className="text-[#FF3B2F]"
                >
                  quitar
                </button>
              </li>
            ))}
          </ul>
        )}
        <p className="mt-1.5 text-[0.78rem] text-[#F4F1E8]/50">
          Con estos antecedentes cotizamos el valor exacto de tu gestión antes de partir.
        </p>
      </div>

      {(errorDocs || solicitar.error) && (
        <p className="mt-2 border-l-2 border-[#FF3B2F] pl-3 text-sm text-[#FF3B2F]">
          {errorDocs ?? solicitar.error?.message}
        </p>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-4">
        <button
          type="submit"
          disabled={solicitar.isPending}
          className="bg-[#D2FD78] px-6 py-2.5 font-[Archivo_Black] text-sm uppercase tracking-tight text-[#0C0C0A] transition-colors hover:bg-[#FF3B2F] hover:text-[#F4F1E8] disabled:opacity-50"
        >
          {solicitar.isPending
            ? "Enviando…"
            : precioDesde
              ? `Solicitar cotización — desde ${clp(precio)}`
              : `Solicitar por ${clp(precio)}`}
        </button>
        <span className="font-mono text-[0.7rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">
          {precioDesde
            ? "10 días hábiles garantizados · 99% de los casos levantados"
            : "Kickoff la toma en 24 h hábiles"}
        </span>
      </div>
    </form>
  );
}

export function Gestiones() {
  const utils = trpc.useUtils();
  const catalogo = trpc.gestiones.catalogo.useQuery(undefined, { retry: false });
  const mias = trpc.gestiones.mias.useQuery(undefined, { retry: false });
  const [abierto, setAbierto] = useState<string | null>(null);

  const refetch = () => {
    utils.gestiones.mias.invalidate();
    utils.iva.panel.invalidate(); // una anotación pudo pasar a "en trámite"
  };

  return (
    <section className="mt-14" id="gestiones">
      <h2 className="flex items-center gap-3 font-mono text-[0.74rem] uppercase tracking-[0.18em] text-[#F4F1E8]/50">
        <span className="h-[1.5px] w-8 bg-[#D2FD78]" />
        ¿Te pegaron igual? Se arregla
      </h2>
      <p className="mt-3 max-w-2xl text-sm leading-relaxed text-[#F4F1E8]/70">
        Gestiones concretas contra los dolores del SII, a{" "}
        <strong className="text-[#F4F1E8]">precio fijo y conocido antes de empezar</strong> — sin horas
        cobradas ni letra chica. Rápido, con seguimiento visible hasta el fin.
      </p>

      {/* Mis solicitudes en seguimiento */}
      {mias.data && mias.data.length > 0 && (
        <div className="mt-6 border-[1.5px] border-[#F4F1E8]" style={{ boxShadow: "6px 6px 0 #D2FD78" }}>
          <p className="border-b-[1.5px] border-[#F4F1E8] px-5 py-3 font-mono text-[0.68rem] uppercase tracking-[0.18em]">
            Tus gestiones en marcha
          </p>
          {mias.data.map((s) => (
            <div
              key={s.id}
              className="border-b border-[#F4F1E8]/15 px-5 py-3.5 last:border-b-0"
            >
              <div className="grid grid-cols-[1fr_auto] items-baseline gap-4">
                <div>
                  <p className="text-[0.95rem] font-medium">{s.gestion?.titulo ?? "Gestión"}</p>
                  <p className="mt-0.5 font-mono text-[0.7rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">
                    Solicitada el {fechaLarga(new Date(s.createdAt))}
                    {s.status === "resuelta" && s.resueltaAt && (
                      <> · resuelta el {fechaLarga(new Date(s.resueltaAt))}</>
                    )}
                    {s.pagadaAt && <> · pagada el {fechaLarga(new Date(s.pagadaAt))}</>}
                  </p>
                </div>
                <StampSolicitud status={s.status} />
              </div>

              {/* Cotización y pago con tarjeta (Webpay integrado) */}
              {s.valorCotizado != null && !s.pagadaAt && s.status !== "sin_efecto" && (
                <div className="mt-3 flex flex-wrap items-center gap-4 border-t border-[#F4F1E8]/15 pt-3">
                  <p className="text-sm text-[#F4F1E8]/70">
                    Valor cotizado para tu caso:{" "}
                    <strong className="font-[Archivo_Black] text-lg text-[#D2FD78]">{clp(s.valorCotizado)}</strong>
                  </p>
                  <BotonPagar solicitudId={s.id} />
                  {s.pagoUrl && (
                    <a
                      href={s.pagoUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="font-mono text-[0.68rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50 underline decoration-[#F4F1E8]/30 underline-offset-4 hover:text-[#D2FD78]"
                    >
                      Link alternativo de pago
                    </a>
                  )}
                </div>
              )}
              {s.pagadaAt && s.valorCotizado != null && (
                <p className="mt-2 font-mono text-[0.72rem] uppercase tracking-[0.1em] text-[#D2FD78]">
                  Pagada: {clp(s.valorCotizado)} ✓
                </p>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Catálogo */}
      <div className="mt-6 grid gap-0 border-[1.5px] border-[#F4F1E8]">
        {(catalogo.data ?? []).map((g, i, arr) => (
          <div
            key={g.slug}
            className={`px-6 py-6 ${i < arr.length - 1 ? "border-b-[1.5px] border-[#F4F1E8]" : ""}`}
          >
            <div className="flex flex-wrap items-baseline justify-between gap-3">
              <h3 className="font-[Archivo_Black] text-xl uppercase tracking-tight">{g.titulo}</h3>
              <div className="flex items-baseline gap-5">
                <span className="font-[Archivo_Black] text-2xl tracking-tight text-[#D2FD78]">
                  {g.precioDesde && (
                    <span className="mr-2 font-mono text-[0.7rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">
                      desde
                    </span>
                  )}
                  {clp(g.precio)}
                </span>
                <span className="font-mono text-[0.7rem] uppercase tracking-[0.1em] text-[#F4F1E8]/50">
                  ~{g.plazoDias} días hábiles
                </span>
              </div>
            </div>
            <p className="mt-1.5 max-w-2xl text-sm text-[#FF3B2F]">{g.dolor}</p>
            <p className="mt-2 max-w-2xl text-[0.9rem] leading-relaxed text-[#F4F1E8]/70">
              {g.incluye}
            </p>
            {g.slug === "levantamiento-anotacion" && (
              <p className="mt-3 inline-block border-[1.5px] border-[#D2FD78] px-3.5 py-2 text-[0.85rem] font-medium text-[#D2FD78]">
                Garantía Kickoff: levantada en 10 días hábiles — como en el 99% de nuestros casos — o te devolvemos el 50% del fee.
              </p>
            )}
            {abierto === g.slug ? (
              <Solicitar
                slug={g.slug}
                precio={g.precio}
                precioDesde={g.precioDesde}
                onHecho={() => {
                  setAbierto(null);
                  refetch();
                }}
              />
            ) : (
              <button
                onClick={() => setAbierto(g.slug)}
                className="mt-4 border-b-2 border-[#D2FD78] pb-0.5 font-semibold text-[#F4F1E8] hover:text-[#D2FD78]"
              >
                Solicitar esta gestión →
              </button>
            )}
          </div>
        ))}
      </div>

      <p className="mt-4 max-w-2xl text-[0.82rem] leading-relaxed text-[#F4F1E8]/50">
        Precios fijos con IVA incluido. Si tu caso no entra en estas gestiones, el diagnóstico es
        sin costo y te decimos con claridad qué procede y cuánto costaría antes de mover un dedo.
      </p>
    </section>
  );
}

/** Plan a Todo Evento: contabilidad + defensa total, $500.000/mes. */
export function PlanTodoEvento() {
  const utils = trpc.useUtils();
  const [abierto, setAbierto] = useState(false);
  const [detalle, setDetalle] = useState("");
  const [enviado, setEnviado] = useState(false);
  const solicitar = trpc.gestiones.solicitar.useMutation({
    onSuccess: () => {
      setEnviado(true);
      utils.gestiones.mias.invalidate();
    },
  });

  return (
    <section className="mt-14">
      <h2 className="flex items-center gap-3 font-mono text-[0.74rem] uppercase tracking-[0.18em] text-[#F4F1E8]/50">
        <span className="h-[1.5px] w-8 bg-[#D2FD78]" />
        Plan a Todo Evento
      </h2>
      <div className="mt-5 border-[1.5px] border-[#F4F1E8] px-6 py-7" style={{ boxShadow: "6px 6px 0 #D2FD78" }}>
        <div className="flex flex-wrap items-baseline gap-x-8 gap-y-2">
          <p className="font-[Archivo_Black] text-3xl tracking-tight md:text-4xl">
            <span className="text-[#FF3B2F]">$500.000</span>
            <span className="text-base font-normal text-[#F4F1E8]/50"> /mes, IVA incluido</span>
          </p>
          <p className="max-w-md text-sm leading-relaxed text-[#F4F1E8]/70">
            Para empresas con ventas hasta <strong className="text-[#F4F1E8]">1.000 UF mensuales</strong> y{" "}
            <strong className="text-[#F4F1E8]">hasta 5 empleados</strong>.
          </p>
        </div>
        <div className="mt-5 grid gap-x-10 gap-y-2.5 md:grid-cols-2">
          {[
            "Contabilidad completa mensual y F29 declarado y pagado en fecha",
            "Remuneraciones y cotizaciones de hasta 5 trabajadores",
            "Defensa ante cualquier irregularidad del SII: multas, anotaciones, fiscalizaciones",
            "Juicio y defensa tributaria cubiertos: reclamos SII y Tribunales Tributarios",
          ].map((t) => (
            <p key={t} className="border-b border-[#F4F1E8]/15 pb-2 text-sm text-[#F4F1E8]/85">
              {t}
            </p>
          ))}
        </div>

        {/* Garantía Anti-Multa — compromiso por escrito en el contrato */}
        <div className="mt-6 -rotate-1 border-[1.5px] border-[#D2FD78] bg-[#D2FD78]/10 px-5 py-4">
          <p className="font-[Archivo_Black] text-sm uppercase tracking-tight text-[#D2FD78]">
            🛡 Garantía Anti-Multa
          </p>
          <p className="mt-1.5 max-w-2xl text-sm leading-relaxed text-[#F4F1E8]/85">
            Garantía Anti-Multa firmada en contrato:{" "}
            <strong className="text-[#F4F1E8]">levantamos tu anotación en 10 días hábiles o te
            devolvemos el 50% del fee</strong>. No es un slogan: es una obligación escrita.
          </p>
        </div>

        {enviado ? (
          <p className="mt-5 inline-block border-[1.5px] border-[#D2FD78] px-4 py-2.5 font-mono text-[0.74rem] uppercase tracking-[0.12em] text-[#D2FD78]">
            Solicitud enviada ✓ — Kickoff te contacta en 24 h hábiles
          </p>
        ) : abierto ? (
          <div className="mt-5 border-t-[1.5px] border-[#F4F1E8]/20 pt-4">
            <textarea
              value={detalle}
              onChange={(e) => setDetalle(e.target.value)}
              rows={2}
              placeholder="Tu empresa en una línea (opcional): giro, ventas aproximadas, n° de empleados…"
              className="w-full border-[1.5px] border-[#F4F1E8]/30 bg-[#0C0C0A] px-3.5 py-2.5 text-sm text-[#F4F1E8] placeholder:text-[#F4F1E8]/40 focus:outline-none focus:ring-2 focus:ring-[#D2FD78]"
            />
            {solicitar.error && (
              <p className="mt-2 border-l-2 border-[#FF3B2F] pl-3 text-sm text-[#FF3B2F]">
                {solicitar.error.message}
              </p>
            )}
            <button
              onClick={() =>
                solicitar.mutate({
                  slug: "plan-todo-evento",
                  detalle: detalle || undefined,
                })
              }
              disabled={solicitar.isPending}
              className="mt-3 bg-[#FF3B2F] px-6 py-2.5 font-[Archivo_Black] text-sm uppercase tracking-tight text-[#F4F1E8] transition-colors hover:bg-[#D2FD78] hover:text-[#0C0C0A] disabled:opacity-50"
            >
              {solicitar.isPending ? "Enviando…" : "Contratar por $500.000/mes"}
            </button>
          </div>
        ) : (
          <button
            onClick={() => setAbierto(true)}
            className="mt-5 border-b-2 border-[#D2FD78] pb-0.5 font-semibold text-[#F4F1E8] hover:text-[#D2FD78]"
          >
            Quiero el Plan a Todo Evento →
          </button>
        )}
      </div>
    </section>
  );
}

/** Botón "Levantar" asociado a una anotación concreta. */
export function BotonLevantar({ anotacionId, isDemo }: { anotacionId: number; isDemo?: boolean }) {
  const utils = trpc.useUtils();
  const catalogo = trpc.gestiones.catalogo.useQuery(undefined, { retry: false });
  const solicitar = trpc.gestiones.solicitar.useMutation({
    onSuccess: () => {
      utils.gestiones.mias.invalidate();
      utils.iva.panel.invalidate();
    },
  });

  const g = catalogo.data?.find((x) => x.slug === "levantamiento-anotacion");
  const precio = g ? `${g.precioDesde ? "desde " : ""}${clp(g.precio)} (IVA incluido)` : null;

  function onLevantar() {
    const msg = precio
      ? `¿Solicitar el levantamiento de esta anotación? Precio ${precio}; te cotizamos el valor exacto antes de partir.`
      : "¿Solicitar el levantamiento de esta anotación? Te cotizamos el valor exacto antes de partir.";
    if (!window.confirm(msg)) return;
    solicitar.mutate({ slug: "levantamiento-anotacion", anotacionId });
  }

  return (
    <span className="inline-flex flex-col items-end gap-1">
      <button
        onClick={onLevantar}
        disabled={solicitar.isPending || isDemo}
        title={isDemo ? "Anotación de demostración: no se puede gestionar" : undefined}
        className="whitespace-nowrap bg-[#D2FD78] px-4 py-1.5 font-[Archivo_Black] text-[0.72rem] uppercase tracking-tight text-[#0C0C0A] transition-colors hover:bg-[#FF3B2F] hover:text-[#F4F1E8] disabled:cursor-not-allowed disabled:opacity-50"
      >
        {solicitar.isPending ? "…" : isDemo ? "Demo" : "Levantar →"}
      </button>
      {solicitar.error && (
        <span role="alert" className="max-w-[16rem] text-right text-[0.75rem] text-[#FF3B2F]">
          {solicitar.error.message}
        </span>
      )}
    </span>
  );
}
