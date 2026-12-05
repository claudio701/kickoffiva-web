import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import type { Context } from "hono";
import { deleteCookie, getCookie, setCookie } from "hono/cookie";
import * as jose from "jose";
import * as cookie from "cookie";
import { env } from "../lib/env";
import { getSessionCookieOptions } from "../lib/cookies";
import { OAuthState, Paths, Session } from "@contracts/constants";
import { Errors } from "@contracts/errors";
import { signSessionToken, verifySessionToken } from "./session";
import { users as kimiUsers } from "./platform";
import { findUserByUnionId, upsertUser } from "../queries/users";
import type { TokenResponse } from "./types";

async function exchangeAuthCode(
  code: string,
  redirectUri: string,
): Promise<TokenResponse> {
  const body = new URLSearchParams({
    grant_type: "authorization_code",
    code,
    client_id: env.appId,
    redirect_uri: redirectUri,
    client_secret: env.appSecret,
  });

  const resp = await fetch(`${env.kimiAuthUrl}/api/oauth/token`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: body.toString(),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`Token exchange failed (${resp.status}): ${text}`);
  }

  return resp.json() as Promise<TokenResponse>;
}

const jwks = jose.createRemoteJWKSet(
  new URL(`${env.kimiAuthUrl}/api/.well-known/jwks.json`),
);

async function verifyAccessToken(
  accessToken: string,
): Promise<{ userId: string; clientId: string }> {
  const { payload } = await jose.jwtVerify(accessToken, jwks);
  const userId = payload.user_id as string;
  const clientId = payload.client_id as string;
  if (!userId) {
    throw new Error("user_id missing from access token");
  }
  return { userId, clientId };
}

export async function authenticateRequest(headers: Headers) {
  const cookies = cookie.parse(headers.get("cookie") || "");
  const token = cookies[Session.cookieName];
  if (!token) {
    console.warn("[auth] No session cookie found in request.");
    throw Errors.forbidden("Invalid authentication token.");
  }
  const claim = await verifySessionToken(token);
  if (!claim) {
    throw Errors.forbidden("Invalid authentication token.");
  }
  const user = await findUserByUnionId(claim.unionId);
  if (!user) {
    throw Errors.forbidden("User not found. Please re-login.");
  }
  return user;
}

/* ------------------------------------------------------------------ */
/* State OAuth firmado (anti-CSRF): "<nonce>.<redirect_b64>.<hmac_hex>" */
/* ------------------------------------------------------------------ */

/** Firma HMAC-SHA256(APP_SECRET) sobre "nonce.redirectUri". */
function signState(nonce: string, redirectUri: string): string {
  return createHmac("sha256", env.appSecret)
    .update(`${nonce}.${redirectUri}`)
    .digest("hex");
}

/**
 * Valida el state del callback: firma HMAC correcta, nonce igual al de la
 * cookie de un solo uso y redirectUri same-origin (path relativo que empieza
 * con "/" y no con "//"). Devuelve el redirectUri o null si algo no cuadra.
 */
function verifyState(state: string, nonceCookie: string | undefined): string | null {
  const parts = state.split(".");
  if (parts.length !== 3) return null;
  const [nonce, redirectB64, firma] = parts;
  if (!nonce || !redirectB64 || !firma) return null;
  if (!nonceCookie || nonce !== nonceCookie) return null;

  const redirectUri = Buffer.from(redirectB64, "base64").toString("utf8");
  // Same-origin estricto: solo paths relativos; "//" sería protocol-relative.
  if (!redirectUri.startsWith("/") || redirectUri.startsWith("//")) return null;

  const esperada = Buffer.from(signState(nonce, redirectUri), "utf8");
  const recibida = Buffer.from(firma, "utf8");
  if (esperada.length !== recibida.length || !timingSafeEqual(esperada, recibida)) {
    return null;
  }
  return redirectUri;
}

/**
 * Inicio del login OAuth: genera un nonce aleatorio, lo guarda en una cookie
 * httpOnly Secure SameSite=Lax de 10 minutos y redirige al authorize de Kimi
 * con el state firmado. Lo monta boot.ts en Paths.oauthLogin.
 */
export function createOAuthLoginHandler() {
  return (c: Context) => {
    const nonce = randomBytes(16).toString("base64url");
    const redirectUri = Paths.oauthCallback;

    const cookieOpts = getSessionCookieOptions(c.req.raw.headers);
    setCookie(c, OAuthState.cookieName, nonce, {
      ...cookieOpts,
      sameSite: "Lax",
      maxAge: OAuthState.maxAgeMs / 1000,
    });

    // base64 estándar no contiene ".", así el split del callback es seguro.
    const state = [
      nonce,
      Buffer.from(redirectUri, "utf8").toString("base64"),
      signState(nonce, redirectUri),
    ].join(".");

    const url = new URL(`${env.kimiAuthUrl}/api/oauth/authorize`);
    url.searchParams.set("client_id", env.appId);
    url.searchParams.set("redirect_uri", new URL(redirectUri, c.req.url).toString());
    url.searchParams.set("response_type", "code");
    url.searchParams.set("scope", "profile");
    url.searchParams.set("state", state);

    return c.redirect(url.toString(), 302);
  };
}

export function createOAuthCallbackHandler() {
  return async (c: Context) => {
    const code = c.req.query("code");
    const state = c.req.query("state");
    const error = c.req.query("error");
    const errorDescription = c.req.query("error_description");

    if (error) {
      if (error === "access_denied") {
        return c.redirect("/", 302);
      }
      return c.json(
        { error, error_description: errorDescription },
        400,
      );
    }

    if (!code || !state) {
      return c.json({ error: "code and state are required" }, 400);
    }

    try {
      // State firmado + nonce de un solo uso: se valida y se invalida la cookie.
      const nonceCookie = getCookie(c, OAuthState.cookieName);
      deleteCookie(c, OAuthState.cookieName, { path: "/" });
      const redirectUriRel = verifyState(state, nonceCookie);
      if (!redirectUriRel) {
        return c.json({ error: "invalid oauth state" }, 400);
      }
      // El state guarda el path relativo; el intercambio del code exige la
      // URL absoluta (misma que se envió al authorize).
      const redirectUri = new URL(redirectUriRel, c.req.url).toString();
      const tokenResp = await exchangeAuthCode(code, redirectUri);
      const { userId } = await verifyAccessToken(tokenResp.access_token);
      const userProfile = await kimiUsers.getProfile(tokenResp.access_token);
      if (!userProfile) {
        throw new Error("Failed to fetch user profile from Kimi Open");
      }

      await upsertUser({
        unionId: userId,
        name: userProfile.name,
        avatar: userProfile.avatar_url,
        lastSignInAt: new Date(),
      });

      const token = await signSessionToken({
        unionId: userId,
        clientId: env.appId,
      });

      const cookieOpts = getSessionCookieOptions(c.req.raw.headers);
      setCookie(c, Session.cookieName, token, {
        ...cookieOpts,
        maxAge: Session.maxAgeMs / 1000,
      });

      return c.redirect("/app", 302);
    } catch (error) {
      console.error("[OAuth] Callback failed", error);
      // Nunca dejar al usuario en un JSON muerto: volver a /app para
      // que pueda reintentar el login con un toque.
      return c.redirect("/app?login=fallo", 302);
    }
  };
}

export { exchangeAuthCode, verifyAccessToken };
