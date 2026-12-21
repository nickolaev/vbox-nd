const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const elements = new Map(), players = [], softwarePlayers = [], windowEvents = {};
function element(id) {
  if (!elements.has(id)) elements.set(id, {value:'', hidden:false, textContent:'', events:{},
    addEventListener(name, fn) { this.events[name] = fn; },
    append(...items){ (this.children ||= []).push(...items); }, replaceChildren(){ this.children = []; },
    pause(){}, load(){}, removeAttribute(){}, canPlayType(){ return ''; }});
  return elements.get(id);
}
const mpegts = {Events:{ERROR:'error'}, isSupported:()=>true, createPlayer(config) {
  const instance = {config, destroyed:false, on(name, fn){this[name] = fn;},
    attachMediaElement(video){this.video = video;}, load(){this.loaded = true;},
    play(){return Promise.resolve();}, destroy(){this.destroyed = true;}};
  players.push(instance); return instance;
}};
class AVPlayer {
  constructor(options){this.options=options; this.played=false; this.destroyed=false; softwarePlayers.push(this);}
  load(url, options){this.url=url; this.loadOptions=options; return new Promise(resolve => {this.resolve=resolve;});}
  play(){this.played=true; return Promise.resolve();}
  on(name, fn){this[name]=fn;}
  destroy(){this.destroyed=true; return this.destroyPromise;}
}
AVPlayer.IOLoader = {CustomIOLoader:class {}, FetchIOLoader:class {
  constructor(options){this.options=options; this.stops=0;}
  open(info, range){this.info=info; this.range=range; return new Promise(resolve => {this.resolveOpen=resolve;});}
  stop(){this.stops++; return Promise.resolve();}
}};
const window = {mpegts, AVPlayer, addEventListener(name, fn){windowEvents[name] = fn;}};
const context = vm.createContext({window, mpegts, AVPlayer, location:{hostname:'vbox'},
  document:{getElementById:element, createElement:()=>element(Symbol()), addEventListener(){}},
  fetch:()=>new Promise(()=>{}), setInterval(){}, confirm(){return false;}, console});
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), context);
const select = c => { context.channel = c; return vm.runInContext('selectChannel(channel)', context); };
const compatible = {frequency_khz:314000, service_id:2022, name:'Test', streams:[{type:27},{type:15}]};
context.catalogue = [compatible, {...compatible, service_id:2023, name:'Other', streams:[{type:99}]}];
vm.runInContext('channels = catalogue; render()', context);
assert.equal(element('result-count').textContent, '2 OF 2 CHANNELS');
assert.match(element('channels').children[0].children[1].children[1].textContent, /Browser ready/);
assert.doesNotMatch(element('channels').children[1].children[1].children[1].textContent, /Browser ready/);
element('browser-compatible').checked = true;
element('browser-compatible').events.change();
assert.equal(element('result-count').textContent, '1 OF 2 CHANNELS');
element('search').value = 'other';
element('search').events.input();
assert.equal(element('result-count').textContent, '0 OF 2 CHANNELS');
element('search').value = '';
async function run() {
await select(compatible);
assert.equal(players.length, 1);
assert.equal(players[0].config.url, '/browser/314000/2022');
assert.equal(players[0].loaded, true);
assert.equal(element('stop-playback').hidden, false);
await select({...compatible, streams:[{type:99}]});
assert.equal(players[0].destroyed, true);
assert.equal(players.length, 1);
assert.match(element('playback-note').textContent, /decoder/i);
await select(compatible);
element('stop-playback').events.click();
assert.equal(players[1].destroyed, true);
await select(compatible);
windowEvents.pagehide();
assert.equal(players[2].destroyed, true);
await select(compatible);
players[3].error();
assert.equal(players[3].destroyed, true);
assert.match(element('playback-note').textContent, /failed/i);
await select({...compatible, streams:[{type:2},{type:3}]});
const loader = softwarePlayers[0].url;
assert.equal(loader.url, '/browser/314000/2022');
assert.equal(loader.ext, 'ts');
assert.equal(loader.fetcher.options.isLive, true);
const pendingOpen = loader.open();
assert.equal(loader.fetcher.info.url, '/browser/314000/2022');
assert.equal(loader.fetcher.range.from, 0);
assert.equal(loader.fetcher.range.to, -1);
assert.equal(softwarePlayers[0].loadOptions.ext, 'ts');
assert.equal(softwarePlayers[0].loadOptions.isLive, true);
assert.equal(softwarePlayers[0].options.enableWebCodecs, false);
let releaseDestroy; softwarePlayers[0].destroyPromise = new Promise(resolve => { releaseDestroy = resolve; });
element('stop-playback').events.click();
assert.equal(loader.fetcher.stops, 1, 'stop aborts pending request immediately');
assert.equal(softwarePlayers[0].destroyed, false, 'destroy waits for load');
loader.fetcher.resolveOpen(0);
assert.equal(await pendingOpen, -1, 'late open cannot revive stopped loader');
assert.equal(await loader.open(), -1, 'stop before open prevents request');
softwarePlayers[0].resolve();
await new Promise(resolve => setImmediate(resolve));
assert.equal(softwarePlayers[0].destroyed, true);
assert.equal(softwarePlayers[0].played, false, 'stale load must not start playback');
const stale = select({...compatible, streams:[{type:27},{type:3}]});
const latest = select(compatible);
await Promise.resolve();
assert.equal(softwarePlayers.length, 1, 'switch waits for pending destroy');
releaseDestroy();
await Promise.all([stale, latest]);
assert.equal(softwarePlayers.length, 1, 'stale switch must not construct player');
assert.equal(players.length, 5);
windowEvents.pagehide();
assert.equal(players[4].destroyed, true);
delete window.AVPlayer;
await select({...compatible, streams:[{type:2},{type:3}]});
assert.match(element('playback-note').textContent, /available decoders/i);
assert.equal(softwarePlayers.length, 1);
}
run().catch(e => { console.error(e); process.exitCode = 1; });
