// Fast frame renderer for a prepared scene folder (renderAt is a pure function of time, so frames can be shot in parallel).
//   node render.cjs <workdir> <outdir> <pages> <time,time,...>      stills: f00000.jpg, f00001.jpg ...
//   node render.cjs <workdir> <outdir> <pages> --fps 30 <seconds>   every frame
const http = require('http'), fs = require('fs'), path = require('path'), os = require('os');
const { chromium } = require(path.join(os.homedir(), 'claude-animation-skills', 'kit', 'node_modules', 'playwright'));
const [work, out, pages, ...rest] = process.argv.slice(2);
const times = rest[0] === '--fps' ? [...Array(Math.round(rest[1] * rest[2]))].map((_, i) => i / rest[1]) : rest[0].split(',').map(Number);
const [width, height] = (process.env.SIZE || '1080x1920').split('x').map(Number);
const types = { '.html': 'text/html', '.js': 'text/javascript', '.woff2': 'font/woff2' };

(async () => {
  const server = http.createServer((q, r) => {
    const file = path.join(path.resolve(work), path.normalize(decodeURIComponent(q.url.split('?')[0])));
    if (!file.startsWith(path.resolve(work)) || !fs.existsSync(file)) { r.writeHead(404); return r.end(); }
    r.writeHead(200, { 'Content-Type': types[path.extname(file)] || 'application/octet-stream' }); fs.createReadStream(file).pipe(r);
  });
  await new Promise((ok) => server.listen(0, '127.0.0.1', ok));
  const browser = await chromium.launch({ channel: 'chrome', headless: true, args: ['--use-angle=d3d11', '--enable-gpu', '--ignore-gpu-blocklist'] });
  fs.mkdirSync(out, { recursive: true });
  let next = 0; const errors = [];
  await Promise.all([...Array(Number(pages))].map(async () => {
    const page = await browser.newPage({ viewport: { width, height } });
    page.on('pageerror', (e) => errors.push(e.message));
    await page.goto(`http://127.0.0.1:${server.address().port}/index.html?${process.env.QUERY || ''}`, { waitUntil: 'networkidle' });
    await page.evaluate(() => document.fonts.ready);
    if (process.env.RDEBUG) console.log('loaded', (performance.now() / 1000).toFixed(1), await page.evaluate(() => { const g = document.createElement('canvas').getContext('webgl2'); const e = g.getExtension('WEBGL_debug_renderer_info'); return g.getParameter(e.UNMASKED_RENDERER_WEBGL); }));
    while (next < times.length && !errors.length) {
      const i = next++;
      await page.evaluate((time) => window.dispatchEvent(new CustomEvent('hf-seek', { detail: { time } })), times[i]);
      if (process.env.RDEBUG) console.log('seek', i, (performance.now() / 1000).toFixed(1));
      await page.screenshot({ path: path.join(out, `f${String(i).padStart(5, '0')}.${process.env.PNG ? 'png' : 'jpg'}`), ...(process.env.PNG ? { omitBackground: true } : { type: 'jpeg', quality: 93 }) });
    }
  }));
  await browser.close(); server.close();
  if (errors.length) { console.error('scene error: ' + errors[0]); process.exit(1); }
  console.log(`${times.length} frames`);
})().catch((e) => { console.error(e.message); process.exit(1); });
