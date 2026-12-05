import { useSearchParams } from "react-router";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";

// El inicio de sesión vive en el servidor (/api/oauth/login): genera el nonce
// anti-CSRF y el state firmado, y redirige al authorize de la plataforma.
const LOGIN_URL = "/api/oauth/login";

export default function Login() {
  const [params] = useSearchParams();
  const fallo = params.get("login") === "fallo";

  return (
    <div className="propuesta-b min-h-screen bg-[#0C0C0A] font-[Archivo] text-[#F4F1E8] antialiased flex items-center justify-center px-5">
      <Card className="w-full max-w-sm rounded-none border-[1.5px] border-[#F4F1E8] bg-[#0C0C0A] text-[#F4F1E8] shadow-[6px_6px_0_#D2FD78]">
        {fallo && (
          <p className="border-b-[1.5px] border-[#FF3B2F] px-5 py-3 text-center font-mono text-[0.7rem] uppercase tracking-[0.12em] text-[#FF3B2F]">
            El acceso no se completó — inténtalo de nuevo
          </p>
        )}
        <CardHeader className="text-center">
          <p className="font-[Archivo_Black] text-2xl tracking-tight">
            KICKOFF<span className="text-[#D2FD78]">IVA</span>
          </p>
          <CardTitle className="font-mono text-[0.72rem] uppercase tracking-[0.2em] text-[#F4F1E8]/60">
            Entra a tu cierre
          </CardTitle>
        </CardHeader>
        <CardContent>
          <Button
            className="w-full rounded-none bg-[#D2FD78] font-[Archivo_Black] uppercase tracking-tight text-[#0C0C0A] hover:bg-[#FF3B2F] hover:text-[#F4F1E8]"
            size="lg"
            onClick={() => {
              window.location.href = LOGIN_URL;
            }}
          >
            Juégatela →
          </Button>
          <p className="mt-4 text-center font-mono text-[0.68rem] uppercase tracking-[0.12em] text-[#F4F1E8]/40">
            Accede a tu cuenta de KickoffIVA
          </p>
        </CardContent>
      </Card>
    </div>
  );
}
