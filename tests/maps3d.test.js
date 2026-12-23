// The 3D maps beta: off, hidden and never asked for until it is switched on; then a tab of
// its own that follows the map picked, leaves the drill where it was, and goes away again.
// The desktop apps open the page from a file, without the 3D page beside it: no switch there.
const fs = require('fs'); const path = require('path'); const { pathToFileURL } = require('url');
const { run, open, until, check, shot, BROWSER } = require('./lib');

const SITE = 'http://r6.test/', PAGE = path.join(__dirname, '..', 'test-results', 'test.html');
const STUB = '<!doctype html><title>stub</title><h1>3D</h1>';

run(async browser => {
  const asked = [];
  const route = r => {
    const p = new URL(r.request().url()).pathname; asked.push(p);
    const body = { '/index.html': () => fs.readFileSync(PAGE, 'utf8'), '/3d/index.html': () => STUB }[p];
    return body ? r.fulfill({ contentType: 'text/html; charset=utf-8', body: body() }) : r.fulfill({ status: 404, body: '' });
  };
  const site = opts => open(browser, SITE + 'index.html', { route: [SITE + '**', route], ...opts });
  const page = await site({ viewport: { width: 1440, height: 900 } });
  const is = (fn, arg) => page.evaluate(fn, arg);
  const at = hash => until(page, h => $('space').firstChild?.contentWindow.location.hash === h, hash);

  check('the switch is there and off', await page.isVisible('#betaRow') && !(await page.isChecked('#optBeta')));
  check('no tabs until it is on', !(await page.isVisible('#appTabs')));
  await page.click('#mapChips button:nth-child(2)');
  const q = await is(() => drill.q.c.key), map = await is(() => settings.map);
  await page.check('#optBeta');
  check('switching it on shows the tabs and stays in the drill', await page.isVisible('#appTabs') && await page.isVisible('#board'));
  check('nothing of it is loaded yet', !asked.some(p => p.startsWith('/3d')), asked.join(' '));

  await page.click('[data-tab="3d"]');
  check('the tab opens on the map picked', await at('#' + map));
  check('it takes the place of the map and the question', await page.isVisible('#space iframe') && !(await page.isVisible('#board')) && !(await page.isVisible('#panel')));
  check('only the map list and the switch stay', await page.isVisible('#mapChips') && await page.isVisible('#betaRow') && !(await page.isVisible('#modeTabs')) && !(await page.isVisible('#resetBtn')));
  check('it fills the window', await is(() => { const r = $('space').getBoundingClientRect(); return r.right > innerWidth - 30 && r.bottom > innerHeight - 30 && r.height > innerHeight * 0.9 && document.documentElement.scrollHeight <= innerHeight; }));
  await page.keyboard.press('Enter');
  check('keys leave the drill alone', await is(k => drill.q.c.key === k && !drill.q.done, q));
  await page.click('[data-tab="drill"]');
  check('back in the drill, same question', await page.isVisible('#board') && !(await page.isVisible('#space')) && await is(k => drill.q.c.key === k, q));
  await page.click('[data-tab="3d"]');
  await page.click('#mapChips button:nth-child(4)');
  check('another map', await at('#' + await is(() => settings.map)));
  const loads = asked.filter(p => p === '/3d/index.html').length;
  check('without loading the page again', loads === 1, loads);
  await page.click('#mapChips button:nth-child(1)');
  check('All maps leaves the one shown', await is(() => settings.map === 'all' && $('space').firstChild.contentWindow.location.hash.length > 1));
  await shot(page, 'maps3d-desktop');

  await page.reload(); await page.waitForFunction(() => $('qCard').textContent.trim() !== '');
  check('the switch is remembered, the drill comes first', await page.isChecked('#optBeta') && await page.isVisible('#appTabs') && await page.isVisible('#board'));
  await page.click('[data-tab="3d"]');
  await page.uncheck('#optBeta');
  check('switching it off closes it', !(await page.isVisible('#appTabs')) && await page.isVisible('#board') && await is(() => !document.querySelector('iframe')));
  check('and is remembered', await is(() => JSON.parse(localStorage.getItem('r6-callout-drill-v1')).prefs.beta === false));
  await page.context().close();

  const phone = await site({ viewport: { width: 390, height: 844 }, context: { hasTouch: true, isMobile: true },
    init: () => localStorage.setItem('r6-callout-drill-v1', '{"prefs":{"beta":true}}') });
  await phone.tap('[data-tab="3d"]');
  check('phone: fills the screen under the tabs', await phone.evaluate(() => {
    const r = $('space').getBoundingClientRect(), t = $('appTabs').getBoundingClientRect();
    return r.width === document.documentElement.clientWidth && r.top >= t.bottom && r.height > innerHeight * 0.75 && document.documentElement.scrollWidth <= innerWidth;
  }));
  await shot(phone, 'maps3d-phone');
  await phone.tap('#menuBtn'); await phone.waitForSelector('#mapChips', { state: 'visible' });
  check('phone: the 3D map is inert behind the drawer', await phone.evaluate(() => $('space').inert && $('appTabs').inert));
  await phone.context().close();

  if (BROWSER === 'chromium') {
    const file = await open(browser, pathToFileURL(PAGE).href, { init: () => localStorage.setItem('r6-callout-drill-v1', '{"prefs":{"beta":true}}') });
    check('from a file: no switch, no tabs, even if saved as on', !(await file.isVisible('#betaRow')) && !(await file.isVisible('#appTabs')));
    await file.context().close();
  }
});
