"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ApiError, checkAuth, login } from "../../lib/api";

// Single-user login page (Step 1).
//
// The password is sent once to POST /auth/login and discarded — it
// is never stored in the browser. The backend answers with a signed
// httpOnly cookie (30 days) that lib/api.ts sends on every call.
// Already logged in? This page sends you straight to the workspace.

export default function LoginPage() {
  const router = useRouter();
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    checkAuth()
      .then((ok) => {
        if (ok && !cancelled) router.replace("/");
      })
      .catch(() => {
        // Backend unreachable: stay here; submitting shows the error.
      });
    return () => {
      cancelled = true;
    };
  }, [router]);

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await login(password);
      router.replace("/");
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setError("Wrong password — try again.");
      } else if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Something went wrong. Try again.");
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-shell">
      <main className="login-card">
        <div className="login-brand">
          MUSE <span>AI</span>
        </div>
        <p className="login-eyebrow">Trading intelligence — private desk</p>
        <h1>Log in</h1>
        <p className="login-sub">
          Enter the desk password to open your workspace.
        </p>
        <form onSubmit={handleSubmit}>
          <label htmlFor="desk-password">Password</label>
          <input
            id="desk-password"
            type="password"
            autoComplete="current-password"
            autoFocus
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            disabled={busy}
          />
          {error && (
            <p role="alert" className="login-error">
              {error}
            </p>
          )}
          <button
            type="submit"
            className="login-submit"
            disabled={busy || password.length === 0}
          >
            {busy ? "Checking…" : "Log in"}
          </button>
        </form>
        <p className="login-footnote">
          Private single-user desk. The password is checked on the
          server and never stored in this browser.
        </p>
      </main>
    </div>
  );
}
