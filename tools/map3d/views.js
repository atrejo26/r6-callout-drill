// Screenshots of a packed 3D page, for checking a model. Exits non-zero on page errors.
//   node views.js <page.html> <out-prefix> "name:Floor:px,py,h:tx,ty,h[:js]" ...
// Floor is a floor button's text ("Whole map", "Basement", "1F" ...). Camera position and target are
// in layer pixels (the units of props/<map>.json) plus height in metres above that floor.
// THREE_DIR points at a local copy of the three 0.160.0 npm package if the CDN is not reachable.
const { chromium } = require('playwright'); const fs = require('fs'), path = require('path');
(async () => {
  const [page_, out, ...views] = process.argv.slice(2), local = process.env.THREE_DIR;
  const b = await chromium.launch({ args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] });
  const p = await b.newPage({ viewport: { width: 1200, height: 750 } });
  let bad = null; p.on('pageerror', e => { bad = e; console.log('pageerror', e.stack.slice(0, 400)); });
  p.on('console', m => { if (m.type() === 'error') console.log('console', m.text().slice(0, 300)); });
  if (local) await p.route('https://cdn.jsdelivr.net/npm/three@0.160.0/**', r => r.fulfill({ body: fs.readFileSync(path.join(local, r.request().url().split('three@0.160.0/')[1])), contentType: 'text/javascript' }));
  await p.goto('file://' + path.resolve(page_));
  for (let i = 0; i < 160 && !bad && !(await p.evaluate(() => !!window.__ready)); i++) await p.waitForTimeout(250);
  if (bad || !(await p.evaluate(() => !!window.__ready))) { console.log('page never became ready'); await b.close(); process.exit(1); }
  await p.waitForTimeout(1200);
  for (const v of views) {
    const [name, floor, pos, tgt, ...js] = v.split(':');
    await p.evaluate(([floor, pos, tgt, js]) => {
      const w = window.__view, btn = [...document.querySelectorAll('#floors button')].find(x => x.textContent === floor);
      if (!btn) throw new Error('no floor button ' + floor);
      btn.click();
      const f = w.M.floors.find(x => x.name === floor), el = f ? (f.n - 1) * w.FH : 0, m = w.M.metres_per_px;
      const [k, dx, dy] = f?.fit || [1, 0, 0];     // coordinates are the floor's own picture's
      const at = q => { let [x, y, h] = q.split(',').map(Number); x = x * k + dx; y = y * k + dy; return [x * m, h + el, y * m - w.M.size[1]]; };
      w.controls.enableDamping = false; w.controls.maxPolarAngle = 3; w.controls.minDistance = 0.1;
      document.querySelectorAll('.panel').forEach(e => { e.style.display = 'none'; });
      if (pos) { w.camera.position.set(...at(pos)); w.controls.target.set(...at(tgt)); w.controls.update(); }
      if (js) eval(js);
    }, [floor, pos, tgt, js.join(':')]);
    await p.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(r)))));
    await p.screenshot({ path: `${out}-${name}.png` });
  }
  console.log(bad ? 'page error' : 'ok', views.length); await b.close(); process.exit(bad ? 1 : 0);
})().catch(e => { console.error(e); process.exit(1); });
