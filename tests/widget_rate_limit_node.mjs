import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const code = fs.readFileSync(new URL("../static/widget.js", import.meta.url), "utf8");
const extract = (name) => {
  const start = code.indexOf("  function " + name + "(");
  assert(start >= 0, name);
  const end = code.indexOf("\n  }", start);
  assert(end >= 0, name);
  return code.slice(start, end + 4);
};
let now = 100_000;
let calls = 0;
const held = [];
const input = { value: "Preserve this follow-up", disabled: false, style: {} };
const sendBtn = {};
const msgs = { scrollTop: 0, scrollHeight: 0 };
const outcome = [];
const state = {
  streaming: false, retryUntil: 0, retryTimer: null, threadId: "existing",
  visitorId: "synthetic", firstMessageSent: true, generation: 0, messages: [
    { role: "user", content: "previous" }, { role: "assistant", content: "answer" },
  ], pinned: [],
};
const div = () => {
  const node = {
    parentNode: { removeChild: () => { node.parentNode = null; } },
    classList: { add() {}, remove() {} }, setAttribute() {}, removeAttribute() {},
    innerHTML: "",
  };
  return node;
};
let n = 0;
const visibility = { classList: { add() {}, remove() {} } };
const context = vm.createContext({
  state, input, msgs, sendBtn, hello: visibility, prompts: {
    ...visibility, querySelectorAll() { return []; },
  },
  Date: { now: () => now },
  setTimeout: (fn) => { held.push(fn); return held.length; },
  clearTimeout() {},
  safeString: (x) => String(x || ""),
  trackAction: () => (status) => outcome.push(status),
  appendMessage: () => div(), showTyping: () => div(), showInput() {},
  historyForRequest: () => state.messages.slice(0, -1), contextPayload: () => ({}),
  renderMarkdown: (x) => x, apiBase: "https://example.invalid",
  contactLinkMarkdown: "contact team",
  fetch: async () => {
    calls += 1; n += 1;
    return n === 1 ? {
      ok: false, status: 429,
      headers: { get: (h) => h === "Retry-After" ? "5" : null },
    } : { ok: true, json: async () => ({ answer: "Useful reply", threadId: "existing" }) };
  },
});
vm.runInContext(["setBusy", "rateLimitWait", "startCooldown", "waitLabel", "send"].map(extract).join("\n"), context);
const flush = () => new Promise((resolve) => setImmediate(resolve));
context.send(input.value, "starter");
await flush();
assert.equal(outcome[0], "limited");
assert.equal(state.messages.length, 2, "rejected turn must not enter model history");
assert.equal(input.value, "Preserve this follow-up");
assert.equal(input.disabled, false, "draft remains editable");
assert.equal(sendBtn.disabled, true);
assert.equal(state.retryUntil, 105_000);
context.send(input.value, "starter");
await flush();
assert.equal(calls, 1, "cooldown must prevent repeated network request");
now = 106_000;
held.at(-1)();
assert.equal(sendBtn.disabled, false);
context.send(input.value, "starter");
await flush();
assert.equal(calls, 2);
assert.equal(outcome[1], "reply");
assert.equal(state.messages.length, 4, "successful retry appends exactly one user/assistant turn");
assert.equal(state.messages[2].content, "Preserve this follow-up");
assert.equal(input.value, "");
assert.equal(context.rateLimitWait(null), 60);
assert.equal(context.rateLimitWait("86401"), 86400);
console.log("Widget 429 draft retention, cooldown, one successful manual retry: passed");
