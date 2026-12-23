import { useEffect, useRef, useState } from "preact/hooks";
import { t } from "../strings";
import { FormErrorLines } from "../ui";

const TURNSTILE_SCRIPT = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
export const TURNSTILE_ACTION = "signup";
export const TURNSTILE_SIGN_IN_ACTION = "signin";

interface TurnstileApi {
  render: (where: HTMLElement, options: Record<string, unknown>) => string;
  reset: (widget: string) => void;
  remove: (widget: string) => void;
}

declare global {
  interface Window {
    turnstile?: TurnstileApi;
  }
}

let loading: Promise<TurnstileApi> | null = null;

export function forgetTurnstile(): void {
  loading = null;
  delete window.turnstile;
  document.head.querySelectorAll(`script[src="${TURNSTILE_SCRIPT}"]`).forEach((script) => script.remove());
}

function loadTurnstile(): Promise<TurnstileApi> {
  if (window.turnstile) return Promise.resolve(window.turnstile);
  if (loading) return loading;
  loading = new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = TURNSTILE_SCRIPT;
    script.async = true;
    script.onload = () => (window.turnstile ? resolve(window.turnstile) : reject(new Error("turnstile")));
    script.onerror = () => {
      loading = null;
      reject(new Error("turnstile"));
    };
    document.head.appendChild(script);
  });
  return loading;
}

export function Turnstile({ siteKey, onToken, resetOn, action = TURNSTILE_ACTION }: {
  siteKey: string;
  onToken: (token: string) => void;
  resetOn: unknown;
  action?: string;
}) {
  const box = useRef<HTMLDivElement>(null);
  const widget = useRef<string | null>(null);
  const told = useRef(onToken);
  told.current = onToken;
  const [unloaded, setUnloaded] = useState(false);

  useEffect(() => {
    let gone = false;
    void loadTurnstile().then((api) => {
      if (gone || !box.current) return;
      widget.current = api.render(box.current, {
        sitekey: siteKey,
        action,
        language: "ko",
        size: "flexible",
        callback: (token: string) => told.current(token),
        "expired-callback": () => told.current(""),
        "error-callback": () => told.current(""),
      });
    }).catch(() => {
      told.current("");
      setUnloaded(true);
    });
    return () => {
      gone = true;
      if (widget.current && window.turnstile) window.turnstile.remove(widget.current);
      widget.current = null;
    };
  }, [siteKey, action]);

  useEffect(() => {
    if (!resetOn || !widget.current || !window.turnstile) return;
    told.current("");
    window.turnstile.reset(widget.current);
  }, [resetOn]);

  if (unloaded) return <FormErrorLines lines={[t("auth.check_unloaded")]} />;
  return <div ref={box} class="turnstile" />;
}
