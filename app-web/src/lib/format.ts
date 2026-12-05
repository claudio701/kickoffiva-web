const MESES = [
  "enero",
  "febrero",
  "marzo",
  "abril",
  "mayo",
  "junio",
  "julio",
  "agosto",
  "septiembre",
  "octubre",
  "noviembre",
  "diciembre",
];

/** $ 1.234.567 (CLP, sin decimales) */
export function clp(n: number): string {
  return new Intl.NumberFormat("es-CL", {
    style: "currency",
    currency: "CLP",
    maximumFractionDigits: 0,
  }).format(n);
}

/** "2026-08" → "agosto 2026" */
export function periodoLargo(period: string): string {
  const [y, m] = period.split("-").map(Number);
  return `${MESES[m - 1]} ${y}`;
}

/** Date → "20 de septiembre de 2026" */
export function fechaLarga(d: Date): string {
  return `${d.getDate()} de ${MESES[d.getMonth()]} de ${d.getFullYear()}`;
}

/** Días enteros desde hoy hasta la fecha (negativo si ya pasó). */
export function diasHasta(d: Date): number {
  const hoy = new Date();
  hoy.setHours(0, 0, 0, 0);
  const limite = new Date(d);
  limite.setHours(0, 0, 0, 0);
  return Math.round((limite.getTime() - hoy.getTime()) / 86_400_000);
}
