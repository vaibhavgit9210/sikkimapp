// sikkimapp control room: the Telegram bot, a web button, the midnight clock,
// and a small store of sealed blobs for the cloud job. It never sees a video.

const REPO = "vaibhavgit9210/sikkimapp";
const WORKFLOW = "make.yml";
// The clock stops a few days after the trip so nothing runs forever.
const CLOCK_ENDS = Date.parse("2027-01-07T00:00:00+05:30");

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
    if (url.pathname.startsWith("/store/")) return store(req, env, url.pathname.slice(7));
    if (url.pathname === "/tg" && req.method === "POST") return telegram(req, env);
    if (url.pathname === "/api" && req.method === "POST") return webApi(req, env);
    if (url.pathname === "/") return new Response(PAGE, { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } });
    return new Response("not found", { status: 404 });
  },
  async scheduled(event, env, ctx) {
    if (Date.now() < CLOCK_ENDS) ctx.waitUntil(dispatch(env, "nightly", ""));
  },
};

async function same(a, b) {
  const enc = new TextEncoder();
  const [x, y] = await Promise.all([a, b].map((v) => crypto.subtle.digest("SHA-256", enc.encode(v || ""))));
  return crypto.subtle.timingSafeEqual(x, y);
}

// ---- store: opaque blobs for the cloud job ----
async function store(req, env, name) {
  if (!(await same(req.headers.get("authorization"), "Bearer " + env.STORE_KEY))) return new Response("no", { status: 403 });
  if (!/^[a-z0-9-]{1,40}$/.test(name)) return new Response("bad name", { status: 400 });
  if (req.method === "GET") {
    const value = await env.STORE.get(name, "arrayBuffer");
    return value ? new Response(value) : new Response("", { status: 404 });
  }
  if (req.method === "PUT") {
    await env.STORE.put(name, await req.arrayBuffer());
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

async function status(env) {
  const note = await env.STORE.get("status");
  const r = await github(env, `/actions/workflows/${WORKFLOW}/runs?per_page=1`);
  if (!r.ok) return `GitHub did not answer (${r.status}).` + (note ? `\nLast note: ${note}` : "");
  const run = (await r.json()).workflow_runs[0];
  if (!run) return "Nothing has run yet.";
  const mins = Math.round((Date.now() - Date.parse(run.run_started_at)) / 60000);
  let line;
  if (run.status === "completed") line = run.conclusion === "success" ? `Idle. The last job finished fine ${mins} min ago.` : `The last job ended as "${run.conclusion}" ${mins} min ago.`;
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
      return (await dispatch(env, "make", day))
        ? `Starting on ${day === "latest" ? "your most recent footage" : day}. I will message you as it goes; a video usually takes 10 to 30 minutes.`
        : "GitHub refused to start the job. Try /status in a minute.";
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
  const message = (await req.json()).message;
  // Only the owner's chat is obeyed; anyone else gets silence.
  if (message && message.text && String(message.chat.id) === String(env.TG_CHAT)) {
    await tg(env, "sendMessage", { chat_id: message.chat.id, text: await command(message.text, env) });
  }
  return new Response("ok");
}

// ---- the web button ----
async function webApi(req, env) {
  if (!(await same(req.headers.get("authorization"), "Bearer " + env.WEB_KEY))) return Response.json({ text: "Wrong key." }, { status: 403 });
  const { say } = await req.json();
  if (!/^\/(make|status)( [a-z0-9-]+)?$/.test(say || "")) return Response.json({ text: "Unknown button." }, { status: 400 });
  return Response.json({ text: await command(say, env) });
}

const PAGE = `<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="robots" content="noindex"><title>Sikkim videos</title>
<style>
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
</style>
<main><h1>Sikkim videos</h1><p>Every night at 12 the day's video is made on its own. These start one now.</p>
<button data-say="/make today">Make today's video</button>
<button data-say="/make yesterday">Make yesterday's video</button>
<button class="quiet" data-say="/status">Check status</button>
<div id="out" role="status"></div></main>
<script>
var m=location.hash.match(/k=([A-Za-z0-9_-]+)/);
if(m){localStorage.setItem("sikkim-key",m[1]);history.replaceState(null,"",location.pathname)}
var key=localStorage.getItem("sikkim-key"),out=document.getElementById("out"),buttons=document.querySelectorAll("button");
if(!key)out.textContent="Open this page once from your key link to unlock the buttons.";
buttons.forEach(function(b){b.disabled=!key;b.onclick=function(){
  buttons.forEach(function(x){x.disabled=true});out.textContent="Asking...";
  fetch("/api",{method:"POST",headers:{authorization:"Bearer "+key,"content-type":"application/json"},body:JSON.stringify({say:b.dataset.say})})
  .then(function(r){return r.json()}).then(function(j){out.textContent=j.text},function(){out.textContent="No connection. Try again."})
  .then(function(){buttons.forEach(function(x){x.disabled=false})})}});
</script></html>`;
