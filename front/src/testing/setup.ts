import { FakeEventSource } from "./fakeEventSource";

Object.defineProperty(globalThis, "EventSource", { value: FakeEventSource, writable: true, configurable: true });
