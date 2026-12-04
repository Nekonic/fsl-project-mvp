import { afterEach, describe, expect, it, vi } from "vitest";
import { readRoundAhead } from "./RoundHeader";
import { rememberedLootTaken } from "../roundMemory";

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("reading a round ahead of its console", () => {
  it("remembers whether the attack console takes loot, so the rail paints its loot button at once", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.endsWith("/attack/state/")) return reply({ phase: "created", takes_loot: true, objectives: [], remaining: { left: 0, total: 0, origin: null, spent: [] } });
      return reply({ round: 77, allocation: 5, wargame: "lootgame", problem: null, matchup: "pvp", phase: "created", ending: false, players: [] });
    }));
    expect(rememberedLootTaken("lootgame")).toBeUndefined();
    await readRoundAhead(77, true, "attack");
    expect(rememberedLootTaken("lootgame")).toBe(true);
  });
});
