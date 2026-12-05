/**
 * Validación de RUT chileno (módulo 11).
 * Acepta formatos "12.345.678-5", "12345678-5" o "123456785".
 */

export function normalizarRut(rut: string): string {
  return rut.replace(/[.\s]/g, "").toUpperCase();
}

export function rutValido(rut: string): boolean {
  const limpio = normalizarRut(rut);
  const match = limpio.match(/^(\d{7,8})-?([\dK])$/);
  if (!match) return false;

  const cuerpo = match[1];
  const dvIngresado = match[2];

  let suma = 0;
  let multiplicador = 2;
  for (let i = cuerpo.length - 1; i >= 0; i--) {
    suma += Number(cuerpo[i]) * multiplicador;
    multiplicador = multiplicador === 7 ? 2 : multiplicador + 1;
  }
  const resto = 11 - (suma % 11);
  const dvEsperado = resto === 11 ? "0" : resto === 10 ? "K" : String(resto);

  return dvIngresado === dvEsperado;
}

/** "12345678-5" → "12.345.678-5" */
export function formatearRut(rut: string): string {
  const limpio = normalizarRut(rut).replace("-", "");
  const cuerpo = limpio.slice(0, -1);
  const dv = limpio.slice(-1);
  const conPuntos = cuerpo.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return `${conPuntos}-${dv}`;
}
