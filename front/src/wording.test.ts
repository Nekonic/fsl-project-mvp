import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import table from "@strings/console.json";
import { t, type StringKey } from "./strings";
import { sentencesOf, slopIn } from "./testing/slop";
import { sourceFiles } from "./testing/sources";

const STRINGS = Object.entries(table as Record<string, string>);
const EXAMPLES = ["w1", "w2"].map((wargame) => readFileSync(`../wargames/${wargame}/wargame.json`, "utf-8")).join("\n");
const POLITE = /(니다|세요)\.?$/;

function keysWhere(wrong: (text: string, key: string) => boolean): string[] {
  return STRINGS.filter(([key, text]) => wrong(text, key)).map(([key, text]) => `${key}: ${text}`);
}

describe("one name for each thing", () => {
  it.each([
    ["판정 대기", /채점 대기/],
    ["적용", /반영/],
    ["출발지 IP가 모두 차단", /(?<!출발지 )IP가 모두 차단|IP를 모두 잃|모두 차단됐을 때/],
    ["차단된 IP", /IP[^,.]*잃|잃은 IP/],
    ["출발지 IP", /출발지(?! IP)(?!IP)/],
    ["관리자", /운영자|스태프/],
    ["라운드", /이번 판/],
    ["대상 사이트", /타깃|공격 대상 사이트|훈련 대상/],
    ["동아리 웹사이트", /홈페이지/],
    ["참여", /참가/],
    ["Agent 난이도", /(?<!로)봇|AI 방어자|AI 공격자/],
    ["공격 Agent", /봇 상대 방어/],
    ["방어 Agent", /봇 상대 공격/],
    ["학습자 역할", /학습자 자리/],
    ["WAF와 IDS 설정", /방어 설정/],
    ["sandbox", /샌드박스/],
    ["1:1", /1:1 대전|사람 대 사람/],
    ["정상 요청", /정상 케이스/],
    ["정상 고객", /정상 사용자|(?<!정상 )고객/],
    ["남은 기회", /남은 실수/],
    ["목표를 달성한 range", /탈취된 range/],
    ["SQL 인젝션", /SQL 삽입/],
    ["탈취 데이터", /loot/i],
    ["탈취됨", /목표를 (얻|잃)|목표가 넘어|넘어간 목표|얻은 목표/],
    ["삭제", /빼기/],
    ["range", /레인지|슬롯|스택/],
    ["signature", /디브리핑|워드프레스|페이로드|프로브|와프|트래버설|콜레이션|브루트포스|레이트 ?리밋|시그니처/],
  ])("%s, in the console or an example wargame, and never %s", (kept, dropped) => {
    expect(STRINGS.some(([, text]) => text.includes(kept)) || EXAMPLES.includes(kept)).toBe(true);
    expect(keysWhere((text) => dropped.test(text))).toEqual([]);
  });

  it.each<[StringKey, string]>([
    ["lobby.step", "Agent 난이도"], ["staff.round.bot_steps", "Agent 난이도"], ["records.col.steps", "Agent 난이도"],
    ["staff.round.bot_step.attack", "공격 Agent 난이도"], ["staff.round.bot_step.defence", "방어 Agent 난이도"], ["lobby.player.bot", "Agent"], ["lobby.bot_name", "Agent 이름"], ["lobby.player.step", "{step} Agent"],
    ["origins.spent", "차단된 IP"], ["objective.lost", "탈취됨"], ["result.achieved", "탈취"], ["end_reason.all_objectives_lost", "목표 모두 탈취됨"], ["objective.lost_by_penalty", "방어 실패로 잃음"],
    ["bot_run.finished", t("phase.ended")], ["result.next_round", "다시하기"], ["staff.delete", "삭제"], ["staff.remove", "삭제"], ["staff.round.title", "라운드 설정"],
    ["brand", "DBA"], ["brand.full", "Defend & Breach Arena"], ["home.my_players", "내 range와 라운드"], ["staff.wargame.check", "실행"],
  ])("%s reads %s", (key, text) => {
    expect(t(key)).toBe(text);
  });
});

describe("how a line is written", () => {
  it("passes the check the rendered screens pass too, which finds each kind of slop", () => {
    const slop = ["플러그인은 세 개를 씁니다.", "판정이 아닙니다", "반납하면 range가 지워집니다.", "공격 실행: x", "보내는 것", "버전 2가 이 공격을 막지 못했다"];
    expect(slop.filter((text) => slopIn(text).length !== 1)).toEqual([]);
    expect(STRINGS.filter(([, text]) => slopIn(text).length).map(([key, text]) => `${key}: ${slopIn(text).join(", ")}`)).toEqual([]);
  });

  it.each([
    ["Hangul in parentheses to explain a word", /\S\s*\([가-힣\s]+\)/, "막음 (방어하는 쪽)"],
    ["a gloss after a number", /(\d|\})(점|건|회|개|분|초)\s*\(/, "2점 (x)"],
    ["a space before a particle", /[A-Za-z0-9\])}] (은|는|이|가|을|를|에|에서|로|으로|와|과|의)(?=[ .,]|$)/, "WAF 가 막음"],
    ["a one-word sentence", /(^|\. )[가-힣]+(?<!니다)\.( |$)/, "실패. 정상 요청을 차단했습니다"],
    ["a rule version as the one that blocks", /버전 ?(\d+|\{\w+\})(가|이)\s[^.]*(막|차단)/, "버전 2가 공격을 막음"],
    ["a guessed duration", /(약|최대|보통) ?\d+ ?(초|분)|\d+ ?(초|분)쯤? ?(이 )?걸/, "1분쯤 걸림"],
    ["a dash for nothing", /^\s*—\s*$/, "—"],
    ["실수 and 기회 in one sentence", /실수[^.]*기회|기회[^.]*실수/, "실수 1회, 남은 기회 2"],
    ["a score, or the response mark that is gone", /점수|\{points\}|두 배로 셉|더한 점|대응|탐지|막았거나/, "대응 점수"],
    ["TP, FP, FN, TN or a case", /\b(TP|FP|FN|TN)\b|케이스|정해진 공격/, "FP 1건"],
    ["how the WAF pane works, or a tab that is gone", /확인하지 않습니다|reload할 수 있습니다|reload로 적용|알림 탭/, "reload로 적용합니다"],
  ])("holds no %s", (_what, wrong, example) => {
    expect(example).toMatch(wrong);
    expect(keysWhere((text) => wrong.test(text))).toEqual([]);
  });

  it("is a short item in a cell and a full 합니다체 sentence in a lead, a notice or an error", () => {
    const short = (key: string) => key.startsWith("ended_by.") || ["loot.blank_rows", "loot.wrong_rows", "loot.wrong_count", "lobby.mistake_rule", "lobby.engine_rule", "lobby.starting_elapsed"].includes(key);
    const prose = (key: string) => /(^error\.|\.lead$|\.lead\.|\.notice$|_notice$|password_rule$)/.test(key) && !["error.at_line", "error.at_file_line"].includes(key);
    expect([STRINGS.filter(([key]) => short(key)).length > 5, STRINGS.filter(([key]) => prose(key)).length > 50]).toEqual([true, true]);
    expect(keysWhere((text, key) => short(key) && sentencesOf(text).some((sentence) => POLITE.test(sentence)))).toEqual([]);
    expect(keysWhere((text, key) => prose(key) && sentencesOf(text).some((sentence) => !POLITE.test(sentence) && !/요[.?]?$|[…?!]$/.test(sentence)))).toEqual([]);
  });
});

const BUTTON_KEYS = [
  "access.vpn.download", "access.vpn.issue", "access.vpn.reissue", "access.vpn.reissue_confirm", "access.vpn.revoke", "access.vpn.revoke_confirm",
  "auth.sign_up", "auth.password_show", "auth.password_hide", "auth.signing_in", "auth.submit", "auth.sign_out", "password.submit", "password.changing",
  "staff.round.mission_add", "common.cancel", "common.reload", "common.to_home",
  "home.held_range.back", "home.join_side", "home.open_range", "home.past_all",
  "lobby.close", "lobby.close_confirm", "lobby.copied", "lobby.copy", "lobby.create_submit",
  "lobby.end", "lobby.end_confirm", "lobby.start", "loot.submit", "memo.open", "memo.grow", "memo.shrink", "memo.close",
  "page.attack", "page.defence", "lobby.discard", "lobby.discard_confirm",
  "range.op.fill", "range.op.empty", "range.op.leftovers", "range.op.fabric_build", "range.op.fabric_remove",
  "home.range_held.go", "records.open", "records.page_previous", "records.page_next", "records.search", "result.next_round", "result.see_logs", "round.forfeit", "round.forfeit_confirm", "round.see_result",
  "signup.submit", "signup.to_login", "site.reload",
  "staff.delete", "staff.delete_confirm", "staff.export", "staff.import", "staff.problems.new",
  "staff.remove", "staff.publish", "staff.unpublish", "staff.problem.start_posture_edit", "staff.problem.start_posture_own", "staff.problem.open_check", "users.reset", "users.reset_confirm", "staff.save", "staff.ready.apply",
  "staff.wargames.new", "staff.quick.make", "staff.quick.by_hand", "staff.wargame.objective_add", "staff.wargame.request_add", "staff.wargame.try", "staff.wargame.pick", "staff.wargame.check",
  "staff.wargame.range_open", "staff.wargame.range_close", "staff.wargame.range_reopen", "staff.problem.try_it",
  "terminal.retry", "terminal.switch.waf", "terminal.switch.ids",
  "users.add", "users.approve", "users.disable", "users.disable_confirm", "users.enable", "users.reject", "users.reject_confirm", "users.delete", "users.delete_confirm", "users.unblock",
] as const;

it("a button says one verb or noun and verb in 6 letters, 추가 alone when it adds, and what it confirms on a second press", () => {
  const wrong = BUTTON_KEYS.flatMap((key) => {
    const label = t(key, { side: t("side.attack") });
    const found = [
      ((label.match(/[가-힣]/g) ?? []).length > 6 || label.trim().split(/\s+/).length > 2) && "too long",
      /(_add|\.new)$/.test(key) && label !== "추가" && "names what it adds",
      key.endsWith("_confirm") && !/\S\s+확인$/.test(label) && "names nothing it confirms",
    ];
    return found.filter(Boolean).map((why) => `${key}: ${label}: ${why}`);
  });
  expect(wrong).toEqual([]);
});

const read = (path: string) => [path, readFileSync(path, "utf-8")] as const;
const SOURCES = sourceFiles().map(read);
const STYLE_FILES = ["src/theme/tokens.css", "src/theme/components.css"].map(read);
const GREY_TEXT = /tone=["{]?["']?(muted|faint)\b|tone-(muted|faint)\b|is-muted\b|--text-muted\b|--frame-text\b|--terminal-dim\b|--text-faint\b|\bmuted\??:/;

describe("grey text", () => {
  it("renders no text in a muted or faint tone: text a learner needs is shown plainly, the rest is not shown", () => {
    expect(SOURCES.length).toBeGreaterThan(50);
    const grey = [...SOURCES, ...STYLE_FILES].flatMap(([path, text]) =>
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
    const [, map] = read("src/panes/Map.tsx");
    expect([...map.matchAll(/\bcolor: (palette\.\w+|"[^"]+")/g)].map((found) => found[1])).toEqual(["palette.ink", "\"data(colour)\"", "palette.ink"]);
  });
});
