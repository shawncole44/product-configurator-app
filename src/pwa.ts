// Offline support: service worker registration, update prompt, connection state and persistent storage.
import { useSyncExternalStore } from "react";

export interface PwaState {
  online: boolean;
  /** The service worker has cached the whole app, so it opens without a connection. */
  offlineReady: boolean;
  /** A newer version has been downloaded and is waiting. */
  updateReady: boolean;
  /** The browser agreed not to clear this app's storage under pressure. */
  storagePersisted: boolean | null;
  /** Running as an installed home-screen app. */
  installed: boolean;
  /** Running inside a sandboxed preview frame, where offline support is unavailable. */
  framed: boolean;
}

const framed = (() => {
  try {
    return window.top !== window.self;
  } catch {
    return true;
  }
})();

let state: PwaState = {
  online: navigator.onLine,
  offlineReady: false,
  updateReady: false,
  storagePersisted: null,
  installed: window.matchMedia?.("(display-mode: standalone)").matches || (navigator as { standalone?: boolean }).standalone === true,
  framed,
};
const listeners = new Set<() => void>();
const set = (patch: Partial<PwaState>) => {
  state = { ...state, ...patch };
  listeners.forEach((l) => l());
};

export function usePwa(): PwaState {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => state,
  );
}

let waiting: ServiceWorker | null = null;

export function applyUpdate(): void {
  if (!waiting) return;
  navigator.serviceWorker.addEventListener("controllerchange", () => location.reload(), { once: true });
  waiting.postMessage("SKIP_WAITING");
}

export function initPwa(): void {
  window.addEventListener("online", () => set({ online: true }));
  window.addEventListener("offline", () => set({ online: false }));

  if (navigator.storage?.persist && !framed) {
    navigator.storage.persisted().then((p) => (p ? true : navigator.storage.persist())).then(
      (p) => set({ storagePersisted: p }),
      () => set({ storagePersisted: false }),
    );
  }

  const secure = location.protocol === "https:" || location.hostname === "localhost" || location.hostname === "127.0.0.1";
  if (!("serviceWorker" in navigator) || !secure || framed || !import.meta.env.PROD) return;

  navigator.serviceWorker.register("./sw.js").then((reg) => {
    const track = (sw: ServiceWorker | null) => {
      if (!sw) return;
      const check = () => {
        if (sw.state !== "installed") return;
        if (navigator.serviceWorker.controller) {
          waiting = sw;
          set({ updateReady: true });
        } else {
          set({ offlineReady: true });
        }
      };
      sw.addEventListener("statechange", check);
      check();
    };
    if (reg.waiting && navigator.serviceWorker.controller) {
      waiting = reg.waiting;
      set({ updateReady: true });
    }
    if (reg.active) set({ offlineReady: true });
    track(reg.installing);
    reg.addEventListener("updatefound", () => track(reg.installing));
    // Look for a new version when the app regains focus with a connection.
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible" && navigator.onLine) reg.update().catch(() => {});
    });
  }).catch(() => {});
}
