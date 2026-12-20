"""Checks the built site/ folder in a real browser. Run after build.py:

    pip install beautifulsoup4 playwright && playwright install chromium
    python3 tests/check_site.py

Fails if a homepage example differs from what the calculator really shows, a page has a
script error, an internal link or sitemap URL is broken, or the phone layout breaks.
"""
import functools, http.server, os, re, sys, threading, glob
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(ROOT, 'site')
HOST = 'https://ratelark.com'
errors = []


def check(ok, msg):
    if not ok:
        errors.append(msg)


def exists(path):
    p = os.path.join(SITE, path.lstrip('/'))
    return os.path.isfile(os.path.join(p, 'index.html')) if path.endswith('/') else os.path.isfile(p)


# ---- static checks ----
pages = sorted(glob.glob(SITE + '/**/index.html', recursive=True))
urls = ['/' + os.path.relpath(os.path.dirname(p), SITE).replace('.', '', 1).strip('/') for p in pages]
urls = [u if u.endswith('/') else u + '/' for u in urls]
redirects = {l.split()[0] for l in open(SITE + '/_redirects', encoding='utf-8') if l.strip()}
for p, u in zip(pages, urls):
    html = open(p, encoding='utf-8').read()
    s = BeautifulSoup(html, 'html.parser')
    check('ratelark.app' not in html, f'{u}: mentions ratelark.app')
    c = s.select_one('link[rel=canonical]')
    check(c and c['href'] == HOST + u, f'{u}: canonical is {c and c["href"]}')
    for el, attr in [(a, 'href') for a in s.select('a[href],link[href]')] + [(a, 'src') for a in s.select('[src]')]:
        full = urlparse(urljoin(HOST + u, el[attr]))
        if full.scheme.startswith('http') and full.netloc == urlparse(HOST).netloc:
            check(exists(full.path) or full.path in redirects, f'{u}: broken link {full.path}')
for loc in re.findall(r'<loc>(.*?)</loc>', open(SITE + '/sitemap.xml', encoding='utf-8').read()):
    check(loc.startswith(HOST) and exists(urlparse(loc).path), f'sitemap: {loc} does not exist')

# German uses "Sie" and Indonesian uses "Anda" everywhere; mixing forms reads badly.
for lang, pat in (('de', r'\b(du|dein\w*|dich|dir)\b'), ('id', r'\bkamu\b')):
    for p, u in zip(pages, urls):
        if u.startswith(f'/{lang}/'):
            s = BeautifulSoup(open(p, encoding='utf-8').read(), 'html.parser')
            for x in s(['script', 'style']):
                x.decompose()
            m = re.search(pat, s.get_text(' '), re.I)
            check(not m, f'{u}: informal wording "{m and m.group(0)}"')


# ---- browser checks ----
class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=SITE))
threading.Thread(target=srv.serve_forever, daemon=True).start()
B = f'http://127.0.0.1:{srv.server_port}'

# homepage tile -> the element (or elements) that hold the calculator's own default result
RESULT = {
    'freelance-hourly-rate-calculator': '#h-rate', 'project-quote-calculator': '#q-total',
    'invoice-generator': '#doc .grand span:last-child', 'markup-margin-calculator': '#m-mg',
    'retainer-vs-hourly-calculator': '#r-diff', 'late-payment-fee-calculator': '#l-total',
    'us-freelance-tax-calculator': '#s-total',
}
num = lambda t: float(re.search(r'[\d,]+(?:\.\d+)?', t).group(0).replace(',', ''))

with sync_playwright() as pw:
    br = pw.chromium.launch()
    ctx = br.new_context(locale='en-US', viewport={'width': 390, 'height': 844})
    ctx.route(lambda url: not url.startswith(B), lambda r: r.abort())
    pg = ctx.new_page()
    seen = []
    pg.on('pageerror', lambda e: seen.append(str(e)))
    for u in urls:
        seen.clear()
        pg.goto(B + u, wait_until='load')
        check(not seen, f'{u}: script error {seen}')
        check('NaN' not in pg.inner_text('body'), f'{u}: shows NaN')
        over = pg.evaluate('document.documentElement.scrollWidth - document.documentElement.clientWidth')
        check(over <= 1, f'{u}: {over}px sideways scroll at 390px')

    pg.goto(B + '/')
    tiles = pg.eval_on_selector_all('.tile', 'e=>e.map(t=>[t.dataset.tool,t.querySelector(".ex").lastChild.textContent])')
    check(f'{len(tiles)} free tools' in pg.get_attribute('meta[property="og:description"]', 'content'), 'social text: wrong tool count')
    for tool, sample in tiles:
        pg.goto(B + f'/en/{tool}/')
        if tool in RESULT:
            real = pg.inner_text(RESULT[tool])
            check(num(sample) == num(real), f'homepage example for {tool}: says {sample}, tool shows {real}')
        else:
            check(sample.split()[-3] in pg.inner_text('main'), f'homepage example for {tool}: {sample} not on the tool page')

    for w, h in ((360, 740), (390, 844), (430, 932), (600, 900), (820, 1180), (1280, 720), (1440, 900)):
        pg.set_viewport_size({'width': w, 'height': h})
        pg.goto(B + '/')
        r = pg.evaluate('''()=>{const b=s=>{const e=document.querySelector(s);if(!e||!e.offsetParent)return null;const r=e.getBoundingClientRect();return{t:r.top,b:r.bottom,l:r.left,r:r.right,m:(r.top+r.bottom)/2}};
          return{brand:b('.nav .brand'),menu:b('#tools-btn'),search:b('.nav .kbtn'),cta:b('.cta .pill.solid'),ghost:b('.ghost'),tag:b('.tag'),
          over:document.documentElement.scrollWidth-document.documentElement.clientWidth}}''')
        check(max(r[k]['m'] for k in ('brand', 'menu', 'search')) - min(r[k]['m'] for k in ('brand', 'menu', 'search')) < 12, f'{w}px: header is not on one row')
        check(r['brand']['r'] <= r['menu']['l'] and r['menu']['r'] <= r['search']['l'] and r['search']['r'] <= w, f'{w}px: header items overlap')
        check(r['over'] <= 1, f'{w}px: homepage scrolls sideways')
        check(r['cta']['b'] <= h, f'{w}x{h}: main buttons are below the first screen ({r["cta"]["b"]:.0f}px)')
        check(r['ghost']['l'] >= 0 and r['ghost']['r'] <= w, f'{w}px: wordmark is cut off')
        check(r['ghost']['b'] <= r['tag']['t'] + 4, f'{w}px: wordmark overlaps the text')
    br.close()

print(f'{len(pages)} pages checked, {len(errors)} problem(s)')
for e in errors[:60]:
    print(' -', e)
sys.exit(bool(errors))
