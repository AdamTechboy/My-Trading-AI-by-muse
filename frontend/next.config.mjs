// Next.js config — Phase R1: first-party cookies via rewrites.
//
// The browser calls /api/* on THIS origin (the Vercel domain in
// production, localhost:3000 in dev) and Next.js proxies those
// requests server-side to the FastAPI backend. The session cookie
// is therefore set on the frontend's own origin (first-party), so
// Safari / Brave / strict Chrome third-party-cookie blocking no
// longer breaks login, and SameSite=Lax works in production
// (COOKIE_SAMESITE=None + cross-origin CORS are no longer needed
// for the deployed path; CORS stays for direct-API local dev).
//
// BACKEND_ORIGIN is a SERVER-ONLY env var (never NEXT_PUBLIC_*):
//   production (Vercel): BACKEND_ORIGIN=https://my-trading-ai-by-muse.onrender.com
//   local dev:           unset -> http://localhost:8000
// The backend URL is not a secret, but keeping it server-side is
// what makes the cookie first-party. Misconfiguration in
// production FAILS THE BUILD/START with a clear message — it never
// silently proxies to localhost.

function resolveBackendOrigin(env) {
  const raw = (env.BACKEND_ORIGIN ?? "").trim();
  if (!raw) {
    if (env.NODE_ENV === "production") {
      throw new Error(
        "BACKEND_ORIGIN is not set. In production the frontend proxies " +
          "/api/* to the backend and needs its origin, e.g. " +
          "BACKEND_ORIGIN=https://my-trading-ai-by-muse.onrender.com " +
          "(set it in the Vercel project env, server-side only — " +
          "never NEXT_PUBLIC_*). Refusing to fall back to localhost."
      );
    }
    return "http://localhost:8000";
  }
  let url;
  try {
    url = new URL(raw);
  } catch {
    throw new Error(
      `BACKEND_ORIGIN is not a valid URL: ${JSON.stringify(raw)}. ` +
        "Expected an origin like https://my-trading-ai-by-muse.onrender.com"
    );
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    throw new Error(
      `BACKEND_ORIGIN must be http(s), got ${JSON.stringify(raw)}.`
    );
  }
  if (url.pathname !== "/" || url.search || url.hash) {
    throw new Error(
      `BACKEND_ORIGIN must be an origin only (no path/query), got ` +
        `${JSON.stringify(raw)}. The /api prefix is stripped by the ` +
        "rewrite; backend routes live at the root (/auth/login, …)."
    );
  }
  return url.origin;
}

const backendOrigin = resolveBackendOrigin(process.env);

/** @type {import('next').NextConfig} */
const nextConfig = {
  async rewrites() {
    return [
      {
        // /api/auth/login -> <backend>/auth/login, query string and
        // Set-Cookie pass through the proxy unchanged.
        source: "/api/:path*",
        destination: `${backendOrigin}/:path*`,
      },
    ];
  },
};

export default nextConfig;
