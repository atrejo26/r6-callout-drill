"""Things standing in doorways, and rooms nobody can walk into, in built models: python3 tools/map3d/reach.py <work>/model/<map> ...

Something in a doorway is often the painted face of the wall beside it, taken for a cabinet. Closed areas are mostly
right (shafts, ledges, roofs of the floor below): compare each with the picture."""
import json, os, sys

import cv2
import numpy as np

CELL = .04                                                                  # metres
OVERHEAD = {'globe', 'pendant', 'chandelier', 'lampion', 'trophy', 'leaves', 'vine', 'ivy', 'lantern', 'beam', 'girder', 'rubble', 'heap'}


def check(folder):
    m = json.load(open(os.path.join(folder, 'model.json')))
    M, (W, H) = m['metres_per_px'], m['size']
    size = int(H / CELL) + 1, int(W / CELL) + 1

    def fill(polys):
        out = np.zeros(size, np.uint8)
        for p in polys or []:
            one = np.zeros(size, np.uint8)
            for i, ring in enumerate(p):
                cv2.fillPoly(one, [np.int32([[x / CELL, (H - y) / CELL] for x, y in ring])], int(i == 0))
            out |= one
        return out

    def box(on, x, y, w, l, deg, value):
        cv2.fillPoly(on, [np.int32(np.round(cv2.boxPoints(((x / CELL, (H - y) / CELL), (max(w / CELL, 1), max(l / CELL, 1)), deg))))], value)

    for i, f in enumerate(m['floors']):
        if f['name'].startswith('Roof'):
            continue
        levels = [f, *f.get('parts', [])]
        every = lambda *keys: np.maximum.reduce([fill(g.get(k)) for g in levels for k in keys])
        slab, doors = every('slab', 'hatch', 'softfloor', 'hatch_rim'), every('doors')
        solid = every('walls', 'soft', 'windows', 'facade') | cv2.dilate(every('rail'), np.ones((3, 3), np.uint8))
        stairs, things, names = np.zeros(size, np.uint8), np.zeros(size, np.int32), {}
        for s in (s for g in levels + m['floors'][i - 1:i] for s in g.get('props', {}).get('stairs', [])):
            if s['kind'] == 'arc':
                cv2.circle(stairs, (int(s['x'] / CELL), int((H - s['y']) / CELL)), int(s.get('r1', 1) / CELL), 1, -1)
            else:
                box(stairs, s['x'], s['y'], s['w'], s['l'] + .16, s.get('rot', 0), 1)
        for it in (it for g in levels for it in g.get('props', {}).get('items', [])):
            it = [*it, *[None] * (10 - len(it))]
            lift = it[9] or 0
            if it[0] in OVERHEAD or lift > 1.4 or it[7] and it[7] + lift < .45:     # nothing one bumps into
                continue
            names[len(names) + 1] = it
            box(things, *it[1:6], len(names))
        n, _, stats, mid = cv2.connectedComponentsWithStats(doors, connectivity=8)
        for x, y, w, h, area, u, v in ((*stats[d], *mid[d]) for d in range(1, n)):
            if area * CELL ** 2 < .03:
                continue
            way, deep, side = np.zeros(size, bool), int(.45 / CELL), int(.15 / CELL)
            flat = w > h
            way[(slice(max(y - deep, 0), y + h + deep), slice(x + side, x + w - side)) if flat else (slice(y + side, y + h - side), slice(max(x - deep, 0), x + w + deep))] = True
            for k in np.unique(things[way & (solid == 0)]):
                share = ((things == k) & way).any(axis=0 if flat else 1).sum() / max(w, h)
                if k and share > .45:
                    t = names[k]
                    print(f"{m['map']} {f['name']}: {t[0]} at {t[1] / M:.0f},{(H - t[2]) / M:.0f} before {share:.0%} of the door at {u * CELL / M:.0f},{v * CELL / M:.0f}")
        free = ((slab | stairs | doors) > 0) & (solid == 0) & (things == 0)
        walk = cv2.erode(free.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11)))       # a body .44 m wide
        n, mark, stats, mid = cv2.connectedComponentsWithStats(walk, connectivity=8)
        joined = {int(np.argmax(stats[1:, 4])) + 1 if n > 1 else 0, *np.unique(mark[stairs > 0])}
        for d in set(range(1, n)) - joined:
            if stats[d][4] * CELL ** 2 > 1.2:
                print(f"{m['map']} {f['name']}: closed area of {stats[d][4] * CELL ** 2:.0f} m2 around {mid[d][0] * CELL / M:.0f},{mid[d][1] * CELL / M:.0f}")


if __name__ == '__main__':
    for folder in sys.argv[1:]:
        check(folder)
