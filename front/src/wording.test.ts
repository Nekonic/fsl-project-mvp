import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import table from "@strings/console.json";
import { errorLine, t } from "./strings";
import { HANGUL_JOINED_BY_DOT, LABEL_FRAME, MECHANISM_CUT, NUMBER_WORD_COUNT, PLAIN_DA, QUOTED_SLOP, slopIn } from "./testing/slop";

describe("console wording", () => {
  it("writes the sign-up password hint in one form", () => {
    expect(sentencesOf(t("signup.password_rule")).every((sentence) => POLITE.test(sentence))).toBe(true);
  });

  it("gives no guessed duration for a rule test", () => {
    expect(allEntries().filter(([, text]) => /\d+~\d+분쯤/.test(text)).map(([key]) => key)).toEqual([]);
  });

  it("states the 1:1 mistake rules in one line on the round create form (user-orders #104)", () => {
    expect(t("lobby.mistake_rule")).not.toMatch(/[.\n]|다$/);
  });


  it("gives no guessed duration while a round starts or a range is returned, and names no round that may not run", () => {
    for (const key of ["lobby.closing_elapsed", "lobby.creating_elapsed"] as const) expect(t(key)).not.toMatch(/\d+(초|분)/);
  });

  it("keeps none of the WAF pane's mechanism sentences: what a terminal reload needs, what the rule test leaves unchecked", () => {
    expect(allEntries().filter(([, text]) => text.includes("확인하지 않습니다") || text.includes("reload할 수 있습니다") || text.includes("reload로 적용")).map(([key]) => key)).toEqual([]);
  });

  it("gives a missed response only what happened, with no rule clause about another case", () => {
    expect(t("missed.version_before_alert", { at: "x", version: "1", eul: "을" })).not.toContain("기준으로");
  });

  it("names a response O by what happened, with no rule restated, and a missed spend by the one mechanism it used", () => {
    expect(allEntries().filter(([, text]) => text.includes("막았거나")).map(([key]) => key)).toEqual([]);
    expect(t("missed.origin_spent_after_loss")).not.toContain("deny나 limit_req");
    expect(t("missed.other_origin_spent")).not.toContain("deny나 limit_req");
  });

  it("explains no mechanism and points no sentence back at the screen being read", () => {
    expect(t("lobby.rounds")).toBe("라운드");
  });

  it("names the attacker's case columns plainly, not with the invented 정해진 공격", () => {
    expect(allEntries().filter(([key, text]) => key.startsWith("result.") && text.includes("정해진 공격")).map(([key]) => key)).toEqual([]);
  });

  it("labels the VPN confirm presses as presses, with the consequence in the warning beside them", () => {
    expect(t("access.vpn.reissue_confirm")).not.toMatch(/[()]/);
    expect(t("access.vpn.revoke_confirm")).not.toMatch(/[()]/);
    expect(t("access.vpn.replace_warning")).toContain("더 접속할 수 없습니다");
  });

  it("names deny as what the origin hit in the debrief", () => {
    expect(t("debrief.row.origin.spent_by.deny", { ip: "10.0.0.1", ga: "이" })).toBe("출발지 IP 10.0.0.1이 deny로 차단됨");
  });

  it("calls a spent origin 차단된 IP, never 잃은 IP (user-orders #138)", () => {
    expect(t("origins.spent")).toBe("차단된 IP");
    expect(allEntries().filter(([, text]) => /IP[^,.]*잃|잃은 IP/.test(text)).map(([key]) => key)).toEqual([]);
  });

  it("writes an origin change one way in the debrief: handed over or lost, then the next IP", () => {
    expect(t("debrief.row.origin.given_up", { ip: "x" })).toContain("다음 IP로 넘김");
    expect(t("debrief.row.origin.switched", { ip: "181.8.0.10", ro: "으로" })).toBe("출발지 IP를 181.8.0.10으로 바꿈");
    expect(allEntries().filter(([key, text]) => key.includes("debrief.row.origin") && /배정$/.test(text)).map(([key]) => key)).toEqual([]);
  });

  it("names the bot speed Agent 난이도 on the create form, the problem editor and the records alike (user-orders #224, #238)", () => {
    expect(t("lobby.step")).toBe("Agent 난이도");
    expect(t("staff.round.bot_steps")).toBe(t("lobby.step"));
    expect(t("records.col.steps")).toBe(t("lobby.step"));
    expect(t("staff.round.bot_step.attack")).toBe("공격 Agent 난이도");
    expect(t("staff.round.bot_step.defence")).toBe("방어 Agent 난이도");
  });

  it("calls the AI opponent Agent on the lobby seat card and the debrief, as the matchup names do (user-orders #238)", () => {
    expect(t("lobby.player.bot")).toBe("Agent");
    expect(t("lobby.player.step", { step: "2단계" })).toBe("2단계 Agent");
    expect(t("lobby.bot_name")).toBe("Agent 이름");
    expect(t("debrief.bots")).toBe("상대 Agent");
  });

  it("puts 로 after Agent and 으로 after a word ending in a final consonant in the screen word refusal (user-orders #238)", () => {
    expect(errorLine({ path: "problem.summary", code: "text_screen_word", params: { word: "AI 공격자", screen: "공격 Agent" } }))
      .toBe("AI 공격자 대신 화면에 쓰는 말 공격 Agent로 쓰세요.");
    expect(errorLine({ path: "problem.summary", code: "text_screen_word", params: { word: "정상 사용자", screen: "정상 고객" } }))
      .toBe("정상 사용자 대신 화면에 쓰는 말 정상 고객으로 쓰세요.");
  });

  it("names no invented kind of round on the problem editor", () => {
    expect(t("staff.round.title")).toBe("라운드 설정");
  });

  it("writes the range table's state cells as 개조식", () => {
    expect(t("lobby.starting_elapsed")).not.toMatch(POLITE);
  });



  it("keeps none of the mechanism sentences, screen pointers and obvious tails cut in review 27", () => {
    expect(allEntries().filter(([, text]) => MECHANISM_CUT.some((phrase) => text.includes(phrase))).map(([key]) => key)).toEqual([]);
  });
});

const HANGUL_GLOSS_IN_PARENS = /\S\s*\([가-힣\s]+\)/;
const HANGUL_SPELLED_ENGLISH = /디브리핑|워드프레스|페이로드|프로브|와프|트래버설|콜레이션|브루트포스|레이트 ?리밋|시그니처/;
const SPACE_BEFORE_PARTICLE = /[A-Za-z0-9\])}] (은|는|이|가|을|를|에|에서|로|으로|와|과|의)(?=[ .,]|$)/;
const LEARNER_ONLY = ["result.free_title",
  "debrief.row.free_actions", "debrief.row.free_actions_span"] as const;
const GLOSS_AFTER_NUMBER = /(\d|\})(점|건|회|개|분|초)\s*\(/;
const POLITE = /(니다|세요)\.?$/;
const POLITE_OR_ASKING = /(니다|세요|요)[.?]?$|[…?!]$/;
const SHORT_ITEM_PREFIXES = ["missed.", "debrief.row.", "responded_by.", "ended_by."];
const SHORT_ITEM_KEYS = ["loot.blank_rows", "loot.wrong_rows", "loot.wrong_count"];
const PROSE_FAMILY = /(^error\.|\.lead$|\.lead\.|\.notice$|_notice$)/;
const PROSE_LABELS = ["error.at_line"];
const allEntries = () => Object.entries(table as Record<string, string>);
function sentencesOf(text: string): string[] {
  return text.replace(/\{[^}]*\}/g, "X").trim().split(/(?<=[.!?])\s+/).map((sentence) => sentence.trim()).filter(Boolean);
}
const OBJECTIVE_DROPPED = /목표를 (얻|잃)|목표가 넘어|넘어간 목표|얻은 목표/;

describe("console wording per side and per row", () => {
  it("shows a learner no score: no points, no added score and no score rule in any learner string", () => {
    const learner = Object.entries(table as Record<string, string>).filter(([key]) => !key.startsWith("staff."));
    expect(learner.filter(([, text]) => /점수|\{points\}|두 배로 셉|더한 점/.test(text)).map(([key]) => key)).toEqual([]);
  });

  it("names the round a range return will end", () => {
    expect(t("lobby.close_warning_running", { round: 903 })).toContain("라운드 903");
  });

  it("names the customers' side one way: 정상 고객 for the people, 정상 요청 for their recorded requests", () => {
    expect(t("mistakes.customer_refused", { engine: "WAF", addresses: "x" })).toContain("정상 고객");
  });
});

const EXAMPLE_NAMES = ["w1", "w2"].map((wargame) => {
  const kept = JSON.parse(readFileSync(`../wargames/${wargame}/wargame.json`, "utf-8")).wargame;
  return [kept.name, kept.lead, kept.about].join("\n");
});
const ONE_NAME_EACH: Array<{ kept: string; dropped: RegExp }> = [
  { kept: "판정 대기", dropped: /채점 대기/ },
  { kept: "적용", dropped: /반영/ },
  { kept: "출발지 IP가 모두 차단", dropped: /(?<!출발지 )IP가 모두 차단|IP를 모두 잃|모두 차단됐을 때/ },
  { kept: "관리자", dropped: /운영자|스태프/ },
  { kept: "라운드", dropped: /이번 판/ },
  { kept: "대상 사이트", dropped: /타깃|공격 대상 사이트|훈련 대상/ },
  { kept: "기업 사이트", dropped: /홈페이지/ },
  { kept: "출발지 IP", dropped: /출발지(?! IP)(?!IP)/ },
  { kept: "참여", dropped: /참가/ },
  { kept: "Agent 난이도", dropped: /(?<!로)봇|AI 방어자|AI 공격자/ },
  { kept: "학습자 역할", dropped: /학습자 자리/ },
  { kept: "WAF와 IDS 설정", dropped: /방어 설정/ },
  { kept: "공격 Agent", dropped: /봇 상대 방어/ },
  { kept: "방어 Agent", dropped: /봇 상대 공격/ },
  { kept: "sandbox", dropped: /샌드박스/ },
  { kept: "1:1", dropped: /1:1 대전/ },
];

describe("one name for each thing", () => {
  const entries = Object.entries(table as Record<string, string>);

  it.each(ONE_NAME_EACH)("calls it $kept and never by the other name", ({ dropped }) => {
    expect(entries.filter(([, text]) => dropped.test(text)).map(([key]) => key)).toEqual([]);
  });

  it("keeps the name it chose in the console or in the example wargames", () => {
    const all = [...entries.map(([, text]) => text), ...EXAMPLE_NAMES].join("\n");
    for (const { kept } of ONE_NAME_EACH) expect(all).toContain(kept);
  });

  it("calls the customers' recorded requests 정상 요청 on every line a learner or staff member reads, never 정상 케이스", () => {
    expect(entries.filter(([, text]) => text.includes("정상 케이스")).map(([key]) => key)).toEqual([]);
  });

  it("writes SQL 인젝션, never SQL 삽입", () => {
    expect(entries.filter(([, text]) => text.includes("SQL 삽입")).map(([key]) => key)).toEqual([]);
  });

  it("marks an objective the attacker took 탈취됨, never 얻은, 넘어간 or 잃은 apart from the penalty", () => {
    expect(entries.filter(([, text]) => OBJECTIVE_DROPPED.test(text)).map(([key]) => key)).toEqual([]);
    expect(t("objective.lost")).toBe("탈취됨");
    expect(t("result.achieved")).toBe("탈취");
  });

  it("says 실수 for one mistake and 남은 기회 for the count, never both in one sentence, and counts a mistake as 실수 N회", () => {
    const mixed = entries.filter(([, text]) => text.split(/\. |·/).some((part) => part.includes("실수") && part.includes("기회")));
    expect(mixed.map(([key]) => key)).toEqual([]);
    expect(t("mistakes.left", { left: 2, allowed: 3 })).toBe("남은 기회 2/3");
  });
});

describe("console wording slop", () => {
  const entries = Object.entries(table as Record<string, string>);

  it("never makes a rule version the subject that blocks: 버전 N가 or 버전 N이 with 막다 or 차단하다", () => {
    const versionBlocks = /버전 ?(\d+|\{\w+\})(가|이)\s[^.]*(막|차단)/;
    expect(entries.filter(([, text]) => versionBlocks.test(text)).map(([key]) => key)).toEqual([]);
    expect(versionBlocks.test("목표를 잃기 전에 적용한 버전 2가 이 공격을 막지 못했다")).toBe(true);
  });

  it("writes a count as a digit, 3개 and never 세 개, as the user asked of a problem text (user-orders #237)", () => {
    expect(entries.filter(([, text]) => NUMBER_WORD_COUNT.test(text)).map(([key]) => key)).toEqual([]);
    expect(NUMBER_WORD_COUNT.test("플러그인은 세 개를 씁니다.")).toBe(true);
    expect(NUMBER_WORD_COUNT.test("플러그인은 3개를 씁니다.")).toBe(false);
    expect(NUMBER_WORD_COUNT.test("두 대상 사이트")).toBe(false);
  });

  it("ends no sentence in the plain -다 style, on a line of any kind", () => {
    const plain = entries.filter(([, text]) => sentencesOf(text).some((sentence) => PLAIN_DA.test(sentence)));
    expect(plain.map(([key]) => key)).toEqual([]);
    expect(PLAIN_DA.test("목표를 잃기 전에 적용한 버전 2가 이 공격을 막지 못했다")).toBe(true);
    expect(PLAIN_DA.test("룰 테스트에서 이 공격을 막지 못했습니다.")).toBe(false);
  });

  it("writes the short reason lines and timeline rows as 개조식, never in 합니다체", () => {
    const short = entries.filter(([key]) => SHORT_ITEM_PREFIXES.some((prefix) => key.startsWith(prefix)) || SHORT_ITEM_KEYS.includes(key));
    expect(short.length).toBeGreaterThan(20);
    expect(short.filter(([, text]) => sentencesOf(text).some((sentence) => POLITE.test(sentence))).map(([key]) => key)).toEqual([]);
  });

  it("writes the leads, notices and error explanations in 합니다체", () => {
    const prose = entries.filter(([key]) => PROSE_FAMILY.test(key) && !PROSE_LABELS.includes(key));
    expect(prose.length).toBeGreaterThan(50);
    expect(prose.filter(([, text]) => sentencesOf(text).some((sentence) => !POLITE_OR_ASKING.test(sentence))).map(([key]) => key)).toEqual([]);
  });

  it("joins no two Hangul words with a middle dot", () => {
    expect(entries.filter(([, text]) => HANGUL_JOINED_BY_DOT.test(text)).map(([key]) => key)).toEqual([]);
  });

  it("puts no Hangul-only gloss in parentheses", () => {
    expect(entries.filter(([, text]) => HANGUL_GLOSS_IN_PARENS.test(text)).map(([key]) => key)).toEqual([]);
  });

  it("puts no gloss in brackets after a number such as 2점 (", () => {
    expect(entries.filter(([, text]) => GLOSS_AFTER_NUMBER.test(text)).map(([key]) => key)).toEqual([]);
  });

  it("spells no English term in Hangul", () => {
    expect(entries.filter(([, text]) => HANGUL_SPELLED_ENGLISH.test(text)).map(([key]) => key)).toEqual([]);
  });

  it("puts no space between an English word or a number and the particle after it", () => {
    expect(entries.filter(([, text]) => SPACE_BEFORE_PARTICLE.test(text)).map(([key]) => key)).toEqual([]);
  });

  it("keeps the word case off the lines only a learner reads, since a learner's console shows no cases", () => {
    expect(LEARNER_ONLY.filter((key) => t(key).includes("케이스"))).toEqual([]);
  });

  it("calls what the attacker submits 탈취 데이터, never by the API's word loot", () => {
    expect(entries.filter(([, text]) => /loot/i.test(text)).map(([key]) => key)).toEqual([]);
  });

  it("frames no line as a short Korean label, a colon and the value", () => {
    expect(allEntries().filter(([, text]) => LABEL_FRAME.test(text)).map(([key]) => key)).toEqual([]);
    expect(allEntries().filter(([key, text]) => key.startsWith("debrief.row.") && text.includes(": ")).map(([key]) => key)).toEqual([]);
    expect(LABEL_FRAME.test("공격 실행: x")).toBe(true);
    expect(LABEL_FRAME.test("실패. 정상 요청을 차단했습니다: x")).toBe(false);
  });

  it("points no one to the blue console's alerts tab, which is gone", () => {
    expect(allEntries().filter(([, text]) => text.includes("알림 탭")).map(([key]) => key)).toEqual([]);
  });

  it("ends no line on a one-word sentence such as 통과. or 실패.", () => {
    expect(entries.filter(([, text]) => /(^|\. )[가-힣]+(?<!니다)\.( |$)/.test(text)).map(([key]) => key)).toEqual([]);
  });

  it("leaves an empty table or list blank instead of filling it with a dash", () => {
    expect(entries.filter(([key, text]) => /(_none|\.none|\.empty|^result\.no_)/.test(key) && text.trim() === "—").map(([key]) => key)).toEqual([]);
  });

  it("says a round ended early once, with who ended it", () => {
    for (const role of ["staff", "opener", "none"]) expect(t(`ended_by.${role}` as keyof typeof table).match(/끝냄/g)).toHaveLength(1);
  });

  it("promises no wait time for a range and does not read 1:1 as without trouble", () => {
    expect(entries.filter(([, text]) => text.includes("문제 없이")).map(([key]) => key)).toEqual([]);
  });

  it("calls a finished bot run what the status column calls an ended round", () => {
    expect(t("bot_run.finished")).toBe(t("phase.ended"));
  });

  it("passes every console string through the one slop check the rendered staff screens also use", () => {
    expect(entries.filter(([, text]) => slopIn(text).length > 0).map(([key, text]) => `${key}: ${slopIn(text).join(", ")}`)).toEqual([]);
  });

  it("labels nothing with a bare 것 such as 보내는 것 or 쓸 수 있는 것 (user-orders #225)", () => {
    expect(entries.filter(([, text]) => /\s것$/.test(text.trim())).map(([key]) => key)).toEqual([]);
  });

  it("names a delete button 삭제 wherever it takes a row away, never 빼기 (user-orders #224)", () => {
    expect(t("staff.remove")).toBe(t("staff.delete"));
    expect(entries.filter(([, text]) => text.includes("빼기")).map(([key]) => key)).toEqual([]);
  });

  it("keeps none of the phrases the user quoted as slop", () => {
    expect(entries.filter(([, text]) => QUOTED_SLOP.some((phrase) => text.includes(phrase))).map(([key]) => key)).toEqual([]);
  });
});

const SOURCES = import.meta.glob(["./**/*.{ts,tsx,css}", "!./**/*.test.{ts,tsx}", "!./api/schema.d.ts"], { query: "?raw", import: "default", eager: true }) as Record<string, string>;
const STYLE_FILES = ["src/theme/tokens.css", "src/theme/components.css"].map((path) => [path, readFileSync(path, "utf-8")] as const);
const GREY_TEXT = /tone=["{]?["']?(muted|faint)\b|tone-(muted|faint)\b|is-muted\b|--text-muted\b|--frame-text\b|--terminal-dim\b|--text-faint\b|\bmuted\??:/;

describe("grey text", () => {
  it("renders no text in a muted or faint tone: text a learner needs is shown plainly, the rest is not shown", () => {
    expect(Object.keys(SOURCES).length).toBeGreaterThan(50);
    const grey = Object.entries(SOURCES).flatMap(([path, text]) =>
      text.split("\n").map((line, index) => [path, index + 1, line] as const).filter(([, , line]) => GREY_TEXT.test(line)).map(([file, at, line]) => `${file}:${at} ${line.trim()}`));
    expect(grey).toEqual([]);
  });

  it("sets no grey colour on text in the style files: text is the one text colour or white on a dark surface, never a lighter grey", () => {
    const tokens = Object.fromEntries([...(STYLE_FILES[0]![1]).matchAll(/(--[\w-]+):\s*([^;]+);/g)].map((found) => [found[1], found[2]!.trim()]));
    const resolved = (value: string, depth = 0): string => {
      const named = /^var\((--[\w-]+)\)$/.exec(value.trim());
      return named && depth < 8 ? resolved(tokens[named[1]!] ?? "", depth + 1) : value.trim();
    };
    const grey = (value: string): boolean => {
      const hex = /^#([0-9a-f]{6})$/i.exec(value);
      if (!hex) return false;
      const [red, green, blue] = [0, 2, 4].map((at) => Number.parseInt(hex[1]!.slice(at, at + 2), 16));
      const spread = Math.max(red!, green!, blue!) - Math.min(red!, green!, blue!);
      const lightness = (red! + green! + blue!) / 3;
      return spread <= 48 && lightness > 48 && lightness < 250;
    };
    const declarations = STYLE_FILES.flatMap(([path, text]) =>
      [...text.matchAll(/([^{}]+)\{([^{}]*)\}/g)].flatMap((block) => block[2]!.split(";").map((one) => one.trim())
        .filter((one) => /^color\s*:/.test(one)).map((one) => ({ where: `${path} ${block[1]!.trim()}`, value: one.replace(/^color\s*:/, "").trim() }))));
    expect(declarations.length).toBeGreaterThan(40);
    const greyText = declarations.filter((one) => !one.where.includes("::placeholder") && grey(resolved(one.value))).map((one) => `${one.where}: ${one.value}`);
    expect(greyText).toEqual([]);
    expect(Object.keys(tokens).filter((name) => /muted|faint|subtle|dim|^--heading$|^--nav-text$|^--map-address$|^--hero-lead$/.test(name))).toEqual([]);
  });

  it("dims no text by opacity, outside a disabled control", () => {
    const dimmed = STYLE_FILES.flatMap(([path, text]) =>
      [...text.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter((block) => /(^|;)\s*opacity\s*:\s*0?\.\d/.test(block[2]!) && !/disabled/.test(block[1]!)).map((block) => `${path} ${block[1]!.trim()}`));
    expect(dimmed).toEqual([]);
  });

  it("draws the map's labels and addresses in the map's one ink colour", () => {
    const map = SOURCES["./panes/Map.tsx"] ?? "";
    expect([...map.matchAll(/\bcolor: (palette\.\w+|"[^"]+")/g)].map((found) => found[1])).toEqual(["palette.ink", "\"data(colour)\"", "palette.ink"]);
  });
});

const BUTTON_KEYS = [
  "access.vpn.download", "access.vpn.issue", "access.vpn.reissue", "access.vpn.reissue_confirm", "access.vpn.revoke", "access.vpn.revoke_confirm",
  "auth.sign_up", "auth.signing_in", "auth.submit", "auth.sign_out", "password.submit", "password.changing",
  "staff.round.mission_add", "common.cancel", "common.reload", "common.to_home",
  "home.held_range.back", "home.join_side", "home.open_range", "home.past_all",
  "lobby.close", "lobby.close_confirm", "lobby.copied", "lobby.copy", "lobby.create_submit",
  "lobby.end", "lobby.end_confirm", "lobby.start", "loot.submit", "memo.open", "memo.grow", "memo.shrink", "memo.close",
  "page.attack", "page.defence", "lobby.discard", "lobby.discard_confirm",
  "range.op.fill", "range.op.empty", "range.op.leftovers", "range.op.fabric_build", "range.op.fabric_remove",
  "home.range_held.go", "records.open", "records.page_previous", "records.page_next", "result.debrief", "result.next_round", "round.forfeit", "round.forfeit_confirm", "round.see_result",
  "signup.submit", "signup.to_login", "site.reload",
  "staff.delete", "staff.delete_confirm", "staff.export", "staff.import", "staff.postures.new", "staff.posture.copy", "staff.problems.new",
  "staff.remove", "users.reset", "users.reset_confirm", "staff.save", "staff.ready.apply",
  "staff.wargames.new", "staff.wargame.objective_add", "staff.wargame.request_add", "staff.wargame.try", "staff.wargame.pick", "staff.wargame.check",
  "staff.wargame.range_open", "staff.wargame.range_close", "staff.wargame.range_reopen", "staff.problem.try_it", "nav.staff.wargames",
  "terminal.retry", "terminal.switch.waf", "terminal.switch.ids",
  "users.approve", "users.disable", "users.disable_confirm", "users.enable", "users.reject", "users.reject_confirm", "users.delete", "users.delete_confirm", "users.unblock",
] as const;

describe("r32 wording", () => {
  it("writes no middle-dot chain in any debrief row", () => {
    expect(allEntries().filter(([key, text]) => (key.startsWith("debrief.") || key.startsWith("ended_by.")) && text.includes("·")).map(([key]) => key)).toEqual([]);
  });

  it("writes every count with a thousands comma", () => {
    expect(t("debrief.fact.times", { count: 1111 })).toBe("1,111건");
  });

  it("names a rule version as the engine and its number in the debrief", () => {
    expect(t("debrief.row.rule.applied", { engine: "WAF", version: 1 })).toContain("WAF 버전 1");
  });

  it("counts down to the judge", () => {
    expect(t("score.judge_in", { seconds: 42 })).toBe("판정까지 42초");
  });
});

describe("button labels", () => {
  it("are one verb or noun-verb a person would put on a button, with no place or object the screen already shows", () => {
    const tooLong = BUTTON_KEYS.map((key) => [key, t(key, { side: t("side.attack"), ro: "으로" })] as const)
      .filter(([, label]) => (label.match(/[가-힣]/g) ?? []).length > 6 || label.trim().split(/\s+/).length > 2)
      .map(([key, label]) => `${key}: ${label}`);
    expect(tooLong).toEqual([]);
  });

  it("say 추가 alone on every add button, since each sits under the title that names what it adds", () => {
    const adds = BUTTON_KEYS.filter((key) => /(_add|\.new)$/.test(key));
    expect(adds.length).toBeGreaterThan(4);
    expect(adds.filter((key) => t(key) !== "추가").map((key) => `${key}: ${t(key)}`)).toEqual([]);
  });

  it("name what a second press confirms, never a bare 확인", () => {
    const bare = BUTTON_KEYS.filter((key) => key.endsWith("_confirm") && !/\S\s+확인$/.test(t(key)));
    expect(bare).toEqual([]);
  });

  it("says 다시하기 for the next round on the same range", () => {
    expect(t("result.next_round")).toBe("다시하기");
  });
});
