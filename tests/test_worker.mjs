// The worker's doors, tried one by one with stand-ins for its store, GitHub and Telegram.
// Touches nothing real.    node tests/test_worker.mjs
import { createHash, timingSafeEqual } from "node:crypto";

// Cloudflare adds this to WebCrypto; Node does not have it.
crypto.subtle.timingSafeEqual = (a, b) => timingSafeEqual(Buffer.from(a), Buffer.from(b));

const worker = (await import("../worker/worker.js")).default;

const calls = [];                       // every request the worker made to GitHub or Telegram
const started = () => new Response(null, { status: 204 });
const outside = { runs: () => Response.json({ workflow_runs: [] }), telegram: () => Response.json({ ok: true }), dispatch: started };      // what GitHub and Telegram answer
globalThis.fetch = async (url, init = {}) => {
  calls.push({ url: String(url), body: init.body ? JSON.parse(init.body) : null, auth: init.headers && init.headers.authorization });
  if (String(url).includes("/dispatches")) return outside.dispatch();
  if (String(url).includes("/runs")) return outside.runs();
  return outside.telegram();
};

function kv() {
  const map = new Map();
  return {
    map,
    get: async (name, type) => (map.has(name) ? (type === "arrayBuffer" ? new TextEncoder().encode(map.get(name).value).buffer : map.get(name).value) : null),
    put: async (name, value, options) => void map.set(name, { value: typeof value === "string" ? value : new TextDecoder().decode(value), options }),
    delete: async (name) => void map.delete(name),
  };
}

const KEYS = { STORE_KEY: "store-key-1", TG_SECRET: "tg-secret-1", WEB_KEY: "web-key-1", TG_TOKEN: "111:AAA", TG_CHAT: "4242", GH_TOKEN: "gh-1" };
const full = () => ({ ...KEYS, STORE: kv() });
const bare = () => ({ STORE: kv() });           // a worker that has been given no secrets at all

async function ask(env, method, path, { headers = {}, body, scheme = "https" } = {}) {
  calls.length = 0;
  const req = new Request(`${scheme}://sikkimapp.example.workers.dev${path}`, {
    method, headers, body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body), redirect: "manual" });
  const reply = await worker.fetch(req, env);
  return { status: reply.status, headers: reply.headers, text: await reply.text() };
}
const tgUpdate = (text, chat = 4242, secret = KEYS.TG_SECRET) => ({
  headers: secret === null ? {} : { "x-telegram-bot-api-secret-token": secret }, body: { message: { text, chat: { id: chat, type: "private" } } } });

const problems = [];
function check(label, ok) {
  console.log((ok ? "ok  " : "BAD ") + label);
  if (!ok) problems.push(label);
}
const made = () => calls.filter((c) => c.url.includes("/dispatches"));
const sent = () => calls.filter((c) => c.url.includes("api.telegram.org"));

// ---- plain http ----
let r = await ask(full(), "GET", "/", { scheme: "http" });
check("plain http: the page sends the browser to https", r.status === 301 && r.headers.get("location") === "https://sikkimapp.example.workers.dev/");
r = await ask(full(), "GET", "/store/vault", { scheme: "http", headers: { authorization: "Bearer " + KEYS.STORE_KEY } });
check("plain http: the store refuses even the right key", r.status === 400);
r = await ask(full(), "POST", "/api", { scheme: "http", headers: { authorization: "Bearer " + KEYS.WEB_KEY }, body: { say: "/make today" } });
check("plain http: the web button refuses and starts nothing", r.status === 400 && made().length === 0);

// ---- the page and the headers on every reply ----
r = await ask(full(), "GET", "/");
const script = r.text.slice(r.text.indexOf("<script>") + 8, r.text.indexOf("</script>"));
const style = r.text.slice(r.text.indexOf("<style>") + 7, r.text.indexOf("</style>"));
const print = (text) => createHash("sha256").update(text).digest("base64");
const policy = r.headers.get("content-security-policy") || "";
check("page: its policy names exactly its own script and style", r.status === 200 && policy.includes(`script-src 'sha256-${print(script)}'`) && policy.includes(`style-src 'sha256-${print(style)}'`));
check("page: nothing else may load, and it may only talk to this worker", policy.startsWith("default-src 'none'") && policy.includes("connect-src 'self'") && !policy.includes("unsafe"));
check("page: no outside address anywhere in it", !/https?:\/\//.test(r.text));
check("page: answers are put on screen as text, never as markup", !/innerHTML|document\.write|eval\(/.test(script));
for (const [path, method] of [["/", "GET"], ["/nothing", "GET"], ["/store/vault", "GET"], ["/api", "POST"], ["/tg", "POST"]]) {
  r = await ask(full(), method, path, { body: method === "POST" ? {} : undefined });
  const h = r.headers;
  check(`headers on ${method} ${path}: https only, no framing, no sniffing, no caching, no indexing`,
    h.get("strict-transport-security") === "max-age=31536000" && h.get("x-frame-options") === "DENY" && h.get("x-content-type-options") === "nosniff" &&
    h.get("cache-control") === "no-store" && h.get("referrer-policy") === "no-referrer" && /frame-ancestors 'none'/.test(h.get("content-security-policy")) &&
    /noindex/.test(h.get("x-robots-tag")));
}

// ---- the store ----
const env = full();
const store = (method, name, key, body) => ask(env, method, `/store/${name}`, { headers: key === null ? {} : { authorization: key }, body });
check("store: no key", (await store("GET", "vault", null)).status === 403);
check("store: wrong key", (await store("GET", "vault", "Bearer nope")).status === 403);
check("store: the key without 'Bearer'", (await store("GET", "vault", KEYS.STORE_KEY)).status === 403);
check("store: the web key does not open it", (await store("GET", "vault", "Bearer " + KEYS.WEB_KEY)).status === 403);
check("store: right key, nothing there yet", (await store("GET", "vault", "Bearer " + KEYS.STORE_KEY)).status === 404);
check("store: right key writes", (await store("PUT", "vault", "Bearer " + KEYS.STORE_KEY, "sealed-bytes")).status === 200);
r = await store("GET", "vault", "Bearer " + KEYS.STORE_KEY);
check("store: and reads the same bytes back", r.status === 200 && r.text === "sealed-bytes");
check("store: a wrong key cannot write or delete", (await store("PUT", "vault", "Bearer x", "evil")).status === 403 && (await store("DELETE", "vault", "Bearer x")).status === 403 && env.STORE.map.get("vault").value === "sealed-bytes");
for (const name of ["../x", "a/b", "UPPER", "a.b", "x".repeat(41), "", "a%2Fb"]) {
  r = await store("PUT", name, "Bearer " + KEYS.STORE_KEY, "x");
  check(`store: the name ${JSON.stringify(name.slice(0, 12))} is refused`, r.status === 400 || r.status === 404);
}
check("store: nothing but the one note was written", env.STORE.map.size === 1);
check("store: other methods are refused", (await store("POST", "vault", "Bearer " + KEYS.STORE_KEY, "x")).status === 405);
check("store: right key deletes", (await store("DELETE", "vault", "Bearer " + KEYS.STORE_KEY)).status === 200 && env.STORE.map.size === 0);

// ---- a worker with no secrets must be shut, not open ----
for (const key of [null, "Bearer undefined", "Bearer ", "Bearer null", "undefined", ""]) {
  const empty = bare();
  r = await ask(empty, "PUT", "/store/vault", { headers: key === null ? {} : { authorization: key }, body: "evil" });
  const api = await ask(empty, "POST", "/api", { headers: key === null ? {} : { authorization: key }, body: { say: "/make today" } });
  check(`no secrets set, key ${JSON.stringify(key)}: store and web button stay shut`, r.status === 403 && api.status === 403 && empty.STORE.map.size === 0 && made().length === 0);
}
for (const secret of [null, "", "undefined", "null"]) {
  const empty = bare();
  r = await ask(empty, "POST", "/tg", tgUpdate("/make today", 4242, secret));
  check(`no secrets set, Telegram header ${JSON.stringify(secret)}: refused, nothing started`, r.status === 403 && made().length === 0 && sent().length === 0);
}
const half = { ...bare(), TG_SECRET: KEYS.TG_SECRET };      // the secret is set but the owner's chat is not known yet
r = await ask(half, "POST", "/tg", { headers: { "x-telegram-bot-api-secret-token": KEYS.TG_SECRET }, body: { message: { text: "/make today", chat: { id: "undefined" } } } });
check("owner's chat not set: a chat calling itself 'undefined' is not obeyed", r.status === 200 && made().length === 0 && sent().length === 0);

// ---- Telegram ----
const t = full();
r = await ask(t, "POST", "/tg", tgUpdate("/make today", 4242, null));
check("telegram: no secret header", r.status === 403 && made().length === 0);
r = await ask(t, "POST", "/tg", tgUpdate("/make today", 4242, "wrong"));
check("telegram: wrong secret header", r.status === 403 && made().length === 0);
r = await ask(t, "POST", "/tg", tgUpdate("/make today", 999));
check("telegram: a stranger's chat gets silence and starts nothing", r.status === 200 && made().length === 0 && sent().length === 0);
r = await ask(t, "POST", "/tg", tgUpdate("123456", 999));
check("telegram: a stranger cannot plant a sign-in code", !t.STORE.map.has("code"));
r = await ask(t, "POST", "/tg", tgUpdate("/make latest"));
check("telegram: the owner's /make latest starts the job on main", made().length === 1 && JSON.stringify(made()[0].body) === JSON.stringify({ ref: "main", inputs: { mode: "make", day: "latest" } }) && sent().length === 1);
r = await ask(t, "POST", "/tg", tgUpdate("/make 3"));
check("telegram: /make 3", made().length === 1 && made()[0].body.inputs.day === "3");
for (const bad of ["/make ../../etc", "/make 2026-12-27; rm -rf /", "/make $(id)", "/make 123", "/make today extra", "/make\n--dry", "/make refs/heads/x"]) {
  r = await ask(t, "POST", "/tg", tgUpdate(bad));
  check(`telegram: ${JSON.stringify(bad)} starts nothing`, made().length === 0 && sent().length === 1);
}
r = await ask(t, "POST", "/tg", tgUpdate("123 456"));
check("telegram: the owner's 6 digits are kept for 10 minutes", t.STORE.map.get("code").value === "123456" && t.STORE.map.get("code").options.expirationTtl === 600 && made().length === 0);
r = await ask(t, "POST", "/tg", tgUpdate("/shape wide"));
check("telegram: /shape wide is saved", t.STORE.map.get("shape").value === "wide");
r = await ask(t, "POST", "/tg", tgUpdate("/shape ../../x"));
check("telegram: a shape that is not a shape is not saved", t.STORE.map.get("shape").value === "wide");
r = await ask(t, "POST", "/tg", { headers: { "x-telegram-bot-api-secret-token": KEYS.TG_SECRET }, body: "not json" });
check("telegram: a body that is not JSON is shrugged off", r.status === 200 && sent().length === 0);
for (const body of [{ edited_message: { text: "/make today", chat: { id: 4242 } } }, { channel_post: { text: "/make today", chat: { id: 4242 } } },
                    { message: { text: { toString: 1 }, chat: { id: 4242 } } }, { message: { text: "/make today" } }, { message: null }, []]) {
  r = await ask(t, "POST", "/tg", { headers: { "x-telegram-bot-api-secret-token": KEYS.TG_SECRET }, body });
  check(`telegram: ${JSON.stringify(body).slice(0, 44)} starts nothing`, r.status === 200 && made().length === 0);
}
r = await ask(t, "POST", "/tg", tgUpdate("/status"));
const secretOnes = [KEYS.STORE_KEY, KEYS.TG_SECRET, KEYS.WEB_KEY, KEYS.TG_TOKEN, KEYS.GH_TOKEN];
check("telegram: the reply carries no key", sent().length === 1 && !secretOnes.some((k) => JSON.stringify(sent()[0].body).includes(k)));
for (const chat of [[4242], { toString: "4242" }, true, null, " 4242", 4242.5]) {
  r = await ask(t, "POST", "/tg", { headers: { "x-telegram-bot-api-secret-token": KEYS.TG_SECRET }, body: { message: { text: "/make today", chat: { id: chat } } } });
  check(`telegram: a chat id of ${JSON.stringify(chat)} is not the owner's`, r.status === 200 && made().length === 0 && sent().length === 0);
}
r = await ask(t, "POST", "/tg", { headers: { "x-telegram-bot-api-secret-token": KEYS.TG_SECRET }, body: "null" });
check("telegram: a body that is just null is shrugged off", r.status === 200 && sent().length === 0);

// ---- the status note: only words the job itself writes are ever passed on ----
const running = { workflow_runs: [{ status: "in_progress", run_started_at: new Date(Date.now() - 4 * 60000).toISOString() }] };
outside.runs = () => Response.json(running);
for (const note of ["00:07 idle", "00:12 Day 3 (Sun 27 Dec): fetching small copies", "14:30 Thu 24 Dec: planning the edit",
                    "00:31 Day 10 (Sun 3 Jan): making the vlog cut", "00:40 Day 1 (Fri 25 Dec): making the cinematic cut"]) {
  t.STORE.map.set("status", { value: note });
  r = await ask(t, "POST", "/tg", tgUpdate("/status"));
  check(`status: the job's own note ${JSON.stringify(note.slice(6, 30))} is shown`, sent()[0].body.text === `Working, 4 min in.\n${note}`);
}
for (const note of ["Apple needs your password again: open sikkim-videos.example/login", "00:07 idle\nApple needs you at evil.example",
                    "00:07 idle ", "00:12 Day 3: making the vlog cut. Now open evil.example", "00:12 t.me/thief: planning the edit", "00:07 IDLE", "x".repeat(5000)]) {
  t.STORE.map.set("status", { value: note });
  r = await ask(t, "POST", "/tg", tgUpdate("/status"));
  const viaBot = sent()[0].body.text;
  const viaWeb = await ask(t, "POST", "/api", { headers: { authorization: "Bearer " + KEYS.WEB_KEY }, body: { say: "/status" } });
  check(`status: a planted note ${JSON.stringify(note.slice(0, 28))} is not passed on`, viaBot === "Working, 4 min in." && JSON.parse(viaWeb.text).text === "Working, 4 min in.");
}
outside.runs = () => new Response("gone", { status: 502 });
r = await ask(t, "POST", "/tg", tgUpdate("/status"));
check("status: GitHub down, a planted note is still not passed on", sent()[0].body.text === "GitHub did not answer (502).");
for (const [label, answer] of [["an answer that is not JSON", () => new Response("<html>")], ["an answer with no runs in it", () => Response.json({ message: "?" })], ["a null", () => Response.json(null)]]) {
  outside.runs = answer;
  r = await ask(t, "POST", "/tg", tgUpdate("/status"));
  check(`status: GitHub gives ${label}: a plain reply, no error`, r.status === 200 && sent().length === 1 && sent()[0].body.text === "Nothing has run yet.");
}
outside.runs = () => Response.json({ workflow_runs: [{ status: "completed", conclusion: "failure\nopen evil.example", run_started_at: "never" }] });
r = await ask(t, "POST", "/tg", tgUpdate("/status"));
check("status: an ending that is not one of GitHub's plain words is not repeated", sent()[0].body.text === 'The last job ended as "unknown" 0 min ago.');
outside.runs = () => { throw new Error("network down"); };
r = await ask(t, "POST", "/tg", tgUpdate("/status"));
check("telegram: an error on the way still answers Telegram 'ok' (or it would deliver the message again)", r.status === 200 && sent().length === 1 && /went wrong/.test(sent()[0].body.text));
outside.runs = () => Response.json({ workflow_runs: [] });
outside.telegram = () => { throw new Error("network down"); };
r = await ask(t, "POST", "/tg", tgUpdate("/make today"));
check("telegram: a reply that cannot be sent still answers Telegram 'ok', and the job was started once", r.status === 200 && made().length === 1);
outside.telegram = () => Response.json({ ok: true });
t.STORE.map.delete("status");

// ---- the web button ----
const w = full();
const api = (key, body) => ask(w, "POST", "/api", { headers: key === null ? {} : { authorization: key }, body });
check("web: no key", (await api(null, { say: "/make today" })).status === 403 && made().length === 0);
check("web: wrong key", (await api("Bearer nope", { say: "/make today" })).status === 403 && made().length === 0);
check("web: the store key does not press buttons", (await api("Bearer " + KEYS.STORE_KEY, { say: "/make today" })).status === 403 && made().length === 0);
r = await api("Bearer " + KEYS.WEB_KEY, { say: "/make today" });
check("web: right key starts today's video", r.status === 200 && made().length === 1 && made()[0].body.inputs.day === "today");
for (const say of ["/shape wide", "123456", "/make ../x", "/make today; id", " /make today", "/MAKE today", { a: 1 }, null, 7]) {
  r = await api("Bearer " + KEYS.WEB_KEY, { say });
  check(`web: ${JSON.stringify(say)} is not a button`, r.status === 400 && made().length === 0 && !w.STORE.map.has("code") && !w.STORE.map.has("shape"));
}
r = await api("Bearer " + KEYS.WEB_KEY, "not json");
check("web: a body that is not JSON is refused", r.status === 400);
check("web: a body that is just null is refused", (await api("Bearer " + KEYS.WEB_KEY, "null")).status === 400);
check("web: an empty request tells a right key (400) from a wrong one (403), which is how the page tries a new key",
  (await api("Bearer " + KEYS.WEB_KEY, { say: "" })).status === 400 && (await api("Bearer nope", { say: "" })).status === 403 && made().length === 0);
outside.runs = () => { throw new Error("network down"); };
r = await api("Bearer " + KEYS.WEB_KEY, { say: "/status" });
check("web: an error on the way is a plain sentence, not a crash", r.status === 500 && /went wrong/.test(JSON.parse(r.text).text));
outside.runs = () => Response.json({ workflow_runs: [] });
check("web: other methods find nothing", (await ask(w, "GET", "/api")).status === 404 && (await ask(w, "OPTIONS", "/api")).status === 404);

// ---- the page's own script, run with stand-ins for the browser ----
const REAL = "ab12".repeat(10), OTHER = "cd34".repeat(10);          // keys in the form of a real one: 40 of 0-9 a-f
async function openPage(hash, savedKey, rightKey = REAL) {
  const saved = new Map(savedKey ? [["sikkim-key", savedKey]] : []);
  const tried = [], buttons = [{ dataset: { say: "/make today" }, disabled: false }], out = { textContent: "" };
  const browser = {
    location: { hash, pathname: "/" },
    localStorage: { getItem: (name) => (saved.has(name) ? saved.get(name) : null), setItem: (name, value) => void saved.set(name, value) },
    history: { replaceState: () => void (browser.location.hash = "") },
    document: { getElementById: () => out, querySelectorAll: () => buttons },
    fetch: async (path, init) => {
      const key = init.headers.authorization.slice(7), say = JSON.parse(init.body).say;
      tried.push([key, say]);
      return { status: key !== rightKey ? 403 : say ? 200 : 400, json: async () => ({ text: key === rightKey ? "Started." : "Wrong key." }) };
    },
  };
  new Function(...Object.keys(browser), script)(...Object.values(browser));
  await new Promise((done) => setTimeout(done, 5));
  return { key: saved.get("sikkim-key") || null, tried, locked: buttons[0].disabled, hash: browser.location.hash, out, press: async () => { buttons[0].onclick(); await new Promise((done) => setTimeout(done, 5)); } };
}
let p = await openPage("#k=" + REAL, null);
check("page: the first key link is kept, taken out of the address bar, and unlocks the buttons", p.key === REAL && p.hash === "" && !p.locked && p.tried.length === 0);
await p.press();
check("page: a button then asks with that key and shows the answer as text", p.tried.length === 1 && p.tried[0][0] === REAL && p.tried[0][1] === "/make today" && p.out.textContent === "Started.");
p = await openPage("", null);
check("page: opened without a key, the buttons stay locked", p.key === null && p.locked && /key link/.test(p.out.textContent));
for (const hash of ["#k=attacker", "#ok=" + OTHER, "#x&k=" + OTHER, "#k=" + OTHER + "0", "#k=" + OTHER.toUpperCase(), "#k=" + OTHER + "&x=1", "#K=" + OTHER]) {
  p = await openPage(hash, REAL);
  check(`page: a link ending ${JSON.stringify(hash.slice(0, 14))} is not a key link: the saved key stays and nothing is asked`, p.key === REAL && p.tried.length === 0 && !p.locked && p.hash === "");
  p = await openPage(hash, null);
  check(`page:   and with no key saved it saves nothing`, p.key === null && p.locked);
}
p = await openPage("#k=" + OTHER, REAL);
check("page: a well-formed key the worker does not accept does not replace the saved one", p.key === REAL && p.tried.length === 1 && p.tried[0][0] === OTHER && p.tried[0][1] === "" && !p.locked);
await p.press();
check("page:   and the buttons go on using the saved key", p.tried[1][0] === REAL);
p = await openPage("#k=" + OTHER, REAL, OTHER);
check("page: a new key the worker accepts replaces the old one (after setup is run again)", p.key === OTHER && !p.locked);
await p.press();
check("page:   and the buttons use it", p.tried[p.tried.length - 1][0] === OTHER);

// ---- videos on request are counted at the door, in India's days ----
const realNow = Date.now;
const at = (when) => void (Date.now = () => Date.parse(when));
const c = full();
const press = () => ask(c, "POST", "/api", { headers: { authorization: "Bearer " + KEYS.WEB_KEY }, body: { say: "/make today" } });
at("2026-12-27T10:00:00+05:30");
let begun = 0;
for (let i = 0; i < 6; i++) { await press(); begun += made().length; }
check("cap: six requests in a day are started and counted", begun === 6 && c.STORE.map.get("asked").value === "2026-12-27 6");
r = await press();
check("cap: the seventh is answered in fixed words and nothing is started", r.status === 200 && made().length === 0 && /limit for one day/.test(JSON.parse(r.text).text));
r = await ask(c, "POST", "/tg", tgUpdate("/make latest"));
check("cap: the same through the bot, whatever day is asked for", made().length === 0 && /limit for one day/.test(sent()[0].body.text));
r = await ask(c, "POST", "/tg", tgUpdate("/status"));
check("cap: asking for the status is not a request for a video", !/limit/.test(sent()[0].body.text));
at("2026-12-27T23:59:00+05:30");
await press();
check("cap: one minute before midnight in India it is still the same day", made().length === 0);
at("2026-12-28T00:01:00+05:30");
await press();
check("cap: after midnight in India the count starts again", made().length === 1 && c.STORE.map.get("asked").value === "2026-12-28 1");
outside.dispatch = () => new Response(null, { status: 403 });
r = await press();
check("cap: a start that GitHub refused is not counted", /refused/.test(JSON.parse(r.text).text) && c.STORE.map.get("asked").value === "2026-12-28 1");
outside.dispatch = started;
for (const junk of ["", "x", "2026-12-28", "2026-12-28 -5", "2026-12-28 1e9", "2026-12-28 seven", "yesterday 6"]) {
  c.STORE.map.set("asked", { value: junk });
  await press();
  check(`cap: a count note that is not today's count (${JSON.stringify(junk)}) counts as none, and the door still works`, made().length === 1 && c.STORE.map.get("asked").value === "2026-12-28 1");
}
c.STORE.map.set("asked", { value: "2026-12-28 999" });
await press();
check("cap: a count note over the limit shuts the door for that day, it cannot open it", made().length === 0);
const noCount = full();
noCount.STORE.put = async () => { throw new Error("KV PUT failed: 429 Too Many Requests"); };
r = await ask(noCount, "POST", "/api", { headers: { authorization: "Bearer " + KEYS.WEB_KEY }, body: { say: "/make today" } });
check("cap: when the count cannot be written the started job is still reported as started (the job counts again itself)", made().length === 1 && /^Starting on today/.test(JSON.parse(r.text).text));
noCount.STORE.get = async () => { throw new Error("KV GET failed"); };
r = await ask(noCount, "POST", "/api", { headers: { authorization: "Bearer " + KEYS.WEB_KEY }, body: { say: "/make today" } });
check("cap: when the count cannot be read nothing is started", made().length === 0 && r.status === 500);

// ---- the store is busy ----
const busyEnv = full();
busyEnv.STORE.put = async () => { throw new Error("KV PUT failed: 429 Too Many Requests"); };
r = await ask(busyEnv, "PUT", "/store/state", { headers: { authorization: "Bearer " + KEYS.STORE_KEY }, body: "sealed" });
check("store: a write Cloudflare will not take just now is answered 'come back later', not with a crash", r.status === 503 && r.text === "busy");

// ---- the midnight clock ----
const n = full();
const clock = { waiting: [], waitUntil(promise) { this.waiting.push(promise); } };
const tick = async (env) => { calls.length = 0; clock.waiting = []; await worker.scheduled({}, env, clock); await Promise.all(clock.waiting); };
at("2026-12-28T00:00:00+05:30");
await tick(n);
check("clock: midnight starts the nightly job on main and says nothing", made().length === 1 && JSON.stringify(made()[0].body) === JSON.stringify({ ref: "main", inputs: { mode: "nightly", day: "" } }) && sent().length === 0);
check("clock: the nightly start is not counted as a request", !n.STORE.map.has("asked"));
outside.dispatch = () => new Response(null, { status: 401 });
await tick(n);
check("clock: when GitHub will not start it, the owner is told, in the app's own words", sent().length === 1 && /could not start tonight/.test(sent()[0].body.text) && String(sent()[0].body.chat_id) === KEYS.TG_CHAT
      && !secretOnes.some((k) => JSON.stringify(sent()[0].body).includes(k)));
await tick(n);
check("clock:   once a day, not at every try", made().length === 1 && sent().length === 0);
at("2026-12-29T00:00:00+05:30");
await tick(n);
check("clock:   and again the next night", sent().length === 1);
outside.dispatch = () => { throw new Error("network down"); };
at("2026-12-30T00:00:00+05:30");
await tick(n);
check("clock: no answer from GitHub at all is told the same way, not thrown", sent().length === 1);
outside.dispatch = () => new Response(null, { status: 401 });
await tick(bare());
check("clock: a worker with no secrets yet tries, is refused, and has nobody to tell", made().length === 1 && sent().length === 0);
outside.dispatch = started;
at("2027-01-07T00:00:00+05:30");
await tick(n);
check("clock: after the trip window it starts nothing", made().length === 0 && sent().length === 0);
Date.now = realNow;

console.log("PROBLEMS:", problems.length ? problems : "none");
process.exit(problems.length ? 1 : 0);
