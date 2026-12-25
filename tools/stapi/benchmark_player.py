#!/usr/bin/env python3
"""Run the production player against paced synthetic DVB streams in isolated Chrome."""
import http.server
import json
import os
import pathlib
import shutil
import socketserver
import subprocess
import tempfile
import threading
import time
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent
WEB = ROOT / 'web'
CHROME = os.environ.get('CHROME', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
CHANNELS = [dict(name=name, frequency_khz=650000, service_id=i + 1, pmt_pid=4096,
                 pcr_pid=256, streams=[dict(type=27, pid=256), dict(type=3, pid=257)])
            for i, name in enumerate(('Red 440', 'Blue 880'))]

class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True

class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB), **kwargs)

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path in ('/channels.json', '/api/status'):
            data = json.dumps(CHANNELS if path == '/channels.json' else {}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif path.startswith(('/browser/650000/', '/stream/650000/')):
            try:
                index = int(path.rsplit('/', 1)[-1]) - 1
                if index not in (0, 1): raise ValueError()
            except ValueError:
                self.send_error(404); return
            self.send_response(200)
            self.send_header('Content-Type', 'video/mp2t')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            if os.environ.get('VBOX_BENCH_RAW') and index == 0:
                try:
                    with open(self.server.clips[index], 'rb') as capture:
                        sent = 0
                        rate = self.server.raw_rate
                        burst = float(os.environ.get('VBOX_BENCH_BURST', '0')) * rate
                        start = time.monotonic()
                        while chunk := capture.read(188 * 128):
                            self.wfile.write(chunk); self.wfile.flush()
                            sent += len(chunk)
                            delay = start + max(0, sent - burst) / rate - time.monotonic()
                            if delay > 0: time.sleep(delay)
                except (BrokenPipeError, ConnectionResetError): pass
                return
            # Match the gateway's PSI normalization, including selected service ID.
            from gateway.browser_ts import BrowserTS
            normalizer = BrowserTS(CHANNELS[index])
            proc = subprocess.Popen(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-re',
                '-readrate_initial_burst', os.environ.get('VBOX_BENCH_BURST', '0'), '-stream_loop', '-1', '-i', str(self.server.clips[index]), '-c', 'copy',
                '-f', 'mpegts', 'pipe:1'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            try:
                while True:
                    chunk = os.read(proc.stdout.fileno(), 188 * 32)
                    if not chunk: break
                    self.wfile.write(normalizer.feed(chunk) if path.startswith('/browser/') else chunk); self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                proc.terminate()
                try: proc.wait(timeout=2)
                except subprocess.TimeoutExpired: proc.kill(); proc.wait()
        else:
            super().do_GET()

def main():
    for binary in ('ffmpeg', 'node'):
        if not shutil.which(binary): raise SystemExit(f'Missing {binary}')
    if not os.path.isfile(CHROME): raise SystemExit(f'Chrome not found: {CHROME}; set CHROME')
    with tempfile.TemporaryDirectory(prefix='vbox-benchmark-') as temp:
        temp = pathlib.Path(temp)
        clips = []
        for i, (color, frequency) in enumerate((('red', 440), ('blue', 880))):
            clip = temp / f'{i}.ts'; clips.append(clip)
            subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y',
                '-f', 'lavfi', '-i', f'color={color}:size=320x180:rate=25',
                '-f', 'lavfi', '-i', f'sine=frequency={frequency}:sample_rate=48000',
                '-t', '12', '-c:v', 'libx264', '-g', '25', '-bf', '2', '-pix_fmt', 'yuv420p',
                '-c:a', 'mp2', '-ac', '2', '-b:a', '256k', '-streamid', '0:256', '-streamid', '1:257',
                '-mpegts_service_id', str(i + 1), '-f', 'mpegts', str(clip)], check=True)
        sample = os.environ.get('VBOX_BENCH_SAMPLE')
        if sample: clips[0] = pathlib.Path(sample).resolve(strict=True)
        if sample and os.environ.get('VBOX_BENCH_RAW'):
            probe = subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries',
                'stream=codec_type,id:format=bit_rate', '-of', 'json', str(clips[0])], text=True)
            info = json.loads(probe)
            streams = info['streams']
            raw_rate = float(os.environ.get('VBOX_BENCH_RAW_RATE', int(info['format']['bit_rate']) / 8))
            video = next(int(s['id'], 0) for s in streams if s['codec_type'] == 'video')
            audio = next(int(s['id'], 0) for s in streams if s['codec_type'] == 'audio')
            CHANNELS[0]['pcr_pid'] = video
            CHANNELS[0]['streams'][0]['pid'] = video
            CHANNELS[0]['streams'][1]['pid'] = audio
        server = Server(('127.0.0.1', 0), Handler); server.clips = clips
        server.raw_rate = raw_rate if sample and os.environ.get('VBOX_BENCH_RAW') else 1500000
        threading.Thread(target=server.serve_forever, daemon=True).start()
        profile = temp / 'profile'; profile.mkdir()
        chrome = subprocess.Popen([CHROME, '--headless=new', '--no-first-run', '--no-default-browser-check',
            '--autoplay-policy=no-user-gesture-required', '--mute-audio', '--remote-debugging-port=0',
            f'--user-data-dir={profile}', 'about:blank'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            port_file = profile / 'DevToolsActivePort'
            for _ in range(100):
                if port_file.exists(): break
                if chrome.poll() is not None: raise RuntimeError('Chrome exited before debugging port opened')
                time.sleep(.1)
            port = int(port_file.read_text().splitlines()[0])
            subprocess.run(['node', str(ROOT / 'benchmark_player_driver.js'), str(port),
                            f'http://127.0.0.1:{server.server_port}/'], check=True)
        finally:
            chrome.terminate()
            try: chrome.wait(timeout=5)
            except subprocess.TimeoutExpired: chrome.kill(); chrome.wait()
            server.shutdown(); server.server_close()

if __name__ == '__main__': main()
