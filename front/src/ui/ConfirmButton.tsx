import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { t } from "../strings";
import { Button, type ButtonTone } from "./Button";

export interface ConfirmButtonProps {
  tone?: ButtonTone;
  armedTone?: ButtonTone;
  small?: boolean;
  busy?: boolean;
  disabled?: boolean;
  confirm: ComponentChildren;
  warning?: ComponentChildren;
  onConfirm: () => void;
  children: ComponentChildren;
}

export function ConfirmButton({ tone = "ghost", armedTone = "danger", small, busy, disabled, confirm, warning, onConfirm, children }: ConfirmButtonProps) {
  const [armed, setArmed] = useState(false);
  const held = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!armed) return undefined;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setArmed(false);
    };
    const onPointer = (event: PointerEvent) => {
      if (!(event.target instanceof Node) || !held.current?.contains(event.target)) setArmed(false);
    };
    window.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointer);
    return () => {
      window.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointer);
    };
  }, [armed]);
  const press = () => {
    if (!armed) {
      setArmed(true);
      return;
    }
    setArmed(false);
    onConfirm();
  };
  return (
    <span ref={held} class="confirm-held">
      <Button tone={armed ? armedTone : tone} small={small} busy={busy} disabled={disabled} onClick={press}>
        {armed ? confirm : children}
      </Button>
      {armed && <Button tone="ghost" small={small} onClick={() => setArmed(false)}>{t("common.cancel")}</Button>}
      {armed && warning && <span class="confirm-warning" role="alert">{warning}</span>}
    </span>
  );
}
