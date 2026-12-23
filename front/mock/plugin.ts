import type { IncomingMessage, ServerResponse } from "node:http";
import type { Plugin, ViteDevServer } from "vite";
import type { Answer, Fixture } from "./fixture";

const VARIANT_COOKIE = "mock_variant";
const VARIANT_ROUTE = "/__mock/variant/";
const EVENT_STREAM = /^\/api\/rounds\/(?<round>\d+)\/events\/stream\/$/;
const ALLOCATION_STREAM = /^\/api\/allocations\/(?<allocation>\d+)\/stream\/$/;
const UNENDING_STREAMS = new Set(["/api/staff/range/stream/", "/api/rounds/stream/"]);
const KEEP_ALIVE_MS = 30_000;

const STAND_INS = [
  {
    prefix: "/vm-terminal/",
    page: (path: string) => `<!doctype html><body style="margin:0;background:#0B1020;color:#D1D5DB;font:13px/1.6 monospace;padding:12px 14px"><span style="color:#4ADE80">${path.includes("/attack/") ? "kali@kali" : "analyst@waf"}</span>:~$ </body>`,
  },
  {
    prefix: "/kibana/",
    page: () => `<!doctype html><body style="margin:0;display:flex;align-items:center;justify-content:center;height:100vh;background:#F8FAFC;color:#556275;font:13px sans-serif">Kibana Discover stand-in</body>`,
  },
];

function patternOf(path: string): RegExp {
  const source = path.replace(/[.*+?^$()|[\]\\]/g, "\\$&").replace(/\\?\{(\w+)\\?\}/g, "(?<$1>[^/]+)");
  return new RegExp(`^${source}$`);
}

function cookieOf(request: IncomingMessage, name: string): string {
  const found = (request.headers.cookie ?? "").split(/;\s*/).find((part) => part.startsWith(`${name}=`));
  return found ? decodeURIComponent(found.slice(name.length + 1)) : "";
}

async function bodyOf(request: IncomingMessage): Promise<unknown> {
  const chunks: Buffer[] = [];
  for await (const chunk of request) chunks.push(chunk as Buffer);
  const text = Buffer.concat(chunks).toString("utf-8");
  if (!text) return undefined;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

function answered(response: ServerResponse, answer: Answer): void {
  response.statusCode = answer.status;
  for (const [name, value] of Object.entries(answer.headers ?? {})) response.setHeader(name, value);
  if (answer.status === 204 || answer.body === undefined) {
    response.end();
    return;
  }
  response.setHeader("Content-Type", "application/json");
  response.end(JSON.stringify(answer.body));
}

export function chosen(fixtures: Fixture[], method: string, path: string, variant: string) {
  const fitting = fixtures
    .filter((fixture) => fixture.method === method)
    .map((fixture) => ({ fixture, found: patternOf(fixture.path).exec(path) }))
    .filter((one) => one.found);
  const pick = fitting.find((one) => variant && one.fixture.variant === variant) ?? fitting.find((one) => !one.fixture.variant);
  return pick ? { fixture: pick.fixture, params: { ...(pick.found?.groups ?? {}) } } : null;
}

function streamFrom(fixtures: Fixture[], round: string, variant: string, request: IncomingMessage, response: ServerResponse): void {
  const path = `/api/rounds/${round}/events/`;
  const pick = chosen(fixtures, "get", path, variant);
  const page = pick?.fixture.answer({ params: pick.params, query: new URLSearchParams("tail=true"), body: undefined, variant }).body as
    { next?: number; judged?: boolean } | undefined;
  const next = page?.next ?? 0;
  const settled = Boolean(page?.judged);
  response.statusCode = 200;
  response.setHeader("Content-Type", "text/event-stream; charset=utf-8");
  response.setHeader("Cache-Control", "no-cache");
  response.write(`retry: 3000\nevent: state\nid: ${next}\ndata: ${JSON.stringify({ next, judged: settled, settled })}\n\n`);
  if (settled) {
    response.end();
    return;
  }
  const alive = setInterval(() => response.write(": keep-alive\n\n"), KEEP_ALIVE_MS);
  request.on("close", () => clearInterval(alive));
}

function heldOpen(state: object, request: IncomingMessage, response: ServerResponse): void {
  response.statusCode = 200;
  response.setHeader("Content-Type", "text/event-stream; charset=utf-8");
  response.setHeader("Cache-Control", "no-cache");
  response.write(`retry: 3000\nevent: state\ndata: ${JSON.stringify(state)}\n\n`);
  if ((state as { settled?: boolean }).settled) {
    response.end();
    return;
  }
  const alive = setInterval(() => response.write(": keep-alive\n\n"), KEEP_ALIVE_MS);
  request.on("close", () => clearInterval(alive));
}

function allocationStateFrom(fixtures: Fixture[], allocation: string, variant: string): object {
  const path = `/api/allocations/${allocation}/`;
  const pick = chosen(fixtures, "get", path, variant);
  const shown = pick?.fixture.answer({ params: pick.params, query: new URLSearchParams(), body: undefined, variant }).body as
    { ready?: boolean; closed?: string | null } | undefined;
  const closed = Boolean(shown?.closed);
  return { ready: Boolean(shown?.ready), closed, settled: closed };
}

async function served(server: ViteDevServer, request: IncomingMessage, response: ServerResponse): Promise<boolean> {
  const url = new URL(request.url ?? "/", "http://mock");
  if (url.pathname.startsWith(VARIANT_ROUTE)) {
    const variant = decodeURIComponent(url.pathname.slice(VARIANT_ROUTE.length));
    response.statusCode = 302;
    response.setHeader("Set-Cookie", `${VARIANT_COOKIE}=${encodeURIComponent(variant)}; Path=/`);
    response.setHeader("Location", url.searchParams.get("to") ?? "/");
    response.end();
    return true;
  }
  const standIn = STAND_INS.find((one) => url.pathname.startsWith(one.prefix));
  if (standIn) {
    response.setHeader("Content-Type", "text/html; charset=utf-8");
    response.end(standIn.page(url.pathname));
    return true;
  }
  if (!url.pathname.startsWith("/api/")) return false;
  const loaded = (await server.ssrLoadModule("/mock/fixtures/index.ts")) as { fixtures: Fixture[] };
  const method = (request.method ?? "GET").toLowerCase();
  const variant = cookieOf(request, VARIANT_COOKIE);
  const streamed = EVENT_STREAM.exec(url.pathname);
  if (streamed && method === "get") {
    streamFrom(loaded.fixtures, streamed.groups?.round ?? "0", variant, request, response);
    return true;
  }
  const allocationStream = ALLOCATION_STREAM.exec(url.pathname);
  if (allocationStream && method === "get") {
    heldOpen(allocationStateFrom(loaded.fixtures, allocationStream.groups?.allocation ?? "0", variant), request, response);
    return true;
  }
  if (UNENDING_STREAMS.has(url.pathname) && method === "get") {
    heldOpen({ settled: false }, request, response);
    return true;
  }
  const pick = chosen(loaded.fixtures, method, url.pathname, variant);
  if (!pick) {
    answered(response, { status: 404, body: { errors: [{ path: "", code: "not_found" }] } });
    server.config.logger.warn(`mock api: no fixture for ${method.toUpperCase()} ${url.pathname}`);
    return true;
  }
  const body = method === "get" ? undefined : await bodyOf(request);
  const answer = pick.fixture.answer({ params: pick.params, query: url.searchParams, body, variant });
  if (url.pathname === "/api/auth/csrf/") response.setHeader("Set-Cookie", "cr_csrf=mock-csrf-token; Path=/");
  answered(response, answer);
  return true;
}

export function mockApi(): Plugin {
  return {
    name: "cr-mock-api",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use((request, response, next) => {
        served(server, request, response)
          .then((done) => {
            if (!done) next();
          })
          .catch((failure: unknown) => next(failure));
      });
    },
  };
}
