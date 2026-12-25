/* Browser driver for benchmark_player.py. Uses Node's built-in WebSocket. */
'use strict';
const [port, url] = process.argv.slice(2);
const sampleMode = Boolean(process.env.VBOX_BENCH_SAMPLE);
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
(async () => {
  const targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
  const ws = new WebSocket(targets.find(t => t.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
  let id = 0; const pending = new Map();
  ws.onmessage = ({data}) => { const m = JSON.parse(data); if (!m.id) return; const p = pending.get(m.id); if (!p) return; pending.delete(m.id); m.error ? p.reject(Error(JSON.stringify(m.error))) : p.resolve(m.result); };
  const send = (method, params = {}) => new Promise((resolve, reject) => { const n = ++id; pending.set(n, {resolve, reject}); ws.send(JSON.stringify({id:n, method, params})); });
  const evaluate = async expression => { const r = await send('Runtime.evaluate', {expression, awaitPromise:true, returnByValue:true}); if (r.exceptionDetails) throw Error(JSON.stringify(r.exceptionDetails)); return r.result.value; };
  await send('Page.enable');
  // Record actual non-silent PCM passed to Web Audio, scoped to each click.
  await send('Page.addScriptToEvaluateOnNewDocument', {source:`(() => {
    window.benchmarkAudio = []; window.benchmarkAudioDuration = 0; window.benchmarkDecoder = {outputs:0, errors:[], config:null, timestamps:[]};
    window.benchmarkDraws = {count:0, last:0, events:[]};
    const originalDraw = CanvasRenderingContext2D.prototype.drawImage;
    CanvasRenderingContext2D.prototype.drawImage = function(image, ...args) {
      const result = originalDraw.call(this, image, ...args);
      if (typeof VideoFrame !== 'undefined' && image instanceof VideoFrame) {
        const at=performance.now(); window.benchmarkDraws.count++; window.benchmarkDraws.last=at; window.benchmarkDraws.lastPts=image.timestamp; if (window.benchmarkDraws.firstPts === undefined) window.benchmarkDraws.firstPts=image.timestamp;
        try { const p=[...this.getImageData(Math.floor(this.canvas.width/2),Math.floor(this.canvas.height/2),1,1).data]; window.benchmarkDraws.events.push({at,pixel:p}); } catch (_) {}
      }
      return result;
    };
    const NativeDecoder = window.VideoDecoder;
    if (NativeDecoder) window.VideoDecoder = class extends NativeDecoder {
      constructor(init) { super({output:f => { window.benchmarkDecoder.outputs++; if (window.benchmarkDecoder.timestamps.length < 5) window.benchmarkDecoder.timestamps.push(f.timestamp); init.output(f); }, error:e => { window.benchmarkDecoder.errors.push(String(e)); init.error(e); }}); }
      configure(config) { if (${Boolean(process.env.VBOX_BENCH_SOFTWARE)}) config = {...config, hardwareAcceleration:'prefer-software'}; window.benchmarkDecoder.config = config; try { return super.configure(config); } catch (e) { window.benchmarkDecoder.errors.push(String(e)); throw e; } }
    };
    const original = AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start = function(...args) {
      if (this.buffer) {
        window.benchmarkAudioDuration += this.buffer.duration;
        const a = this.buffer.getChannelData(0); let power = 0, crossings = 0;
        for (let i=1;i<a.length;i++) { power += a[i]*a[i]; if ((a[i-1]<0)!=(a[i]<0)) crossings++; }
        if (power / a.length > 1e-7) window.benchmarkAudio.push({at:performance.now(), scheduledAt:performance.now()+Math.max(0,(args[0] || 0)-this.context.currentTime)*1000, hz:crossings*this.buffer.sampleRate/(2*a.length), rms:Math.sqrt(power/a.length)});
      }
      return original.apply(this,args);
    };
  })();`});
  await send('Page.navigate', {url});
  for (let i=0;i<100;i++) { if (await evaluate("document.querySelectorAll('.channel').length === 2")) break; await sleep(100); }
  async function switchTo(index, timeout = 12000, rapid = false) {
    await evaluate(`window.benchmarkAudio=[]; window.benchmarkDraws.events=[]; ${rapid ? "document.querySelectorAll('.channel')[0].click();" : ""} document.querySelectorAll('.channel')[${index}].click()`);
    const started = Date.now(); let observation;
    do {
      observation = await evaluate(`(() => {
        const t=window.vboxPlaybackTiming || null;
        const elements=[...document.querySelectorAll('#software-video canvas, #watch canvas, #video')];
        let pixel=null;
        for (const e of elements) { try { if (e.hidden || !e.getBoundingClientRect().width) continue; const c=document.createElement('canvas'); c.width=1;c.height=1; const ctx=c.getContext('2d');ctx.drawImage(e,0,0,1,1);pixel=[...ctx.getImageData(0,0,1,1).data]; if (pixel[3]) break; } catch (_) {} }
        return {timing:t, pixel, decoder:window.benchmarkDecoder, draws:window.benchmarkDraws.events, audio:window.benchmarkAudio, note:document.querySelector('#playback-note').textContent};
      })()`);
      const p=observation.pixel, target=p && (sampleMode && index===0 ? p[0]+p[1]+p[2]>15 : index===0 ? p[0]>100 && p[0]>p[2]*2 : p[2]>100 && p[2]>p[0]*2);
      const t=observation.timing;
      const matchAudio=observation.audio.find(a => a.at >= t?.tap && (sampleMode && index===0 || Math.abs(a.hz-(index===0 ? 440 : 880)) < 120));
      const matchDraw=observation.draws.find(d => d.at >= t?.tap && (sampleMode && index===0 ? d.pixel[0]+d.pixel[1]+d.pixel[2]>15 : index===0 ? d.pixel[0]>100 && d.pixel[0]>d.pixel[2]*2 : d.pixel[2]>100 && d.pixel[2]>d.pixel[0]*2));
      if (target && matchAudio && matchDraw && t && Number.isFinite(t.tap) && Number.isFinite(t.firstFrame) && Number.isFinite(t.firstSound) && t.firstFrame >= t.tap && t.firstSound >= t.tap && await evaluate('performance.now()') >= matchAudio.scheduledAt) return {...observation, matchAudio, matchDraw};
      await sleep(40);
    } while (Date.now()-started < timeout);
    throw Error(`Switch ${index} timed out: ${JSON.stringify(observation)}`);
  }
  const cold=await switchTo(0);
  if (sampleMode) {
    console.log('real sample start '+JSON.stringify({timing:cold.timing, matchDraw:cold.matchDraw, matchAudio:cold.matchAudio, decoder:cold.decoder}));
    const baseline = await evaluate('({frames:window.benchmarkDecoder.outputs, draws:window.benchmarkDraws.count, pts:window.benchmarkDraws.lastPts, audio:window.benchmarkAudio.length, duration:window.benchmarkAudioDuration})');
    await sleep(15000);
    const later = await evaluate(`(() => ({frames:window.benchmarkDecoder.outputs, draws:window.benchmarkDraws.count, lastDraw:window.benchmarkDraws.last, pts:window.benchmarkDraws.lastPts, audio:window.benchmarkAudio.length, duration:window.benchmarkAudioDuration,
      lastAudio:window.benchmarkAudio.at(-1), now:performance.now(), note:document.querySelector('#playback-note').textContent}))()`);
    console.log('real sample after 15s '+JSON.stringify({baseline,later,delta:{draws:later.draws-baseline.draws, ptsSeconds:(later.pts-baseline.pts)/1e6, audioSeconds:later.duration-baseline.duration}}));
    if (later.frames <= baseline.frames + 5 || later.draws - baseline.draws < 300 || (later.pts-baseline.pts)/1e6 < 13.5 || later.duration-baseline.duration < 13.5 || later.now-later.lastDraw > 1500 || later.audio <= baseline.audio + 5 || !later.lastAudio || later.now-later.lastAudio.at > 1500) throw Error('Playback did not continue for 15 seconds');
    for (const index of [1,0,1,0]) {
      const switched=await switchTo(index); const t=switched.timing;
      console.log('real/synthetic switch '+JSON.stringify({channel:index+1, data:t.firstData-t.tap, frame:switched.matchDraw.at-t.tap, sound:switched.matchAudio.scheduledAt-t.tap, matched:Math.max(switched.matchDraw.at,switched.matchAudio.scheduledAt)-t.tap}));
    }
    ws.close(); return;
  }
  console.log('cold start '+JSON.stringify(cold.timing));
  const results=[];
  for (let i=0;i<10;i++) {
    const index=(i+1)%2;
    const r=await switchTo(index); const t=r.timing;
    const row={channel:index+1, data:t.firstData-t.tap, frame:r.matchDraw.at-t.tap, sound:r.matchAudio.scheduledAt-t.tap, matched:Math.max(r.matchDraw.at,r.matchAudio.scheduledAt)-t.tap, pixel:r.pixel, audio:r.audio[r.audio.length-1]};
    results.push(row); console.log(JSON.stringify(row));
  }
  // Cancel an in-flight switch immediately, then require the final program's pixels and telemetry.
  const final=await switchTo(1, 12000, true); await sleep(1000);
  const stale=await evaluate(`(() => ({draws:window.benchmarkDraws.events, audio:window.benchmarkAudio}))()`);
  if (stale.draws.some(d => d.at >= final.timing.tap && d.pixel[0]>100 && d.pixel[0]>d.pixel[2]*2) || stale.audio.some(a => a.at >= final.timing.tap && Math.abs(a.hz-440)<120)) throw Error('Cancelled channel produced a late draw or audio buffer');
  console.log('cancellation '+JSON.stringify({timing:final.timing, matchDraw:final.matchDraw, matchAudio:final.matchAudio}));
  for (const key of ['data','frame','sound','matched']) { const a=results.map(r=>r[key]).filter(Number.isFinite).sort((a,b)=>a-b); console.log(`${key}: n=${a.length} min=${a[0]?.toFixed(1)} median=${((a[(a.length-1)>>1]+a[a.length>>1])/2).toFixed(1)} p90=${a[Math.ceil(a.length*.9)-1]?.toFixed(1)} max=${a[a.length-1]?.toFixed(1)} ms`); }
  ws.close();
})().catch(e => { console.error(e.stack); process.exit(1); });
