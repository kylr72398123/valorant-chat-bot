import "./styles.css";
import { invoke } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { openUrl } from "@tauri-apps/plugin-opener";

type DeskSettings = {
  sending: boolean;
  targetChat: string;
  allowTriggersFrom: string;
  bannerSpeed: string;
  loops: number;
  cooldownUser: number;
  disabledCommands: string[];
  logEnabled: boolean;
  henrikConfigured: boolean;
  henrikKeyHint: string;
  henrikApiKey: string;
  clearHenrikKey: boolean;
};

type RuntimeStatus = {
  attached: boolean;
  riotLockfile: boolean;
  /** false = Riot is running but wasn't started through our proxy (chat can't work). */
  proxyActive?: boolean;
  valorantRunning?: boolean;
  gameName: string;
  gameTag: string;
  valorantPhase: string;
  chatReady: boolean;
  chatTarget: string;
  dryRun: boolean;
  lastError: string;
  lastEvent: string;
  hint: string;
  keyNeededAt?: number;
};

type ChatCommand = { name: string; group: string; help: string; aliases?: string[]; delay?: number; frames?: string[][] };
type View = "home" | "settings" | "rank" | "skins" | "about";

const GROUPS: [string, string][] = [
  ["banner", "banner"],
  ["callouts", "callouts"],
  ["art", "art"],
  ["games", "games"],
  ["text", "text"],
  ["stats", "stats"],
];

const appEl = document.querySelector<HTMLDivElement>("#app")!;

/** Backend call with a timeout and a readable error message. */
async function call<T>(cmd: string, args?: Record<string, unknown>, timeoutMs = 15000): Promise<T> {
  let timer: number | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = window.setTimeout(() => reject(new Error(`${cmd} timed out`)), timeoutMs);
  });
  try {
    return await Promise.race([invoke<T>(cmd, args), timeout]);
  } catch (err) {
    throw new Error(errText(err));
  } finally {
    clearTimeout(timer);
  }
}

function errText(err: unknown): string {
  const raw = err instanceof Error ? err.message : typeof err === "string" ? err : JSON.stringify(err);
  return (raw || "unknown error").replace(/\s+/g, " ").slice(0, 140);
}


const win = getCurrentWindow();

const icons = {
  min: `<svg viewBox="0 0 24 24"><path d="M6 12h12"/></svg>`,
  close: `<svg viewBox="0 0 24 24"><path d="M7 7l10 10"/><path d="M17 7 7 17"/></svg>`,
};

// ── state ──
const THEME_KEY = "valorant-chat-theme";
let theme: "dark" | "light" = localStorage.getItem(THEME_KEY) === "light" ? "light" : "dark";
document.documentElement.setAttribute("data-theme", theme);

let settings: DeskSettings = {
  sending: true,
  targetChat: "all",
  allowTriggersFrom: "anyone",
  bannerSpeed: "normal",
  loops: 2,
  cooldownUser: 8,
  disabledCommands: [],
  logEnabled: true,
  henrikConfigured: false,
  henrikKeyHint: "",
  henrikApiKey: "",
  clearHenrikKey: false,
};
let runtime: RuntimeStatus = {
  attached: false,
  riotLockfile: false,
  gameName: "",
  gameTag: "",
  valorantPhase: "",
  chatReady: false,
  chatTarget: "",
  dryRun: true,
  lastError: "",
  lastEvent: "",
  hint: "",
};
let commands: ChatCommand[] = [];
let view: View = "home";
let busy = false; // launching / starting / stopping
let userStopped = false; // user pressed stop: don't auto-attach again
let launching = false;
let launchStartedAt = 0;
let flash = "";
let flashIsError = false;
let confirmRestart = false; // first click on "restart valorant" asks to confirm
let pollFailures = 0;
let startFailures = 0; // consecutive bot start failures; auto-attach pauses at 3
let startError = "";
let commandsError = "";
let selected = "";
let query = "";
let draft = "";
let galleryTick: number | undefined;
let galleryEls: { pre: HTMLElement; frames: string[][]; i: number }[] = [];
let sending = false;
let keyModal = "";
let riskOk = false;
let seenKeyAt: number | null = null;
let rankTier = 27;
let rankBoard = 1;
let rankBusy = false;

type LoadoutPlayer = { name: string; me: boolean; ally: boolean; agent: string; level?: number | null; stats?: { tier: number; rr: number; peak: number; wins: number; games: number } | null; weapons: Record<string, { skin: string; chroma?: string }> };
type SkinInfo = { name: string; img: string };
let loadouts: { phase: string; players: LoadoutPlayer[] } | null = null;
let loadoutsBusy = false;
let openPlayer = -1;
let loadoutsAt = 0;
let loadoutsErr = "";
const weaponPick = "9c82e19d-4575-0200-1a81-3eacf00cf872";
let weaponList: { id: string; name: string }[] = [];
const skinById = new Map<string, SkinInfo>();
const chromaById = new Map<string, SkinInfo>();
const agentById = new Map<string, SkinInfo>();
let assetsLoaded: Promise<void> | null = null;

const RANK_FAMILIES: [string, string, number[]][] = [
  ["unranked", "#8a8a8a", [0]],
  ["iron", "#6f6f6f", [3, 4, 5]],
  ["bronze", "#a5764a", [6, 7, 8]],
  ["silver", "#c7cdd1", [9, 10, 11]],
  ["gold", "#e2b33c", [12, 13, 14]],
  ["platinum", "#3fb7c2", [15, 16, 17]],
  ["diamond", "#c58ff0", [18, 19, 20]],
  ["ascendant", "#3fbf7f", [21, 22, 23]],
  ["immortal", "#e0435c", [24, 25, 26]],
  ["radiant", "#ffe27a", [27]],
];

const RANK_ICONS = "https://media.valorant-api.com/competitivetiers/03621f52-342b-cf4e-4f86-9350a49c6d04";

function rankIcon(tier: number, size: "small" | "large") {
  return `<img class="rankicon rankicon--${size}" src="${RANK_ICONS}/${tier}/${size}icon.png" alt="" loading="lazy" draggable="false" />`;
}

function rankName(tier: number) {
  const fam = RANK_FAMILIES.find(([, , t]) => t.includes(tier));
  if (!fam) return "?";
  return fam[2].length > 1 ? `${fam[0]} ${fam[2].indexOf(tier) + 1}` : fam[0];
}
let previewTimer: number | undefined;
let polling = false;

// ── status line ──
function status(): { tone: "off" | "warn" | "on"; title: string; sub: string } {
  if (pollFailures >= 3) return { tone: "off", title: "can't read bot status", sub: "retrying…" };
  if (launching && !runtime.riotLockfile) return { tone: "warn", title: "launching valorant…", sub: "" };
  if (!runtime.riotLockfile) return { tone: "off", title: "valorant is closed", sub: "" };
  if (launching) return { tone: "warn", title: "restarting through the app…", sub: "" };
  if (openedOutside()) {
    return runtime.valorantRunning
      ? { tone: "off", title: "not linked to chat", sub: "valorant was opened outside the app" }
      : { tone: "off", title: "not linked to chat", sub: "riot was opened outside the app" };
  }
  if (!runtime.attached) {
    if (busy) return { tone: "warn", title: "starting…", sub: "" };
    if (startFailures >= 3) return { tone: "off", title: "bot keeps crashing", sub: startError };
    return { tone: "off", title: "bot stopped", sub: startError || who() };
  }
  const sub = [who(), phaseName(runtime.valorantPhase)].filter(Boolean).join(" · ");
  if (runtime.lastError) return { tone: "warn", title: runtime.lastError.slice(0, 60), sub };
  if (!runtime.chatReady) return { tone: "warn", title: "waiting for a match", sub };
  if (runtime.dryRun) return { tone: "warn", title: "ready · test mode (not sending)", sub };
  return { tone: "on", title: `ready · ${runtime.chatTarget || settings.targetChat} chat`, sub };
}

function phaseName(p: string) {
  const names: Record<string, string> = {
    MENUS: "in menus",
    PREGAME: "agent select",
    INGAME: "in match",
    IN_PROGRESS: "in match",
  };
  return names[(p || "").toUpperCase()] ?? (p || "").toLowerCase().replaceAll("_", " ");
}

function openedOutside() {
  return runtime.riotLockfile && runtime.proxyActive === false;
}

function who() {
  return runtime.gameName ? `${runtime.gameName}${runtime.gameTag ? "#" + runtime.gameTag : ""}` : "";
}

function primaryButton() {
  if (openedOutside() || (launching && runtime.riotLockfile)) {
    if (launching) return `<button class="btn" disabled>…</button>`;
    if (!runtime.valorantRunning) return `<button class="btn" data-action="launch">restart riot</button>`;
    return confirmRestart
      ? `<button class="btn" data-action="launch">close game &amp; restart</button>`
      : `<button class="btn" data-action="confirm-restart">restart valorant</button>`;
  }
  if (!runtime.riotLockfile) {
    return `<button class="btn" data-action="launch" ${launching ? "disabled" : ""}>${launching ? "…" : "launch"}</button>`;
  }
  return `<button class="btn" data-action="${runtime.attached ? "stop" : "start"}" ${busy ? "disabled" : ""}>${
    busy ? "…" : runtime.attached ? "stop" : "start"
  }</button>`;
}

// ── views ──
function statusView() {
  const st = status();
  const sub = st.sub || (runtime.attached ? runtime.lastEvent || "type ;help in game chat" : "");
  return `<div class="tstatus" data-tone="${st.tone}" title="${esc(sub)}">
      <span class="dot"></span>
      <span class="tstatus__text"><span class="tstatus__title">${esc(st.title)}</span>${sub ? `<span class="tstatus__sub">${esc(sub)}</span>` : ""}</span>
      ${primaryButton()}
    </div>`;
}

let paintedStatus = "";

function paintStatus() {
  const slot = appEl.querySelector<HTMLElement>(".titlebar__status");
  if (!slot) return;
  const html = statusView();
  if (html === paintedStatus) return;
  paintedStatus = html;
  slot.innerHTML = html;
  bind(slot);
}

function homeView() {
  return commandsView();
}

function commandsView() {
  const off = new Set(settings.disabledCommands);
  const noKey = !settings.henrikConfigured;
  const groups = GROUPS.map(([g, title]) => {
    const items = commands.filter((c) => c.group === g);
    if (!items.length) return "";
    const cards = items
      .map((c) => {
        const dim = g === "stats" && noKey && c.name !== "roster";
        const cls = ["card", off.has(c.name) && "is-off", dim && "is-dim", selected === c.name && "is-sel"].filter(Boolean).join(" ");
        const hay = [c.name, ...(c.aliases ?? []), c.help].join(" ").toLowerCase();
        const mini = c.frames?.length
          ? `<pre class="card__art" data-mini="${c.name}">${esc(c.frames[0].join("\n"))}</pre>`
          : `<span class="card__txt">${esc(c.help)}</span>`;
        return `<button class="${cls}" data-pick="${c.name}" data-hay="${esc(hay)}" title="${esc(c.help)}${dim ? " · needs a HenrikDev key (settings)" : ""}"><span class="card__mini">${mini}</span><span class="card__name">;${c.name}</span></button>`;
      })
      .join("");
    return `<div class="group"><span class="group__title">${title}</span><div class="gallery">${cards}</div></div>`;
  }).join("");
  const empty = commandsError
    ? `<p class="muted">couldn't load commands: ${esc(commandsError)} <button class="link" data-action="reload-commands">retry</button></p>`
    : `<p class="muted">loading…</p>`;
  return `<div class="cmds">
      <div class="cmds__list">
        <input class="field cmds__search" data-search placeholder="search commands" value="${esc(query)}" autocomplete="off" spellcheck="false" />
        <div class="scroll">${groups || empty}</div>
      </div>
      ${previewPane()}
    </div>`;
}

function previewPane() {
  const c = commands.find((x) => x.name === selected);
  const isOn = c ? !settings.disabledCommands.includes(c.name) : true;
  const frames = c?.frames ?? [];
  const chat = settings.targetChat === "party" ? "(Party)" : settings.targetChat === "team" ? "(Team)" : "(All)";
  const me = runtime.gameName || "You";
  const bubble = !c
    ? `<p class="muted">click a command to preview it</p>`
    : frames.length
      ? `<pre class="bubble__art" data-frames>${esc(frames[0].join("\n"))}</pre>`
      : `<p class="bubble__txt">${esc(c.group === "stats" ? "replies with live stats" : c.group === "banner" ? "scrolls your text across chat" : c.help)}</p>`;
  return `<aside class="preview">
      <form class="try" data-try>
        <input class="field try__input" data-draft placeholder="banner gg ez" value="${esc(draft)}" autocomplete="off" spellcheck="false" />
        <button type="submit" class="btn btn--send" ${sending || !isOn ? "disabled" : ""} title="${isOn ? "" : "Turned off"}">${sending ? "…" : "run in chat"}</button>
      </form>
      <div class="bubble">
        <span class="bubble__who">${chat} ${esc(me)}:</span>
        ${bubble}
      </div>
      ${c ? `<p class="preview__help">${esc(c.help)}</p>` : ""}
    </aside>`;
}

function settingsView() {
  const key =
    settings.henrikConfigured
      ? `<span class="key-saved">saved ${esc(settings.henrikKeyHint)}</span><button class="link" data-action="clear-key">remove</button>`
      : `<input type="password" class="field" data-key placeholder="paste key for stats" autocomplete="off" spellcheck="false" />
         <button class="link" data-action="get-key">get</button>`;
  return `
    <div class="scroll form">
      ${row("send to chat", toggle("sending", settings.sending))}
      ${row("chat", select("targetChat", [["all", "all"], ["team", "team"], ["party", "party"]]))}
      ${row("who can use", select("allowTriggersFrom", [["anyone", "anyone"], ["team", "team"], ["self", "only me"]]))}
      ${row("banner speed", select("bannerSpeed", [["slow", "slow"], ["normal", "normal"], ["fast", "fast"]]))}
      ${row("loops", select("loops", [["1", "1×"], ["2", "2×"], ["3", "3×"], ["4", "4×"], ["5", "5×"]]))}
      ${row("cooldown", `<input class="field field--num" type="number" min="0" max="120" data-field="cooldownUser" value="${settings.cooldownUser}" /> s`)}
      ${row("HenrikDev key", key)}
      ${row("chat log", toggle("logEnabled", settings.logEnabled))}
      ${row("theme", `<button class="link" data-action="theme">${theme}</button>`)}
    </div>`;
}

const CREDITS: [string, string, string][] = [
  ["made by", "dsk.wtf", "https://dsk.wtf/"],
  ["ui by", "kylr72398123", "https://github.com/kylr72398123"],
  ["jett art", "kuro_momo3 on X", "https://x.com/kuro_momo3"],
  ["chat proxy", "Deceive by molenzwiebel", "https://github.com/molenzwiebel/Deceive"],
  ["rank changer", "ValoDaiv by McDaived", "https://github.com/McDaived/ValoDaiv"],
  ["loadouts", "Valorant-Companion by RXJpaw", "https://github.com/RXJpaw/Valorant-Companion"],
  ["stats", "HenrikDev API", "https://github.com/Henrik-3/unofficial-valorant-api"],
];

function rankView() {
  const color = RANK_FAMILIES.find(([, , t]) => t.includes(rankTier))?.[1] ?? "var(--text)";
  const showBoard = rankTier >= 24;
  const families = RANK_FAMILIES.map(([fam, famColor, tiers]) => {
    const tiles = tiers
      .map(
        (t) =>
          `<button class="ranktile ${rankTier === t ? "is-sel" : ""}" data-tier="${t}" title="${esc(rankName(t))}">${rankIcon(t, "small")}<span>${tiers.length > 1 ? tiers.indexOf(t) + 1 : ""}</span></button>`,
      )
      .join("");
    return `<div class="rankfam ${tiers.length === 1 ? "rankfam--single" : ""}" style="--rank:${famColor}"><span class="rankfam__name">${fam}</span><div class="rankfam__tiles">${tiles}</div></div>`;
  }).join("");
  return `<div class="rankpage">
      <div class="scroll rankgrid">${families}</div>
      <aside class="rankside" style="--rank:${color}">
        <div class="rankside__hero">${rankIcon(rankTier, "large")}</div>
        <p class="rankside__pick">${esc(rankName(rankTier))}</p>
        <div class="rankside__board" ${showBoard ? "" : "hidden"}>
          <span class="muted">leaderboard</span>
          <span class="rankside__hash">#</span>
          <input class="field field--num" type="number" min="0" max="99999" data-board value="${rankBoard}" />
        </div>
        <button class="btn btn--send rankside__apply" data-action="apply-rank" ${rankBusy ? "disabled" : ""}>${rankBusy ? "applying…" : "apply rank"}</button>
        <p class="muted rankside__note">Shows on your profile for friends. Valorant must be open.</p>
      </aside>
    </div>`;
}

function loadAssets() {
  assetsLoaded ??= (async () => {
    const [w, a] = await Promise.all([
      fetch("https://valorant-api.com/v1/weapons").then((r) => r.json()),
      fetch("https://valorant-api.com/v1/agents?isPlayableCharacter=true").then((r) => r.json()),
    ]);
    const order = ["Vandal", "Phantom", "Operator", "Sheriff", "Spectre", "Ghost", "Classic", "Melee"];
    weaponList = (w.data ?? [])
      .map((x: { uuid: string; displayName: string }) => ({ id: x.uuid.toLowerCase(), name: x.displayName }))
      .sort((x: { name: string }, y: { name: string }) => {
        const ix = order.indexOf(x.name), iy = order.indexOf(y.name);
        return (ix < 0 ? 99 : ix) - (iy < 0 ? 99 : iy) || x.name.localeCompare(y.name);
      });
    for (const weapon of w.data ?? []) {
      for (const skin of weapon.skins ?? []) {
        const first = skin.chromas?.[0];
        skinById.set(skin.uuid.toLowerCase(), { name: skin.displayName, img: skin.displayIcon || first?.fullRender || first?.displayIcon || "" });
        for (const c of skin.chromas ?? []) {
          chromaById.set(c.uuid.toLowerCase(), { name: skin.displayName, img: c.fullRender || c.displayIcon || skin.displayIcon || "" });
        }
      }
    }
    for (const ag of a.data ?? []) agentById.set(ag.uuid.toLowerCase(), { name: ag.displayName, img: ag.displayIcon || "" });
  })().catch((err) => {
    assetsLoaded = null;
    throw err;
  });
  return assetsLoaded;
}

async function loadLoadouts() {
  if (loadoutsBusy) return;
  const wait = Math.ceil((loadoutsAt + 15000 - Date.now()) / 1000);
  if (wait > 0) {
    setFlash(`wait ${wait}s before refreshing again`);
    return;
  }
  loadoutsAt = Date.now();
  loadoutsBusy = true;
  loadoutsErr = "";
  render();
  try {
    const [data] = await Promise.all([call<typeof loadouts>("match_loadouts", undefined, 30000), loadAssets()]);
    loadouts = data;
    openPlayer = -1;
  } catch (err) {
    loadoutsErr = errText(err);
  }
  loadoutsBusy = false;
  render();
}

function skinOf(p: LoadoutPlayer, weaponId: string) {
  const pick = p.weapons[weaponId];
  return pick ? (pick.chroma && chromaById.get(pick.chroma.toLowerCase())) || skinById.get(pick.skin.toLowerCase()) : undefined;
}

function loadoutRow(p: LoadoutPlayer) {
  const idx = loadouts?.players.indexOf(p) ?? -1;
  const agent = agentById.get(p.agent.toLowerCase());
  const skin = skinOf(p, weaponPick);
  const label = p.name || agent?.name || "hidden";
  const open = idx === openPlayer;
  const st = p.stats;
  const tierColor = st ? RANK_FAMILIES.find(([, , t]) => t.includes(st.tier))?.[1] : undefined;
  const bits = st
    ? [
        st.tier ? `<b style="color:${tierColor}">${esc(rankName(st.tier))}</b> ${st.rr}rr` : `<b>unranked</b>`,
        st.peak > st.tier ? `peak ${esc(rankName(st.peak))}` : "",
        st.games ? `${st.wins}W/${st.games} ${Math.round((st.wins / st.games) * 100)}%` : "",
        p.level ? `lvl ${p.level}` : "",
      ].filter(Boolean)
    : [p.level ? `lvl ${p.level}` : "", "rank unavailable"].filter(Boolean);
  const all = open
    ? `<div class="lall">${weaponList
        .map((w) => {
          const sk = skinOf(p, w.id);
          return `<div class="lall__item ${w.id === weaponPick ? "is-pick" : ""}"><span class="lall__img">${sk?.img ? `<img src="${sk.img}" alt="" loading="lazy" />` : ""}</span><span class="lall__name">${esc(sk?.name ?? `Standard ${w.name}`)}</span></div>`;
        })
        .join("")}</div>`
    : "";
  return `<button class="lrow ${p.me ? "is-me" : ""} ${open ? "is-open" : ""}" data-expand="${idx}" aria-expanded="${open}">
      <span class="lrow__agent">${agent?.img ? `<img src="${agent.img}" alt="" loading="lazy" />` : ""}</span>
      <span class="lrow__who"><span class="lrow__name">${st?.tier ? `${rankIcon(st.tier, "small").replace("rankicon--small", "rankicon--tiny")} ` : ""}${esc(label)}${p.me ? ` <span class="muted">(you)</span>` : ""}</span><span class="lrow__stats">${bits[0] ?? ""}</span>${bits.length > 1 ? `<span class="lrow__stats">${bits.slice(1).join(" · ")}</span>` : ""}</span>
      <span class="lrow__img">${skin?.img ? `<img src="${skin.img}" alt="" loading="lazy" />` : ""}</span>
    </button>${all}`;
}

function skinsView() {
  const top = `<div class="lhead">
      <span class="muted">${loadouts?.phase && loadouts.phase !== "none" ? `${esc(loadouts.phase)} · click a player to see all their skins` : "click a player to see all their skins"}</span>
      <button class="btn" data-action="refresh-loadouts" ${loadoutsBusy ? "disabled" : ""}>${loadoutsBusy ? "loading…" : "refresh"}</button>
    </div>`;
  let body: string;
  if (loadoutsErr) body = `<p class="muted lempty">couldn't read loadouts: ${esc(loadoutsErr)}</p>`;
  else if (!loadouts) body = `<p class="muted lempty">${loadoutsBusy ? "reading your match…" : "press refresh during agent select or a match"}</p>`;
  else if (!loadouts.players.length) body = `<p class="muted lempty">not in a match right now. Open this during agent select or a match.</p>`;
  else {
    const allies = loadouts.players.filter((p) => p.ally).map(loadoutRow).join("");
    const enemies = loadouts.players.filter((p) => !p.ally).map(loadoutRow).join("");
    body = `<div class="lteams">
        <section class="lteam lteam--ally"><p class="lteam__title">your team</p>${allies}</section>
        ${enemies ? `<section class="lteam lteam--enemy"><p class="lteam__title">enemies</p>${enemies}</section>` : ""}
      </div>`;
  }
  return `${top}<div class="scroll">${body}</div>`;
}

function aboutView() {
  const rows = CREDITS.map(([label, name, url]) =>
    row(label, `<button class="link link--url" data-url="${url}" title="${url}">${esc(name)} ↗</button>`),
  ).join("");
  return `<div class="scroll form">${rows}</div>`;
}

const TABS: [View, string][] = [
  ["home", "chat"],
  ["rank", "rank changer"],
  ["skins", "loadouts"],
  ["settings", "settings"],
  ["about", "about"],
];
let paintedTab = "";

function paintTabs() {
  const nav = appEl.querySelector<HTMLElement>(".tabs");
  const key = view + (settings.sending ? "" : "-test");
  if (!nav || paintedTab === key) return;
  paintedTab = key;
  nav.innerHTML = TABS.map(
    ([v, label]) =>
      `<button class="tab ${view === v ? "is-active" : ""}" data-view="${v}">${label}${v === "settings" && !settings.sending ? `<span class="tab__badge">test</span>` : ""}</button>`,
  ).join("");
  nav.querySelectorAll<HTMLElement>("[data-view]").forEach((el) =>
    el.addEventListener("click", () => {
      view = el.dataset.view as View;
      render();
      if (view === "skins" && !loadouts && !loadoutsBusy) void loadLoadouts();
    }),
  );
}
function row(label: string, control: string) {
  return `<div class="row"><span class="row__label">${label}</span><span class="row__ctl">${control}</span></div>`;
}
function toggle(field: "sending" | "logEnabled", on: boolean) {
  return `<button class="toggle" role="switch" aria-checked="${on}" data-switch="${field}"></button>`;
}
function select(field: keyof DeskSettings, opts: [string, string][]) {
  const cur = String(settings[field]);
  return `<select class="field" data-field="${field}">${opts
    .map(([v, l]) => `<option value="${v}" ${cur === v ? "selected" : ""}>${l}</option>`)
    .join("")}</select>`;
}
function esc(s: string) {
  return s.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
}

let lastHtml = "";

function body() {
  if (view === "about") return aboutView();
  if (view === "rank") return rankView();
  if (view === "skins") return skinsView();
  return view === "settings" ? settingsView() : homeView();
}

function render() {
  let html: string;
  try {
    html = body();
  } catch (err) {
    // A rendering bug must never leave a blank window.
    console.error(err);
    html = `<p class="muted">something broke: ${esc(errText(err))}</p><button class="link" data-view="home">back</button>`;
  }
  let shell = appEl.querySelector<HTMLElement>(".shell");
  if (!shell) {
    appEl.innerHTML = `
      <div class="shell">
        <div class="shell__art" aria-hidden="true"></div>
        <header class="titlebar">
          <span class="titlebar__brand">valorant chat</span>
          <nav class="tabs"></nav>
          <span class="flash"></span>
          <div class="titlebar__status"></div>
          <button class="icon-btn" data-action="minimize" title="Minimize">${icons.min}</button>
          <button class="icon-btn icon-btn--danger" data-action="close" title="Close">${icons.close}</button>
        </header>
        <main class="main"></main>
        <div class="modal-root"></div>
      </div>`;
    shell = appEl.querySelector<HTMLElement>(".shell")!;
    shell.querySelectorAll<HTMLElement>(".titlebar [data-action]").forEach(bindAction);
    // Move the window from anywhere on the bar except its buttons.
    shell.addEventListener("mousedown", (e) => {
      const ev = e as MouseEvent;
      if (ev.button !== 0 || (ev.target as HTMLElement).closest("button, input, select, textarea, label, .scroll, .bubble")) return;
      ev.preventDefault();
      win.startDragging().catch((err) => setFlash(`can't move window: ${errText(err)}`, true));
    });
  }
  paintFlash();
  paintTabs();
  paintStatus();
  paintModal();
  // Skip identical redraws: replacing buttons every poll would eat clicks.
  if (html === lastHtml) return;
  lastHtml = html;
  const main = shell.querySelector<HTMLElement>(".main")!;
  main.innerHTML = html;
  bind(main);
  animatePreview(main);
}

let paintedModal = "";

function paintModal() {
  const rootEl = appEl.querySelector<HTMLElement>(".modal-root");
  if (!rootEl) return;
  if (settings.henrikConfigured) keyModal = "";
  const want = riskOk ? keyModal : "\u0000risk";
  if (paintedModal === want) return;
  paintedModal = want;
  rootEl.innerHTML = !riskOk
    ? `<div class="modal modal--risk" role="alertdialog" aria-modal="true" aria-labelledby="risk-title" aria-describedby="risk-body">
        <div class="modal__card">
          <p class="modal__title" id="risk-title">Heads up</p>
          <div id="risk-body">
            <p>This is a third-party tool that uses Riot's local and online APIs to interact with Valorant. It sends chat messages, reads match info and changes what friends see on your profile.</p>
            <p>We don't know of any confirmed bans from tools like this, and Riot has confirmed that Deceive, which this tool's chat connection is based on, won't get you banned. That still isn't a guarantee for this tool: sending automated chat messages and changing your profile go beyond what Riot has approved.</p>
            <p>This tool isn't affiliated with or endorsed by Riot Games.</p>
            <p class="risk-terms">By clicking agree, you accept these terms and use it at your own risk. Any ban, suspension or other penalty on your account is your responsibility. The developers aren't liable for it.</p>
          </div>
          <div class="modal__actions">
            <button class="btn" data-action="risk-cancel">close</button>
            <button class="btn btn--send" data-action="risk-agree">agree</button>
          </div>
        </div>
      </div>`
    : keyModal
    ? `<div class="modal" role="dialog" aria-modal="true" aria-labelledby="key-title">
        <div class="modal__card">
          <p class="modal__title" id="key-title">${esc(keyModal)} needs a HenrikDev key</p>
          <p class="muted">Stats come from the free HenrikDev API. Paste your key once and every stats command works.</p>
          <input type="password" class="field" data-key placeholder="paste HenrikDev key" autocomplete="off" spellcheck="false" />
          <div class="modal__actions">
            <button class="link" data-action="get-key">get a free key ↗</button>
            <button class="btn" data-action="close-modal">close</button>
          </div>
        </div>
      </div>`
    : "";
  bind(rootEl);
  (rootEl.querySelector<HTMLElement>("[data-key]") ?? rootEl.querySelector<HTMLElement>('[data-action="risk-agree"]'))?.focus();
}

function openKeyModal(cmd: string) {
  keyModal = cmd;
  paintModal();
}

function setFlash(text: string, isError = false) {
  flash = text;
  flashIsError = isError;
  paintFlash();
  if (text) setTimeout(() => flash === text && setFlash(""), isError ? 6000 : 2000);
}

function paintFlash() {
  const el = appEl.querySelector<HTMLElement>(".flash");
  if (!el) return;
  el.textContent = flash;
  el.title = flash;
  el.classList.toggle("is-error", flashIsError);
}

function filterChips(root: HTMLElement) {
  const q = query.trim().toLowerCase();
  root.querySelectorAll<HTMLElement>(".group").forEach((g) => {
    let shown = 0;
    g.querySelectorAll<HTMLElement>("[data-pick]").forEach((c) => {
      const hit = !q || (c.dataset.hay ?? "").includes(q);
      c.hidden = !hit;
      if (hit) shown++;
    });
    g.hidden = shown === 0;
  });
}

function animate(pre: HTMLElement, frames: string[][], delayMs: number) {
  let i = 0;
  let hold = 0;
  return window.setInterval(() => {
    if (i === frames.length - 1 && hold++ < 3) return;
    hold = 0;
    i = (i + 1) % frames.length;
    pre.textContent = frames[i].join("\n");
  }, Math.max(250, delayMs));
}

function animatePreview(root: HTMLElement) {
  clearInterval(galleryTick);
  galleryEls = [];
  root.querySelectorAll<HTMLElement>("[data-mini]").forEach((pre) => {
    const c = commands.find((x) => x.name === pre.dataset.mini);
    if (c?.frames && c.frames.length > 1) galleryEls.push({ pre, frames: c.frames, i: 0 });
  });
  if (galleryEls.length) {
    galleryTick = window.setInterval(() => {
      if (document.hidden) return;
      for (const g of galleryEls) {
        g.i = (g.i + 1) % g.frames.length;
        g.pre.textContent = g.frames[g.i].join("\n");
      }
    }, 600);
  }
  startBigPreview(root);
}

function startBigPreview(root: HTMLElement) {
  clearInterval(previewTimer);
  const el = root.querySelector<HTMLElement>("[data-frames]");
  const c = commands.find((x) => x.name === selected);
  if (el && c?.frames && c.frames.length > 1) previewTimer = animate(el, c.frames, (c.delay ?? 0.6) * 1000);
}

function refreshPreview() {
  const cmds = appEl.querySelector<HTMLElement>(".main .cmds");
  const aside = cmds?.querySelector<HTMLElement>(".preview");
  if (!cmds || !aside) return render();
  cmds.querySelectorAll(".card.is-sel").forEach((c) => c.classList.remove("is-sel"));
  if (selected) cmds.querySelector(`[data-pick="${selected}"]`)?.classList.add("is-sel");
  const tmp = document.createElement("div");
  tmp.innerHTML = previewPane();
  const next = tmp.firstElementChild as HTMLElement;
  aside.replaceWith(next);
  bind(next);
  startBigPreview(next);
  lastHtml = "";
}

function commandText() {
  const t = draft.trim();
  return t.startsWith(";") ? t : ";" + t;
}

async function applyRank() {
  if (rankBusy) return;
  rankBusy = true;
  render();
  try {
    await call("set_rank", { tier: rankTier, leaderboard: rankTier >= 24 ? rankBoard : 0 }, 20000);
    setFlash(`rank set to ${rankName(rankTier)}`);
  } catch (err) {
    setFlash(errText(err), true);
  }
  rankBusy = false;
  render();
}

async function sendSelected() {
  if (sending) return;
  if (!draft.trim()) {
    setFlash("pick a command or type one, like banner gg", true);
    return;
  }
  const text = commandText();
  const name = text.slice(1).split(/\s+/)[0]?.toLowerCase() ?? "";
  const cmd = commands.find((c) => c.name === name || c.aliases?.includes(name));
  if (cmd?.group === "stats" && cmd.name !== "roster" && !settings.henrikConfigured) {
    openKeyModal(";" + cmd.name);
    return;
  }
  sending = true;
  refreshPreview();
  try {
    await call("trigger_command", { text, channel: settings.targetChat }, 8000);
    setFlash(settings.sending ? `sent ${text} to ${settings.targetChat} chat` : `test mode: ${text} only logged, turn on send to chat in settings`);
  } catch (err) {
    setFlash(errText(err), true);
  }
  sending = false;
  refreshPreview();
}

// ── events ──
function bindAction(el: HTMLElement) {
  el.addEventListener("click", () => {
    onAction(el.dataset.action!).catch((err) => setFlash(errText(err), true));
  });
}

function bind(root: HTMLElement) {
  root.querySelectorAll<HTMLElement>("[data-action]").forEach(bindAction);
  root.querySelectorAll<HTMLElement>("[data-url]").forEach((el) =>
    el.addEventListener("click", () => {
      const url = el.dataset.url!;
      openUrl(url).catch(() => setFlash(`open ${url} in your browser`, true));
    }),
  );
  root.querySelectorAll<HTMLElement>("[data-view]").forEach((el) =>
    el.addEventListener("click", () => {
      view = el.dataset.view as View;
      render();
    }),
  );
  root.querySelectorAll<HTMLButtonElement>("[data-switch]").forEach((el) =>
    el.addEventListener("click", () => {
      const f = el.dataset.switch as "sending" | "logEnabled";
      settings[f] = !settings[f];
      el.setAttribute("aria-checked", String(settings[f]));
      lastHtml = ""; // DOM edited by hand: next render must redraw
      void persist();
    }),
  );
  root.querySelectorAll<HTMLButtonElement>("[data-pick]").forEach((el) =>
    el.addEventListener("click", () => {
      selected = el.dataset.pick!;
      draft = selected;
      refreshPreview();
    }),
  );
  const draftEl = root.querySelector<HTMLInputElement>("[data-draft]");
  draftEl?.addEventListener("input", () => {
    draft = draftEl.value;
    const name = draft.trim().replace(/^;/, "").split(/\s+/)[0]?.toLowerCase() ?? "";
    const hit = commands.find((c) => c.name === name || c.aliases?.includes(name));
    if (hit && hit.name !== selected) {
      selected = hit.name;
      refreshPreview();
      const again = appEl.querySelector<HTMLInputElement>("[data-draft]");
      again?.focus();
      again?.setSelectionRange(again.value.length, again.value.length);
    }
  });
  root.querySelector<HTMLFormElement>("[data-try]")?.addEventListener("submit", (e) => {
    e.preventDefault();
    void sendSelected();
  });
  root.querySelectorAll<HTMLButtonElement>("[data-expand]").forEach((el) =>
    el.addEventListener("click", () => {
      const i = Number(el.dataset.expand);
      openPlayer = openPlayer === i ? -1 : i;
      render();
    }),
  );
  root.querySelectorAll<HTMLButtonElement>("[data-tier]").forEach((el) =>
    el.addEventListener("click", () => {
      rankTier = Number(el.dataset.tier);
      render();
    }),
  );
  const boardEl = root.querySelector<HTMLInputElement>("[data-board]");
  boardEl?.addEventListener("change", () => {
    const n = Math.round(Number(boardEl.value));
    rankBoard = Number.isFinite(n) ? Math.min(99999, Math.max(0, n)) : 0;
    render();
  });
  const searchEl = root.querySelector<HTMLInputElement>("[data-search]");
  searchEl?.addEventListener("input", () => {
    query = searchEl.value;
    filterChips(root);
  });
  if (searchEl) filterChips(root);
  root.querySelectorAll<HTMLSelectElement | HTMLInputElement>("[data-field]").forEach((el) =>
    el.addEventListener("change", () => {
      const f = el.dataset.field!;
      if (f === "cooldownUser") {
        const n = Math.round(Number(el.value));
        settings.cooldownUser = Number.isFinite(n) ? Math.min(120, Math.max(0, n)) : 8;
        el.value = String(settings.cooldownUser);
      }
      else if (f === "loops") settings.loops = Math.min(5, Math.max(1, Number(el.value) || 2));
      else (settings as Record<string, unknown>)[f] = el.value;
      lastHtml = "";
      void persist();
    }),
  );
  const keyEl = root.querySelector<HTMLInputElement>("[data-key]");
  const saveKey = () => {
    const k = keyEl!.value.trim();
    if (!k) return;
    if (k.length < 16 || /\s/.test(k)) {
      setFlash("that doesn't look like a HenrikDev key", true);
      return;
    }
    settings.henrikApiKey = k;
    void persist(true);
  };
  keyEl?.addEventListener("keydown", (e) => e.key === "Enter" && saveKey());
  keyEl?.addEventListener("paste", () => setTimeout(saveKey, 0));
}

async function onAction(action: string) {
  if (action === "minimize") return win.minimize();
  if (action === "close") return win.close();
  if (action === "launch") {
    confirmRestart = false;
    autoTries = AUTO_MAX;
    return launch();
  }
  if (action === "confirm-restart") {
    // Restarting closes the user's game: make them click twice.
    confirmRestart = true;
    render();
    window.setTimeout(() => {
      if (confirmRestart) {
        confirmRestart = false;
        renderLive();
      }
    }, 5000);
    return;
  }
  if (action === "start") {
    userStopped = false;
    startFailures = 0;
    startError = "";
    return start();
  }
  if (action === "reload-commands") return loadCommands();
  if (action === "apply-rank") return applyRank();
  if (action === "refresh-loadouts") return loadLoadouts();
  if (action === "risk-cancel") return win.close();
  if (action === "risk-agree") {
    riskOk = true;
    paintModal();
    return poll();
  }
  if (action === "close-modal") {
    keyModal = "";
    return paintModal();
  }
  if (action === "stop") {
    userStopped = true;
    return stop();
  }
  if (action === "get-key") return openUrl("https://api.henrikdev.xyz/dashboard/").catch(() => setFlash("open api.henrikdev.xyz/dashboard in your browser", true));
  if (action === "clear-key") {
    settings.clearHenrikKey = true;
    return persist(true);
  }
  if (action === "theme") {
    theme = theme === "dark" ? "light" : "dark";
    localStorage.setItem(THEME_KEY, theme);
    document.documentElement.setAttribute("data-theme", theme);
    render();
  }
}

// ── backend ──
let restartTimer: number | undefined;
let saving: Promise<void> = Promise.resolve();

/** Save (one at a time); if the bot is running, restart it so changes apply. */
function persist(rerender = false): Promise<void> {
  saving = saving.then(async () => {
    try {
      await call("save_settings", { settings });
      setFlash("saved");
      if (runtime.attached) {
        clearTimeout(restartTimer);
        restartTimer = window.setTimeout(async () => {
          await stop(true);
          await start();
        }, 1200);
      }
    } catch (err) {
      setFlash(`not saved: ${errText(err)}`, true);
      rerender = true;
    }
    // Always re-read what is really on disk, so the window never shows unsaved state.
    try {
      settings = { ...settings, ...(await call<DeskSettings>("get_settings")) };
    } catch {
      /* keep what we have */
    }
    settings.henrikApiKey = "";
    settings.clearHenrikKey = false;
    if (rerender) render();
  });
  return saving;
}

let autoTries = 0;
let retryTimer: number | undefined;
const AUTO_MAX = 3;

function retryLaunch(reason: string) {
  launching = false;
  if (autoTries >= AUTO_MAX) {
    setFlash(`couldn't restart riot after ${AUTO_MAX} tries: ${reason}`, true);
    render();
    return;
  }
  setFlash(`${reason}, retrying in 5s`, true);
  render();
  clearTimeout(retryTimer);
  retryTimer = window.setTimeout(() => void autoLaunch(), 5000);
}

async function autoLaunch() {
  if (launching || busy || !riskOk || runtime.valorantRunning) return;
  if (runtime.riotLockfile && runtime.proxyActive !== false) return;
  autoTries += 1;
  await launch(true);
}

async function launch(auto = false) {
  clearTimeout(retryTimer);
  launching = true;
  launchStartedAt = Date.now();
  userStopped = false;
  render();
  const startedAt = launchStartedAt;
  try {
    await call("launch_valorant", undefined, 20000);
    // Give up on the "launching" state if Riot never shows up.
    window.setTimeout(() => {
      if (launching && launchStartedAt === startedAt && !(runtime.riotLockfile && runtime.proxyActive !== false)) {
        if (auto) return retryLaunch("riot didn't come back linked");
        launching = false;
        setFlash("valorant didn't start (see logs/proxy.err.log)", true);
        render();
      }
    }, auto ? 25000 : 90000);
  } catch (err) {
    if (auto) return retryLaunch(errText(err));
    launching = false;
    setFlash(errText(err), true);
    render();
  }
}

async function start() {
  if (busy) return;
  busy = true;
  renderLive();
  try {
    runtime = { ...runtime, ...(await call<RuntimeStatus>("start_hub", undefined, 20000)) };
    if (runtime.attached) {
      startFailures = 0;
      startError = "";
    } else {
      startFailures += 1;
    }
  } catch (err) {
    startFailures += 1;
    startError = errText(err);
  }
  busy = false;
  renderLive();
}

async function stop(quiet = false) {
  busy = true;
  if (!quiet) renderLive();
  try {
    runtime = { ...runtime, ...(await call<RuntimeStatus>("stop_hub")) };
  } catch (err) {
    setFlash(`couldn't stop: ${errText(err)}`, true);
  }
  busy = false;
  if (!quiet) renderLive();
}

/** Status polling only redraws the home view, so typing elsewhere is never wiped. */
function renderLive() {
  paintStatus();
}

async function poll() {
  if (polling) return; // never stack polls if the backend is slow
  polling = true;
  try {
    runtime = { ...runtime, ...(await call<RuntimeStatus>("get_runtime_status", undefined, 8000)) };
    pollFailures = 0;
    const keyAt = runtime.keyNeededAt ?? 0;
    if (seenKeyAt === null) seenKeyAt = keyAt;
    else if (keyAt > seenKeyAt) {
      seenKeyAt = keyAt;
      if (!settings.henrikConfigured) openKeyModal(runtime.lastEvent.split(" ")[0] || "stats");
    }
  } catch (err) {
    pollFailures += 1;
    if (pollFailures === 3) setFlash(errText(err), true);
    renderLive();
    return;
  } finally {
    polling = false;
  }
  // The new proxy is up within a second while the old Riot is still closing,
  // so give the restart a few seconds before trusting "riot + proxy" again.
  if (launching && runtime.riotLockfile && runtime.proxyActive !== false && Date.now() - launchStartedAt > 8000) {
    launching = false;
  }
  if (!runtime.riotLockfile) {
    userStopped = false;
    startFailures = 0;
  }
  if (
    riskOk &&
    autoTries === 0 &&
    !launching &&
    !busy &&
    !userStopped &&
    !runtime.valorantRunning &&
    (openedOutside() || !runtime.riotLockfile)
  ) {
    void autoLaunch();
  }
  // Seamless: attach whenever Riot is running, unless the user stopped it
  // or the bot crashed three times in a row.
  if (
    runtime.riotLockfile &&
    !openedOutside() &&
    !launching &&
    !runtime.attached &&
    !busy &&
    !userStopped &&
    riskOk &&
    startFailures < 3
  ) {
    void start();
  }
  renderLive();
}

const COMMANDS_KEY = "valorant-chat-commands";

async function loadCommands() {
  commandsError = "";
  if (!commands.length) {
    try {
      const cached = JSON.parse(localStorage.getItem(COMMANDS_KEY) || "[]");
      if (Array.isArray(cached) && cached.length) {
        commands = cached;
        render();
      }
    } catch {
      localStorage.removeItem(COMMANDS_KEY);
    }
  }
  try {
    const list = await call<ChatCommand[]>("list_commands", undefined, 20000);
    const fresh = Array.isArray(list) ? list.filter((c) => c && typeof c.name === "string") : [];
    const raw = JSON.stringify(fresh);
    if (raw !== JSON.stringify(commands)) {
      commands = fresh;
      localStorage.setItem(COMMANDS_KEY, raw);
    }
    if (!commands.length) commandsError = "empty list";
  } catch (err) {
    if (!commands.length) commandsError = errText(err);
  }
  render();
}

async function init() {
  // Anything unexpected shows in the top bar instead of silently breaking the window.
  window.addEventListener("error", (e) => setFlash(`error: ${errText(e.error ?? e.message)}`, true));
  window.addEventListener("unhandledrejection", (e) => setFlash(`error: ${errText(e.reason)}`, true));
  render();
  try {
    settings = { ...settings, ...(await call<DeskSettings>("get_settings")) };
  } catch (err) {
    setFlash(`settings: ${errText(err)}`, true);
  }
  await Promise.all([loadCommands(), poll()]);
  render();
  setInterval(() => void poll(), 2000);
}

void init();
