import { useState } from "preact/hooks";
import { t } from "../strings";
import { Button, type ButtonTone } from "./Button";

function copiedByHand(text: string): boolean {
  const held = document.createElement("textarea");
  held.value = text;
  held.style.position = "fixed";
  document.body.append(held);
  held.select();
  try {
    return document.execCommand("copy");
  } finally {
    held.remove();
  }
}

export function CopyButton({ text, tone = "ghost" }: { text: string; tone?: ButtonTone }) {
  const [copied, setCopied] = useState("");
  const copy = async () => {
    const written = navigator.clipboard?.writeText
      ? await navigator.clipboard.writeText(text).then(() => true, () => false)
      : copiedByHand(text);
    setCopied(written ? text : "");
  };
  return <Button tone={tone} small onClick={() => void copy()}>{copied === text ? t("lobby.copied") : t("lobby.copy")}</Button>;
}
