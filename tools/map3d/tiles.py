"""Gridded crop of a floor photo, with what the model has drawn over it.

Usage: python3 tools/map3d/tiles.py <work-dir> <map id> <floor n> <out.png> [x y w h] [--scale S] [--plain]

Coordinates are layer pixels, the units of props/<map>.json. Without a box the
whole floor is shown. --plain leaves the overlays out. Overlay colours:
  walls cyan, facade white, breakable yellow, windows blue, doorways magenta,
  openings/hatches green, railings orange, furniture red, paths and stairs lime
"""
import argparse, json, os, sys
import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import r6calls  # noqa: E402

COL = dict(walls=(255, 255, 0), facade=(255, 255, 255), soft=(0, 220, 255), windows=(255, 90, 0), doors=(255, 0, 255),
           hatch=(0, 255, 0), rail=(0, 140, 255), slab=(0, 160, 0))


def main():
    a = argparse.ArgumentParser()
    a.add_argument('work'); a.add_argument('mid'); a.add_argument('floor', type=int); a.add_argument('out')
    a.add_argument('box', nargs='*', type=int); a.add_argument('--scale', type=float); a.add_argument('--plain', action='store_true')
    a = a.parse_args()
    pic = cv2.imread(os.path.join(a.work, 'layers', a.mid, f'f{a.floor}-pic.png'), cv2.IMREAD_UNCHANGED)
    if a.box:
        x0, y0, w, h = a.box
        x0, y0 = max(x0, 0), max(y0, 0)
    else:
        ys, xs = np.where(pic[..., 3] > 40)
        x0, y0 = max(xs.min() - 20, 0), max(ys.min() - 20, 0)
        w, h = xs.max() + 20 - x0, ys.max() + 20 - y0
    s = a.scale or min(4.0, 1560 / max(w, h))
    im = pic[y0:y0 + h, x0:x0 + w]
    im = 255 * (im[..., :3] * (im[..., 3:] / 255.) / 255) ** 0.7      # lift the dark photos
    im = cv2.resize(im.clip(0, 255).astype(np.uint8), None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
    P = lambda q: np.round((np.asarray(q, float) - [x0, y0]) * s).astype(np.int32)
    step = 100 if s < 1.3 else 50
    for v, n, o in ((0, w, x0), (1, h, y0)):
        for t in range(int(np.ceil(o / step)) * step, int(o + n), step):
            q = round((t - o) * s)
            p1, p2 = ((q, 0), (q, im.shape[0])) if v == 0 else ((0, q), (im.shape[1], q))
            cv2.line(im, p1, p2, (150, 150, 70) if t % 100 == 0 else (95, 95, 45), 1)
            if t % 100 == 0:
                cv2.putText(im, str(t), (q + 2, 12) if v == 0 else (2, q - 3), 0, 0.45, (0, 255, 255), 1)
    if not a.plain:
        folder = r6calls.MAPS[a.mid][0]
        mf = os.path.join(a.work, 'model', folder, 'model.json')
        if os.path.exists(mf):
            m = json.load(open(mf)); k, H = m['metres_per_px'], m['size'][1]
            f = next(f for f in m['floors'] if f['n'] == a.floor)
            fk, fx, fy = f.get('fit', [1.0, 0, 0])
            for key, c in COL.items():
                for poly in f.get(key) or []:
                    for ring in poly:
                        cv2.polylines(im, [P([[(x / k - fx) / fk, ((H - y) / k - fy) / fk] for x, y in ring])], True, c, 1)
        pf = os.path.join(HERE, 'props', a.mid + '.json')
        ex = json.load(open(pf))['floors'].get(str(a.floor), {}) if os.path.exists(pf) else {}
        for t, cx, cy, iw, ih, *r in ex.get('items', []):
            b = P(cv2.boxPoints(((float(cx), float(cy)), (float(iw), float(ih)), float(r[0] if r else 0))))
            cv2.polylines(im, [b], True, (70, 70, 255), 2)
            up = np.radians((r[0] if r else 0) - 90)                  # tick towards the item's back / front
            c = P([cx, cy]); cv2.line(im, c, P([cx + np.cos(up) * ih / 2, cy + np.sin(up) * ih / 2]), (70, 70, 255), 1)
            cv2.putText(im, t[:7], tuple(int(v) for v in b.min(0) + [2, 11]), 0, 0.38, (120, 255, 120), 1)
        for t, pw, pts, *_ in ex.get('paths', []):
            cv2.polylines(im, [P(pts)], False, (0, 255, 160), max(1, int(pw * s / 3)))
        for q in ex.get('stairs', []):
            if q['kind'] == 'arc':
                for r in (q['r0'], q['r1']):
                    cv2.ellipse(im, tuple(int(v) for v in P([q['x'], q['y']])), (int(r * s), int(r * s)), 0, min(q['a0'], q['a1']), max(q['a0'], q['a1']), (0, 255, 160), 2)
                continue
            rot = q.get('rot', 0)
            cv2.polylines(im, [P(cv2.boxPoints(((float(q['x']), float(q['y'])), (float(q['w']), float(q['l'])), float(rot))))], True, (0, 255, 160), 2)
            up = np.radians(rot - 90)
            if q['kind'] == 'flight':                                  # arrow points to the top of the stair
                d = np.array([np.cos(up), np.sin(up)]) * q['l'] / 2 * .8
                cv2.arrowedLine(im, P(np.array([q['x'], q['y']]) - d), P(np.array([q['x'], q['y']]) + d), (0, 255, 160), 2)
    cv2.imwrite(a.out, im)
    print(a.out, im.shape[1], 'x', im.shape[0], f'(scale {s:.2f})')


if __name__ == '__main__':
    main()
