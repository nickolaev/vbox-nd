"use strict";
let player = null, softwarePlayer = null, fastPlayer = null, playbackGeneration = 0;
let cleanup = Promise.resolve();
let softwareLoader = null, softwareOperation = Promise.resolve();
const browserCompatible = c => Array.isArray(c.streams) && ((window.VBoxFastPlayer && VBoxFastPlayer.supported(c)) || ((c.streams.some(s => s.type === 27) && c.streams.some(s => s.type === 15) && window.mpegts && mpegts.isSupported()) || (window.AVPlayer && c.streams.some(s => [2,27].includes(s.type)) && c.streams.some(s => [3,4,15].includes(s.type)))));
function stopPlayback(message = "Playback stopped.") {
  playbackGeneration++;
  if (fastPlayer) { const old = fastPlayer; fastPlayer = null; old.destroy(); }
  $("fast-video").hidden = true;
  if (player) {
    // Drop ownership before destroy, which can synchronously report errors.
    const old = player;
    player = null;
    old.destroy();
  }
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
  return cleanup;
}
async function playChannel(c, key, legacy = false) {
  const video = $("video"), generation = playbackGeneration;
  $("playback-note").textContent = "Switching channels…";
  // Construct before the first await so AudioContext is unlocked by the tap.
  let fast = null;
  if (!legacy && window.VBoxFastPlayer && VBoxFastPlayer.supported(c)) {
    try {
      fast = new VBoxFastPlayer(c, $("fast-video"), window.vboxPlaybackTiming, reason => {
        if (fastPlayer !== fast) return;
        if (reason === "busy") { stopPlayback("The tuner is busy. Stop streaming or wait for the scan to finish."); return; }
        if (reason === "connection") { stopPlayback("Could not connect to the live stream."); return; }
        stopPlayback();
        playChannel(c, key, true);
      }, () => {
        const t = window.vboxPlaybackTiming;
        if (fastPlayer === fast && t.firstFrame != null && t.firstSound != null)
          $("playback-note").textContent = `Live · Picture ${Math.round(t.firstFrame - t.tap)} ms · Audio scheduled ${Math.round(t.firstSound - t.tap)} ms`;
      });
      fastPlayer = fast;
    } catch (_) { fast = null; }
  }
  await cleanup;
  if (generation !== playbackGeneration) return;
  if (fast && fastPlayer === fast) {
    video.hidden = true; $("fast-video").hidden = false;
    $("stop-playback").hidden = false; $("playback-note").textContent = "Starting live playback…";
    fast.start(`/stream/${key}?fast=1`);
  } else if (!browserCompatible(c) || (legacy && !window.AVPlayer && !(c.streams.some(s => s.type === 15) && window.mpegts && mpegts.isSupported()))) {
    $("playback-note").textContent = "This browser cannot play this channel with the available decoders.";
  } else if (c.streams.some(s => s.type === 27) && c.streams.some(s => s.type === 15) && window.mpegts && mpegts.isSupported()) {
    try {
      const current = mpegts.createPlayer({type:"mpegts", isLive:true, url:`/browser/${key}`});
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
      const loader = new AbortableLoader(`/browser/${key}`);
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
}
