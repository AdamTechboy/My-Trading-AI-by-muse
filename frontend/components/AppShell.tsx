"use client";

// Phase R5 persistent shell: auth guard once, desktop sidebar,
// phone bottom navigation. No page filler — title + content only.

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { checkAuth, logout } from "../lib/api";
import { NAV_ITEMS, activeNavHref, pageTitle } from "../lib/navigation";
import { ThemeToggle } from "./ThemeControl";

function NavIcon({ path }: { path: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      width="22"
      height="22"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={path} />
    </svg>
  );
}

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() ?? "/cockpit";
  const router = useRouter();
  const [authState, setAuthState] = useState<"checking" | "ok">("checking");
  const active = activeNavHref(pathname);

  useEffect(() => {
    let cancelled = false;
    checkAuth()
      .then((ok) => {
        if (cancelled) return;
        if (ok) setAuthState("ok");
        else router.replace("/login");
      })
      .catch(() => {
        if (!cancelled) router.replace("/login");
      });
    return () => {
      cancelled = true;
    };
  }, [router]);

  async function handleLogout() {
    try {
      await logout();
    } finally {
      router.replace("/login");
    }
  }

  if (authState === "checking") {
    return (
      <div className="app-shell">
        <div className="main-column">
          <main className="page-container">
            <p className="loading-note" role="status">
              Checking session…
            </p>
          </main>
        </div>
      </div>
    );
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <Link className="brand-lockup" href="/cockpit" aria-label="Cockpit">
          <span className="brand-mark" aria-hidden="true">
            <svg viewBox="0 0 40 40" width="29" height="29" fill="none">
              <path
                d="M7 29V11h5l8 10 8-10h5v18h-5V19l-8 9-8-9v10H7Z"
                fill="currentColor"
              />
              <path
                d="M29 8h5"
                stroke="#22D3EE"
                strokeWidth="2.5"
                strokeLinecap="round"
              />
            </svg>
          </span>
          <span className="brand-copy">
            <strong>
              MUSE <span>AI</span>
            </strong>
          </span>
        </Link>

        <nav className="sidebar-nav" aria-label="Main">
          {NAV_ITEMS.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className={"nav-item" + (active === item.href ? " is-active" : "")}
              aria-current={active === item.href ? "page" : undefined}
            >
              <span className="nav-icon">
                <NavIcon path={item.icon} />
              </span>
              <span className="nav-label">{item.label}</span>
            </Link>
          ))}
          <Link
            href="/tools/risk"
            className={
              "nav-item" + (pathname === "/tools/risk" ? " is-active" : "")
            }
            aria-current={pathname === "/tools/risk" ? "page" : undefined}
          >
            <span className="nav-icon">
              <NavIcon path="M12 3 20 6v5c0 5-3.4 8.2-8 10-4.6-1.8-8-5-8-10V6l8-3Zm-3 9 2 2 4-4" />
            </span>
            <span className="nav-label">Risk</span>
          </Link>
        </nav>

        <div className="sidebar-bottom">
          <button className="nav-item" type="button" onClick={handleLogout}>
            <span className="nav-label">Log out</span>
          </button>
        </div>
      </aside>

      <div className="main-column">
        <header className="app-topbar">
          <h1>{pageTitle(pathname)}</h1>
          <div className="topbar-actions">
            <ThemeToggle />
            <button
            className="topbar-logout"
            type="button"
            onClick={handleLogout}
          >
              Log out
            </button>
          </div>
        </header>
        <main className="page-container">
          <section className="view-content">{children}</section>
        </main>
      </div>

      <nav className="bottom-nav" aria-label="Main">
        {NAV_ITEMS.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            className={
              "bottom-nav-item" + (active === item.href ? " is-active" : "")
            }
            aria-current={active === item.href ? "page" : undefined}
          >
            <NavIcon path={item.icon} />
            <span>{item.label}</span>
          </Link>
        ))}
      </nav>
    </div>
  );
}
