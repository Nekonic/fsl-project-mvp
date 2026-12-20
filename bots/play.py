from __future__ import annotations

from pathlib import Path

PROMPTS = Path(__file__).resolve().parent / "prompts"
SIDE_PROMPTS = {"attack": "attacker.md", "defence": "defender.md"}
DRIVER_PROMPT = "claude_code.md"


def system_prompt(side: str, *, driving_the_cli: bool = False) -> str:
    if side not in SIDE_PROMPTS:
        raise ValueError(f"side must be one of {tuple(SIDE_PROMPTS)}, not {side!r}")
    parts = [(PROMPTS / SIDE_PROMPTS[side]).read_text()]
    if driving_the_cli:
        parts.append((PROMPTS / DRIVER_PROMPT).read_text())
    return "\n\n".join(parts)

