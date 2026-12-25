"use strict";
// Selected-service MPEG-TS to PES. PTS values are unwrapped on a shared clock.
class VBoxTSDemux {
  constructor(videoPid, audioPid, onVideo, onAudio) {
    this.videoPid = videoPid; this.audioPid = audioPid;
    this.onVideo = onVideo; this.onAudio = onAudio;
    this.pending = new Uint8Array(0); this.pes = new Map(); this.groups = new Map();
    this.counters = new Map(); this.clock = null;
  }
  timestamp(p) {
    let t = (p[0] & 14) * 536870912 + p[1] * 4194304 + (p[2] & 254) * 16384 + p[3] * 128 + (p[4] >> 1);
    if (this.clock !== null) t += Math.round((this.clock - t) / 8589934592) * 8589934592;
    this.clock = t;
    return t * 1000000 / 90000;
  }
  drop(pid) { this.pes.delete(pid); this.groups.delete(pid); if (pid === this.audioPid) this.audioContinuation = false; }
  output(pid, nextPts) {
    const group = this.groups.get(pid); this.groups.delete(pid);
    if (!group || !group.parts.length) return;
    const n = group.parts.reduce((a, b) => a + b.length, 0);
    const data = new Uint8Array(n); let pos = 0;
    for (const p of group.parts) { data.set(p, pos); pos += p.length; }
    const starts = [0];
    if (pid === this.videoPid) {
      let auds = 0;
      for (let i = 0; i + 3 < n; i++) {
        if (data[i] === 0 && data[i + 1] === 0 && data[i + 2] === 1 && (data[i + 3] & 31) === 9) {
          if (++auds > 1) starts.push(i && data[i - 1] === 0 ? i - 1 : i);
        }
      }
    }
    // Only interpolate when the following PTS gives a plausible forward
    // interval. This assumes evenly spaced presentation order; B-frame PTS
    // reordering and variable frame rate cannot be reconstructed here.
    const delta = nextPts - group.pts;
    const count = starts.length;
    const usable = count === 1 || (delta > 0 && delta <= 1000000 && count <= 25);
    for (let j = 0; j < (usable ? count : 1); j++) {
      const end = j + 1 < count ? starts[j + 1] : n;
      if (end > starts[j]) (pid === this.videoPid ? this.onVideo : this.onAudio)(data.subarray(starts[j], end), group.pts == null ? null : group.pts + (count > 1 && usable ? delta * j / count : 0));
    }
  }
  // Parse as soon as the header arrives so normal PES-per-picture streams
  // are emitted at the next PES boundary, without another frame of latency.
  header(pid, state) {
    if (state.parsed) return true;
    const n = state.parts.reduce((a, b) => a + b.length, 0);
    if (n < 9) return false;
    const data = new Uint8Array(n); let pos = 0;
    for (const p of state.parts) { data.set(p, pos); pos += p.length; }
    const start = 9 + data[8], flags = (data[7] >> 6) & 3;
    if (data[0] || data[1] || data[2] !== 1 || (data[6] & 0xc0) !== 0x80 || flags === 1 || (flags && data[8] < (flags === 3 ? 10 : 5))) {
      this.drop(pid); return false;
    }
    if (n < start) return false;
    if (flags && ((data[9] & 0xf1) !== (flags === 3 ? 0x31 : 0x21) || !(data[11] & 1) || !(data[13] & 1))) {
      this.drop(pid); return false;
    }
    if (flags) {
      const pts = this.timestamp(data.subarray(9, 14));
      this.output(pid, pts);
      this.groups.set(pid, {pts, parts: [], size: 0});
    }
    const length = (data[4] << 8) | data[5];
    if (length && length < start - 6) { this.drop(pid); return false; }
    state.remaining = length ? length - (start - 6) : null;
    if (pid === this.audioPid && !flags && !this.groups.has(pid) && this.audioContinuation)
      this.groups.set(pid, {pts:null, parts:[], size:0});
    state.parsed = true; state.parts = [];
    this.append(pid, data.subarray(start), state);
    return true;
  }
  append(pid, bytes, state) {
    if (state.remaining !== null) {
      bytes = bytes.subarray(0, state.remaining);
      state.remaining -= bytes.length;
    }
    const group = this.groups.get(pid);
    if (!group || !bytes.length) return;
    group.size += bytes.length;
    if (group.size > 2 * 1024 * 1024) { this.drop(pid); return; }
    group.parts.push(bytes);
    if (pid === this.audioPid && state.remaining === 0) {
      this.output(pid); this.audioContinuation = true;
    }
  }
  push(chunk) {
    const data = new Uint8Array(this.pending.length + chunk.length);
    data.set(this.pending); data.set(chunk, this.pending.length);
    let i = 0;
    while (i + 188 <= data.length) {
      if (data[i] !== 0x47) { i++; continue; }
      const pid = ((data[i + 1] & 31) << 8) | data[i + 2], flags = data[i + 3];
      if (pid === this.videoPid || pid === this.audioPid) {
        if ((data[i + 1] & 128) || (flags & 0xc0)) { this.drop(pid); this.counters.delete(pid); i += 188; continue; }
        let off = i + 4; if (flags & 32) off += 1 + data[off];
        if (off > i + 188) { this.drop(pid); this.counters.delete(pid); i += 188; continue; }
        const discontinuity = (flags & 32) && data[i + 4] > 0 && (data[i + 5] & 128);
        if (discontinuity) { this.drop(pid); this.counters.delete(pid); }
        if (flags & 16 && off < i + 188) {
          const cc = flags & 15, previous = this.counters.get(pid);
          if (previous !== undefined && cc === previous) { i += 188; continue; }
          if (previous !== undefined && cc !== ((previous + 1) & 15)) this.drop(pid);
          this.counters.set(pid, cc);
          if (data[i + 1] & 64) {
            const old = this.pes.get(pid);
            if (old && !old.parsed) this.drop(pid);
            this.pes.set(pid, {parts: [], parsed: false});
          }
          const state = this.pes.get(pid);
          if (state) {
            const bytes = data.slice(off, i + 188);
            if (state.parsed) this.append(pid, bytes, state);
            else { state.parts.push(bytes); this.header(pid, state); }
          }
        }
      }
      i += 188;
    }
    this.pending = data.slice(i);
  }
}
globalThis.VBoxTSDemux = VBoxTSDemux;
