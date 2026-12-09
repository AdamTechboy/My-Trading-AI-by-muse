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
    <div
      style={{
        minHeight: "100vh",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        background: "var(--bg)",
        padding: "24px",
      }}
    >
      <main
        style={{
          width: "100%",
          maxWidth: "380px",
          background: "var(--surface)",
          border: "1px solid var(--line)",
          borderRadius: "var(--radius)",
          padding: "32px 28px",
          boxShadow: "var(--shadow)",
        }}
      >
        <div style={{ marginBottom: "8px" }}>
          <strong style={{ fontSize: "20px", letterSpacing: "0.04em" }}>
            MUSE <span style={{ color: "var(--accent)" }}>AI</span>
          </strong>
        </div>
        <p
          style={{
            margin: "0 0 24px",
            color: "var(--muted)",
            fontSize: "13px",
            letterSpacing: "0.08em",
            textTransform: "uppercase",
          }}
        >
          Trading intelligence — private desk
        </p>
        <h1 style={{ fontSize: "22px", margin: "0 0 8px" }}>Log in</h1>
        <p style={{ margin: "0 0 24px", color: "var(--text-soft)" }}>
          Enter the desk password to open your workspace.
        </p>
        <form onSubmit={handleSubmit}>
          <label
            htmlFor="desk-password"
            style={{
              display: "block",
              marginBottom: "8px",
              color: "var(--muted)",
              fontSize: "13px",
            }}
          >
            Password
          </label>
          <input
            id="desk-password"
            type="password"
            autoComplete="current-password"
            autoFocus
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            disabled={busy}
            style={{
              width: "100%",
              padding: "12px 14px",
              marginBottom: "16px",
              borderRadius: "10px",
              border: "1px solid var(--line-strong)",
              background: "var(--surface-raised)",
              color: "var(--text)",
              fontSize: "15px",
              outline: "none",
            }}
          />
          {error && (
            <p
              role="alert"
              style={{
                margin: "0 0 16px",
                padding: "10px 12px",
                borderRadius: "10px",
                background: "var(--negative-soft)",
                color: "var(--negative)",
                fontSize: "14px",
              }}
            >
              {error}
            </p>
          )}
          <button
            type="submit"
            disabled={busy || password.length === 0}
            style={{
              width: "100%",
              padding: "12px 14px",
              borderRadius: "10px",
              border: "none",
              background: "var(--accent)",
              color: "#07120f",
              fontSize: "15px",
              fontWeight: 700,
              cursor: busy || password.length === 0 ? "not-allowed" : "pointer",
              opacity: busy || password.length === 0 ? 0.55 : 1,
            }}
          >
            {busy ? "Checking…" : "Log in"}
          </button>
        </form>
      </main>
    </div>
  );
}
