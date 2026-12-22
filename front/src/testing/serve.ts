import { vi } from "vitest";

export type Answer = (body: unknown, call: string) => Response | Promise<Response>;

export interface Served {
  answers: Record<string, Answer>;
  calls: Array<{ call: string; body: unknown }>;
  called: string[];
}

export function json(body: unknown, status = 200): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

export function refusal(status: number, code: string, path = "", params: object = {}): Response {
  return json({ errors: [{ path, code, params }] }, status);
}

export const nothing: Answer = () => json([]);

export function serve(answers: Record<string, Answer>, under = "", otherwise: Answer = () => refusal(404, "not_found")): Served {
  const served: Served = { answers, calls: [], called: [] };
  document.cookie = "cr_csrf=token";
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const asked = `${init?.method ?? "GET"} ${String(input).replace(under, "")}`;
    const call = asked in served.answers ? asked : asked.split("?")[0]!;
    const body = init?.body ? JSON.parse(String(init.body)) as unknown : undefined;
    served.calls.push({ call, body });
    served.called.push(call);
    const answer = served.answers[call] ?? otherwise;
    const aborted = new Promise<never>((_, reject) => init?.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError"))));
    return Promise.race([answer(body, asked), aborted]);
  }));
  return served;
}

export function bodiesOf<Body>(served: Served, call: string): Body[] {
  return served.calls.filter((one) => one.call === call).map((one) => one.body as Body);
}
