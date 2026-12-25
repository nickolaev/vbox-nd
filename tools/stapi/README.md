# DVB-C tuner service

The partitioned Debian image can include a tuner service that uses libraries,
modules and the cable frequency table extracted from the user-supplied VJ.2.66
or VJ.2.66.20 firmware. It runs with the matching stock kernel and does not start the vendor
application. The default stock image does not include this service. Generated
images contain vendor material and must not be redistributed without the
necessary rights.

Run `make debian-tuner` after `make debian-setup` and before building the
partitioned Debian image. The tuner is not included unless the cache contains
the compiled bridge. Use the same `DEBIAN_CACHE` setting for setup, tuner
build and image build. The file-backed Debian profile does not support this
bundle. Use a cache without the tuner bridge for that profile.

The launcher verifies the complete matching tuner file set before starting the
bridge. VJ.2.66.20 has a larger stream configuration and shared ring header;
the bridge selects its layout using the export added by that release. Both
versions use the same MPEG-TS draining and caching logic. Start/stop/close and
unregister run on the control thread, with separate timing in service logs.
An uncertain shutdown ends the SDK session instead of accepting another tune
on the same process. `make debian-tuner-test` tests both layouts and cancellation,
including occupied rings and outstanding mock producer callbacks. Physical
capture and boot tests of VJ.2.66.20 passed on one XTi 3452-21. A 30-minute
run recorded 12 transport continuity events on two programmes, with no ring
saturation or reader overruns.

## First login

Open `https://vbox:8080/` on an isolated network. Replace `vbox` with the
configured hostname. Port 8080 now requires TLS. Update existing bookmarks
and download a new playlist. The first boot generates a self-signed certificate
for the hostname and loopback. A browser will warn about the issuer, and
using a DHCP address can also produce a name mismatch. Verify the SHA-256
fingerprint using a trusted console or an already verified SSH connection
before entering a password.

```sh
sudo openssl x509 -in /var/lib/vbox-tv/gateway.pem -noout -fingerprint -sha256
```

Sign in as `admin`. If this is the first login on a fresh USB installation,
enter `admin` and choose a different password (12–128 UTF-8 bytes, no control
characters). Anyone who knows the initial password can claim the device
until that step is complete. If SSH already changed it, enter the new password.
The web interface and SSH share the Debian account. Debian's
[shadow expiry flag](https://manpages.debian.org/trixie/passwd/shadow.5.en.html)
drives the prompt and [passwd -k](https://manpages.debian.org/trixie/passwd/passwd.1.en.html)
performs the web change as the account owner. Later changes use `passwd` in SSH.

The browser receives an eight-hour Secure, HttpOnly, SameSite=Strict cookie.
Signing out stops playback for that session. Restarting the service or changing
the system password invalidates browser sessions. Five failed logins in one
minute throttle the client address. The gateway still runs with root privileges
for local account and tuner access. Keep it on a trusted LAN.

## Channels and playback

| Use case | How to play |
| --- | --- |
| Browser | Select a channel. Switching cancels the previous capture from this session, including while it is tuning. |
| VLC over HTTPS | On the same computer, open **Fast VLC login** and choose **Create VLC password**. Open the downloaded playlist or HTTPS stream link in VLC. Verify the certificate and enter `vlc` and the temporary password. |
| VLC over UDP | On the same computer, open `vlc udp://@:1234`. Select a channel and press **Send via UDP**. To switch, select another channel and press **Send via UDP** again. Use **Stop UDP stream** when done. |

HTTPS carries MPEG-TS over TCP. VLC sends HTTP Basic credentials on each
request. The playlist contains no credentials. The temporary password is a
random 256-bit value valid only for the playlist and original streams, from
the IP address that requested it. Avoid saving it in VLC. Creating another
one in the same web session replaces it. Signing out, session expiry, account
changes and gateway restarts revoke it. Active streams recheck it every five
seconds. **Hide** only clears the displayed value.

The existing `admin` login still works in VLC. It runs the system password
check for every channel, which takes longer on the SH4. Fast VLC login checks
the temporary credential and current account state without caching a verifier
of the admin password.

[UDP unicast](https://docs.videolan.me/vlc-user/desktop/3.0/en/advanced/streaming/stream_over_udp.html)
keeps the VLC listener open across switches. It sends up to seven TS packets
per datagram, without encryption or retransmission. The destination is always
the requesting IPv4 address, on a port from 1024 through 65535. Allow that port
through the receiving computer's firewall. Avoid proxies and SSH tunnels for
UDP, since the gateway sees the proxy or tunnel endpoint as the receiver.
Closing the tab leaves UDP running until stopped, signed out or expired.

The gateway reserves one tuner. Requests during a scan or from another viewer
while streaming receive HTTP 503. New requests from one browser session or one external
player address replace that viewer's stream. Check **Select without playing
in the browser** to avoid starting a browser stream before opening VLC.

### Channel switching

Live HTTPS and UDP playback share one `bridge live` process. The gateway
passes a fresh Unix socket for each channel. Closing the old socket cancels
capture even during a tune. The bridge stops and closes the old stream,
unregisters the tuner and waits for a new lock before delivering packets on
the new socket. This keeps buffered bytes from crossing between channels.

The vendor SDK takes about four to five seconds to shut down on the VBox.
The gateway keeps it initialized between switches and starts shutdown after
ten seconds without a viewer. A scan, restart or service shutdown also
closes the bridge and waits for the hardware lock to be released. The next
cold start includes the firmware checks and SDK initialization. Measure time
to the first transport packet separately from time to the first picture.
VLC may still need stream metadata, a decodable picture and playback buffering
after the tuner locks. UDP can keep one listening port
open while the logged-in browser changes the channel.

The service has a dedicated OpenSSL TLS configuration that prefers ChaCha20
for TLS 1.3 when the client supports it. The physical SH4 benchmark found
software ChaCha20-Poly1305 substantially faster than AES-GCM. The service
retains both AES-GCM suites, the existing TLS minimum version, certificate
verification and authentication.

On Linux, capture and streaming workers use a nice value of -10 without
changing scheduling policies. This gives ordinary-scheduler delivery threads
more CPU weight than SSH/sudo password verification; existing vendor real-time
thread policies remain intact. The HTTP/UDP worker restores its original
priority when its stream closes; the bridge inherits the capture priority
when it starts.
The gateway's main thread and web password-verification workers retain their
original priority. This does not change PAM, password hashes, TLS or
real-time scheduling. If raising priority is unavailable, the gateway logs
the failure and continues at its existing priority. SSH/sudo authentication
can take longer while capture and streaming consume the CPU; authentication
deadlines remain unchanged.

#### Experimental warm HTTPS programmes

The compiled bridge can keep selected programmes ready on one or both DVB-C
tuners. It filters packets in SH4 code, retains a bounded transport history,
and starts a new original-stream response with PAT, PMT, PCR and a recent MPEG-2 I-picture
or H.264 IDR access point. Each programme uses up to 8 MiB of packet history.
An access point older than 3.5 seconds, a continuity gap or an overwritten
buffer invalidates the cached start. Playback starts slightly behind the broadcast
live edge when replaying the cached access point.
An active stream continues through ordinary transport continuity gaps so the
decoder can recover. A new viewer waits for a fresh validated access point.

The feature is opt-in. An administrator can create
`/var/lib/vbox-tv/buffered-channels.json` with the selected catalogue keys
and restart the TV service. The following configuration was tested on the
physical VBox.

```json
[
  ["306000/2001", "306000/2002", "306000/2003", "306000/2006"],
  ["482000/2902", "482000/2903", "482000/2905", "482000/2906"]
]
```

Each inner list selects one multiplex and up to four MPEG-2 or AVC programmes.
The lists must use different multiplexes and each must fit the hardware
limit of 24 distinct PIDs. The tested groups use 15 and 17 PIDs, including
two HD programmes. Eight programme caches require up to 64 MiB of packet
history. Invalid or missing configuration keeps the normal
single-tuner mode. A rescan reloads the selection against the new catalogue.

The first HTTPS request for a selected programme starts the configured
captures. Subsequent requests can use their retained access points.
The browser's H.264/MP2 player requests `/stream/<frequency>/<service>?fast=1`.
For an authenticated browser and a selected, compatible buffered programme,
the gateway selects the newest valid retained access point at least two seconds
old, or the oldest available valid point if none is old enough. It retains up
to 16 completed access points and rejects points older than 3.5 seconds or
already evicted from packet history. Stale input, continuity gaps and PMT
changes invalidate cached joins. The fast snapshot is capped at 24,576 transport
packets (4,620,288 bytes). The gateway sends cached packets for the selected
MPEG audio PID first, then the remaining cached packets and ordinary transport.
The player uses their timestamps to align the first decodable picture and audio
on a shared clock, with a 16 ms initial scheduling lead. If audio arrives late,
it shifts the shared clock forward to avoid overlapping subsequent buffers.
The older starting point provides more playable audio but increases distance from
the live edge. Key age is not a measurement of glass-to-glass latency. Without
a compatible buffered cache, or when the query is ignored by an older gateway,
the player receives the ordinary stream. Legacy clients do not use the query. Unselected programmes,
legacy browser-normalized playback and UDP use the ordinary capture path. Leaving the warm groups or waiting for the normal idle
shutdown requires acquiring and filling the caches again. Authentication
and the single-viewer lease still apply. The mode uses one SDK process with
independently drained rings, and all tuner control operations occur on its
main thread.

Each buffered tuner uses 512 capture slots of 14 transport packets (2,632
payload bytes per slot). The two rings use approximately 2.6 MiB together.
The bridge alternates tuner order, consumes at most 16 slots per pass and
returns capacity to the producer in batches of eight. It polls immediately
if either ring has pending slots, or waits up to six milliseconds otherwise.
Steady-state output coalesces small writes for up to 16 milliseconds to
reduce TLS overhead. The extra replay history accommodates temporary
reader delays during HD startup. Capture statistics, continuity gaps and
reader backlog are logged when the bridge closes its captures. The ordinary
capture path retains its original slot size and count.

An installed-service stability test of the above selection captured 4.08 GB
across both tuners over approximately ten minutes. Three 150-second HD
playback sessions completed without interruption. All 120 warm VLC switches
produced a visible frame (265 ms median, 472 ms p95, 1,035 ms maximum).
Neither ring reached capacity and no programme reader overran its history.
The bridge recorded one continuity gap on service 2002; the other seven
programmes had zero gaps. Median device CPU utilization was 75.3%, with
at least 225 MiB of free RAM and no swap use during the test.

Rebuild the bridge with `make debian-tuner` using the image's Debian cache
when updating the gateway from a version that predates `bridge buffered`.
The new gateway and bridge need to be installed together for this mode.

## Scans and device controls

The first boot scans the firmware's DVB-C frequency table in the background.
It may take around 30 minutes. Stop playback and click **Force rescan** on the
signed-in page to repeat it. Incomplete results can seed an empty catalogue.
Interrupted, invalid or empty rescans preserve a usable catalogue. A failed
first scan without usable records retries on the next service start. The
vendor table may omit frequencies or modulations.

Restart remains restricted to a signed-in loopback connection with explicit
confirmation. Run the following, then open `https://localhost:8081/`.

```sh
ssh -L 8081:127.0.0.1:8080 admin@vbox
```

## Maintenance

The root-owned program lives in `/usr/local/lib/vbox-tv`. Persistent state
is in `/var/lib/vbox-tv` and service diagnostics are in `/run/vbox-tv.log`.
Keep `gateway.pem` private because it contains the TLS key.

* The [Makefile](Makefile) links the CLI, vendor SDK, tuner, capture and live
  objects. Production and mock tests use the same build.
* [gateway](gateway/) separates authentication, HTTPS routing, device jobs,
  catalogue publishing, DVB discovery, tuner ownership and browser TS handling.
  First boot and manual rescan share one job and one reservation.
* [web](web/) separates login, the channel UI and the player lifecycle.

Authenticated reads include `/channels.json`, `/api/status`, `/scan-status`,
`/playlist.m3u`, `/stream/<frequency-kHz>/<service-id>` and the browser variant
`/browser/<frequency-kHz>/<service-id>`. Controls require same-origin JSON POST.

## Browser playback

Select a channel in the web interface to start playback. For a channel with
H.264 video and MPEG audio, the browser can read the original `/stream/`
transport stream, demultiplex it locally, decode H.264 with WebCodecs and
decode MPEG-1 Layer II audio in the bundled JavaScript decoder. Audio is
scheduled with Web Audio using broadcast timestamps. The decoder currently
supports 48 kHz MPEG-1 Layer II using the standard allocation table for at
least 56 kbit/s per channel; MPEG-2 low-sampling-rate audio and other sampling
rates are not supported by this path. The browser must support the broadcast's
actual H.264 format, which can include interlaced video. Availability of the
APIs does not guarantee that a given stream will decode on a device.

When a selected channel or browser cannot use that path, the player tries its
legacy paths where available. The bundled [mpegts.js](https://github.com/xqq/mpegts.js) 1.8.2 repackages
H.264/AAC streams for compatible browsers without re-encoding. Its Apache 2.0
license and bundled notices are in `web/mpegts.LICENSE` and
`web/mpegts.js.LICENSE.txt`, with dependency licenses in
`web/mpegts.dependencies.LICENSE`. The browser filter uses the scanned track
types. The optional software path below can cover additional codecs when its
assets are supplied. Use the playlist or stream link with a compatible
external player if playback fails. The picture and audio times shown by the
new player are local timing diagnostics; audio time is when playback was
scheduled, not a measurement of audible sound. Browser startup and switching
performance still need physical-device testing.

### Browser software decoder

MPEG-2 video and MPEG audio (including MP2) can be decoded on the viewing
device by optional [libmedia AVPlayer](https://github.com/zhaohappy/libmedia)
WebAssembly assets, without re-encoding or a local helper. They are not
included: the exact corresponding FFmpeg source revision for the previously
tested binaries has not been established. The experiments used AVPlayer
1.4.0 with assets from upstream revision
`b0f4c88bc48070e92c322704dd02a3436541dca8`; the [upstream build guide](https://github.com/zhaohappy/libmedia/blob/b0f4c88bc48070e92c322704dd02a3436541dca8/site/docs/guide/compile-wasm.en-US.md)
describes its customized FFmpeg source and build. Review applicable licenses
and corresponding-source obligations before redistributing binaries.

For local experimentation, supply matching AVPlayer 1.4.0 assets in the
ignored `tools/stapi/web/avplayer/` directory before building. The player
expects `avplayer.js`, its numbered `*.avplayer.js` chunks,
`decode/{mpeg2video,h264,mp3,aac}.wasm`, `resample/resample.wasm`, and
`stretchpitch/stretchpitch.wasm`. The image builder copies the directory if
present. Missing or incompatible assets prevent software playback. Software
decoding uses CPU on the viewing device.
