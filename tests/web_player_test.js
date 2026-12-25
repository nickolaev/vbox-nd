const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const elements = new Map(), players = [], softwarePlayers = [], windowEvents = {};
function element(id) {
  if (!elements.has(id)) elements.set(id, {value:'', hidden:false, textContent:'', events:{},
    addEventListener(name, fn) { this.events[name] = fn; },
    append(...items){ (this.children ||= []).push(...items); }, replaceChildren(){ this.children = []; },
    focus(){}, pause(){}, load(){}, removeAttribute(){}, canPlayType(){ return ''; }});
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
  fetch:()=>new Promise(()=>{}), performance:{now:()=>1}, setInterval(){}, confirm(){return false;}, console});
const web = require('node:path').dirname(process.argv[2]);
for (const name of ['player.js', 'app.js']) {
  vm.runInContext(fs.readFileSync(web + '/' + name, 'utf8'), context);
}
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
// Some decoders report an error synchronously during teardown.
await select(compatible);
const prior = players.at(-1);
prior.destroy = () => { prior.error(); prior.destroyed = true; };
await Promise.all([select(compatible), select({...compatible, service_id:2200})]);
assert.equal(prior.destroyed, true);
assert.equal(players.at(-1).config.url, '/browser/314000/2200');
assert.equal(players.length, 7);

const calls = [];
let status = 200, redirected = false, device = {};
context.location.replace = path => { assert.equal(path, '/'); redirected = true; };
context.fetch = async (path, opts) => {
  if (opts.method === 'POST') calls.push([path, JSON.parse(opts.body)]);
  return {status, ok:status < 400, json:async () => path === '/channels.json' ? [compatible] : device};
};
await vm.runInContext('update()', context);
assert.equal(element('scan').disabled, false);
assert.equal(element('reboot').disabled, true);
await element('scan').events.click();
assert.deepEqual(calls.pop(), ['/api/scan', {}]);
element('udp-port').value = '80';
await element('udp-start').events.click();
assert.equal(calls.length, 0);
assert.equal(players.at(-1).destroyed, false);
device = {udp_active:true, tuner_busy:true};
element('udp-port').value = '1234';
await element('udp-start').events.click();
assert.equal(players.at(-1).destroyed, true);
assert.deepEqual(calls.pop(), ['/api/udp', {channel:'314000/2200', port:1234}]);
assert.equal(element('udp-stop').hidden, false);
assert.equal(element('scan').disabled, true);
await select(compatible);
assert.equal(players.length, 7, 'active UDP suppresses browser autoplay');
device = {};
await element('udp-stop').events.click();
assert.equal(element('udp-stop').hidden, true);
assert.deepEqual(calls.pop(), ['/api/udp/stop', {}]);
status = 401;
await vm.runInContext('update()', context);
assert.equal(redirected, true);
redirected = false;
status = 200;
await element('logout').events.click();
assert.deepEqual(calls.pop(), ['/api/logout', {}]);
assert.equal(redirected, true);

// Fast playback is constructed in the tap stack and a newer tap destroys it
// immediately, even before the previous async selection resumes.
const fastPlayers = [];
class FakeFastPlayer {
  static supported(c) { return c.streams.some(s => s.type === 3); }
  constructor(c, canvas, timing, error, onTiming) { this.error=error; this.onTiming=onTiming; this.timing=timing; fastPlayers.push(this); }
  start(url) { this.url=url; }
  destroy() { this.destroyed=true; }
}
window.VBoxFastPlayer = context.VBoxFastPlayer = FakeFastPlayer;
const fastChannel = {...compatible, streams:[{type:27,pid:100},{type:3,pid:101}]};
const firstFast = select(fastChannel);
assert.equal(fastPlayers.length, 1, 'audio unlock setup happens synchronously');
const secondFast = select({...fastChannel, service_id:2201});
assert.equal(fastPlayers[0].destroyed, true);
await Promise.all([firstFast, secondFast]);
assert.equal(fastPlayers[0].url, undefined);
assert.equal(fastPlayers[1].url, '/stream/314000/2201?fast=1');
fastPlayers[1].timing.firstFrame = 11; fastPlayers[1].timing.firstSound = 16;
fastPlayers[1].onTiming();
assert.match(element('playback-note').textContent, /Picture 10 ms.*Audio scheduled 15 ms/);
element('stop-playback').events.click();
assert.equal(fastPlayers[1].destroyed, true);
delete window.VBoxFastPlayer; delete context.VBoxFastPlayer;

redirected = false;
const login = vm.createContext({document:context.document, location:context.location, fetch:context.fetch, TextEncoder});
vm.runInContext(fs.readFileSync(web + '/login.js', 'utf8'), login);
const submit = () => element('login').events.submit({preventDefault(){}});
element('change').hidden = true;
element('password').value = 'wrong';
status = 401;
await submit();
assert.deepEqual(calls.pop(), ['/api/login', {password:'wrong'}]);
assert.equal(element('password').value, '');
assert.match(element('login-error').textContent, /Incorrect/);
element('password').value = 'old';
status = 409;
await submit();
assert.deepEqual(calls.pop(), ['/api/login', {password:'old'}]);
assert.equal(element('change').hidden, false);
element('new-password').value = 'a new passphrase';
await submit();
assert.equal(calls.length, 0, 'must confirm new password');
element('confirmation').value = 'a new passphrase';
status = 200;
await submit();
assert.deepEqual(calls.pop(), ['/api/login', {password:'old', new_password:'a new passphrase'}]);
assert.equal(redirected, true);
}
run().catch(e => { console.error(e); process.exitCode = 1; });
