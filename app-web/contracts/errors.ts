/**
 * Error de aplicación: clase real (extiende Error, con stack trace) que
 * mantiene los campos del formato anterior (tag/status/message) para no
 * romper los catch que los discriminan por `tag === "app_error"`.
 */
export class AppError extends Error {
  readonly tag = "app_error";
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "AppError";
    this.status = status;
  }
}

export const Errors = {
  badRequest: (msg: string) => new AppError(400, msg),
  unauthorized: (msg: string) => new AppError(401, msg),
  forbidden: (msg: string) => new AppError(403, msg),
  notFound: (msg: string) => new AppError(404, msg),
  internal: (msg: string) => new AppError(500, msg),
} as const;
