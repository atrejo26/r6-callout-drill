// node layers.js <svg> <outdir> <vx> <vy> <vw> <vh> <px> <floor> <layer...>
// Renders each layer of "Floor <floor>" alone (or "bg" = Background group) on a transparent page.
const { chromium } = require('playwright');
const fs = require('fs'), path = require('path');
(async () => {
  const [svgPath, outDir, vx, vy, vw, vh, px, floor, ...layers] = process.argv.slice(2);
  const W = +px, H = Math.round(+px * vh / vw);
  const b = await chromium.launch();
  const page = await b.newPage({ viewport: { width: W, height: H } });
  await page.goto('file://' + path.resolve(svgPath), { waitUntil: 'load', timeout: 300000 });
  await page.evaluate(([vb, W, H]) => {
    const s = document.documentElement;
    s.setAttribute('viewBox', vb); s.setAttribute('width', W); s.setAttribute('height', H);
    s.setAttribute('preserveAspectRatio', 'none'); s.style.display = 'block'; s.style.background = 'transparent';
  }, [`${vx} ${vy} ${vw} ${vh}`, W, H]);
  fs.mkdirSync(outDir, { recursive: true });
  for (const layer of layers) {
    await page.evaluate(([floor, layer]) => {
      const s = document.documentElement;
      for (const g of s.children) if (g.tagName === 'g') g.style.display = 'none';
      if (layer === 'bg') { s.querySelector('g[id="Background"]').style.display = 'inline'; return; }
      const f = s.querySelector(`g[id="Floor ${floor}"]`); f.style.display = 'inline';
      for (const c of f.children) {
        const id = c.id || '';
        const show = layer === 'all' ? !/-(txt|losw|losf|sec|hst)$/.test(id)
          : layer === 'pic' ? c.tagName === 'image' : new RegExp(`^${floor}-${layer}(-\\d+)?$`).test(id);
        c.style.display = show ? 'inline' : 'none';
      }
    }, [floor, layer]);
    await page.waitForTimeout(800);
    const out = path.join(outDir, `f${floor}-${layer}.png`);
    await page.screenshot({ path: out, omitBackground: true });
    console.log(out);
  }
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
