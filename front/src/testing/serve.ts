import { vi } from "vitest";

export type Answer = (body: unknown) => Response | Promise<Response>;

export interface Served {
  answers: Record<string, Answer>;
  calls: Array<{ call: string; body: unknown }>;
}

export function json(body: unknown, status = 200): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

export function refusal(status: number, code: string, path = "", params: object = {}): Response {
  return json({ errors: [{ path, code, params }] }, status);
}

export function serve(answers: Record<string, Answer>, under = ""): Served {
  const served: Served = { answers, calls: [] };
  document.cookie = "cr_csrf=token";
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const call = `${init?.method ?? "GET"} ${String(input).split("?")[0]!.replace(under, "")}`;
    const body = init?.body ? JSON.parse(String(init.body)) as unknown : undefined;
    served.calls.push({ call, body });
    const answer = served.answers[call];
    const aborted = new Promise<never>((_, reject) => init?.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError"))));
    return answer ? Promise.race([answer(body), aborted]) : refusal(404, "not_found");
  }));
  return served;
}

export function bodiesOf<Body>(served: Served, call: string): Body[] {
  return served.calls.filter((one) => one.call === call).map((one) => one.body as Body);
}
