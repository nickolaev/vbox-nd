# DVB-C tuner service

The partitioned Debian image can include a tuner service that uses libraries,
modules and the cable frequency table extracted from the user-supplied VJ.2.66
firmware. It runs with the matching stock kernel and does not start the vendor
application. The default stock image does not include this service. Generated
images contain vendor material and must not be redistributed without the
necessary rights.

Run `make debian-tuner` after `make debian-setup` and before building the
partitioned Debian image. The tuner is not included unless the cache contains
the compiled bridge. Use the same `DEBIAN_CACHE` setting for setup, tuner
build and image build. The file-backed Debian profile does not support this
bundle; use a cache without the tuner bridge for that profile.

## Channels and playback

Open `http://vbox:8080/` (or use the device's IP address) to browse channels,
watch supported streams, check status and download the M3U playlist. The device
name must resolve on playlist clients because the M3U uses the configured
hostname even when you access the interface by IP address.

- `/playlist.m3u` — playlist for VLC or another MPEG-TS player.
- `/channels.json` — scanned channel metadata.
- `/stream/<frequency-kHz>/<service-id>` — original MPEG transport stream.
- `/scan-status` — scan status and whether scanning is running.
- `/api/status` — device uptime, disk and swap space, scan and tuner state.

The service uses one tuner stream at a time; other stream requests may receive
HTTP 503 while it is busy. Scanning also occupies the tuner. The HTTP service
listens on the network without client authentication: use a trusted network.

New images start with an empty catalogue and run a background scan of the
vendor DVB-C frequency table on first boot. A partial scan can publish usable
results; interrupted or unsuccessful scans with no usable records retry at the
next boot. The table does not necessarily cover every frequency or modulation.
To start a rescan or restart the device through the interface, establish an
SSH tunnel and use the local address:

```sh
ssh -L 8081:127.0.0.1:8080 admin@vbox
```

Open `http://localhost:8081/` while the tunnel is connected. A rescan preserves
the existing catalogue if it does not finish successfully.

## Browser playback

The bundled [mpegts.js](https://github.com/xqq/mpegts.js) 1.8.2 repackages
H.264/AAC streams for compatible browsers without re-encoding. Its Apache 2.0
license and bundled notices are in `web/mpegts.LICENSE` and
`web/mpegts.js.LICENSE.txt`, with dependency licenses in
`web/mpegts.dependencies.LICENSE`. The browser filter uses the scanned track
types. Use the playlist or stream link with a compatible external player if
playback fails.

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
