// Walks a packed 3D page on foot from the attacker spawns, in 30 cm steps, and lists the rooms
// that cannot be reached: a blocked doorway, a broken stair, or a room only a hatch leads to.
//   node walk.js <page.html> [open] [out.json]     open: with the floor hatches open; out.json: every
//   place stood on, [x, y, height] in 1F picture pixels and metres
// THREE_DIR as in views.js.
const { chromium } = require('playwright'); const fs = require('fs'), path = require('path');
(async () => {
  const args = process.argv.slice(2), page_ = args[0], open = args.includes('open'), out = args.find(a => a.endsWith('.json')), local = process.env.THREE_DIR;
  const b = await chromium.launch({ args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] });
  const p = await b.newPage({ viewport: { width: 300, height: 200 } });
  let bad = null; p.on('pageerror', e => { bad = e; console.log('pageerror', e.stack.slice(0, 400)); });
  if (local) await p.route('https://cdn.jsdelivr.net/npm/three@0.160.0/**', r => r.fulfill({ body: fs.readFileSync(path.join(local, r.request().url().split('three@0.160.0/')[1])), contentType: 'text/javascript', headers: { 'access-control-allow-origin': '*' } }));
  await p.goto('file://' + path.resolve(page_));
  await p.waitForFunction(() => window.__ready, null, { timeout: 60000 });
  const res = await p.evaluate(open => {
    const w = window.__view, { M, FH } = w, D = 0.3;
    if (open) document.getElementById('bHatch').click();
    w.setWalk(true); w.walkGrid();
    const seen = new Set(), todo = [], key = q => `${Math.round(q.x / D)},${Math.round(q.z / D)},${Math.round(q.y / 0.9)}`;
    const t0 = performance.now();
    for (const s of M.spawns) todo.push(w.standNear(s[2], 0, -s[3]));
    const m = 14, got = [], X = [0, M.size[0], ...todo.map(q => q.x)], Z = [0, -M.size[1], ...todo.map(q => q.z)], x0 = Math.min(...X) - m, x1 = Math.max(...X) + m, z0 = Math.min(...Z) - m, z1 = Math.max(...Z) + m;
    let steps = 0;
    while (todo.length && performance.now() - t0 < 50000) {
      const q = todo.pop(); steps++;
      for (const [dx, dz] of [[D, 0], [-D, 0], [0, D], [0, -D]]) {
        const n = w.step(q, dx, dz); if (!n || n.x < x0 || n.x > x1 || n.z > z1 || n.z < z0) continue;
        const k = key(n); if (seen.has(k)) continue; seen.add(k); todo.push(n); got.push(n);
      }
    }
    const miss = [], all = [];
    for (const f of M.floors.flatMap(f => [f, ...(f.parts || []).map(p => ({ ...p, n: f.n }))])) for (const l of f.labels || []) {
      if (!l.room) continue;
      const y = (w.elev?.(f.n) ?? (f.n - 1) * FH) + (f.dz || 0), ok = got.some(g => Math.abs(g.y - y) < 1.9 && Math.hypot(g.x - l.x, g.z + l.y) < 1.6);
      all.push(l.name); if (!ok) miss.push(`${f.name} ${l.name} (${Math.round(l.x / M.metres_per_px)},${Math.round((M.size[1] - l.y) / M.metres_per_px)})`);
    }
    return { rooms: all.length, miss, steps, spots: got.map(g => [Math.round(g.x / M.metres_per_px), Math.round((M.size[1] + g.z) / M.metres_per_px), +g.y.toFixed(2)]), starts: M.spawns.map(s => w.standNear(s[2], 0, -s[3])), ms: Math.round(performance.now() - t0), left: todo.length };
  }, !!open);
  console.log(`${path.basename(page_, '.html')}: ${res.rooms - res.miss.length} of ${res.rooms} rooms reached, ${res.steps} steps in ${res.ms} ms${res.left ? ', NOT FINISHED' : ''}`);
  for (const x of res.miss) console.log('   not reached:', x);
  if (out) fs.writeFileSync(out, JSON.stringify(res));
  await b.close(); process.exit(bad ? 1 : 0);
})().catch(e => { console.error(e.message.slice(0, 600)); process.exit(1); });
