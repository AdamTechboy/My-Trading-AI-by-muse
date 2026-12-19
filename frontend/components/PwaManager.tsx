"use client";

// PWA shell behaviour (19 Dec 2026): service-worker registration with
// an explicit update prompt, an honest offline banner, and the
// install action.
//
// Safety: this component never caches or replays trading data — that
// is the service worker's network-only rule (public/sw.js). When the
// browser reports offline, the banner says plainly that instructions
// and prices may be stale; it does not hide the screen, because the
// trader may still need to see what the last instruction was, clearly
// labelled as not live.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  INSTALL_DISMISS_KEY,
  OFFLINE_MESSAGE,
  isIosSafari,
  isStandalone,
  shouldShowInstall,
} from "../lib/pwa";

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

function readDismissedAt(): number | null {
  try {
    const raw = window.localStorage.getItem(INSTALL_DISMISS_KEY);
    const value = raw ? Number(raw) : NaN;
    return Number.isFinite(value) ? value : null;
  } catch {
    return null;
  }
}

export default function PwaManager() {
  const [offline, setOffline] = useState(false);
  const [updateReady, setUpdateReady] = useState(false);
  const [installVisible, setInstallVisible] = useState(false);
  const [manualStepsOpen, setManualStepsOpen] = useState(false);
  const [iosSafari, setIosSafari] = useState(false);
  const deferredPrompt = useRef<BeforeInstallPromptEvent | null>(null);
  const waitingWorker = useRef<ServiceWorker | null>(null);
  const reloading = useRef(false);

  // Offline / online state.
  useEffect(() => {
    const sync = () => setOffline(!navigator.onLine);
    sync();
    window.addEventListener("offline", sync);
    window.addEventListener("online", sync);
    return () => {
      window.removeEventListener("offline", sync);
      window.removeEventListener("online", sync);
    };
  }, []);

  // Service worker registration + update prompt (production only, so
  // local dev never fights a cached shell).
  useEffect(() => {
    if (process.env.NODE_ENV !== "production") return;
    if (!("serviceWorker" in navigator)) return;

    let registration: ServiceWorkerRegistration | null = null;

    const onControllerChange = () => {
      if (reloading.current) return;
      reloading.current = true;
      window.location.reload();
    };
    navigator.serviceWorker.addEventListener(
      "controllerchange",
      onControllerChange,
    );

    const watchWorker = (worker: ServiceWorker) => {
      worker.addEventListener("statechange", () => {
        if (
          worker.state === "installed" &&
          navigator.serviceWorker.controller
        ) {
          waitingWorker.current = worker;
          setUpdateReady(true);
        }
      });
    };

    navigator.serviceWorker
      .register("/sw.js", { scope: "/" })
      .then((reg) => {
        registration = reg;
        if (reg.waiting && navigator.serviceWorker.controller) {
          waitingWorker.current = reg.waiting;
          setUpdateReady(true);
        }
        reg.addEventListener("updatefound", () => {
          if (reg.installing) watchWorker(reg.installing);
        });
      })
      .catch(() => {
        // Registration failure (e.g. non-HTTPS preview) must never
        // break the app; it simply runs as a normal website.
      });

    const onVisible = () => {
      if (document.visibilityState === "visible") {
        registration?.update().catch(() => undefined);
      }
    };
    document.addEventListener("visibilitychange", onVisible);

    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      navigator.serviceWorker.removeEventListener(
        "controllerchange",
        onControllerChange,
      );
    };
  }, []);

  // Install action: native prompt where available, honest manual
  // steps where it is not. Hidden when already installed/standalone,
  // and for 14 days after the user dismisses it.
  useEffect(() => {
    const standalone = isStandalone({
      displayModeStandalone: window.matchMedia("(display-mode: standalone)")
        .matches,
      navigatorStandalone: (
        navigator as Navigator & { standalone?: boolean }
      ).standalone,
    });
    setIosSafari(isIosSafari(navigator.userAgent));
    setInstallVisible(
      shouldShowInstall({
        standalone,
        dismissedAt: readDismissedAt(),
        now: Date.now(),
      }),
    );

    const onBeforeInstallPrompt = (event: Event) => {
      event.preventDefault();
      deferredPrompt.current = event as BeforeInstallPromptEvent;
      if (!standalone) setInstallVisible(true);
    };
    const onAppInstalled = () => {
      deferredPrompt.current = null;
      setInstallVisible(false);
      setManualStepsOpen(false);
    };
    window.addEventListener("beforeinstallprompt", onBeforeInstallPrompt);
    window.addEventListener("appinstalled", onAppInstalled);
    return () => {
      window.removeEventListener(
        "beforeinstallprompt",
        onBeforeInstallPrompt,
      );
      window.removeEventListener("appinstalled", onAppInstalled);
    };
  }, []);

  const dismissInstall = useCallback(() => {
    try {
      window.localStorage.setItem(INSTALL_DISMISS_KEY, String(Date.now()));
    } catch {
      // Storage unavailable: hide for this session at least.
    }
    setInstallVisible(false);
    setManualStepsOpen(false);
  }, []);

  const handleInstall = useCallback(async () => {
    const promptEvent = deferredPrompt.current;
    if (promptEvent) {
      await promptEvent.prompt();
      const choice = await promptEvent.userChoice;
      deferredPrompt.current = null;
      if (choice.outcome === "accepted") {
        setInstallVisible(false);
      } else {
        dismissInstall();
      }
      return;
    }
    setManualStepsOpen((open) => !open);
  }, [dismissInstall]);

  const handleUpdate = useCallback(() => {
    waitingWorker.current?.postMessage({ type: "SKIP_WAITING" });
    // controllerchange reloads; if no worker is waiting (edge case),
    // a plain reload still gets the fresh shell network-first.
    if (!waitingWorker.current) window.location.reload();
  }, []);

  return (
    <>
      {offline && (
        <div className="pwa-offline-banner" role="alert">
          <strong>Offline.</strong> {OFFLINE_MESSAGE}
        </div>
      )}

      {updateReady && (
        <div className="pwa-update-banner" role="status">
          <span>A new version of the app is available.</span>
          <button type="button" onClick={handleUpdate}>
            Update now
          </button>
          <button
            type="button"
            className="pwa-banner-dismiss"
            aria-label="Dismiss update notice"
            onClick={() => setUpdateReady(false)}
          >
            Later
          </button>
        </div>
      )}

      {installVisible && (
        <div className="pwa-install">
          {manualStepsOpen && (
            <div
              className="pwa-install-steps"
              role="dialog"
              aria-label="How to install this app"
            >
              <strong>Install Muse AI on your phone</strong>
              {iosSafari ? (
                <ol>
                  <li>Tap the Share button in Safari.</li>
                  <li>Tap “Add to Home Screen”.</li>
                  <li>Tap “Add” — the app opens full-screen from your home screen.</li>
                </ol>
              ) : (
                <ol>
                  <li>Tap the browser menu (⋮) in Chrome.</li>
                  <li>Tap “Install app” or “Add to Home screen”.</li>
                  <li>Confirm “Install” — the app opens full-screen from your home screen.</li>
                </ol>
              )}
              <p>
                You will log in once inside the installed app; the
                session then lasts as usual.
              </p>
            </div>
          )}
          <div className="pwa-install-row">
            <button
              type="button"
              className="pwa-install-button"
              onClick={handleInstall}
            >
              Install app
            </button>
            <button
              type="button"
              className="pwa-install-dismiss"
              aria-label="Dismiss install suggestion"
              onClick={dismissInstall}
            >
              ×
            </button>
          </div>
        </div>
      )}
    </>
  );
}
