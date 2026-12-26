"""What the walls of each room are made of, and what kind of shelf, desk or cupboard stands in it.

"rooms" in a map's props:
  "trim":   {"door": colour of the door frames, "window": of the window frames, "beam": of the beams over open passages}
  "kinds":  {name: {"up": [material, colour, ...], "low": [material, colour, ...], "h": height of the lower part, "rail": colour, "skirt": colour}}
  "<floor>": {"*": kind for every other room ("a|b": a for solid walls, b for those that can be broken), "<room>": kind, "@x,y": kind of the room at that place of the floor's picture,
              "faces": [[kind, x0, y0, x1, y1], ...] single walls whose face lies in that part of the picture; with "pillars" after the numbers only posts, round or square, up to 0.8 m
              "inside": [room, ...] rooms that lie indoors although their walls were taken for outer ones; "pillars": 0: boxes as high as the room keep their own colour}
  "looks":  {"<floor>": {"*" or room or "@x,y" (the room there) or "@@x,y" (the one thing there): {type: look}}}: a shelf becomes "shelf:books", see BUILD in viewer.html
  "stairs": {"kinds": {name: {...}}, "<floor>": {"*" or "@@x,y": name}}: how flights are built, see flight in viewer.html
A room is what walls, doors, windows and open passages close in. The model gets, per edge of a wall, the number of its kind in base 36 ("." = none).

    python rooms.py <folder> <props.json> [picture.png]     applies it to a model that is already built (and draws the rooms)
"""
import json
import math
import os
import re
import sys

import numpy as np
from shapely.geometry import Point, Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

SOLID = ('walls', 'soft', 'windows', 'doors', 'headers', 'facade')
DIGITS = '0123456789abcdefghijklmnopqrstuvwxyz'
region = lambda polys: unary_union([Polygon(p[0], p[1:]).buffer(0) for p in polys or [] if len(p) and len(p[0]) > 2])


def rooms_of(fl):
    """The rooms of a storey: [outline, names of the labels in it]."""
    every = (fl, *fl.get('parts', []))
    shut = unary_union([region(g.get(k)) for g in every for k in SOLID]).buffer(.03, join_style=2)
    hull = unary_union([Polygon(g.exterior) for u in [unary_union([shut] + [region(g.get(k)) for g in every for k in ('slab', 'softfloor')]).buffer(.05)] for g in getattr(u, 'geoms', [u])])
    free = hull - shut
    out = [[g, []] for g in getattr(free, 'geoms', [free]) if g.area > .25]
    for lb in [lb for g in every for lb in g.get('labels', [])]:
        at = Point(lb['x'], lb['y'])
        near = min(out, key=lambda r: r[0].distance(at), default=None)
        if near is not None and near[0].distance(at) < .4:
            near[1].insert(0 if lb.get('room') else len(near[1]), lb['name'])
    return out


def chosen(table, found, to_m, what):
    """Per room its entry in the table: by a place in it, by the name of a label in it, else the one for all."""
    pick, used = [table.get('*')] * len(found), set()
    for name, v in table.items():
        if name in ('*', 'faces', 'inside', 'pillars'):
            continue
        if name[0] == '@':
            at = Point(*to_m(*map(float, name[1:].split(','))))
            hits = [i for i, r in enumerate(found) if r[0].distance(at) < .15][:1]
        else:
            hits = [i for i, r in enumerate(found) if name in r[1]]
        if not hits:
            print(f'  !! {what}: no room {name}')
        for i in hits:
            pick[i] = v
            used.add(i)
    return pick


def apply(model, props):
    """Writes model['kinds'] and each floor's 'wear', and says more precisely what stands in the rooms."""
    spec, M, high = props.get('rooms'), model['metres_per_px'], model['size'][1]
    if not spec:
        return
    to_m = lambda x, y: (x * M, high - y * M)
    if 'stairs' in spec:
        flights(model, spec['stairs'], to_m)
    trim = spec.get('trim', {})
    model['trim'] = {k: v for k, v in trim.items() if k != 'beam'}
    if 'beam' in trim:
        for g in [g for fl in model['floors'] if fl.get('out') for g in (fl, *fl.get('parts', []))]:
            for it in g.get('props', {}).get('items', []):
                if it[0] == 'beam':
                    it[6] = [int(trim['beam'][q:q + 2], 16) for q in (1, 3, 5)]
    names = list(spec.get('kinds', {}))
    model['kinds'] = [spec['kinds'][k] for k in names]
    for fl in model['floors']:
        n, every = str(fl['n']), (fl, *fl.get('parts', []))
        looks = spec.get('looks', {}).get(n)
        if n not in spec and not looks or not fl.get('out'):
            continue
        found = rooms_of(fl)
        tree = STRtree([r[0] for r in found])
        if n in spec:
            pick = chosen(spec[n], found, to_m, f"{model['map']} floor {n}")
            own = [(k, bool(rest), box(*(min(p) for p in zip(to_m(a, b), to_m(c, d))), *(max(p) for p in zip(to_m(a, b), to_m(c, d))))) for k, a, b, c, d, *rest in spec[n].get('faces', [])]
            inside = [i for i, on in enumerate(chosen({'*': None, **{r: 1 for r in spec[n].get('inside', [])}}, found, to_m, f"{model['map']} inside {n}")) if on]
            if inside:
                for g in every:
                    come_in(g, [found[i][0] for i in inside])
            ends_in(every, [r[0] if pick[i] else None for i, r in enumerate(found)])
            for g in every if spec[n].get('pillars', 1) else []:
                for it in g.get('props', {}).get('items', []):
                    if it[0] == 'box' and (it[7] or 0) >= 2.95 and not (len(it) > 9 and it[9]):
                        i = int(tree.nearest(Point(it[1], it[2])))
                        if found[i][0].distance(Point(it[1], it[2])) < .05 and pick[i]:
                            it[0] = f"box:={names.index(pick[i].split('|')[0])}"
            for g in every:
                g['wear'] = {key: [wear(poly, out[i] if i < len(out) else [], found, tree, pick, own, names, key == 'soft') for i, poly in enumerate(g[key])]
                             for key in ('walls', 'soft', 'doors', 'windows', 'headers') if g.get(key) for out in [g.get('out', {}).get(key) or []]}
        if looks:
            pick = chosen({k: v for k, v in looks.items() if not re.match(r'@@', k)}, found, to_m, f"{model['map']} looks {n}")
            single = [(to_m(*map(float, k[2:].split(','))), v) for k, v in looks.items() if k.startswith('@@')]
            for g in every:
                for it in g.get('props', {}).get('items', []):
                    if not isinstance(it[0], str):
                        continue
                    if ':=' in it[0]:
                        continue
                    kind, at = it[0].split(':')[0], Point(it[1], it[2])
                    i = int(tree.nearest(at))
                    look = (pick[i] or {}).get(kind) if found[i][0].distance(at) < .6 else None
                    look = look or looks.get('*', {}).get(kind)
                    for p, v in single:
                        if math.dist(p, it[1:3]) < .35 and kind in v:
                            look = v[kind]
                    it[0] = f'{kind}:{look}' if look else kind


def ends_in(every, rooms):
    """The short end of a wall counts as an inner face if what is to be seen of it, beside the window or wall it meets, lies in a room."""
    keys, rooms = ('walls', 'soft', 'windows', 'doors'), [r for r in rooms if r]
    solid = STRtree([Polygon(p[0]).buffer(0) for g in every for key in keys for p in g.get(key) or []])
    tree = STRtree(rooms) if rooms else None
    for g in every if rooms else []:
        for key in ('walls', 'soft'):
            for poly, rows in zip(g.get(key) or [], g.get('out', {}).get(key) or []):
                ring, row = np.array(poly[0], float), list(rows[0]) if rows else []
                area = float(np.sum(ring[:, 0] * np.roll(ring[:, 1], -1) - np.roll(ring[:, 0], -1) * ring[:, 1]))
                for k in range(min(len(ring), len(row))):
                    a, b = ring[k], ring[(k + 1) % len(ring)]
                    L = float(np.hypot(*(b - a)))
                    if row[k] != '1' or not 1e-3 < L < 1:
                        continue
                    o = np.array([(b - a)[1], -(b - a)[0]]) / L * (1 if area > 0 else -1) * .03
                    seen = [q for q in (Point(*(a + (b - a) * f + o)) for f in np.linspace(.04, .96, 13)) if not len(solid.query(q, 'within'))]
                    if seen and all(len(tree.query(q, 'dwithin', .05)) for q in seen):
                        row[k] = '0'
                if rows:
                    rows[0] = ''.join(row)


def come_in(g, regions):
    """Faces that look into one of these rooms are inner ones."""
    for key in ('walls', 'soft', 'windows', 'doors', 'headers'):
        for poly, rows in zip(g.get(key) or [], g.get('out', {}).get(key) or []):
            for j, ring in enumerate(poly[:len(rows)]):
                ring = np.array(ring, float)
                turn = (1 if float(np.sum(ring[:, 0] * np.roll(ring[:, 1], -1) - np.roll(ring[:, 0], -1) * ring[:, 1])) > 0 else -1) * (1 if j == 0 else -1)
                row = list(rows[j])
                for k in range(min(len(ring), len(row))):
                    a, b = ring[k], ring[(k + 1) % len(ring)]
                    L = float(np.hypot(*(b - a)))
                    if row[k] == '1' and L > 1e-6 and any(r.distance(Point(*((a + b) / 2 + np.array([(b - a)[1], -(b - a)[0]]) / L * turn * .12))) < .05 for r in regions):
                        row[k] = '0'
                rows[j] = ''.join(row)


def flights(model, spec, to_m):
    for fl in model['floors']:
        table = spec.get(str(fl['n']), spec.get('*'))
        table = {'*': table} if isinstance(table, str) else table
        for g in (fl, *fl.get('parts', [])):
            for s in g.get('props', {}).get('stairs', []) if table else []:
                name = next((v for k, v in table.items() if k[0] == '@' and math.dist(to_m(*map(float, k[2:].split(','))), (s['x'], s['y'])) < 1), table.get('*'))
                if name:
                    s.update(spec['kinds'][name] if s['kind'] != 'flight' else {'look': spec['kinds'][name]})


def wear(poly, out, found, tree, pick, own, names, soft):
    rows, one = [], lambda v: v and v.split('|')[-1 if soft else 0]
    ends = np.array(poly[0], float)
    size = np.ptp(ends, axis=0)
    small = size.max() < .8 and size.max() < 1.4 * size.min()
    for j, ring in enumerate(poly):
        ring, row = np.array(ring, float), ''
        area = float(np.sum(ring[:, 0] * np.roll(ring[:, 1], -1) - np.roll(ring[:, 0], -1) * ring[:, 1]))
        turn = (1 if area > 0 else -1) * (1 if j == 0 else -1)
        for k in range(len(ring)):
            a, b = ring[k], ring[(k + 1) % len(ring)]
            L = float(np.hypot(*(b - a)))
            if L < 1e-6 or (out[j][k] if j < len(out) and k < len(out[j]) else '0') == '1':
                row += '.'
                continue
            o = np.array([(b - a)[1], -(b - a)[0]]) / L * turn
            votes = {}
            for f in (.2, .5, .8):
                at = Point(*(a + (b - a) * f + o * .12))
                i = int(tree.nearest(at))
                d = found[i][0].distance(at)
                name = one(next((kd for kd, few, r in own if (small or not few) and r.contains(at)), pick[i] if d < .6 else None))
                votes[name] = votes.get(name, 0) + (2 if d < .02 else 1)
            name = max(votes, key=votes.get)
            row += DIGITS[names.index(name)] if name else '.'
        rows.append(row)
    return rows


def picture(model, path):
    """Every storey with its rooms numbered: name and place."""
    import cv2
    M, high, tiles = model['metres_per_px'], model['size'][1], []
    for fl in model['floors']:
        if not fl.get('out'):
            continue
        found, every = rooms_of(fl), (fl, *fl.get('parts', []))
        b = unary_union([r[0] for r in found]).bounds
        S = 1500 / max(b[2] - b[0], b[3] - b[1])
        px = lambda q: np.int32([[(x - b[0]) * S + 20, (b[3] - y) * S + 20] for x, y in q])
        im = np.full((int((b[3] - b[1]) * S) + 40, int((b[2] - b[0]) * S) + 40, 3), 255, np.uint8)
        for i, (g, _) in enumerate(found):
            cv2.fillPoly(im, [px(g.exterior.coords)] + [px(r.coords) for r in g.interiors], [int(v) for v in 200 + 50 * np.sin(np.array([i, i * 1.7 + 1, i * 2.3 + 2]))])
        for key, c in (('walls', (60, 60, 60)), ('soft', (60, 170, 230)), ('windows', (230, 160, 60)), ('doors', (120, 200, 120)), ('headers', (200, 160, 200))):
            for g in every:
                for p in g.get(key) or []:
                    cv2.fillPoly(im, [px(r) for r in p], c)
        for g, who in found:
            at = g.representative_point()
            x, y = px([(at.x, at.y)])[0]
            text = [who[0] if who else '-', f'@{at.x / M:.0f},{(high - at.y) / M:.0f}'] if g.area > 1.2 else ['.']
            for q, t in enumerate(text):
                for c, w in (((255, 255, 255), 4), ((0, 0, 0), 1)):
                    cv2.putText(im, t, (int(x) - 30, int(y) + 17 * q), 0, .5, c, w, cv2.LINE_AA)
        cv2.putText(im, f"{model['map']} {fl['n']}", (8, 16), 0, .6, (0, 0, 200), 2)
        tiles.append(im)
    h = max(t.shape[0] for t in tiles)
    cv2.imwrite(path, np.hstack([cv2.copyMakeBorder(t, 0, h - t.shape[0], 0, 12, cv2.BORDER_CONSTANT, value=(0, 0, 0)) for t in tiles]))


if __name__ == '__main__':
    path = os.path.join(sys.argv[1], 'model.json')
    model, props = json.load(open(path)), json.load(open(sys.argv[2]))
    if len(sys.argv) > 3:
        picture(model, sys.argv[3])
    apply(model, props)
    json.dump(model, open(path, 'w'), separators=(',', ':'))
