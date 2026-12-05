export const Session = {
  cookieName: "kimi_sid",
  maxAgeMs: 30 * 24 * 60 * 60 * 1000,
} as const;

/**
 * Cookie de un solo uso que respalda el `state` firmado del login OAuth
 * (anti-CSRF): vive 10 minutos, lo justo para completar el redirect.
 */
export const OAuthState = {
  cookieName: "kimi_oauth_state",
  maxAgeMs: 10 * 60 * 1000,
} as const;

export const ErrorMessages = {
  unauthenticated: "Authentication required",
  insufficientRole: "Insufficient permissions",
} as const;

export const Paths = {
  login: "/login",
  oauthLogin: "/api/oauth/login",
  oauthCallback: "/api/oauth/callback",
} as const;
