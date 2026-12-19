export const HANGUL_JOINED_BY_DOT = /[가-힣]·[가-힣]/;
export const NUMBER_WORD_COUNT = /(?<![가-힣0-9])(?:열(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉)?|한|두|세|네|다섯|여섯|일곱|여덟|아홉|스무|스물)(?:\s*(?:개|가지|곳|명|건)|\s+대)(?=(?:의|을|를|이|가|은|는|와|과|로|으로|에|에서|에게|만|도|씩|뿐|째|까지|부터|입니다|이고|이며|이면|이나)*(?![가-힣]))/;
export const QUOTED_SLOP = ["판정이 아닙니다", "스스로 적은", "경보", "정상 사용자", "케이스 없는", "하되"];
export const BARE_GEOT_LABEL = /\s것$/;
export const PLAIN_DA = /(?<=[가-힣])(?<!니)다\.?$/;
export const LABEL_FRAME = /^[가-힣]+( [가-힣]+){0,3}: /;
export const MECHANISM_CUT = [
  "늦게 들어오는 알림", "목표 전부를 두고 겨룹니다", "공격 행동으로 기록됩니다", "프로필은 계정마다 하나",
  "90일 동안 보관", "비워 두면", "똑같아야 목표를 달성한 것으로", "이 화면이 저절로", "다른 학습자에게 열려 있거나",
  "range가 지워집니다", "미리 기록해 둔 probes의 pcap",
  "빈 slot 하나에서 케이스를 모두", "이 모드와 상관없이", "pcap을 이 룰로 다시 읽는", "이번 라운드에 보낸 요청을 이 설정으로", "파일 내용이 달라 따로", "카드 중 하나를 무작위로",
  "보관한 뒤로 바뀌지 않습니다", "승인되면 로그인할 수", "승인 후 로그인할 수", "이 플랫폼에", "이 range", "이 화면에서",
  "이 접속 환경", "자동으로 들어갑니다", "최대 1분쯤", "IP를 잃지 않습니다", "함께 씁니다", "라운드마다 바뀌므로",
  "플랫폼이 중지", "플랫폼이 멈춤", "20초까지", "pcap만 남겨 두기", "이 페이지를 나가면", "모든 slot이 준비됐거나",
  "slot마다 stack 상태를", "최대 1분쯤 걸림", "지금 probes를 새 기록으로", "몇 초 안에 새 버전으로", "여기서", "비밀번호를 물어도",
  "플랫폼이 쓰기 때문에", "CRS가 탐지도 차단도", "{host}로 오는 요청 전체에", "http 블록에 두는 지시어", "평범한 페이지만 요청",
  "모두 잃은 것으로 셉니다", "실수로 세지 않고 적용할 수도", "아직 바뀔 수 있습니다", "키는 바뀌지 않고",
  "-J와 -i만으로는", "두 번 확인하라고", "이 라운드의 Kali", "그사이 실행한 명령은", "직접 입력했든 아니든",
  "통과하지 않아", "통과하지 못해", "통과한 뒤 터미널에서",
];
export const ENGLISH_RUN = /[A-Za-z][\w'’-]*(?:\s+[A-Za-z][\w'’-]*){2,}/;
export const BARE_ENGINE_CODE = /(?<![\w.-])(ids|waf|crs)(?![\w.-])/;

function sentencesOf(text: string): string[] {
  return text.replace(/\{[^}]*\}/g, "X").trim().split(/(?<=[.!?])\s+/).map((sentence) => sentence.trim()).filter(Boolean);
}

export function slopIn(text: string): string[] {
  const found: string[] = [];
  if (HANGUL_JOINED_BY_DOT.test(text)) found.push("hangul joined by a middle dot");
  if (NUMBER_WORD_COUNT.test(text)) found.push("a count in a Korean number word instead of a digit");
  if (QUOTED_SLOP.some((phrase) => text.includes(phrase))) found.push("a phrase the user quoted as slop");
  if (MECHANISM_CUT.some((phrase) => text.includes(phrase))) found.push("a mechanism sentence cut in review 27");
  if (LABEL_FRAME.test(text)) found.push("a short Korean label, a colon and the value");
  if (BARE_GEOT_LABEL.test(text.trim())) found.push("a label ending in a bare 것");
  if (sentencesOf(text).some((sentence) => PLAIN_DA.test(sentence))) found.push("a sentence in the plain -다 style");
  return found;
}

export function slopInRendered(text: string): string[] {
  const found = slopIn(text);
  if (text.includes("·")) found.push("a middle dot");
  if (ENGLISH_RUN.test(text)) found.push("a run of three English words outside code");
  if (BARE_ENGINE_CODE.test(text)) found.push("an engine's lowercase API code");
  return found;
}
