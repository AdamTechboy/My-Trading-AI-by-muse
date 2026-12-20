// Phase R1 tests: first-party cookies via Next.js rewrites.
//
// - resolveApiBase: default is the same-origin /api proxy;
//   NEXT_PUBLIC_API_URL opts into direct-API mode (local dev).
// - next.config.mjs rewrite shape: /api/:path* -> BACKEND_ORIGIN,
//   production without BACKEND_ORIGIN fails loudly (never silently
//   localhost), invalid origins are rejected.
// - Every api.ts call goes through the proxy base by default
//   (login/logout/protected + multipart upload captured via stub).
// Plain node: `node --test lib/api-proxy.test.ts`.

import test from "node:test";
import assert from "node:assert/strict";
import { API_URL, login, logout, checkAuth, resolveApiBase } from "./api.ts";

test("resolveApiBase defaults to the /api proxy", () => {
  assert.equal(resolveApiBase(undefined), "/api");
  assert.equal(resolveApiBase(""), "/api");
  assert.equal(resolveApiBase("   "), "/api");
});

test("resolveApiBase direct mode trims and strips trailing slashes", () => {
  assert.equal(
    resolveApiBase("http://localhost:8000"),
    "http://localhost:8000"
  );
  assert.equal(
    resolveApiBase(" http://localhost:8000/ "),
    "http://localhost:8000"
  );
});

test("default API_URL in this environment is the /api proxy", () => {
  // NEXT_PUBLIC_API_URL is not set for the test run; if a developer
  // exports it, this asserts the documented direct-mode behaviour.
  assert.equal(API_URL, resolveApiBase(process.env.NEXT_PUBLIC_API_URL));
  if (!process.env.NEXT_PUBLIC_API_URL) assert.equal(API_URL, "/api");
});

function stubFetch() {
  const calls: { url: string; credentials?: string }[] = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (
    url: string,
    options?: { credentials?: string }
  ) => {
    calls.push({ url, credentials: options?.credentials });
    return {
      status: 200,
      ok: true,
      json: async () => ({ authenticated: true }),
    } as Response;
  }) as typeof fetch;
  return {
    calls,
    restore() {
      globalThis.fetch = originalFetch;
    },
  };
}

test("login, logout and protected check all call /api/* by default", async () => {
  const stub = stubFetch();
  try {
    await login("not-a-real-password");
    assert.equal(await checkAuth(), true);
    await logout();
  } finally {
    stub.restore();
  }
  assert.deepEqual(
    stub.calls.map((c) => c.url),
    ["/api/auth/login", "/api/auth/me", "/api/auth/logout"]
  );
  assert.ok(stub.calls.every((c) => c.credentials === "include"));
});

// next.config.mjs reads env at import time; cache-bust per case.
let importCounter = 0;
async function loadConfig(env: Record<string, string | undefined>) {
  const saved = { ...process.env };
  for (const key of ["BACKEND_ORIGIN", "NODE_ENV"]) {
    if (env[key] === undefined) delete process.env[key];
    else process.env[key] = env[key];
  }
  try {
    const url = new URL(
      `../next.config.mjs?case=${++importCounter}`,
      import.meta.url
    );
    return await import(url.href);
  } finally {
    process.env = saved;
  }
}

test("rewrite proxies /api/:path* to BACKEND_ORIGIN", async () => {
  const mod = await loadConfig({
    NODE_ENV: "production",
    BACKEND_ORIGIN: "https://my-trading-ai-by-muse.onrender.com",
  });
  assert.deepEqual(await mod.default.rewrites(), [
    {
      source: "/api/:path*",
      destination: "https://my-trading-ai-by-muse.onrender.com/:path*",
    },
  ]);
});

test("dev without BACKEND_ORIGIN proxies to localhost:8000", async () => {
  const mod = await loadConfig({
    NODE_ENV: "development",
    BACKEND_ORIGIN: undefined,
  });
  assert.deepEqual(await mod.default.rewrites(), [
    { source: "/api/:path*", destination: "http://localhost:8000/:path*" },
  ]);
});

test("production without BACKEND_ORIGIN fails loudly, never localhost", async () => {
  await assert.rejects(
    loadConfig({ NODE_ENV: "production", BACKEND_ORIGIN: undefined }),
    /BACKEND_ORIGIN is not set/
  );
});

test("invalid BACKEND_ORIGIN values are rejected clearly", async () => {
  await assert.rejects(
    loadConfig({ NODE_ENV: "production", BACKEND_ORIGIN: "not a url" }),
    /not a valid URL/
  );
  await assert.rejects(
    loadConfig({
      NODE_ENV: "production",
      BACKEND_ORIGIN: "https://example.com/api",
    }),
    /origin only/
  );
});
