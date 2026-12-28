import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { askQuestion, BackendError, type AgentStep } from "../src/lib/backend.ts";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

/** Serve `text` as a response body split into `size`-byte network chunks. */
function mockStream(text: string, size: number) {
  const bytes = new TextEncoder().encode(text);
  globalThis.fetch = async () =>
    new Response(
      new ReadableStream({
        start(controller) {
          for (let i = 0; i < bytes.length; i += size) {
            controller.enqueue(bytes.slice(i, i + size));
          }
          controller.close();
        },
      }),
    );
}

const STEP = 'event: step\ndata: {"agent":"router","detail":"Route: résearch"}\n\n';
const ANSWER = 'event: answer\ndata: {"answer":"Yes — [1]"}\n\n';

for (const size of [1, 7, 10_000]) {
  test(`parses events split into ${size}-byte chunks`, async () => {
    mockStream(STEP + ANSWER, size);
    const steps: AgentStep[] = [];
    const answer = await askQuestion("q", [], (step) => steps.push(step));
    assert.deepEqual(steps, [{ agent: "router", detail: "Route: résearch" }]);
    assert.equal(answer.answer, "Yes — [1]");
  });
}

test("handles CRLF line endings split across chunks", async () => {
  mockStream((STEP + ANSWER).replaceAll("\n", "\r\n"), 1);
  assert.equal((await askQuestion("q", [], () => {})).answer, "Yes — [1]");
});

test("surfaces error events", async () => {
  mockStream('event: error\ndata: {"error":"Budget used up"}\n\n', 5);
  await assert.rejects(askQuestion("q", [], () => {}), new BackendError("Budget used up"));
});

test("reports a stream that ends without an answer", async () => {
  mockStream(STEP, 50);
  await assert.rejects(askQuestion("q", [], () => {}), /connection closed/);
});

test("shows the rate-limit message from the backend", async () => {
  globalThis.fetch = async () => Response.json({ detail: "Rate limit reached" }, { status: 429 });
  await assert.rejects(askQuestion("q", [], () => {}), /Rate limit reached/);
});

test("trims long history to what the backend accepts", async () => {
  let sent = "";
  globalThis.fetch = async (_url, init) => {
    sent = String(init?.body);
    return new Response(ANSWER);
  };
  await askQuestion("q", [{ role: "assistant", content: "x".repeat(5000) }], () => {});
  assert.equal(JSON.parse(sent).history[0].content.length, 4000);
});
