"use strict";
const $ = id => document.getElementById(id);
let channels = [], selected = "", scanning = false, player = null, softwarePlayer = null, playbackGeneration = 0;
let cleanup = Promise.resolve();
let softwareLoader = null, softwareOperation = Promise.resolve();
const human = value => value == null ? "—" : String(value);
const local = location.hostname === "localhost" || location.hostname === "127.0.0.1";
const size = value => Number.isFinite(value) ? `${(value / 1073741824).toFixed(1)} GiB` : "—";
const browserCompatible = c => Array.isArray(c.streams) && ((c.streams.some(s => s.type === 27) && c.streams.some(s => s.type === 15) && window.mpegts && mpegts.isSupported()) || (window.AVPlayer && c.streams.some(s => [2,27].includes(s.type)) && c.streams.some(s => [3,4,15].includes(s.type))));
function render() {
  const query = $("search").value.trim().toLocaleLowerCase();
  const visible = channels.filter(c => String(c.name || c.service_id).toLocaleLowerCase().includes(query) && (!$('browser-compatible').checked || browserCompatible(c)));
  $("channel-count").textContent = channels.length;
  $("result-count").textContent = `${visible.length} OF ${channels.length} CHANNELS`;
  const list = $("channels"); list.replaceChildren();
  if (!visible.length) { const p = document.createElement("p"); p.className = "empty"; p.textContent = scanning ? "Scanning for channels. This can take around 30 minutes." : channels.length ? "No channels match your search." : "No channels yet. Run a channel scan to get started."; list.append(p); return; }
  for (const c of visible) {
    const key = `${c.frequency_khz}/${c.service_id}`, name = String(c.name || `Channel ${c.service_id}`);
    const button = document.createElement("button"); button.type = "button"; button.className = "channel" + (key === selected ? " selected" : "");
    const logo = document.createElement("span"); logo.className = "channel-logo"; logo.textContent = name.trim().slice(0, 2).toLocaleUpperCase();
    const info = document.createElement("span"); info.className = "channel-info";
    const title = document.createElement("strong"); title.textContent = name;
    const detail = document.createElement("small"); detail.textContent = `${c.frequency_khz / 1000} MHz · Service ${c.service_id}${browserCompatible(c) ? " · Browser ready" : ""}`;
    const arrow = document.createElement("span"); arrow.className = "arrow"; arrow.textContent = "›"; info.append(title, detail); button.append(logo, info, arrow);
    button.addEventListener("click", () => selectChannel(c)); list.append(button);
  }
}
function stopPlayback(message = "Playback stopped.") {
  playbackGeneration++;
  if (player) { player.destroy(); player = null; }
  if (softwarePlayer) {
    const old = softwarePlayer; softwarePlayer = null;
    const loader = softwareLoader; softwareLoader = null;
    if (loader) loader.stop().catch(() => {});
    const operation = softwareOperation;
    cleanup = cleanup.then(() => operation.catch(() => {})).then(() => old.destroy()).catch(() => {});
  }
  $("software-video").hidden = true;
  $("video").hidden = false;
  const video = $("video"); video.pause(); video.removeAttribute("src"); video.load();
  $("stop-playback").hidden = true;
  $("playback-note").textContent = message;
}
async function selectChannel(c) {
  stopPlayback();
  selected = `${c.frequency_khz}/${c.service_id}`; const url = `/stream/${selected}`;
  $("watch-empty").hidden = true; $("watch").hidden = false; $("watch-name").textContent = c.name || `Channel ${c.service_id}`;
  $("watch-detail").textContent = `${c.frequency_khz / 1000} MHz · Service ${c.service_id}`; $("open-stream").href = url;
  const video = $("video"), generation = playbackGeneration;
  render();
  await cleanup;
  if (generation !== playbackGeneration) return;
  if (!browserCompatible(c)) {
    $("playback-note").textContent = "This browser cannot play this channel with the available decoders.";
  } else if (c.streams.some(s => s.type === 27) && c.streams.some(s => s.type === 15) && window.mpegts && mpegts.isSupported()) {
    try {
      const current = mpegts.createPlayer({type:"mpegts", isLive:true, url:`/browser/${selected}`});
      player = current;
      current.on(mpegts.Events.ERROR, () => { if (player === current) stopPlayback("Playback failed. The tuner may be busy or this stream may be unsupported."); });
      current.attachMediaElement(video); current.load();
      $("stop-playback").hidden = false; $("playback-note").textContent = "Starting live playback…";
      current.play().then(() => { if (generation === playbackGeneration) $("playback-note").textContent = "Live playback"; }).catch(() => { if (generation === playbackGeneration) $("playback-note").textContent = "Press play to start."; });
    } catch (_) { stopPlayback("Could not start playback in this browser."); }
  } else if (window.AVPlayer) {
    video.hidden = true; $("software-video").hidden = false;
    $("stop-playback").hidden = false; $("playback-note").textContent = "Starting live playback…";
    const assets = {2:"mpeg2video", 27:"h264", 86017:"mp3", 86018:"aac"};
    try {
      class AbortableLoader extends AVPlayer.IOLoader.CustomIOLoader {
        constructor(url) { super(); this.url = url; this.stopped = false; this.fetcher = new AVPlayer.IOLoader.FetchIOLoader({isLive:true}); }
        get ext() { return "ts"; }
        async open() {
          if (this.stopped) return -1;
          const result = await this.fetcher.open({url:this.url}, {from:0,to:-1});
          if (this.stopped) { await this.fetcher.stop(); return -1; }
          return result;
        }
        read(buffer, options) { return this.fetcher.read(buffer, options); }
        seek(position, options) { return this.fetcher.seek(position, options); }
        size() { return this.fetcher.size(); }
        async stop() { this.stopped = true; await this.fetcher.stop(); }
      }
      const loader = new AbortableLoader(`/browser/${selected}`);
      const current = new AVPlayer({container:$("software-video"), enableWorker:false, enableWebCodecs:false, checkUseMSE:() => false,
        getWasm:(type, codec) => type === "decoder" ? `/avplayer/decode/${assets[codec]}.wasm` : type === "resampler" ? "/avplayer/resample/resample.wasm" : type === "stretchpitcher" ? "/avplayer/stretchpitch/stretchpitch.wasm" : ""});
      softwarePlayer = current; softwareLoader = loader;
      if (typeof current.on === "function") current.on("error", () => { if (softwarePlayer === current) stopPlayback("Playback failed. The tuner may be busy or this stream may be unsupported."); });
      softwareOperation = Promise.resolve(current.load(loader, {isLive:true, ext:"ts"})).then(result => {
        if (softwarePlayer !== current) return;
        if (typeof result === "number" && result < 0) throw new Error("Playback load failed");
        return current.play();
      }).then(result => { if (typeof result === "number" && result < 0) throw new Error("Playback failed"); if (generation === playbackGeneration) $("playback-note").textContent = "Live playback"; })
        .catch(() => { if (softwarePlayer === current) stopPlayback("Playback failed. The tuner may be busy or this stream may be unsupported."); });
    } catch (_) { stopPlayback("Could not start playback in this browser."); }
  } else { $("playback-note").textContent = "This browser does not support live MPEG-TS playback."; }
  render();
}
async function update() {
  try {
    const [channelResponse, statusResponse] = await Promise.all([fetch("/channels.json", {cache:"no-store"}), fetch("/api/status", {cache:"no-store"})]);
    if (!channelResponse.ok || !statusResponse.ok) throw new Error("Device unavailable");
    const data = await channelResponse.json(), status = await statusResponse.json();
    channels = Array.isArray(data) ? data : []; scanning = Boolean(status.scan_running ?? status.scan?.running);
    $("connection").className = "connection"; $("connection").innerHTML = "<i></i> Connected"; $("device-status").textContent = "Online";
    $("scan-status").textContent = scanning ? "Scanning" : human(status.scan_status ?? status.scan?.status ?? status.scan);
    $("storage").textContent = size(status.disk_free_bytes);
    $("swap").textContent = size(status.swap_free_bytes);
    $("scan").disabled = scanning || Boolean(status.tuner_busy) || !local;
    $("reboot").disabled = !local;
    $("scan-access").textContent = local ? (status.tuner_busy ? "A tuner is in use. Stop playback before scanning." : "Scanning occupies the tuners. Restarting interrupts streams and access.") : `To scan or restart, run ssh -L 8081:127.0.0.1:8080 admin@${location.hostname} and open http://localhost:8081.`;
    render();
  } catch (_) { $("connection").className = "connection offline"; $("connection").innerHTML = "<i></i> Disconnected"; $("device-status").textContent = "Unavailable"; $("scan-status").textContent = "—"; $("storage").textContent = "—"; $("swap").textContent = "—"; $("scan").disabled = true; $("reboot").disabled = true; }
}
async function action(path, label, payload = {}) {
  $("action-message").textContent = `${label}…`;
  try { const r = await fetch(path, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(payload)}); const body = await r.json().catch(() => ({})); if (!r.ok) throw new Error(body.error || `Request failed (${r.status})`); $("action-message").textContent = body.message || `${label} requested.`; await update(); }
  catch (e) { $("action-message").textContent = e.message; }
}
$("search").addEventListener("input", render);
$("browser-compatible").addEventListener("change", render);
$("stop-playback").addEventListener("click", () => stopPlayback());
window.addEventListener("pagehide", () => stopPlayback());
$("scan").addEventListener("click", () => action("/api/scan", "Starting scan"));
$("reboot").addEventListener("click", () => {
  if (local && confirm("Restart the VBox? Playback and device access will be interrupted until it returns.")) {
    action("/api/reboot", "Restart", {confirm:"reboot"});
  }
});
document.addEventListener("keydown", e => { if (e.key === "/" && !["INPUT", "TEXTAREA"].includes(document.activeElement.tagName)) { e.preventDefault(); $("search").focus(); } });
update(); setInterval(update, 10000);
