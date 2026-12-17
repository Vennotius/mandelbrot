"""Draws a map of the favourites: the full Mandelbrot set with a thumbnail of each favourite
around it and a line to the point it is centred on. Shows where favourites crowd together and
where there are gaps worth exploring. Also draws a sheet of all the favourites, with those not
yet committed in a section of their own.

    python tools/favourites_map.py [repo]

repo defaults to the repository this script is in. Needs Python with numpy and Pillow, and
Chrome or Edge. Thumbnails are rendered by the app itself in headless Chrome and cached in
tools/out/thumbs per favourite, so only new favourites are rendered (delete that folder to
render them all again). The map is written to tools/out/favourites-map.png and the sheet to
tools/out/favourites-sheet.png.
"""
import base64
import hashlib
import http.server
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading

import numpy as np
from PIL import Image, ImageDraw, ImageFont

TOOLS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(TOOLS, '..'))
OUT = os.path.join(TOOLS, 'out')
THUMBS = os.path.join(OUT, 'thumbs')
T = 320  # thumbnail size as rendered

BROWSERS = [
    r'C:\Program Files\Google\Chrome\Application\chrome.exe',
    r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
    r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
    '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/microsoft-edge',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
]

# Loads each favourite in the app in an iframe, forces a square view, waits until the render is
# finished and posts the canvas back.
HARNESS = """<!doctype html><html><body style="margin:0">
<iframe id="f" width="760" height="760" style="border:0"></iframe>
<script type="module">
const {size, type, todo} = await (await fetch('/__todo')).json()
const f = document.getElementById('f')
const sleep = ms => new Promise(r => setTimeout(r, ms))
for (const {key, entry} of todo) {
  const t0 = performance.now()
  f.src = '/index.html?params=' + encodeURIComponent(entry)
  await new Promise(r => f.onload = r)
  const doc = f.contentDocument
  const st = doc.createElement('style')
  st.textContent = `#mandelbrot{width:${size}px!important;height:${size}px!important}`
  // clear the render time in the same task as the resize: the app only reacts to the resize later,
  // so a render time shown after this belongs to a render started at the new size
  doc.head.appendChild(st)
  doc.getElementById('renderTimeValue').innerText = ''
  const canvas = doc.getElementById('mandelbrot-canvas')
  // finished when the canvas has the new size, the render time is shown and the progress
  // indicator is hidden, for 1s
  let stable = 0
  while (stable < 4 && performance.now() - t0 < 900000) {
    await sleep(250)
    const done = canvas.width === size && doc.getElementById('renderTimeValue').innerText &&
                 doc.getElementById('progress-canvas').style.display === 'none'
    stable = done ? stable + 1 : 0
  }
  const data = canvas.toDataURL(type, 0.85)
  await fetch('/__save', {method: 'POST', body: JSON.stringify({key, data})})
}
await fetch('/__save', {method: 'POST', body: JSON.stringify({done: true})})
</script></body></html>"""


def parse_favorites(src):
    body = src[src.index('const FAVORITES = ['):src.index('\n]')]
    return re.findall(r'"([A-Za-z0-9+/=]+)"', body)


def read_favorites():
    return parse_favorites(open(os.path.join(REPO, 'favorites.js'), encoding='utf8').read())


def committed_favorites():
    """The favourites as last committed, or None when that can't be read from git."""
    try:
        src = subprocess.run(['git', 'show', 'HEAD:favorites.js'], cwd=REPO, capture_output=True,
                             encoding='utf8', check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return parse_favorites(src)


def decode(entry):
    return json.loads(base64.b64decode(entry + '=' * (-len(entry) % 4)))


def zoom_exp(params):
    z = params['zoom']
    return math.log10(int(z['bigInt'])) - z['scale'] * math.log10(2)


def thumb_key(entry):
    return hashlib.sha1(entry.encode()).hexdigest()[:16]


def thumb_path(entry):
    return os.path.join(THUMBS, thumb_key(entry) + '.png')


def render_thumbnails(files, folder, size, mime='image/png'):
    """Renders each favourite in `files` (file name -> favourite) into `folder` as a size x size
    image of type `mime`. Files that already exist are skipped."""
    todo = [{'key': name, 'entry': e} for name, e in files.items() if not os.path.exists(os.path.join(folder, name))]
    if not todo:
        return
    browser = next((b for b in BROWSERS if os.path.exists(b)), None) or sys.exit('Chrome or Edge not found')
    os.makedirs(folder, exist_ok=True)
    finished = threading.Event()
    rendered = []

    class Handler(http.server.SimpleHTTPRequestHandler):
        extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                          '.mjs': 'text/javascript', '.js': 'text/javascript'}

        def __init__(self, *a, **k):
            super().__init__(*a, directory=REPO, **k)

        def log_message(self, *a):
            pass

        def end_headers(self):
            self.send_header('Cache-Control', 'no-store')
            super().end_headers()

        def reply(self, data, ctype):
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == '/__harness':
                return self.reply(HARNESS.encode(), 'text/html')
            if self.path == '/__todo':
                return self.reply(json.dumps({'size': size, 'type': mime, 'todo': todo}).encode(), 'application/json')
            super().do_GET()

        def do_POST(self):
            msg = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            if msg.get('done'):
                finished.set()
            else:
                with open(os.path.join(folder, msg['key']), 'wb') as fh:
                    fh.write(base64.b64decode(msg['data'].split(',')[1]))
                rendered.append(msg['key'])
                print(f"  rendered {len(rendered)} of {len(todo)}", end='\r', flush=True)
            self.reply(b'', 'text/plain')

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    profile = tempfile.mkdtemp(prefix='favourites-map-')
    print(f'Rendering {len(todo)} thumbnails in {os.path.basename(browser)}...')
    chrome = subprocess.Popen([browser, '--headless=new', f'--user-data-dir={profile}', '--no-first-run',
                               '--disable-background-timer-throttling', '--disable-renderer-backgrounding',
                               '--window-size=800,800', f'http://127.0.0.1:{server.server_address[1]}/__harness'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not finished.wait(timeout=960 * len(todo)):
            sys.exit('Timed out rendering thumbnails')
    finally:
        chrome.terminate()
        chrome.wait()
        server.shutdown()
        shutil.rmtree(profile, ignore_errors=True)
    print()


def mandelbrot_image(re0, re1, im0, im1, w, h):
    """The full set in the colours of the 'mandelbrot' palette. Rows go down with +imag, like the app."""
    c = np.linspace(re0, re1, w)[None, :] + 1j * np.linspace(im0, im1, h)[:, None]
    z = np.zeros_like(c)
    n = np.full(c.shape, -1.0)
    alive = np.ones(c.shape, bool)
    for k in range(400):
        z[alive] = z[alive] ** 2 + c[alive]
        esc = alive & (np.abs(z) > 64)
        n[esc] = k + 1 - np.log2(np.log2(np.abs(z[esc])))
        alive &= ~esc
    cols = np.array([[0, 7, 100], [32, 107, 203], [237, 255, 255], [255, 170, 0], [0, 2, 0]], float)
    t = (np.sqrt(np.maximum(n, 0)) * 0.6) % len(cols)
    i0 = np.floor(t).astype(int)
    f = (t - i0)[..., None]
    rgb = cols[i0] * (1 - f) + cols[(i0 + 1) % len(cols)] * f
    rgb[n < 0] = 0
    return Image.fromarray(rgb.astype(np.uint8))


def assign(points, slots):
    """Gives each point a slot so that the total line length is minimal under pair swaps.
    Two crossing lines can always be swapped for shorter ones, so the result has no crossings."""
    d = lambda a, b: math.hypot(a[0] - b[0], a[1] - b[1])
    asg = list(range(len(points)))  # point i -> slot asg[i]
    free = list(range(len(points), len(slots)))
    improved = True
    while improved:
        improved = False
        for i in range(len(points)):
            for j in range(len(points)):
                si, sj = asg[i], asg[j]
                if d(points[i], slots[sj]) + d(points[j], slots[si]) < \
                        d(points[i], slots[si]) + d(points[j], slots[sj]) - 1e-9:
                    asg[i], asg[j] = sj, si
                    improved = True
            for k, sk in enumerate(free):
                si = asg[i]
                if d(points[i], slots[sk]) < d(points[i], slots[si]) - 1e-9:
                    asg[i], free[k] = sk, si
                    improved = True
    return asg


def font(size):
    for name in ('segoeui.ttf', 'DejaVuSans.ttf', 'Arial.ttf'):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


def draw_map(entries):
    params = [decode(e) for e in entries]
    fx = lambda x: int(x['bigInt']) / 2 ** x['scale']

    # a square frame of thumbnails, k per side, around the map
    S, GAP, LAB = 240, 16, 28
    CW, CH = S + GAP, S + LAB + GAP
    k = 3
    while 4 * k - 4 < len(entries):
        k += 1
    W, H = k * CW + GAP, k * CH + GAP
    cells = [(c, 0) for c in range(k)] + [(k - 1, r) for r in range(1, k - 1)] + \
            [(c, k - 1) for c in reversed(range(k))] + [(0, r) for r in reversed(range(1, k - 1))]
    slot_xy = [(GAP + c * CW, GAP + r * CH) for c, r in cells]
    slot_c = [(x + S / 2, y + S / 2) for x, y in slot_xy]

    re0, re1, im0, im1 = -2.15, 0.65, -1.3, 1.3
    ppu = min((W - 2 * CW - 80) / (re1 - re0), (H - 2 * CH - 60) / (im1 - im0))
    mw, mh = int((re1 - re0) * ppu), int((im1 - im0) * ppu)
    mx, my = (W - mw) // 2, (H - mh) // 2
    points = [(mx + (fx(p['center'][0]) - re0) * ppu, my + (fx(p['center'][1]) - im0) * ppu) for p in params]
    asg = assign(points, slot_c)

    img = Image.new('RGB', (W, H), (18, 18, 22))
    img.paste(mandelbrot_image(re0, re1, im0, im1, mw, mh), (mx, my))
    dr = ImageDraw.Draw(img)
    for i, s in enumerate(asg):
        dr.line([points[i], slot_c[s]], fill=(0, 0, 0), width=6)
    for i, s in enumerate(asg):
        dr.line([points[i], slot_c[s]], fill=(255, 255, 255), width=2)
    for x, y in set(points):
        dr.ellipse([x - 7, y - 7, x + 7, y + 7], fill=(255, 60, 60), outline=(0, 0, 0), width=2)
    label = font(18)
    for i, s in enumerate(asg):
        x, y = slot_xy[s]
        dr.rectangle([x - 2, y - 2, x + S + 1, y + S + 1], fill=(90, 90, 100))
        img.paste(Image.open(thumb_path(entries[i])).convert('RGB').resize((S, S), Image.LANCZOS), (x, y))
        dr.text((x + 2, y + S + 3), f"#{i}  1e{zoom_exp(params[i]):.0f}", font=label, fill=(220, 220, 220))
    out = os.path.join(OUT, 'favourites-map.png')
    img.save(out)
    print(f'Wrote {out}')


def draw_sheet(entries, committed):
    """All favourites in a grid, those not in `committed` in a section of their own."""
    PAD, LAB, HEAD, COLS = 12, 26, 50, 6
    new = [i for i, e in enumerate(entries) if committed is not None and e not in committed]
    sections = [(t, idx) for t, idx in [('Favourites', [i for i in range(len(entries)) if i not in new]),
                                         ('Not committed yet', new)] if idx]
    rows = lambda idx: math.ceil(len(idx) / COLS)
    img = Image.new('RGB', (COLS * (T + PAD) + PAD, sum(HEAD + rows(idx) * (T + LAB + PAD) for _, idx in sections)),
                    (24, 24, 28))
    dr = ImageDraw.Draw(img)
    head, label = font(26), font(17)
    y = 0
    for title, idx in sections:
        dr.text((PAD, y + 10), f'{title} ({len(idx)})', font=head, fill=(255, 255, 255))
        for k, i in enumerate(idx):
            x, ty = PAD + (k % COLS) * (T + PAD), y + HEAD + (k // COLS) * (T + LAB + PAD)
            img.paste(Image.open(thumb_path(entries[i])).convert('RGB').resize((T, T)), (x, ty))
            p = decode(entries[i])
            dr.text((x + 2, ty + T + 2), f"#{i}  1e{zoom_exp(p):.0f}  it {p['max_iter']}  "
                    f"{p['palette'].get('id', 'custom')}", font=label, fill=(220, 220, 220))
        y += HEAD + rows(idx) * (T + LAB + PAD)
    out = os.path.join(OUT, 'favourites-sheet.png')
    img.save(out)
    print(f'Wrote {out}')


if __name__ == '__main__':
    entries = read_favorites()
    render_thumbnails({os.path.basename(thumb_path(e)): e for e in entries}, THUMBS, T)
    draw_map(entries)
    draw_sheet(entries, committed_favorites())
