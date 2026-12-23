// node marks.js <svg>: where the drawing puts its symbols, in its own units, as JSON:
// {bg: {pic: [x, y, w, h], cam: [...], ip: [...]}, "1": {cam: [{x, y, w, h, text, id}], fe, gp, bmb, hst, sec, txt}}
const { chromium } = require('playwright'); const path = require('path');
(async () => {
  const b = await chromium.launch(), p = await b.newPage({ viewport: { width: 1200, height: 800 } });
  await p.goto('file://' + path.resolve(process.argv[2]), { waitUntil: 'load', timeout: 300000 });
  const out = await p.evaluate(() => {
    const s = document.documentElement, inv = s.getScreenCTM().inverse(), r = v => Math.round(v * 100) / 100;
    const box = e => { const q = e.getBoundingClientRect(), a = new DOMPoint(q.left, q.top).matrixTransform(inv), c = new DOMPoint(q.right, q.bottom).matrixTransform(inv); return { x: r((a.x + c.x) / 2), y: r((a.y + c.y) / 2), w: r(c.x - a.x), h: r(c.y - a.y) }; };
    const stray = { g1: 'fe', layer6: 'fe' };   // Bank's Basement and Lair's 2F each have one extinguisher outside its layer
    const res = {};
    for (const g of s.children) {
      if (g.tagName !== 'g') continue;
      g.style.display = 'inline'; const name = g.id === 'Background' ? 'bg' : (g.id.match(/^Floor (\d+)$/) || [])[1]; if (name === undefined) continue;
      const f = res[name] = {};
      for (const c of g.children) {
        let k = (c.id || '').replace(/^(bg|\d+)-/, '').replace(/-\d+$/, ''); if (stray[k]) k = stray[k]; c.style.display = 'inline';
        if (k === 'pic' || (name === 'bg' && c.tagName === 'image')) { const q = box(c); f.pic = [r(q.x - q.w / 2), r(q.y - q.h / 2), q.w, q.h]; continue; }
        if (!['cam', 'fe', 'gp', 'bmb', 'hst', 'sec', 'txt', 'ip'].includes(k)) continue;
        (f[k] ||= []).push(...[...c.children].map(e => ({ ...box(e), tag: e.tagName, id: e.id, text: e.textContent.trim().replace(/\s+/g, ' ').slice(0, 60) })).filter(e => e.w || e.h));
      }
    }
    return res;
  });
  console.log(JSON.stringify(out)); await b.close();
})().catch(e => { console.error(e); process.exit(1); });
