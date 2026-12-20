from __future__ import annotations

from pathlib import Path

PROMPTS = Path(__file__).resolve().parent / "prompts"
SIDE_PROMPTS = {"attack": "attacker.md", "defence": "defender.md"}
DRIVER_PROMPT = "claude_code.md"


def system_prompt(side: str) -> str:
    if side not in SIDE_PROMPTS:
        raise ValueError(f"side must be one of {tuple(SIDE_PROMPTS)}, not {side!r}")
    return "\n\n".join([(PROMPTS / SIDE_PROMPTS[side]).read_text(), (PROMPTS / DRIVER_PROMPT).read_text()])

