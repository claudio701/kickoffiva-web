import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Link } from "react-router";

export default function NotFound() {
  return (
    <div className="propuesta-b min-h-screen bg-[#0C0C0A] font-[Archivo] text-[#F4F1E8] antialiased flex items-center justify-center px-5">
      <Card className="w-full max-w-sm rounded-none border-[1.5px] border-[#F4F1E8] bg-[#0C0C0A] text-[#F4F1E8] text-center shadow-[6px_6px_0_#FF3B2F]">
        <CardHeader>
          <CardTitle className="font-[Archivo_Black] text-5xl tracking-tight text-[#FF3B2F]">404</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="text-[#F4F1E8]/60">Esta página no existe — como una multa justa del SII.</p>
          <Button asChild className="w-full rounded-none bg-[#D2FD78] font-[Archivo_Black] uppercase tracking-tight text-[#0C0C0A] hover:bg-[#FF3B2F] hover:text-[#F4F1E8]">
            <Link to="/">Volver al inicio</Link>
          </Button>
        </CardContent>
      </Card>
    </div>
  );
}
