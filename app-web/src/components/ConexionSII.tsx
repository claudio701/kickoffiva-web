import { useState } from "react";
import { trpc } from "@/providers/trpc";
import { formatearRut, normalizarRut, rutValido } from "@contracts/rut";
import { fechaLarga } from "@/lib/format";

export function ConexionSII() {
  const utils = trpc.useUtils();
  const estado = trpc.sii.estado.useQuery(undefined, { retry: false });

  const [rut, setRut] = useState("");
  const [clave, setClave] = useState("");
  const [errorLocal, setErrorLocal] = useState<string | null>(null);

  const guardar = trpc.sii.guardar.useMutation({
    onSuccess: () => {
      setRut("");
      setClave("");
      setErrorLocal(null);
      utils.sii.estado.invalidate();
    },
  });
  const eliminar = trpc.sii.eliminar.useMutation({
    onSuccess: () => utils.sii.estado.invalidate(),
  });

  const credencial = estado.data;

  function onGuardar(e: React.FormEvent) {
    e.preventDefault();
    const limpio = normalizarRut(rut);
    if (!rutValido(limpio)) {
      setErrorLocal("RUT inválido: revisa el dígito verificador.");
      return;
    }
    if (clave.length < 6) {
      setErrorLocal("La clave tributaria tiene al menos 6 caracteres.");
      return;
    }
    setErrorLocal(null);
    guardar.mutate({ rut: formatearRut(limpio), clave });
  }

  const inputCls =
    "w-full border-[1.5px] border-[#F4F1E8]/30 bg-[#0C0C0A] px-3.5 py-2.5 font-mono text-sm text-[#F4F1E8] placeholder:text-[#F4F1E8]/40 focus:outline-none focus:ring-2 focus:ring-[#D2FD78]";

  return (
    <section className="mt-14">
      <h2 className="flex items-center gap-3 font-mono text-[0.74rem] uppercase tracking-[0.18em] text-[#F4F1E8]/50">
        <span className="h-[1.5px] w-8 bg-[#D2FD78]" />
        Conexión con el SII
      </h2>

      <div className="mt-5 max-w-2xl border-[1.5px] border-[#F4F1E8] bg-[#0C0C0A]" style={{ boxShadow: "6px 6px 0 #D2FD78" }}>
        <div className="flex flex-wrap items-baseline justify-between gap-3 border-b-[1.5px] border-[#F4F1E8] px-6 py-4">
          <h3 className="font-mono text-[0.72rem] uppercase tracking-[0.2em]">
            Credencial tributaria
          </h3>
          {credencial ? (
            <span className="inline-block -rotate-3 whitespace-nowrap border-[1.5px] border-[#D2FD78] px-2 py-0.5 font-mono text-[0.66rem] uppercase tracking-[0.14em] text-[#D2FD78]">
              Guardada cifrada
            </span>
          ) : (
            <span className="inline-block -rotate-3 whitespace-nowrap border-[1.5px] border-[#FF3B2F] px-2 py-0.5 font-mono text-[0.66rem] uppercase tracking-[0.14em] text-[#FF3B2F]">
              Sin credencial
            </span>
          )}
        </div>

        <div className="px-6 py-6">
          {estado.isLoading ? (
            <p className="font-mono text-xs uppercase tracking-[0.15em] text-[#F4F1E8]/50">
              Revisando bóveda…
            </p>
          ) : credencial ? (
            <div>
              <dl className="grid max-w-md gap-2 text-sm">
                <div className="flex justify-between gap-6 border-b border-[#F4F1E8]/20 pb-2">
                  <dt className="font-mono text-[0.66rem] uppercase tracking-[0.12em] text-[#F4F1E8]/50">
                    RUT
                  </dt>
                  <dd className="font-medium">{credencial.rut}</dd>
                </div>
                <div className="flex justify-between gap-6 border-b border-[#F4F1E8]/20 pb-2">
                  <dt className="font-mono text-[0.66rem] uppercase tracking-[0.12em] text-[#F4F1E8]/50">
                    Clave
                  </dt>
                  <dd className="font-mono font-medium">••••••••</dd>
                </div>
                <div className="flex justify-between gap-6">
                  <dt className="font-mono text-[0.66rem] uppercase tracking-[0.12em] text-[#F4F1E8]/50">
                    Actualizada
                  </dt>
                  <dd className="font-medium">{fechaLarga(new Date(credencial.updatedAt))}</dd>
                </div>
              </dl>
              <div className="mt-5 flex flex-wrap gap-4">
                <button
                  onClick={() => {
                    setErrorLocal(null);
                    eliminar.mutate();
                  }}
                  disabled={eliminar.isPending}
                  className="border-b-2 border-[#FF3B2F] pb-0.5 font-mono text-[0.74rem] uppercase tracking-[0.12em] text-[#F4F1E8] hover:text-[#FF3B2F] disabled:opacity-50"
                >
                  {eliminar.isPending ? "Eliminando…" : "Eliminar credencial"}
                </button>
                <span className="font-mono text-[0.7rem] text-[#F4F1E8]/50">
                  ¿Cambió tu clave? Guarda una nueva abajo.
                </span>
              </div>
            </div>
          ) : null}

          {/* Formulario (nueva credencial o reemplazo) */}
          <form onSubmit={onGuardar} className={credencial ? "mt-6 border-t-[1.5px] border-[#F4F1E8]/20 pt-6" : ""}>
            <p className="mb-4 font-mono text-[0.7rem] uppercase tracking-[0.18em] text-[#F4F1E8]/50">
              {credencial ? "Reemplazar credencial" : "Guarda tu clave para conectar con el SII"}
            </p>
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="block">
                <span className="mb-1.5 block font-mono text-[0.66rem] uppercase tracking-[0.12em] text-[#F4F1E8]/70">
                  RUT de la empresa
                </span>
                <input
                  value={rut}
                  onChange={(e) => setRut(e.target.value)}
                  placeholder="12.345.678-5"
                  autoComplete="off"
                  inputMode="text"
                  enterKeyHint="next"
                  className={inputCls}
                />
              </label>
              <label className="block">
                <span className="mb-1.5 block font-mono text-[0.66rem] uppercase tracking-[0.12em] text-[#F4F1E8]/70">
                  Clave tributaria (sii.cl)
                </span>
                <input
                  type="password"
                  value={clave}
                  onChange={(e) => setClave(e.target.value)}
                  placeholder="••••••••"
                  autoComplete="new-password"
                  enterKeyHint="done"
                  className={inputCls}
                />
              </label>
            </div>

            {(errorLocal || guardar.error) && (
              <p className="mt-3 border-l-2 border-[#FF3B2F] pl-3 text-sm text-[#FF3B2F]">
                {errorLocal ?? guardar.error?.message}
              </p>
            )}

            <button
              type="submit"
              disabled={guardar.isPending}
              className="mt-5 bg-[#F4F1E8] px-6 py-3 font-semibold text-[#0C0C0A] transition-colors hover:bg-[#D2FD78] disabled:opacity-50"
            >
              {guardar.isPending ? "Cifrando y guardando…" : "Guardar cifrada"}
            </button>
          </form>

          <p className="mt-6 max-w-xl text-[0.82rem] leading-relaxed text-[#F4F1E8]/50">
            Tu clave se cifra con AES-256-GCM antes de guardarse y solo se
            descifra en memoria en el momento de conectar con el SII: nadie del
            equipo puede leerla. Aun así, la vía oficial y más segura es tu{" "}
            <strong className="text-[#F4F1E8]/80">certificado digital</strong> (.pfx) — súbelo abajo.
          </p>
        </div>
      </div>

      <CertificadoDigital inputCls={inputCls} />
    </section>
  );
}

/** Máx. ~300 KB de archivo .pfx (un certificado típico pesa < 20 KB). */
const MAX_CERT_BYTES = 300_000;

function CertificadoDigital({ inputCls }: { inputCls: string }) {
  const utils = trpc.useUtils();
  const estado = trpc.sii.estadoCertificado.useQuery(undefined, { retry: false });

  const [rut, setRut] = useState("");
  const [archivo, setArchivo] = useState<File | null>(null);
  const [errorLocal, setErrorLocal] = useState<string | null>(null);

  const subir = trpc.sii.subirCertificado.useMutation({
    onSuccess: () => {
      setRut("");
      setArchivo(null);
      setErrorLocal(null);
      utils.sii.estadoCertificado.invalidate();
    },
  });
  const eliminar = trpc.sii.eliminarCertificado.useMutation({
    onSuccess: () => utils.sii.estadoCertificado.invalidate(),
  });

  const cert = estado.data;

  function leerBase64(file: File): Promise<string> {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const resultado = String(reader.result ?? "");
        resolve(resultado.includes(",") ? resultado.split(",")[1] : resultado);
      };
      reader.onerror = () => reject(new Error("No se pudo leer el archivo"));
      reader.readAsDataURL(file);
    });
  }

  async function onSubir(e: React.FormEvent) {
    e.preventDefault();
    const limpio = normalizarRut(rut);
    if (!rutValido(limpio)) {
      setErrorLocal("RUT inválido: revisa el dígito verificador.");
      return;
    }
    if (!archivo) {
      setErrorLocal("Selecciona tu archivo .pfx o .p12.");
      return;
    }
    if (archivo.size > MAX_CERT_BYTES) {
      setErrorLocal("El certificado excede el tamaño máximo (~300 KB).");
      return;
    }
    try {
      const contenido = await leerBase64(archivo);
      setErrorLocal(null);
      subir.mutate({ rut: formatearRut(limpio), nombre: archivo.name, contenido });
    } catch {
      setErrorLocal("No se pudo leer el archivo. Intenta de nuevo.");
    }
  }

  return (
    <div className="mt-8 max-w-2xl border-[1.5px] border-[#F4F1E8] bg-[#0C0C0A]" style={{ boxShadow: "6px 6px 0 #D2FD78" }}>
      <div className="flex flex-wrap items-baseline justify-between gap-3 border-b-[1.5px] border-[#F4F1E8] px-6 py-4">
        <h3 className="font-mono text-[0.72rem] uppercase tracking-[0.2em]">
          Certificado digital (.pfx)
        </h3>
        {cert ? (
          <span className="inline-block -rotate-3 whitespace-nowrap border-[1.5px] border-[#D2FD78] px-2 py-0.5 font-mono text-[0.66rem] uppercase tracking-[0.14em] text-[#D2FD78]">
            Guardado cifrado
          </span>
        ) : (
          <span className="inline-block -rotate-3 whitespace-nowrap border-[1.5px] border-[#F4F1E8]/40 px-2 py-0.5 font-mono text-[0.66rem] uppercase tracking-[0.14em] text-[#F4F1E8]/60">
            Opcional — vía oficial
          </span>
        )}
      </div>

      <div className="px-6 py-6">
        {estado.isLoading ? (
          <p className="font-mono text-xs uppercase tracking-[0.15em] text-[#F4F1E8]/50">
            Revisando bóveda…
          </p>
        ) : cert ? (
          <div>
            <dl className="grid max-w-md gap-2 text-sm">
              <div className="flex justify-between gap-6 border-b border-[#F4F1E8]/20 pb-2">
                <dt className="font-mono text-[0.66rem] uppercase tracking-[0.12em] text-[#F4F1E8]/50">
                  RUT
                </dt>
                <dd className="font-medium">{cert.rut}</dd>
              </div>
              <div className="flex justify-between gap-6 border-b border-[#F4F1E8]/20 pb-2">
                <dt className="font-mono text-[0.66rem] uppercase tracking-[0.12em] text-[#F4F1E8]/50">
                  Archivo
                </dt>
                <dd className="font-mono font-medium">{cert.nombre}</dd>
              </div>
              <div className="flex justify-between gap-6">
                <dt className="font-mono text-[0.66rem] uppercase tracking-[0.12em] text-[#F4F1E8]/50">
                  Actualizado
                </dt>
                <dd className="font-medium">{fechaLarga(new Date(cert.updatedAt))}</dd>
              </div>
            </dl>
            <button
              onClick={() => {
                setErrorLocal(null);
                eliminar.mutate();
              }}
              disabled={eliminar.isPending}
              className="mt-5 border-b-2 border-[#FF3B2F] pb-0.5 font-mono text-[0.74rem] uppercase tracking-[0.12em] text-[#F4F1E8] hover:text-[#FF3B2F] disabled:opacity-50"
            >
              {eliminar.isPending ? "Eliminando…" : "Eliminar certificado"}
            </button>
          </div>
        ) : (
          <form onSubmit={onSubir}>
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="block">
                <span className="mb-1.5 block font-mono text-[0.66rem] uppercase tracking-[0.12em] text-[#F4F1E8]/70">
                  RUT de la empresa
                </span>
                <input
                  value={rut}
                  onChange={(e) => setRut(e.target.value)}
                  placeholder="12.345.678-5"
                  autoComplete="off"
                  enterKeyHint="done"
                  className={inputCls}
                />
              </label>
              <label className="block">
                <span className="mb-1.5 block font-mono text-[0.66rem] uppercase tracking-[0.12em] text-[#F4F1E8]/70">
                  Archivo .pfx / .p12
                </span>
                <input
                  type="file"
                  accept=".pfx,.p12"
                  onChange={(e) => setArchivo(e.target.files?.[0] ?? null)}
                  className="w-full border-[1.5px] border-dashed border-[#F4F1E8]/30 bg-[#0C0C0A] px-3.5 py-2 font-mono text-xs text-[#F4F1E8]/70 file:mr-3 file:border-0 file:bg-[#D2FD78] file:px-3 file:py-1 file:font-mono file:text-[0.7rem] file:uppercase file:text-[#0C0C0A] focus:outline-none focus:ring-2 focus:ring-[#D2FD78]"
                />
              </label>
            </div>

            {(errorLocal || subir.error) && (
              <p className="mt-3 border-l-2 border-[#FF3B2F] pl-3 text-sm text-[#FF3B2F]">
                {errorLocal ?? subir.error?.message}
              </p>
            )}

            <button
              type="submit"
              disabled={subir.isPending}
              className="mt-5 bg-[#D2FD78] px-6 py-3 font-semibold text-[#0C0C0A] transition-colors hover:bg-[#F4F1E8] disabled:opacity-50"
            >
              {subir.isPending ? "Cifrando y subiendo…" : "Subir certificado cifrado"}
            </button>
          </form>
        )}

        <p className="mt-6 max-w-xl text-[0.82rem] leading-relaxed text-[#F4F1E8]/50">
          Lo emite el SII (u otro proveedor acreditado) y es la vía oficial para
          la conexión automática. El archivo se guarda cifrado con AES-256-GCM y{" "}
          <strong className="text-[#F4F1E8]/80">la clave del certificado no se almacena</strong>:
          te la pediremos solo en el momento de conectar.
        </p>
      </div>
    </div>
  );
}
