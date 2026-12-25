"use strict";
class VBoxFastPlayer {
  static softwareServices = new Set();
  static supported(c) {
    return typeof VideoDecoder !== "undefined" && typeof EncodedVideoChunk !== "undefined" &&
      typeof VBoxMP2 !== "undefined" && typeof VBoxTSDemux !== "undefined" &&
      typeof (window.AudioContext || window.webkitAudioContext) !== "undefined" &&
      Array.isArray(c.streams) && c.streams.some(s => s.type === 27 && Number.isInteger(s.pid)) &&
      !c.streams.some(s => s.type === 15) && c.streams.some(s => (s.type === 3 || s.type === 4) && Number.isInteger(s.pid));
  }
  constructor(channel, canvas, timing, onError, onTiming) {
    this.canvas = canvas; this.ctx = canvas.getContext("2d"); this.timing = timing; this.onError = onError; this.onTiming = onTiming || (() => {});
    this.abort = new AbortController(); this.closed = false; this.frames = []; this.sources = new Set();
    this.videoQueue = []; this.videoBytes = 0; this.inFlight = 0;
    this.mp2 = new VBoxMP2(); this.anchor = null; this.nextAudio = null; this.startAudio = []; this.audioPts = null; this.lastAudioPts = null; this.pendingAudioPts = null;
    this.serviceKey = channel.frequency_khz != null && channel.service_id != null ? `${channel.frequency_khz}:${channel.service_id}` : null;
    this.software = this.serviceKey != null && VBoxFastPlayer.softwareServices.has(this.serviceKey); this.retryChunks = []; this.retryBytes = 0; this.decoder = this.makeDecoder();
    try { this.audio = new (window.AudioContext || window.webkitAudioContext)(); }
    catch (error) { this.decoder.close(); throw error; }
    // Called in the click handler, before any await, to unlock audio on iOS.
    this.audio.resume().catch(() => {});
    this.timeout = setTimeout(() => { if (this.timing.firstFrame == null || this.timing.firstSound == null || this.audio.state === "suspended") this.fail(); }, 12000);
    const video = channel.streams.find(s => s.type === 27);
    const audio = channel.streams.find(s => s.type === 3) || channel.streams.find(s => s.type === 4);
    this.demux = new VBoxTSDemux(video.pid, audio.pid,
      (data, pts) => { try { this.video(data, pts); } catch (_) { this.fail(); } },
      (data, pts) => { try { this.sound(data, pts); } catch (_) { this.fail(); } });
  }
  makeDecoder() {
    const decoder = new VideoDecoder({
      output: frame => { if (this.decoder === decoder) { this.inFlight = Math.max(0, this.inFlight - 1); this.output(frame); } else frame.close(); },
      error: () => { if (this.decoder === decoder) this.decoderError(); }
    });
    decoder.ondequeue = () => { if (this.decoder === decoder) this.pumpVideo(); };
    return decoder;
  }
  decoderError() {
    if (this.closed) return;
    if (this.software || this.timing.firstFrame != null) { this.fail(); return; }
    this.software = true; this.configured = false; this.anchor = null; this.nextAudio = null;
    this.timing.firstSound = null; this.startupReady = false;
    clearTimeout(this.timer); this.timer = null; for (const frame of this.frames) frame.close(); this.frames = [];
    for (const source of this.sources) { try { source.stop(); } catch (_) {} }
    this.sources.clear(); this.mp2 = new VBoxMP2(); this.pendingAudioPts = null;
    const chunks = this.retryChunks; this.retryChunks = []; this.retryBytes = 0;
    this.videoQueue = []; this.videoBytes = 0; this.inFlight = 0;
    try {
      this.decoder = this.makeDecoder();
      for (const chunk of chunks) this.video(chunk.data, chunk.pts);
    } catch (_) { this.fail(); }
  }
  start(url) {
    this.run(url).catch(() => { if (!this.closed) this.fail("connection"); });
  }
  async run(url) {
    const response = await fetch(url, {cache:"no-store", signal:this.abort.signal});
    if (!response.ok || !response.body) { this.fail(response.status === 503 ? "busy" : "connection"); return; }
    const reader = response.body.getReader(); this.reader = reader;
    if (this.closed) { await reader.cancel(); return; }
    while (!this.closed) {
      const {value, done} = await reader.read(); if (done) throw new Error("stream ended");
      if (this.timing.firstData == null) this.timing.firstData = performance.now();
      for (let offset = 0; offset < value.length && !this.closed; offset += 188 * 32) {
        while (!this.closed && (this.videoBytes > 8 * 1024 * 1024 || this.videoQueue.length > 75 ||
          (this.videoQueue.length > 1 && this.videoQueue[this.videoQueue.length - 1].pts - this.videoQueue[0].pts > 2000000) ||
          this.audioBackpressure())) {
          this.pumpVideo();
          await new Promise(resolve => setTimeout(resolve, 20));
        }
        if (!this.closed) this.demux.push(value.subarray(offset, offset + 188 * 32));
      }
    }
  }
  fail(reason = "decoder") { if (!this.closed) this.onError(reason); }
  audioBackpressure() {
    if (this.nextAudio === null || this.nextAudio <= this.audio.currentTime + 1.5) return false;
    // Prioritized startup may place several seconds of audio before video.
    // Let video catch up to that audio, while bounding any audio-only stream.
    return this.nextAudio > this.audio.currentTime + 5 ||
      (this.latestVideoPts != null && this.time(this.latestVideoPts) >= this.nextAudio - 1.5);
  }
  video(data, pts) {
    let key = false, hasPicture = false, hasSps = false, hasPps = false;
    const starts = [];
    for (let i = 0; i + 4 < data.length; i++) {
      if (!data[i] && !data[i+1] && data[i+2] === 1) starts.push(i);
    }
    for (let i = 0; i < starts.length; i++) {
      const pos = starts[i], type = data[pos+3] & 31;
      const nal = data.slice(pos, i + 1 < starts.length ? starts[i+1] : data.length);
      if (type === 7 && nal.length >= 7) { this.sps = nal; hasSps = true; }
      if (type === 8) { this.pps = nal; hasPps = true; }
      if (type >= 1 && type <= 5) hasPicture = true;
      if (type === 5) key = true;
    }
    if (!hasPicture) return;
    if (!this.configured) {
      if (!key || !this.sps || !this.pps) return;
      const codec = "avc1." + Array.from(this.sps.subarray(4, 7), b => b.toString(16).padStart(2, "0")).join("");
      this.decoder.configure({codec, optimizeForLatency:true, ...(this.software ? {hardwareAcceleration:"prefer-software"} : {})}); this.configured = true;
      this.startPts = pts;
    }
    if (key && (!hasSps || !hasPps)) {
      const prefix = [!hasSps && this.sps, !hasPps && this.pps].filter(Boolean);
      if (prefix.length) {
        const joined = new Uint8Array(prefix.reduce((n, p) => n + p.length, data.length));
        let at = 0; for (const p of prefix) { joined.set(p, at); at += p.length; }
        joined.set(data, at); data = joined;
      }
    }
    if (!this.software && this.timing.firstFrame == null && this.retryChunks.length < 60 && this.retryBytes + data.length <= 4 * 1024 * 1024) {
      this.retryChunks.push({data:data.slice(), pts}); this.retryBytes += data.length;
    }
    this.latestVideoPts = pts;
    this.videoQueue.push({data, pts, key}); this.videoBytes += data.length;
    this.pumpVideo();
  }
  pumpVideo() {
    if (this.closed || !this.configured || this.pumping) return;
    this.pumping = true;
    try {
      while (this.videoQueue.length && this.frames.length + this.inFlight < 16 && this.decoder.decodeQueueSize < 8) {
        const item = this.videoQueue.shift(); this.videoBytes -= item.data.length;
        this.inFlight++;
        this.decoder.decode(new EncodedVideoChunk({type:item.key ? "key" : "delta", timestamp:Math.round(item.pts), data:item.data}));
      }
    } catch (_) { this.fail(); }
    finally { this.pumping = false; }
  }
  time(pts) {
    if (!this.anchor) {
      this.anchor = {pts, audio:this.audio.currentTime + 0.016};
    }
    return this.anchor.audio + (pts - this.anchor.pts) / 1000000;
  }
  output(frame) {
    if (this.closed) return frame.close();
    this.frames.push(frame); this.frames.sort((a,b) => a.timestamp - b.timestamp);
    while (this.frames.length > 30) this.frames.shift().close();
    if (!this.anchor) this.startPlayback();
    if (this.anchor && !this.timer) this.present();
    this.pumpVideo();
  }
  present() {
    this.timer = null;
    if (this.closed || !this.anchor || !this.frames.length) return;
    const frame = this.frames[0], delay = (this.time(frame.timestamp) - this.audio.currentTime) * 1000;
    if (delay > 0) { this.timer = setTimeout(() => this.present(), Math.min(delay, 100)); return; }
    this.frames.shift();
    if (delay > -250) this.draw(frame);
    frame.close(); this.pumpVideo(); this.present();
  }
  draw(frame) {
    if (this.canvas.width !== frame.displayWidth) this.canvas.width = frame.displayWidth;
    if (this.canvas.height !== frame.displayHeight) this.canvas.height = frame.displayHeight;
    this.ctx.drawImage(frame, 0, 0);
    if (this.timing.firstFrame == null) {
      this.timing.firstFrame = performance.now(); this.retryChunks = []; this.retryBytes = 0; this.startAudio = [];
      if (this.software && this.serviceKey != null) VBoxFastPlayer.softwareServices.add(this.serviceKey);
      this.onTiming();
    }
  }
  startPlayback() {
    if (this.anchor || !this.frames.length || !this.startAudio.length) return;
    const picturePts = this.frames[0].timestamp;
    // Drop audio before the first decodable picture, including partial frames.
    while (this.startAudio.length && this.startAudio[0].pts + this.startAudio[0].duration * 1000000 <= picturePts)
      this.startAudio.shift();
    if (!this.startAudio.length) return;
    // If audio begins later, advance decoded pictures until their timelines meet.
    if (this.startAudio[0].pts > picturePts + 40000) {
      this.frames.shift().close();
      this.pumpVideo();
      if (this.frames.length) this.startPlayback();
      return;
    }
    if (!this.startupReady) {
      if (!this.timer) this.timer = setTimeout(() => {
        this.timer = null; this.startupReady = true; this.startPlayback();
      }, 50);
      return;
    }
    this.time(picturePts);
    const pending = this.startAudio.slice();
    // Schedule sound first, then present picture on the same clock.
    for (const item of pending) this.scheduleAudio(item.frame, item.pts, picturePts);
    this.pumpVideo();
    if (!this.timer) this.present();
  }
  sound(data, pts) {
    const pending = this.mp2.pending;
    const splitFrame = pending && pending.length && pending[0] === 0xff && this.audioPts != null;
    if (pts != null && pts === this.lastAudioPts && this.audioPts != null) pts = null;
    else if (pts != null) this.lastAudioPts = pts;
    if (splitFrame && pts != null) this.pendingAudioPts = pts;
    const frames = this.mp2.push(data);
    let framePts = splitFrame || pts == null ? this.audioPts : pts;
    if (framePts == null) return;
    for (const frame of frames) {
      const duration = frame.channels[0].length / frame.sampleRate;
      if (!this.anchor || this.timing.firstFrame == null) {
        if (this.startPts == null || framePts + duration * 1000000 > this.startPts)
          this.startAudio.push({frame, pts:framePts, duration});
        while (this.startAudio.length > 200) this.startAudio.shift();
      }
      if (this.anchor) this.scheduleAudio(frame, framePts);
      framePts += duration * 1000000;
      if (splitFrame && this.pendingAudioPts != null) {
        framePts = this.pendingAudioPts; this.pendingAudioPts = null;
      }
    }
    this.audioPts = framePts;
    if (!this.anchor) this.startPlayback();
  }
  scheduleAudio(frame, pts, minimumPts = -Infinity) {
    const skip = Math.min(frame.channels[0].length, Math.max(0, Math.ceil((minimumPts - pts) * frame.sampleRate / 1000000)));
    if (skip === frame.channels[0].length) return;
    pts += skip / frame.sampleRate * 1000000;
    const atPts = this.time(pts);
    const jump = this.nextAudio !== null && atPts - this.nextAudio > 3;
    if (this.nextAudio === null || Math.abs(this.nextAudio - atPts) > 0.25) this.nextAudio = atPts;
    // A large forward timestamp discontinuity must not stall reads forever.
    // A continuous cached audio burst is not a timestamp discontinuity.
    if (jump && this.nextAudio > this.audio.currentTime + 3) {
      const shift = this.nextAudio - this.audio.currentTime - 0.15;
      this.anchor.audio -= shift; this.nextAudio -= shift;
      for (const source of this.sources) { try { source.stop(); } catch (_) {} }
      this.sources.clear();
    }
    // If decoding cannot keep up, move the common clock forward instead of
    // discarding every later audio frame. Video uses the same adjusted clock.
    if (this.nextAudio < this.audio.currentTime) {
      const shift = this.audio.currentTime + 0.016 - this.nextAudio;
      this.anchor.audio += shift; this.nextAudio += shift;
    }
    {
      const duration = (frame.channels[0].length - skip) / frame.sampleRate;
      const at = this.nextAudio; this.nextAudio += duration;
      if (at < this.audio.currentTime - 0.1) return;
      const buffer = this.audio.createBuffer(frame.channels.length, frame.channels[0].length - skip, frame.sampleRate);
      frame.channels.forEach((channel, i) => buffer.copyToChannel(channel.subarray(skip), i));
      const source = this.audio.createBufferSource(); source.buffer = buffer; source.connect(this.audio.destination);
      this.sources.add(source); source.onended = () => this.sources.delete(source);
      source.start(Math.max(at, this.audio.currentTime));
      if (this.timing.firstSound == null) { this.timing.firstSound = performance.now() + Math.max(0, at - this.audio.currentTime) * 1000; this.onTiming(); }
    }
  }
  destroy() {
    if (this.closed) return; this.closed = true; this.abort.abort();
    if (this.reader) this.reader.cancel().catch(() => {});
    clearTimeout(this.timer); clearTimeout(this.timeout); for (const f of this.frames) f.close();
    this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height); this.frames = [];
    this.videoQueue = []; this.videoBytes = 0; this.startAudio = [];
    for (const source of this.sources) { try { source.stop(); } catch (_) {} }
    this.sources.clear(); if (this.decoder.state !== "closed") this.decoder.close();
    this.audio.close().catch(() => {});
  }
}
globalThis.VBoxFastPlayer = VBoxFastPlayer;
