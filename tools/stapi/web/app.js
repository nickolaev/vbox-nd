"use strict";
const $ = id => document.getElementById(id);
let channels = [], selected = "", scanning = false, udpActive = false;
const human = value => value == null ? "—" : String(value);
const local = location.hostname === "localhost" || location.hostname === "127.0.0.1";
const size = value => Number.isFinite(value) ? `${(value / 1073741824).toFixed(1)} GiB` : "—";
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
async function selectChannel(c) {
  window.vboxPlaybackTiming = {tap:performance.now(), firstData:null, firstFrame:null, firstSound:null};
  stopPlayback();
  selected = `${c.frequency_khz}/${c.service_id}`; const url = `/stream/${selected}`;
  $("watch-empty").hidden = true; $("watch").hidden = false; $("watch-name").textContent = c.name || `Channel ${c.service_id}`;
  $("watch-detail").textContent = `${c.frequency_khz / 1000} MHz · Service ${c.service_id}`; $("open-stream").href = url;
  render();
  if ($("no-autoplay").checked || udpActive) {
    $("playback-note").textContent = "Channel selected. Open the link or send it to VLC.";
    return;
  }
  await playChannel(c, selected);
}
async function request(path, options = {}) {
  const response = await fetch(path, {cache:"no-store", ...options});
  if (response.status === 401) {
    stopPlayback();
    location.replace("/");
    throw new Error("Please sign in again.");
  }
  return response;
}
async function update() {
  try {
    const [channelResponse, statusResponse] = await Promise.all([request("/channels.json"), request("/api/status")]);
    if (!channelResponse.ok || !statusResponse.ok) throw new Error("Device unavailable");
    const data = await channelResponse.json(), status = await statusResponse.json();
    channels = Array.isArray(data) ? data : []; scanning = Boolean(status.scan_running ?? status.scan?.running);
    $("connection").className = "connection"; $("connection").innerHTML = "<i></i> Connected"; $("device-status").textContent = "Online";
    $("scan-status").textContent = scanning ? "Scanning" : human(status.scan_status ?? status.scan?.status ?? status.scan);
    $("storage").textContent = size(status.disk_free_bytes);
    $("swap").textContent = size(status.swap_free_bytes);
    const busy = Boolean(status.tuner_busy);
    udpActive = Boolean(status.udp_active);
    $("udp-stop").hidden = !udpActive;
    $("udp-start").disabled = scanning;
    $("scan").disabled = scanning || busy;
    $("reboot").disabled = !local || scanning || busy;
    $("scan-access").textContent = scanning ? "Scanning can take around 30 minutes." :
      busy ? "Stop streaming before scanning." :
      local ? "Scanning occupies the tuner." :
      `To restart, run ssh -L 8081:127.0.0.1:8080 admin@${location.hostname} and open https://localhost:8081.`;
    render();
  } catch (_) { $("connection").className = "connection offline"; $("connection").innerHTML = "<i></i> Disconnected"; $("device-status").textContent = "Unavailable"; $("scan-status").textContent = "—"; $("storage").textContent = "—"; $("swap").textContent = "—"; $("scan").disabled = true; $("reboot").disabled = true; }
}
async function action(path, label, payload = {}, message = $("action-message")) {
  message.textContent = `${label}…`;
  try {
    const response = await request(path, {
      method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(payload)
    });
    if (response.status === 503) throw new Error("The tuner is busy. Stop streaming or wait for the scan to finish.");
    if (!response.ok) throw new Error(`Request failed (${response.status})`);
    if (path === "/api/logout") {
      location.replace("/");
      return;
    }
    message.textContent = `${label} requested.`;
    await update();
  } catch (e) {
    message.textContent = e.message;
  }
}
function clearVlcPassword() {
  $("vlc-password").value = "";
  $("vlc-result").hidden = true;
  $("vlc-message").textContent = "";
}
$("vlc-create").addEventListener("click", async () => {
  clearVlcPassword();
  $("vlc-create").disabled = true;
  try {
    const response = await request("/api/vlc", {
      method:"POST", headers:{"Content-Type":"application/json"}, body:"{}"
    });
    if (!response.ok) throw new Error();
    const {password} = await response.json();
    if (!$("vlc-login").open) return;
    $("vlc-password").value = password;
    $("vlc-result").hidden = false;
    $("vlc-password").focus();
    $("vlc-password").select();
    $("vlc-message").textContent = "Copy the selected password into VLC.";
  } catch (_) {
    $("vlc-message").textContent = "Could not create a VLC password. Try again.";
  } finally {
    $("vlc-create").disabled = false;
  }
});
$("vlc-hide").addEventListener("click", () => {
  clearVlcPassword();
  $("vlc-create").focus();
});
$("vlc-login").addEventListener("toggle", () => {
  if (!$("vlc-login").open) clearVlcPassword();
});
$("logout").addEventListener("click", () => {
  clearVlcPassword();
  stopPlayback();
  return action("/api/logout", "Sign out");
});
$("udp-port").addEventListener("input", () => {
  $("udp-url").textContent = `udp://@:${$("udp-port").value}`;
});
$("udp-start").addEventListener("click", async () => {
  const port = Number($("udp-port").value);
  if (!Number.isInteger(port) || port < 1024 || port > 65535) {
    $("udp-message").textContent = "Choose a UDP port from 1024 to 65535.";
    return;
  }
  const channel = selected;
  const stopped = stopPlayback();
  $("udp-start").disabled = true;
  try {
    await stopped;
    if (selected === channel) await action("/api/udp", "UDP stream", {channel, port}, $("udp-message"));
  } finally {
    $("udp-start").disabled = scanning;
  }
});
$("udp-stop").addEventListener("click", () => action("/api/udp/stop", "Stop UDP", {}, $("udp-message")));
$("search").addEventListener("input", render);
$("browser-compatible").addEventListener("change", render);
$("stop-playback").addEventListener("click", () => stopPlayback());
window.addEventListener("pagehide", () => {
  $("vlc-login").open = false;
  clearVlcPassword();
  stopPlayback();
});
$("scan").addEventListener("click", () => action("/api/scan", "Channel scan"));
$("reboot").addEventListener("click", () => {
  if (local && confirm("Restart the VBox? Playback and device access will be interrupted until it returns.")) {
    action("/api/reboot", "Restart", {confirm:"reboot"});
  }
});
document.addEventListener("keydown", e => { if (e.key === "/" && !["INPUT", "TEXTAREA"].includes(document.activeElement.tagName)) { e.preventDefault(); $("search").focus(); } });
update(); setInterval(update, 10000);
