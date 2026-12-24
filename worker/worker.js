// sikkimapp control room: the Telegram bot, a web button, the midnight clock,
// and a small store of sealed blobs for the cloud job. It never sees a video.

const REPO = "vaibhavgit9210/sikkimapp";
const WORKFLOW = "make.yml";
// The clock stops a few days after the trip so nothing runs forever.
const CLOCK_ENDS = Date.parse("2027-01-07T00:00:00+05:30");
// Videos on request in one day (the same number as MAKES_A_DAY in pipeline/config.py, where the job counts again).
const MAKES_A_DAY = 6;

const HELP = [
  "What I understand:",
  "/make  build a video from today's clips so far",
  "/make yesterday  (or a trip day number like /make 3, or a date like /make 2026-12-27)",
  "/make latest  the most recent day that has any footage",
  "/status  what the cloud job is doing",
  "/shape auto | vertical | wide  the shape of the videos",
  "A 6-digit number on its own is passed to Apple as a sign-in code.",
  "",
  "Every night at 12 the day's video is made on its own.",
].join("\n");

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    const local = url.hostname === "localhost" || url.hostname === "127.0.0.1";
    if (url.protocol !== "https:" && !local) {
      // A key must never travel in the clear. A browser is sent to the https page; anything else is refused.
      if (req.method === "GET" && url.pathname === "/") return Response.redirect(`https://${url.host}/`, 301);
      return new Response("https only", { status: 400 });
    }
    const reply = await route(req, env, url);
    const out = new Response(reply.body, reply);
    for (const [name, value] of Object.entries(HEADERS)) if (!out.headers.has(name)) out.headers.set(name, value);
    return out;
  },
  async scheduled(event, env, ctx) {
    if (Date.now() < CLOCK_ENDS) ctx.waitUntil(nightly(env));
  },
};

// The date in India, where the trip's days begin and end.
const today = () => new Date(Date.now() + 5.5 * 3600e3).toISOString().slice(0, 10);

// The night's start. If GitHub will not take it, the owner hears of it (once a day) instead of nothing.
async function nightly(env) {
  if (await dispatch(env, "nightly", "").catch(() => false)) return;
  if (!env.TG_TOKEN || !env.TG_CHAT) return;
  if ((await env.STORE.get("told-start").catch(() => null)) === today()) return;
  await tg(env, "sendMessage", { chat_id: env.TG_CHAT, text:
    "I could not start tonight's video job: GitHub did not accept the request. GitHub also starts it by itself later in the night, " +
    "so the video may still come. If this happens again tomorrow, the GitHub token has probably stopped working: " +
    "at the Mac, run tools/setup.py github" }).catch(() => null);
  await env.STORE.put("told-start", today()).catch(() => null);
}

// On every reply: https from now on, no framing, no caching, no indexing, and nothing may load or run
// unless a reply says so itself (only the page does, for its own script and style).
const HEADERS = {
  "strict-transport-security": "max-age=31536000",
  "content-security-policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
  "x-frame-options": "DENY",
  "x-content-type-options": "nosniff",
  "referrer-policy": "no-referrer",
  "cross-origin-opener-policy": "same-origin",
  "cross-origin-resource-policy": "same-origin",
  "x-robots-tag": "noindex, nofollow",
  "cache-control": "no-store",
};

async function route(req, env, url) {
  if (url.pathname.startsWith("/store/")) return store(req, env, url.pathname.slice(7));
  if (url.pathname === "/tg" && req.method === "POST") return telegram(req, env);
  if (url.pathname === "/api" && req.method === "POST") return webApi(req, env);
  if (url.pathname === "/" && (req.method === "GET" || req.method === "HEAD")) {
    return new Response(PAGE, { headers: { "content-type": "text/html; charset=utf-8", "content-security-policy": await pagePolicy() } });
  }
  return new Response("not found", { status: 404 });
}

// True only when both are there and equal. A key this worker has not been given matches nothing,
// so a missing secret locks a door instead of opening it.
async function same(given, expected) {
  if (!given || !expected) return false;
  const enc = new TextEncoder();
  const [x, y] = await Promise.all([given, expected].map((v) => crypto.subtle.digest("SHA-256", enc.encode(v))));
  return crypto.subtle.timingSafeEqual(x, y);
}

const bearer = (secret) => secret && "Bearer " + secret;

// ---- store: opaque blobs for the cloud job ----
async function store(req, env, name) {
  if (!(await same(req.headers.get("authorization"), bearer(env.STORE_KEY)))) return new Response("no", { status: 403 });
  if (!/^[a-z0-9-]{1,40}$/.test(name)) return new Response("bad name", { status: 400 });
  if (req.method === "GET") {
    const value = await env.STORE.get(name, "arrayBuffer");
    return value ? new Response(value) : new Response("", { status: 404 });
  }
  if (req.method === "PUT") {
    try {
      await env.STORE.put(name, await req.arrayBuffer());
    } catch {       // Cloudflare takes one write a second for a name: the job is told to come back, it tries again
      return new Response("busy", { status: 503 });
    }
    return new Response("ok");
  }
  if (req.method === "DELETE") {
    await env.STORE.delete(name);
    return new Response("ok");
  }
  return new Response("", { status: 405 });
}

// ---- GitHub: start the cloud job, read how it is doing ----
function github(env, path, init = {}) {
  return fetch(`https://api.github.com/repos/${REPO}${path}`, {
    ...init,
    headers: { authorization: `Bearer ${env.GH_TOKEN}`, accept: "application/vnd.github+json", "user-agent": "sikkimapp-worker" },
  });
}

async function dispatch(env, mode, day) {
  const r = await github(env, `/actions/workflows/${WORKFLOW}/dispatches`, {
    method: "POST",
    body: JSON.stringify({ ref: "main", inputs: { mode, day } }),
  });
  return r.status === 204;
}

// What the job itself writes as its status. Anything else under that name was put there by somebody else
// and is not passed on: the bot and the page never say words that someone else chose.
const NOTE = /^\d\d:\d\d (idle|[A-Za-z0-9 ()]{1,30}: (fetching small copies|planning the edit|making the (vlog|cinematic) cut))$/;

async function status(env) {
  const kept = await env.STORE.get("status");
  const note = kept && NOTE.test(kept) ? kept : "";
  const r = await github(env, `/actions/workflows/${WORKFLOW}/runs?per_page=1`);
  if (!r.ok) return `GitHub did not answer (${r.status}).` + (note ? `\nLast note: ${note}` : "");
  const runs = ((await r.json().catch(() => null)) || {}).workflow_runs;
  const run = Array.isArray(runs) ? runs[0] : null;
  if (!run) return "Nothing has run yet.";
  const mins = Math.round((Date.now() - Date.parse(run.run_started_at)) / 60000) || 0;
  const ended = /^[a-z_]{1,20}$/.test(run.conclusion) ? run.conclusion : "unknown";
  let line;
  if (run.status === "completed") line = ended === "success" ? `Idle. The last job finished fine ${mins} min ago.` : `The last job ended as "${ended}" ${mins} min ago.`;
  else if (run.status === "in_progress") line = `Working, ${mins} min in.`;
  else line = "Waiting for a cloud machine to start.";
  return note ? `${line}\n${note}` : line;
}

const DAY = /^(today|yesterday|latest|\d{1,2}|\d{4}-\d{2}-\d{2})$/;

async function command(text, env) {
  const digits = text.replace(/\s/g, "");
  if (/^\d{6}$/.test(digits)) {
    await env.STORE.put("code", digits, { expirationTtl: 600 });
    return "Got it. Passing the code to Apple.";
  }
  const [word, ...rest] = text.replace(/@\w+/, "").trim().split(/\s+/);
  const arg = rest.join(" ").toLowerCase();
  switch (word.toLowerCase()) {
    case "/make": {
      const day = arg || "today";
      if (!DAY.test(day)) return "Say /make, /make yesterday, /make latest, /make 3 (trip day) or /make 2026-12-27.";
      // Counted here at the door as well as in the job, so that whoever got hold of the button or the chat
      // cannot start run after run: past the day's number nothing is started at all.
      const [date, count] = ((await env.STORE.get("asked")) || "").split(" ");
      const asked = date === today() && /^\d{1,3}$/.test(count) ? Number(count) : 0;
      if (asked >= MAKES_A_DAY) return TOO_MANY;
      if (!(await dispatch(env, "make", day))) return "GitHub refused to start the job. Try /status in a minute.";
      await env.STORE.put("asked", `${today()} ${asked + 1}`).catch(() => null);      // the job is started either way, and it counts again itself
      return `Starting on ${day === "latest" ? "your most recent footage" : day}. I will message you as it goes; a video usually takes 10 to 30 minutes.`;
    }
    case "/status":
      return status(env);
    case "/shape":
      if (!["auto", "vertical", "wide"].includes(arg)) return "Say /shape auto, /shape vertical or /shape wide.";
      await env.STORE.put("shape", arg);
      return arg === "auto" ? "Videos will follow how you held the phone that day." : `Videos will be ${arg} from now on.`;
    default:
      return HELP;
  }
}

const OOPS = "Something went wrong on my side. Try again in a minute.";
const TOO_MANY = `That is ${MAKES_A_DAY} requests today, which is the limit for one day. The nightly video is not affected, and you can ask again after midnight.`;

// ---- Telegram ----
function tg(env, method, body) {
  return fetch(`https://api.telegram.org/bot${env.TG_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

async function telegram(req, env) {
  if (!(await same(req.headers.get("x-telegram-bot-api-secret-token"), env.TG_SECRET))) return new Response("no", { status: 403 });
  const message = ((await req.json().catch(() => null)) || {}).message;
  // Only the owner's own chat with the bot is obeyed; anyone else gets silence.
  const chat = message && message.chat && message.chat.id;
  if (env.TG_CHAT && message && typeof message.text === "string" && ["number", "string"].includes(typeof chat) && String(chat) === String(env.TG_CHAT)) {
    // Whatever goes wrong from here on, Telegram still gets its "ok": told of an error it would deliver
    // the same message again, and a /make along with it.
    let text;
    try {
      text = await command(message.text, env);
    } catch {
      text = OOPS;
    }
    await tg(env, "sendMessage", { chat_id: chat, text }).catch(() => null);
  }
  return new Response("ok");
}

// ---- the web button ----
async function webApi(req, env) {
  if (!(await same(req.headers.get("authorization"), bearer(env.WEB_KEY)))) return Response.json({ text: "Wrong key." }, { status: 403 });
  const { say } = (await req.json().catch(() => null)) || {};
  if (typeof say !== "string" || !/^\/(make|status)( [a-z0-9-]+)?$/.test(say)) return Response.json({ text: "Unknown button." }, { status: 400 });
  try {
    return Response.json({ text: await command(say, env) });
  } catch {
    return Response.json({ text: OOPS }, { status: 500 });
  }
}

const STYLE = `
:root{color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0d1117;color:#e6edf3;
font:17px/1.45 -apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif;
padding:calc(24px + env(safe-area-inset-top)) 20px calc(24px + env(safe-area-inset-bottom))}
main{width:100%;max-width:380px;padding:22px;border-radius:24px;background:rgba(255,255,255,.07);
-webkit-backdrop-filter:blur(24px) saturate(170%);backdrop-filter:blur(24px) saturate(170%);
box-shadow:inset 0 .5px 0 rgba(255,255,255,.35),0 18px 50px rgba(0,0,0,.45)}
h1{margin:0 0 4px;font-size:21px}p{margin:0 0 16px;color:#9da7b3;font-size:15px}
button{display:block;width:100%;margin:10px 0 0;padding:14px;border:0;border-radius:999px;font:inherit;font-weight:600;
color:#0d1117;background:#e6edf3}button.quiet{color:#e6edf3;background:rgba(255,255,255,.12)}
button:disabled{opacity:.5}
#out{margin-top:16px;min-height:3em;white-space:pre-wrap;color:#c9d1d9;font-size:15px}
@media (prefers-reduced-transparency:reduce){main{background:#161b22;-webkit-backdrop-filter:none;backdrop-filter:none}}
`;

// The key arrives once, in the part of the link after "#" (never sent to any server), and is kept by the browser
// for this address only. It is taken only in the exact form of a real key. Once a key is saved, a different one
// replaces it only if the worker accepts it (a wrong key is refused with 403 before the request is even read; a
// right key with an empty request gets 400), so a stray link cannot lock the page.
const SCRIPT = `
var out=document.getElementById("out"),buttons=document.querySelectorAll("button");
var key=localStorage.getItem("sikkim-key"),m=location.hash.match(/^#k=([0-9a-f]{40})$/);
if(location.hash)history.replaceState(null,"",location.pathname);
function ask(k,say){return fetch("/api",{method:"POST",headers:{authorization:"Bearer "+k,"content-type":"application/json"},body:JSON.stringify({say:say})})}
function show(){buttons.forEach(function(b){b.disabled=!key});if(!key)out.textContent="Open this page once from your key link to unlock the buttons."}
function keep(k){key=k;localStorage.setItem("sikkim-key",k);show()}
if(m&&!key)keep(m[1]);
else if(m&&m[1]!==key)ask(m[1],"").then(function(r){if(r.status===400)keep(m[1])},function(){});
show();
buttons.forEach(function(b){b.onclick=function(){
  buttons.forEach(function(x){x.disabled=true});out.textContent="Asking...";
  ask(key,b.dataset.say)
  .then(function(r){return r.json()}).then(function(j){out.textContent=j.text},function(){out.textContent="No connection. Try again."})
  .then(function(){buttons.forEach(function(x){x.disabled=false})})}});
`;

const PAGE = `<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="robots" content="noindex"><title>Sikkim videos</title>
<style>${STYLE}</style>
<main><h1>Sikkim videos</h1><p>Every night at 12 the day's video is made on its own. These start one now.</p>
<button data-say="/make today">Make today's video</button>
<button data-say="/make yesterday">Make yesterday's video</button>
<button class="quiet" data-say="/status">Check status</button>
<div id="out" role="status"></div></main>
<script>${SCRIPT}</script></html>`;

// The page may run exactly this script and use exactly this style, and talk only to this worker.
let policy;
async function pagePolicy() {
  if (!policy) {
    const print = async (text) => btoa(String.fromCharCode(...new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)))));
    policy = `default-src 'none'; script-src 'sha256-${await print(SCRIPT)}'; style-src 'sha256-${await print(STYLE)}'; ` +
      "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'";
  }
  return policy;
}
