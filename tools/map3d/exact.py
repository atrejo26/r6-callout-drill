"""Real walls and openings. The drawings paint walls far thicker than they are and set doors by eye. Bullet marks in recorded
matches lie on the true faces: props/exact/<id>.json keeps, per floor, in the model's metres,
  faces  [nx, ny, d, s0, s1]  a true wall face: n . p = d, from s0 to s1 along (-ny, nx)
  doors / windows  [x, y, degrees, width]  the true middle and width of an opening
  soft   [nx, ny, d, s0, s1, thickness]  the middle line of a breakable wall
  thin, thick  how thick inner and outer walls are.
Every face of the drawn walls moves to its true place; faces nobody has marked follow the one they are in line with, or the
other side of their wall, or the usual thickness. Points are neither added nor taken away: pictures and flags belong to a ring's sides."""
import json
import math
import os
import re

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union
from shapely.validation import explain_validity

KEYS = ('walls', 'soft', 'windows', 'doors', 'headers')


def load(here, mid):
    p = os.path.join(here, 'props', 'exact', mid + '.json')
    return json.load(open(p)) if os.path.exists(p) and not os.environ.get('DRAWN') else None


def solid_of(fl, keys=KEYS + ('facade',)):
    return unary_union([Polygon(r[0], r[1:]).buffer(0) for k in keys for r in fl.get(k) or [] if len(r[0]) > 2])


def oblong(ring):
    """middle, direction along the wall, length, thickness of a door or window"""
    r = np.array(ring, float)
    s = [r[(i + 1) % 4] - r[i] for i in range(4)]
    a, b = (s[0] - s[2]) / 2, (s[1] - s[3]) / 2
    if np.hypot(*a) < np.hypot(*b):
        a, b = b, a
    return r.mean(0), a / np.hypot(*a), float(np.hypot(*a)), float(np.hypot(*b))


def lying(ring, u0):
    """the same, for an opening known to run along u0, though it may be deeper than wide"""
    c, u, w, t = oblong(ring)
    if u0 is not None:
        if abs(u @ u0) < .7:
            u, w, t = np.array([-u[1], u[0]]), t, w
        if u @ u0 < 0:
            u = -u
    return c, u, w, t


class Side:
    __slots__ = 'key ring i a b L t n c d s0 s1 th inner out by sure other'.split()


def sides(fl):
    sol = solid_of(fl).buffer(.012)
    shapely.prepare(sol)
    out = []
    for key in KEYS:
        for pi, poly in enumerate(fl.get(key) or []):
            flags = (fl.get('out') or {}).get(key) or []
            for ri, ring in enumerate(poly):
                r = np.array(ring, float)
                n = len(r) - (len(r) > 1 and np.allclose(r[0], r[-1]))
                r = r[:n]
                area = np.sum(r[:, 0] * np.roll(r[:, 1], -1) - np.roll(r[:, 0], -1) * r[:, 1])
                sign = (1 if area > 0 else -1) * (-1 if ri else 1)
                for i in range(n):
                    s = Side()
                    s.key, s.ring, s.i, s.a, s.b = key, ring, i, r[i], r[(i + 1) % n]
                    s.L = float(np.hypot(*(s.b - s.a)))
                    if s.L < 1e-6:
                        s.t = s.n = np.zeros(2)
                        s.th, s.inner, s.out, s.by, s.sure, s.d, s.s0, s.s1, s.c = 0, True, False, 0., 1, 0, 0, 0, s.a
                        out.append(s)
                        continue
                    s.t = (s.b - s.a) / s.L
                    s.n = np.array([s.t[1], -s.t[0]]) * sign
                    s.c = (s.a + s.b) / 2
                    s.d = float(s.n @ s.c)
                    u = np.array([-s.n[1], s.n[0]])
                    s.s0, s.s1 = sorted((float(u @ s.a), float(u @ s.b)))
                    s.inner = bool(shapely.contains_xy(sol, *(s.c + s.n * .04)))
                    q = np.arange(.02, 1.3, .01)
                    th = []
                    for f in (.2, .5, .8):
                        v = ~shapely.contains_xy(sol, *(s.a + (s.b - s.a) * f - s.n * q[:, None]).T)
                        th.append(q[np.argmax(v)] - .012 if v.any() else 9.)
                    s.th = float(np.median(th))
                    f = flags[pi][ri] if pi < len(flags) and ri < len(flags[pi]) else ''
                    s.out = i < len(f) and f[i] == '1'
                    s.by, s.sure, s.other = None, 0, None
                    out.append(s)
    return out


def arms(fl, soft):
    """A breakable wall drawn round a corner in one piece whose two arms are thin: each arm becomes a wall of its own, and they meet."""
    flags = [f['soft'] for f in (fl.get('out'), fl.get('glow'), (fl.get('skin') or {}).get('at')) if f and f.get('soft')]
    for i, poly in enumerate(list(fl.get('soft') or [])):
        ring = poly[0][:-1] if poly[0][0] == poly[0][-1] else poly[0]
        P = Polygon(ring).buffer(0)
        own = []
        for x, y, d, s0, s1, T in soft:
            n, u = np.array([x, y]), np.array([-y, x])
            line = LineString([n * d + u * (s0 + .1), n * d + u * (s1 - .1)])
            if line.intersection(P).length > .8 * line.length:
                own.append([n, u, d, s0, s1, T])
        if len(own) != 2 or len(ring) < 6 or abs(own[0][0] @ own[1][0]) > .2 or len(poly) > 1:
            continue
        old = [(j, np.array(a, float), np.array(b, float)) for j, (a, b) in enumerate(zip(ring, ring[1:] + ring[:1]))]
        ccw = Polygon(ring).exterior.is_ccw
        looks = [f[i][0] if i < len(f) and f[i] else None for f in flags]
        for k, (n, u, d, s0, s1, T) in enumerate(own):
            N, _, D, _, _, W = own[1 - k]
            at = D * (N @ u)                                    # where the other arm's middle line crosses this one
            for e in (s0, s1):
                if abs(at - e) < 1.2 and abs(at - e) == min(abs(at - s0), abs(at - s1)):
                    reach = at + (W / 2 if k == 0 else -W / 2) * (1 if e == s1 else -1)        # one runs through, the other ends at it
                    s0, s1 = (reach, s1) if e == s0 else (s0, reach)
                    break
            q = [n * (d + T / 2 * a) + u * b for a, b in ((-1, s0), (1, s0), (1, s1), (-1, s1))]
            if Polygon(q).exterior.is_ccw != ccw:
                q = q[::-1]
            new = [[round(float(v), 3) for v in p] for p in q]
            look = []
            for a, b in zip(q, q[1:] + q[:1]):
                t = (b - a) / max(np.hypot(*(b - a)), 1e-9)
                look.append(max(old, key=lambda o: ((o[2] - o[1]) @ t) / max(np.hypot(*(o[2] - o[1])), 1e-9) * 10 - np.hypot(*((o[1] + o[2]) / 2 - (a + b) / 2)))[0])
            if k == 0:
                poly[0][:] = new
            else:
                fl['soft'].append([new])
            for f, src in zip(flags, looks):
                cell = [src[j] if src and j < len(src) else None for j in look]
                cell = ''.join(c or '0' for c in cell) if isinstance(src, str) else cell
                if k == 0:
                    if src:
                        f[i] = [cell]
                else:
                    f.append([cell])


def apply(fl, data, name='', cuts=()):
    """Moves the faces of floor fl. data: this floor's entry; cuts: outlines along which it was split into parts;
    returns the openings as (old, new) oblongs and the moved faces."""
    specks(fl)
    level(fl)
    arms(fl, data.get('soft', []))
    solid = unary_union([Polygon(q[0], q[1:]).buffer(0) for key in ('walls', 'soft', 'doors', 'windows') for q in fl.get(key) or []])
    whole = set()                                               # round columns with a measured middle and radius
    for x, y, r, x0, y0 in data.get('round', []):
        for poly in fl.get('walls') or []:
            P = Polygon(poly[0])
            if len(poly[0]) > 6 and np.hypot(P.centroid.x - x0, P.centroid.y - y0) < .25 and 4 * math.pi * P.area / P.length ** 2 > .7 and P.area < 2:
                c = np.array(P.centroid.coords[0])
                poly[0][:] = [[round(float(v), 3) for v in np.array([x, y]) + r * (np.array(q, float) - c) / np.hypot(*(np.array(q, float) - c))] for q in poly[0]]
                whole.add(id(poly[0]))
    S = sides(fl)
    for s in S:
        if id(s.ring) in whole:
            s.by, s.sure = 0., 3
    if cuts:                                                    # where a wall was cut in two is no face of it
        line = unary_union([Polygon(c).exterior for c in cuts])
        for s in S:
            if not s.inner and s.L > .03 and max(line.distance(Point(*z)) for z in (s.a, s.b, s.c)) < .13:
                s.inner = True
    thin, thick = data.get('thin', .17), data.get('thick', .34)
    F = [(np.array(f[:2]), *f[2:5]) for f in data.get('faces', []) if len(f) < 6]
    free = [s for s in S if not s.inner]
    usual = [s.th for s in free if s.th < .9 and not s.out and s.key == 'walls' and s.L > .8]
    excess = max(0., (float(np.median(usual)) - thin) / 2) if usual else 0.
    before = [(key, *oblong(poly[0][:4]), poly[0]) for key in ('doors', 'windows') for poly in fl.get(key) or [] if len(poly[0]) - (poly[0][0] == poly[0][-1]) == 4]
    held = joined(fl)
    opened, moved = [], []
    # openings: their two ends
    for key in ('doors', 'windows'):
        real = data.get(key, [])
        for poly in fl.get(key) or []:
            if len(poly[0]) - (poly[0][0] == poly[0][-1]) != 4:
                continue
            c, u, w, t = oblong(poly[0][:4])
            best = None
            for x, y, deg, W, *drawn in real:
                e = np.array([x, y]) - c
                v = np.array([math.cos(math.radians(deg)), math.sin(math.radians(deg))])
                if drawn:                                       # drawn at another place along the wall
                    if abs(v @ u) > .97 and np.hypot(*(np.array(drawn[:2]) - c)) < .35:
                        best = (-1, float(e @ u), W)
                        moved.append(c + u * float(e @ u))
                    continue
                if abs(v @ u) > .97 and abs(e @ np.array([-u[1], u[0]])) < .45 and abs(e @ u) < max(.75, w / 2):
                    if best is None or abs(e @ u) < best[0]:
                        best = (abs(e @ u), float(e @ u), W)
            if best:
                lo, hi = best[1] - best[2] / 2, best[1] + best[2] / 2
            elif key == 'doors' and data.get('door') and .8 < w < data['door'][1]:
                lo, hi = -.5, .5
            elif key == 'windows' and data.get('window') and data['window'][0] < w < data['window'][1]:
                lo, hi = -data['window'][2] / 2, data['window'][2] / 2
            else:
                continue
            opened.append((key, c, u, w, t, lo, hi, poly[0]))
    for key, c, u, w, t, lo, hi, ring in opened:
        v = np.array([-u[1], u[0]])
        for s in S:
            if s.L < .03 or abs(s.n @ u) < .97:
                continue
            e = s.c - c
            if abs(e @ v) > t / 2 + .1:
                continue
            for old, new in ((-w / 2, lo), (w / 2, hi)):
                if abs(e @ u - old) < (.02 if s.ring is ring else .07) and (s.ring is ring or s.inner):
                    s.by, s.sure = float((new - old) * (s.n @ u)), 3
    # breakable walls whose panels are full of holes: the marks run along their middle
    for s in free:
        if s.key == 'soft' and s.by is None and s.L > .3:
            for x, y, d, s0, s1, T in data.get('soft', []):
                turn = x * s.n[0] + y * s.n[1]
                u = np.array([-y, x])
                on = min(max(u @ s.a, u @ s.b), s1) - max(min(u @ s.a, u @ s.b), s0)
                by = (d - np.array([x, y]) @ s.c) * np.sign(turn) + T / 2
                if abs(turn) > .985 and on > .6 * s.L and abs(by) < 1:
                    s.by, s.sure = float(by), 3
                    break
    # faces with marks of their own; a short one rather goes along with the long one it is in line with
    def own(lo, hi, reach):
        for s in free:
            if s.by is not None or not lo <= s.L < hi:
                continue
            best = None
            for n, d, s0, s1 in F:
                off = d - n @ s.c                               # a side drawn a little slanted: measured at its middle
                if n @ s.n > .985 and abs(off) < reach:
                    q = sorted((n[0] * z[1] - n[1] * z[0]) for z in (s.a, s.b))
                    on = min(q[1], s1) - max(q[0], s0)
                    if on > .3 * s.L or on > .6:
                        r = (on - 2 * abs(off), off)
                        best = max(best or r, r)
            if best:
                s.by, s.sure = float(best[1]), 2
    # walls that are drawn at quite another place: [.., where the drawing has this face]
    for s in free:
        for x, y, d, s0, s1, *old in data.get('faces', []):
            n = np.array([x, y])
            if old and s.by is None and s.L > .08 and n @ s.n > .985 and abs(old[0] - n @ s.c) < .3:
                q = sorted((x * z[1] - y * z[0]) for z in (s.a, s.b))
                on = min(q[1], s1) - max(q[0], s0)
                if on > .3 * s.L or on > .6:
                    s.by, s.sure = float(d - n @ s.c), 2
    own(.4, 1e9, .45)
    # faces in one line, also across doors
    order = sorted(free, key=lambda s: (round(math.degrees(math.atan2(s.n[1], s.n[0])) / 2), s.d))
    lines, last = [], None
    for s in order:
        if last is not None and s.n @ last.n > .999 and abs(s.d - last.d) < .02:
            lines[-1].append(s)
        else:
            lines.append([s])
        last = s
    for line in lines:
        sure = [s for s in line if s.sure == 2 and s.L > .25]
        for s in line:
            if s.by is None and s.L > .03:
                near = [(max(s.s0 - q.s1, q.s0 - s.s1, 0), -q.L, q.by) for q in sure]
                if near and min(near)[0] < 3:
                    s.by, s.sure = min(near)[2], 1
        for s in sure:                                          # a step of less than 3 cm is none
            q = [(p.L, p.by) for p in sure if abs(p.by - s.by) < .03 and max(s.s0 - p.s1, p.s0 - s.s1, 0) < 6]
            s.by = float(np.average([b for _, b in q], weights=[l for l, _ in q]))
    own(.08, .4, .2)
    # an outer wall as thick as they are on this map, from its inner face: where walls are drawn too thick for the plan ("outer")
    if data.get('outer'):
        inside = [q for q in free if q.sure == 2 and not q.out and q.key in ('walls', 'soft', 'windows') and q.L > .5]
        for s in free:
            if s.by is None and s.out and s.L > .3:
                got = []
                for q in inside:
                    back = s.d + q.d                            # how far behind it the drawing has the inner face
                    if q.n @ s.n < -.995 and .3 < back < 1.5 and min(s.s1, -q.s0) - max(s.s0, -q.s1) > min(1., .5 * s.L):
                        got.append(data['outer'] - back - q.by)
                if got and -1.2 < max(got) < .1:
                    s.by, s.sure = float(max(got)), 1
    # the rest: from the other side of the wall, or as thick as such walls are
    for s in free:
        if s.by is None and s.th < 1.2:
            u = np.array([-s.n[1], s.n[0]])
            for q in free:
                if q.sure in (1, 2) and q.n @ s.n < -.985 and abs(q.n @ (s.c - s.n * s.th) - q.d) < .05 and min(s.s1, -q.s0) - max(s.s0, -q.s1) > .3 * min(s.L, q.L):
                    if s.other is None or q.sure > s.other[1]:
                        s.other = (q.by, q.sure, q.out)
    for s in free:
        if s.by is not None:
            continue
        if s.th > .9:                                           # a block, or the end of a wall
            s.by = -excess if s.L < .9 else -min(excess, .05) if 'block' not in data else data['block']
            continue
        T = thick if s.out or (s.other and s.other[2]) else thin
        T = min(T, s.th + .05) if s.th > .1 else s.th
        s.by = T - s.th - s.other[0] if s.other else (T - s.th) / 2
        if s.other and abs(s.by) > max(s.th * .6, .1):
            s.by = (T - s.th) / 2
    for s in S:
        if s.by is None:
            s.by = 0.
    # doors, windows and soft walls lie in the wall they are part of: its faces are theirs
    wall = [s for s in free if s.key == 'walls' and s.L > .12]
    for s in free:
        if s.key in ('walls', 'headers') or s.sure == 3 or s.L < .25:
            continue
        near = []
        for q in wall:
            off = q.d - q.n @ s.c
            if q.n @ s.n > .997 and abs(off) < max(.2, excess * 1.5 + .08):
                k = sorted((q.n[0] * z[1] - q.n[1] * z[0]) for z in (s.a, s.b))
                gap = max(k[0] - q.s1, q.s0 - k[1])
                if gap < .12:
                    near.append((q.L * (1 + q.sure), off + q.by))
        if near and not (s.key == 'soft' and s.sure == 2 and abs(max(near)[1] - s.by) > .08):
            s.by, s.sure = max(near)[1], max(s.sure, 1)
    # thinner than a wall can be: one side went in line with a face of something else, so the less certain one follows the other
    for s in sorted(wall, key=lambda s: (s.sure, -abs(s.by))):
        if not .1 < s.th < 1.2 or s.sure > 2 or s.L < .3:
            continue
        back = []
        for q in wall:
            on = min(s.s1, -q.s0) - max(s.s0, -q.s1)
            if q.n @ s.n < -.985 and abs(q.n @ (s.c - s.n * s.th) - q.d) < .05 and on > .5 * s.L:
                back.append((on, s.th + s.by + q.by, q))
        if back:
            on, now, q = max(back, key=lambda z: z[0])
            if now < (.13 if s.sure < 2 else .1) and ((s.sure, -abs(s.by)) <= (q.sure, -abs(q.by)) or s.sure <= q.sure and on <= .5 * q.L):
                T = min(thick if s.out or q.out else thin, s.th + .05)
                if T > now + .02:
                    s.by, s.sure = float(T - s.th - q.by), 1
    # new rings
    moved, bad, rings = [], 0, {}
    for s in S:
        rings.setdefault(id(s.ring), []).append(s)
    flags = [f for f in (fl.get('out'), fl.get('glow'), (fl.get('skin') or {}).get('at')) if f]
    for key in KEYS:
        for i, poly in enumerate(fl.get(key) or []):
            new = []
            for ring in poly:
                E = rings[id(ring)]
                closed = len(ring) > 1 and ring[0] == ring[-1]
                for _ in range(30):                             # a short piece between two that move towards each other keeps a little
                    q = corner(E, 1)
                    turned = [i for i, e in enumerate(E) if e.L > .04 and (q[(i + 1) % len(q)][0] - q[i][-1]) @ e.t < .012]
                    if not turned:
                        break
                    for i in turned:
                        for e in (E[i - 1], E[(i + 1) % len(E)]):
                            e.by *= .8
                q, held_back = settle(E)
                bad += held_back
                new.append((ring, q, closed))
            for j, (ring, q, closed) in enumerate(new):
                for f in flags:                                 # a step between two sides looks like the one before it
                    row = f.get(key) or []
                    if i < len(row) and row[i] and j < len(row[i]) and row[i][j] and len(row[i][j]) >= len(q):
                        r = row[i][j]
                        more = [v for k, c in enumerate(q) for v in ([r[k - 1 if k else len(q) - 1]] if len(c) > 1 else []) + [r[k]]] + list(r[len(q):])
                        row[i][j] = ''.join(more) if isinstance(r, str) else more
                pts = [[round(float(x), 3), round(float(y), 3)] for c in q for x, y in c]
                ring[:] = pts + ([list(pts[0])] if closed else [])
    align(fl, {id(ring): u for _, _, u, _, _, ring in before})
    jambs(fl)
    slant = square(fl, S)
    spikes = tidy(fl)
    mended = mend(fl, held, moved)
    slant += square(fl, S)
    spikes += fingers(fl) + bumps(fl, S)
    carved = carve(fl, [np.array(z) for z in data.get('shut', [])], moved)
    for x0, y0, x1, y1, *lintel in data.get('gone', []):        # nothing stands here, players walk through; lintel: but the wall goes on above them
        hole = shapely.box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        for key in ('walls', 'soft'):
            for poly in list(fl.get(key) or []):
                was = Polygon(poly[0], poly[1:]).buffer(0)
                if was.intersection(hole).area < 1e-4:
                    continue
                left = [g for g in getattr(was - hole, 'geoms', [was - hole]) if g.geom_type == 'Polygon' and g.area > .004]
                recut(fl, key, poly, left)
                if lintel and lintel[0]:
                    fl.setdefault('headers', []).extend([[[round(x, 3), round(y, 3)] for x, y in g.exterior.coords]] for g in getattr(was & hole, 'geoms', [was & hole]) if g.geom_type == 'Polygon' and g.area > .01)
    shaved = shave(fl)
    reached = reach(fl, solid, [shapely.box(min(q[0], q[2]), min(q[1], q[3]), max(q[0], q[2]), max(q[1], q[3])) for q in data.get('gone', [])])
    done = [(k, c, u, w, t, *oblong(ring[:4])) for k, c, u, w, t, ring in before]
    for _, _, u, _, _, c2, u2, _, _, ring in [(*d, b[-1]) for d, b in zip(done, before)]:
        if abs(u @ u2) < .7:                                    # deeper than wide: its first side tells which way it lies
            closed = ring[0] == ring[-1]
            r = [list(z) for z in (ring[:-1] if closed else ring)]
            r = r[1:] + r[:1]
            ring[:] = r + ([list(r[0])] if closed else [])
            e = np.array(r[1]) - np.array(r[0])
            if abs(e @ u) < .7 * np.hypot(*e):
                r = r[1:] + r[:1]
                ring[:] = r + ([list(r[0])] if closed else [])
            fl.setdefault('deep', []).append([round(float(v), 3) for v in c2])
    n = sum(s.L for s in free if s.sure == 2), sum(s.L for s in free if s.sure == 1), sum(s.L for s in free)
    print(f'{name}: real walls: {n[0] / max(n[2], 1):.0%} of the faces measured, {n[1] / max(n[2], 1):.0%} in line with such; {len(opened)} of {len(done)} openings set, {mended} gaps beside them closed, {spikes} spikes cut, {slant} slants squared, {carved} walls kept out of openings, {reached} ends brought up to their wall, {shaved} cleaned of slivers' + (f'; {bad} outlines held back somewhere' if bad else ''))
    return done, [s for s in free if s.L > .1]


def corner(E, scale):
    """the ring's corners once each side has moved outwards by its .by: one point each, two where a face goes on with a step"""
    out = []
    for p, q in zip([E[-1]] + E[:-1], E):                       # the point where p ends and q starts
        x = q.a
        cross = p.t[0] * q.t[1] - p.t[1] * q.t[0]
        if abs(cross) > .12:
            a, b = x + p.n * p.by * scale, x + q.n * q.by * scale
            k = ((b - a)[0] * q.t[1] - (b - a)[1] * q.t[0]) / cross
            y = a + p.t * k
            if np.hypot(*(y - x)) > 1.6 or abs(cross) < .5 and np.hypot(*(y - x)) > .45:
                y = x + (p.n * p.by + q.n * q.by) * scale / 2
        elif abs(p.by - q.by) * scale > .012 and min(p.L, q.L) > .04 and p.t @ q.t > 0:
            out.append([x + p.n * p.by * scale, x + q.n * q.by * scale])
            continue
        else:
            y = x + ((p.n * p.by * p.L + q.n * q.by * q.L) / max(p.L + q.L, 1e-6)) * scale
        out.append([y])
    return out


def settle(E):
    """The ring's corners once its sides have moved. Where it would cross itself, the sides there stay back, and only those. -> corners, whether any did"""
    back = False
    for _ in range(60):
        q = corner(E, 1)
        turned = [i for i, s in enumerate(E) if s.L > .04 and (q[(i + 1) % len(q)][0] - q[i][-1]) @ s.t < .004]
        near = {(i + o) % len(E) for i in turned for o in (-1, 0, 1)}
        if not turned:
            pts = [z for c in q for z in c]
            P = Polygon(pts) if len(pts) > 2 else None
            if P is None or P.is_valid:
                return q, back
            at = [float(v) for v in re.findall(r'-?[\d.]+(?:e-?\d+)?', explain_validity(P).split('[')[-1])[:2]]
            if len(at) < 2:
                break
            line = [LineString([q[i][-1], q[(i + 1) % len(q)][0]]).distance(Point(at)) for i in range(len(E))]
            near = {i for i, d in enumerate(line) if d < max(.02, min(line) + .02)}
            near |= {(i + o) % len(E) for i in near for o in (-1, 1)}
        back = True
        for i in near:
            E[i].by *= .6
    for s in E:
        s.by = 0.
    return corner(E, 1), True


def level(fl):
    """A door or window drawn a few degrees askew lies as the wall does."""
    long = []
    for key in ('walls', 'soft'):
        for poly in fl.get(key) or []:
            for ring in poly:
                r = np.array(ring, float)
                for a, b in zip(r, np.roll(r, -1, 0)):
                    if np.hypot(*(b - a)) > .6:
                        long.append((a, b, float(np.hypot(*(b - a)))))
    for key in ('doors', 'windows'):
        for poly in fl.get(key) or []:
            ring = poly[0]
            if len(ring) - (ring[0] == ring[-1]) != 4:
                continue
            c, u, w, t = oblong(ring[:4])
            best = None
            for a, b, L in long:
                d = (b - a) / L
                d = d if d @ u > 0 else -d
                off = abs(d[0] * u[1] - d[1] * u[0])
                if d @ u > .9 and np.hypot(*((a + b) / 2 - c)) < L / 2 + w / 2 + .4 and (best is None or off < best[0]):
                    best = (off, d)
            if best and .012 < best[0] < .11:
                d = best[1]
                v = np.array([-d[1], d[0]])
                m = [((np.array(z) - c) @ u > 0, (np.array(z) - c) @ np.array([-u[1], u[0]]) > 0) for z in ring]
                ring[:] = [[round(float(x), 3) for x in c + d * (w / 2 if i else -w / 2) + v * (t / 2 if j else -t / 2)] for i, j in m]


def specks(fl):
    """Holes in a wall smaller than a hand are faults of the drawing."""
    for key in ('walls', 'soft'):
        for i, poly in enumerate(fl.get(key) or []):
            for j in range(len(poly) - 1, 0, -1):
                if Polygon(poly[j]).area < .03:
                    del poly[j]
                    for flags in (fl.get('out'), fl.get('glow'), (fl.get('skin') or {}).get('at')):
                        row = (flags or {}).get(key) or []
                        if i < len(row) and row[i] and j < len(row[i]):
                            del row[i][j]


def bumps(fl, S):
    """A short step out of a wall and back, or into it, where none is drawn, comes from faces that moved apart: the wall goes straight on."""
    flags = [f for f in (fl.get('out'), fl.get('glow'), (fl.get('skin') or {}).get('at')) if f]
    drawn = [s for s in S if .03 < s.L < .95]
    n = 0
    for key in ('walls', 'soft'):
        for i, poly in enumerate(fl.get(key) or []):
            for j, ring in enumerate(poly):
                closed = ring[0] == ring[-1]
                while len(ring) - closed > 6:
                    m = len(ring) - closed
                    q = np.array(ring[:m], float)
                    for k in range(m):
                        z = [q[(k + o) % m] for o in range(-2, 4)]
                        e = [b - a for a, b in zip(z, z[1:])]              # along, step, the bump's face, step back, along
                        l = [max(float(np.hypot(*x)), 1e-9) for x in e]
                        if not (l[2] < .7 and .012 < l[1] < .5 and .012 < l[3] < .5 and l[0] > .05 and l[4] > .05):
                            continue
                        t = e[2] / l[2]
                        if min(e[0] @ t / l[0], e[4] @ t / l[4]) < .99 or max(abs(e[1] @ t) / l[1], abs(e[3] @ t) / l[3]) > .1 or e[1] @ e[3] > 0:
                            continue
                        c = (z[2] + z[3]) / 2
                        if any(abs(s.t @ t) > .98 and np.hypot(*(s.c - c)) < .45 and abs(s.L - l[2]) < .25 for s in drawn):
                            continue
                        # the face goes to the nearer of its neighbours' lines
                        new = [q[o] for o in range(m) if o not in (k, (k + 1) % m)]
                        gone = {k, (k + 1) % m}
                        put = z[4] - t * l[2] if l[3] <= l[1] else z[1] + t * l[2]
                        if l[3] <= l[1]:                                    # keeps the first step, shorter: its end moves
                            new, gone, spot, at = [x.copy() for x in q], {(k + 1) % m, (k + 2) % m}, k, put
                        else:
                            new, gone, spot, at = [x.copy() for x in q], {(k - 1) % m, k}, (k + 1) % m, put
                        new[spot] = at
                        new = [x for o, x in enumerate(new) if o not in gone]
                        P = Polygon(new)
                        if P.is_valid and P.area > .6 * Polygon(q).area:
                            break
                    else:
                        break
                    for h in flags:
                        row = h.get(key) or []
                        if i < len(row) and row[i] and j < len(row[i]) and row[i][j] and len(row[i][j]) >= m:
                            r = list(row[i][j])
                            if spot == k:                                   # the long side after the bump now starts at its foot
                                r[k] = r[(k + 2) % m]
                            r = [x for o, x in enumerate(r) if o not in gone]
                            row[i][j] = ''.join(r) if isinstance(row[i][j], str) else r
                    ring[:] = [[round(float(x), 3) for x in y] for y in new]
                    if closed:
                        ring.append(list(ring[0]))
                    n += 1
    return n


def jambs(fl):
    """The small piece of wall between a door or window and a breakable wall fills just that gap, as thick as the opening."""
    soft = unary_union([Polygon(q[0], q[1:]).buffer(0) for q in fl.get('soft') or [] if len(q[0]) > 2])
    if soft.is_empty:
        return
    for poly in fl.get('walls') or []:
        ring = poly[0]
        P = Polygon(ring).buffer(0)
        if len(poly) > 1 or P.is_empty or P.area > .3 or not P.intersects(soft) and P.distance(soft) > .05:
            continue
        for key in ('doors', 'windows'):
            for o in fl.get(key) or []:
                if len(o[0]) - (o[0][0] == o[0][-1]) != 4 or Polygon(o[0]).distance(P) > .04:
                    continue
                c, u, w, t = oblong(o[0][:4])
                v = np.array([-u[1], u[0]])
                q = (np.array(ring, float) - c) @ np.array([u, v]).T
                sg = 1 if q[:, 0].mean() > 0 else -1
                if abs(q[:, 1]).max() > t / 2 + .09 or (q[:, 0] * sg).max() > w / 2 + 1:
                    continue
                cut = soft.intersection(LineString([c + u * sg * (w / 2 - .02), c + u * sg * (w / 2 + 1.1)]))
                if cut.is_empty:
                    continue
                far = min(float((np.array(z) - c) @ u) * sg for g in getattr(cut, 'geoms', [cut]) for z in g.coords)
                if (q[:, 0] * sg).max() < far - .08:              # something else lies between the two
                    continue
                far = max(far, w / 2 + .012)
                new = [c + u * sg * a + v * b for a, b in ((w / 2, -t / 2), (far, -t / 2), (far, t / 2), (w / 2, t / 2))]
                if (Polygon(new).exterior.is_ccw) != (Polygon(ring).exterior.is_ccw):
                    new.reverse()
                i = next(k for k, z in enumerate(fl['walls']) if z is poly)
                for flags in (fl.get('out'), fl.get('glow'), (fl.get('skin') or {}).get('at')):
                    row = (flags or {}).get('walls') or []
                    if i < len(row) and row[i] and row[i][0]:       # each side looks like the side of the old piece that faces the same way
                        r, m = row[i][0], len(ring) - (ring[0] == ring[-1])
                        if len(r) < m:
                            continue
                        e = np.roll(np.array(ring[:m], float), -1, 0) - np.array(ring[:m], float)
                        look = [r[int(np.argmax(e @ (np.array(b) - np.array(a)) / max(math.dist(a, b), 1e-6)))] for a, b in zip(new, new[1:] + new[:1])]
                        row[i][0] = ''.join(look) if isinstance(r, str) else look
                new = [[round(float(x), 3) for x in z] for z in new]
                ring[:] = new + ([list(new[0])] if ring[0] == ring[-1] else [])
                break
            else:
                continue
            break


def fingers(fl):
    """Parts of a wall no thicker than 4 cm, and slits no wider, left by faces that moved: gone."""
    flags = [f for f in (fl.get('out'), fl.get('glow'), (fl.get('skin') or {}).get('at')) if f]
    n = 0
    for key in ('walls', 'soft'):
        for i, poly in enumerate(fl.get(key) or []):
            for j, ring in enumerate(poly):
                closed = ring[0] == ring[-1]
                while len(ring) - closed > 5:
                    m = len(ring) - closed
                    q = np.array(ring[:m], float)
                    for k in range(m):
                        a, b, c, d = (q[(k + o) % m] for o in (-1, 0, 1, 2))
                        e, f, g = b - a, c - b, d - c
                        le, lf, lg = (float(np.hypot(*z)) for z in (e, f, g))
                        if not (.004 < lf < .04 and le > .02 and lg > .02 and e @ g < -.97 * le * lg):
                            continue
                        if le <= lg:                                # the point on the longer side opposite the shorter one's start
                            z, keep = c + g / lg * min(le, lg), 0
                        else:
                            z, keep = b - e / le * lg, 1
                        new = [q[o] for o in range(m) if o not in (k, (k + 1) % m)]
                        at = [o for o in range(m) if o not in (k, (k + 1) % m)].index((k - 1) % m) + 1
                        new.insert(at, z)
                        if Polygon(new).is_valid and Polygon(new).area > .6 * Polygon(q).area:
                            break
                    else:
                        break
                    for h in flags:
                        row = h.get(key) or []
                        if i < len(row) and row[i] and j < len(row[i]) and row[i][j] and len(row[i][j]) >= m:
                            r = list(row[i][j])
                            nr = [r[o] for o in range(m) if o not in (k, (k + 1) % m)]
                            nr.insert(at, r[(k + 1) % m])
                            row[i][j] = ''.join(nr) if isinstance(row[i][j], str) else nr
                    ring[:] = [[round(float(x), 3) for x in z] for z in new]
                    if closed:
                        ring.append(list(ring[0]))
                    n += 1
    return n


def square(fl, S):
    """What is drawn straight stays straight: an edge that came out slanted, where nothing slanted is drawn, becomes a corner or a step.
    It goes on in line with what it touches."""
    flags = [f for f in (fl.get('out'), fl.get('glow'), (fl.get('skin') or {}).get('at')) if f]
    long = [(s.c, d, s.L) for s in S if s.L > .6 for d in (s.t, np.array([-s.t[1], s.t[0]]))]       # small bits of an outline are crooked themselves
    if not long:
        return 0
    C, D, L0 = (np.array([d[k] for d in long]) for k in range(3))
    def ways(c, reach=.7):
        near = np.hypot(*(C - c).T) < L0 / 2 + reach
        return D[near]
    rough = {}                                                  # rock and round things: most of the outline follows no straight side
    for s in S:
        if s.L > .02:
            d = ways(s.c)
            r = rough.setdefault(id(s.ring), [0., 0.])
            r[0] += s.L
            r[1] += s.L * (len(d) == 0 or np.abs(d @ np.array([-s.t[1], s.t[0]])).min() > .06)
    n = 0
    edges = lambda own: [(np.array(r[k], float), np.array(r[(k + 1) % len(r)], float)) for key in ('walls', 'soft', 'doors', 'windows') for q in fl.get(key) or [] for r in q if r is not own for k in range(len(r) - (r[0] == r[-1]))]
    for key in ('walls', 'soft'):
        for i, poly in enumerate(fl.get(key) or []):
            for j, ring in enumerate(poly):
                closed = ring[0] == ring[-1]
                r = rough.get(id(ring))
                if r and r[1] > .35 * r[0]:
                    continue
                for _ in range(12):
                    m = len(ring) - closed
                    q = np.array(ring[:m], float)
                    todo = None
                    for k in range(m):
                        a, b = q[k], q[(k + 1) % m]
                        e = b - a
                        l = float(np.hypot(*e))
                        if not .03 < l < 2.2:
                            continue
                        near = ways((a + b) / 2)
                        if not len(near):
                            continue
                        side = np.abs(near @ np.array([-e[1], e[0]])) / l             # sine of the angle to each drawn side
                        if side.min() < .05:
                            continue
                        u = near[side.argmin()]
                        v = np.array([-u[1], u[0]])
                        off = float(e @ v)
                        if abs(off) < .012:
                            continue
                        todo = k, a, b, u, v, off, l
                        break
                    if not todo:
                        break
                    k, a, b, u, v, off, l = todo
                    p, z = q[(k - 1) % m], q[(k + 2) % m]
                    along = lambda w: abs(w @ v) < .06 * max(np.hypot(*w), 1e-9)
                    before, after = along(a - p), along(z - b)
                    c1, c2 = b - v * off, a + v * off                      # on in line with a; in line with b
                    if before != after:
                        c = c1 if before else c2
                    else:
                        others = edges(ring)
                        def fit(d):                                         # how much of what it touches lies on that line
                            t = 0.
                            for f, g in others:
                                w = g - f
                                lw = np.hypot(*w)
                                if lw > .05 and along(w) and abs((f - d) @ v) < .02 and min(np.hypot(*(f - a)), np.hypot(*(f - b)), np.hypot(*(g - a)), np.hypot(*(g - b))) < .5:
                                    t += min(lw, 1)
                            return t
                        f1, f2 = fit(a), fit(b)
                        if abs(f1 - f2) > .05:
                            c = c1 if f1 > f2 else c2
                        else:                                                # the smaller piece of wall
                            c = min((c1, c2), key=lambda c: Polygon([*q[:k + 1], c, *q[k + 1:]]).buffer(0).area)
                    new = [*q[:k + 1], c, *q[k + 1:]]
                    N = Polygon(new)
                    if not N.is_valid:
                        c = c2 if c is c1 else c1
                        new = [*q[:k + 1], c, *q[k + 1:]]
                        N = Polygon(new)
                        if not N.is_valid:
                            break
                    look = []
                    for f in flags:
                        row = f.get(key) or []
                        r = row[i][j] if i < len(row) and row[i] and j < len(row[i]) and row[i][j] and len(row[i][j]) >= m else None
                        look.append((f, r and [*r[:k + 1], r[k], *r[k + 1:]]))
                    ring[:] = [[round(float(x), 3), round(float(y), 3)] for x, y in new]
                    # points in the middle of a straight side go
                    t = 0
                    while t < len(ring) and len(ring) > 4:
                        x, y, w = (np.array(ring[(t + o) % len(ring)], float) for o in (-1, 0, 1))
                        g, h = y - x, w - y
                        lg, lh = np.hypot(*g), np.hypot(*h)
                        if min(lg, lh) < .004 or abs(g[0] * h[1] - g[1] * h[0]) < .004 * lg * lh:
                            look = [(f, r and [v for o, v in enumerate(r) if o != ((t - 1) % len(ring) if lg < lh else t)]) for f, r in look]
                            del ring[t]
                        else:
                            t += 1
                    if closed:
                        ring.append(list(ring[0]))
                    for f, r in look:
                        if r:
                            f[key][i][j] = ''.join(r) if isinstance(f[key][i][j], str) else r
                    n += 1
    return n


def flush(low, high):
    """Outer walls drawn in one plane on two floors stand in one plane: the one with more marks says where. low, high: a floor and its parts, each."""
    group = lambda fls: [(g, f) for g in fls for f in g.get('faces') or [] if f.out and f.L > .4]
    A, B, moves, n = group(low), group(high), {}, 0
    for gb, b in B:
        best = None
        for ga, a in A:
            if a.n @ b.n > .995 and abs(a.d - b.d) < .1:
                on = min(a.s1, b.s1) - max(a.s0, b.s0)
                if on > .4 * min(a.L, b.L) and (best is None or on > best[0]):
                    best = (on, ga, a)
        if not best:
            continue
        _, ga, a = best
        pa, pb = a.d + a.by, b.d + b.by
        if not .012 < abs(pa - pb) < .4:
            continue
        g, f, to = (gb, b, pa) if a.L * (a.sure == 2) >= b.L * (b.sure == 2) else (ga, a, pb)
        moves.setdefault(id(f), (g, f, to))
    for g, f, to in moves.values():
        was, u = f.d + f.by, np.array([-f.n[1], f.n[0]])
        for key in KEYS:
            for poly in g.get(key) or []:
                for ring in poly:
                    r = np.array(ring, float)
                    s = r @ u
                    hit = (np.abs(r @ f.n - was) < .012) & (s > f.s0 - .5) & (s < f.s1 + .5)
                    if hit.sum() < 2:
                        continue
                    r[hit] += f.n * (to - was)
                    if Polygon(r).is_valid and Polygon(r).area > .3 * Polygon(ring).area:
                        old = oblong(ring[:4]) if key in ('doors', 'windows') and len(ring) - (ring[0] == ring[-1]) == 4 else None
                        ring[:] = [[round(float(x), 3), round(float(y), 3)] for x, y in r]
                        if old:
                            for i, e in enumerate(g.get('set') or []):
                                if e[0] == key and math.dist(e[5], old[0]) < .02:
                                    g['set'][i] = (*e[:5], *oblong(ring[:4]))
        f.by = to - f.d
        n += 1
    return n


FAR = .2


def shift(fl, faces):
    """Where an outer wall really stands well inside or outside the drawn one, the floor or roof loses or gains the strip between; the parapet follows."""
    cut, more, beyond = [], [], []
    for f in faces:
        if f.out and abs(f.by) > FAR and f.L > .1:
            u = np.array([-f.n[1], f.n[0]])
            q = Polygon([f.n * d + u * s for d, s in ((f.d + (.03 if f.by < 0 else -.03), f.s0 - .02), (f.d + (.03 if f.by < 0 else -.03), f.s1 + .02), (f.d + f.by, f.s1 + .02), (f.d + f.by, f.s0 - .02))])
            (cut if f.by < 0 else more).append(q)
            if f.by < 0:
                beyond.append(Polygon([f.n * d + u * s for d, s in ((f.d + .03, f.s0 - .8), (f.d + .03, f.s1 + .8), (f.d + f.by, f.s1 + .8), (f.d + f.by, f.s0 - .8))]))
    if not cut and not more:
        return
    whole = lambda ps: unary_union([Polygon(p[0], p[1:]).buffer(0) for p in ps or []])
    rings = lambda g: [[[[round(x, 3), round(y, 3)] for x, y in q.coords] for q in (p.exterior, *p.interiors)]
                       for p in getattr(g, 'geoms', [g]) if p.geom_type == 'Polygon' and p.area > .02]
    cut, more = unary_union(cut), unary_union(more)
    more = more - unary_union(beyond)      # not past the corner of a wall that has moved in
    for key, rim in (('slab', 'parapet'), ('raised', 'parapet_up')):
        old = whole(fl.get(key))
        if old.is_empty or not isinstance(fl[key][0][0][0], (list, tuple)):
            continue
        new = ((old - cut) | (more if old.intersects(more.buffer(.1)) else Polygon())).buffer(-.02, join_style=2).buffer(.02, join_style=2)
        fl[key] = rings(new)
        edge = whole(fl.get(rim))
        if not edge.is_empty:
            wide = 2 * edge.area / edge.length
            strip = (cut | more).buffer(wide + .05, join_style=2) & edge.buffer(1., join_style=2)
            fl[rim] = rings((edge - (cut | more).buffer(.02, join_style=2)) & new | (new - new.buffer(-wide, join_style=2)) & strip)


def slabs(fl, faces):
    """The floor (or the roof) ends where the outer walls under its edge end."""
    shift(fl, faces)
    outer = [f for f in faces if f.out and FAR >= abs(f.by) > .004 and f.L > .3]
    for poly in fl.get('slab') or []:
        for ri, ring in enumerate(poly):
            closed = len(ring) > 1 and ring[0] == ring[-1]
            r = np.array(ring[:-1] if closed else ring, float)
            if len(r) < 3 or not outer:
                continue
            area = np.sum(r[:, 0] * np.roll(r[:, 1], -1) - np.roll(r[:, 0], -1) * r[:, 1])
            sign, E = (1 if area > 0 else -1) * (-1 if ri else 1), []
            for a, b in zip(r, np.roll(r, -1, 0)):
                s = Side()
                s.a, s.b, s.L = a, b, float(np.hypot(*(b - a)))
                s.t = (b - a) / max(s.L, 1e-9)
                s.n = np.array([s.t[1], -s.t[0]]) * sign
                s.by, best = 0., .15
                for f in outer:
                    if s.L > .1 and f.n @ s.n > .985 and -.12 < s.n @ a - f.d < .16:
                        on = min(max((f.a - a) @ s.t, (f.b - a) @ s.t), s.L) - max(min((f.a - a) @ s.t, (f.b - a) @ s.t), 0)
                        if on / s.L > best:
                            best, s.by = on / s.L, f.by
                E.append(s)
            q, _ = settle(E)
            pts = [[round(float(x), 3), round(float(y), 3)] for c in q for x, y in c]
            ring[:] = pts + ([list(pts[0])] if closed else [])


def across(solid, p, v, c, reach=.7):
    """from where to where the wall at p reaches, measured along v from c"""
    cut = solid.intersection(LineString([p - v * reach, p + v * reach]))
    best = None
    for g in getattr(cut, 'geoms', [cut]):
        if g.geom_type == 'LineString' and g.length > .05:
            lo, hi = sorted(float((np.array(q) - c) @ v) for q in (g.coords[0], g.coords[-1]))
            miss = max(lo, -hi, 0)
            if miss < .3 and (best is None or miss < best[0]):
                best = (miss, lo, hi)
    return best and best[1:]


def align(fl, way={}):
    """An opening is as thick as the wall it is in and lies in line with it; so does the short piece of wall beside a door."""
    def band(ring, c, u, w, solid):
        v = np.array([-u[1], u[0]])
        ends = [e for e in (across(solid, c + u * sg * (w / 2 + .07), v, c) for sg in (1, -1)) if e and .08 < e[1] - e[0] < .75]
        if not ends:
            return
        if len(ends) == 2 and max(abs(ends[0][0] - ends[1][0]), abs(ends[0][1] - ends[1][1])) < .07:
            lo, hi = np.mean(ends, 0)
        else:
            lo, hi = min(ends, key=lambda e: e[1] - e[0])
        return v, float(lo), float(hi)
    polys = lambda keys: [Polygon(q[0], q[1:]).buffer(0) for k in keys for q in fl.get(k) or [] if len(q[0]) > 2]
    solid = unary_union(polys(('walls', 'soft')))
    for key in ('doors', 'windows', 'headers'):
        for poly in fl.get(key) or []:
            ring = poly[0]
            if len(ring) - (ring[0] == ring[-1]) != 4:
                continue
            c, u, w, t = lying(ring[:4], way.get(id(ring)))
            b = band(ring, c, u, w, solid) if t < 1 else None
            if b and abs(b[2] - b[1] - t) < .2 and abs(b[1] + b[2]) < .4:        # and not the length of a wall that crosses there
                v, lo, hi = b
                ring[:] = [[round(float(z), 3) for z in np.array(q) + v * ((lo if (np.array(q) - c) @ v < 0 else hi) - (np.array(q) - c) @ v)] for q in ring]
    # jambs: short pieces with an opening or a breakable wall on both sides, wider than those
    rest = unary_union(polys(('soft', 'doors', 'windows', 'headers')))
    for poly in fl.get('walls') or []:
        ring = poly[0]
        P = Polygon(ring).buffer(0)
        if len(poly) > 1 or P.is_empty or P.area > .3 or not 3 < len(ring) < 16:
            continue
        box = np.array(P.minimum_rotated_rectangle.exterior.coords)
        for k in (0, 1):
            u = box[k + 1] - box[k]
            w = float(np.hypot(*u))
            c = box[:4].mean(0)
            if w < .02 or w > 1.6:
                continue
            u = u / w
            v = np.array([-u[1], u[0]])
            ends = [across(rest, c + u * sg * (w / 2 + .07), v, c) for sg in (1, -1)]
            if all(ends) and max(abs(ends[0][0] - ends[1][0]), abs(ends[0][1] - ends[1][1])) < .12 and ends[0][1] - ends[0][0] < .6:
                lo, hi = min(e[0] for e in ends), max(e[1] for e in ends)
                ring[:] = [[round(float(z), 3) for z in np.array(q) + v * (min(max((np.array(q) - c) @ v, lo), hi) - (np.array(q) - c) @ v)] for q in ring]
                break


def pieces(fl, keys=KEYS):
    return [(k, q, Polygon(q[0], q[1:]).buffer(0)) for k in keys for q in fl.get(k) or [] if len(q[0]) > 2]


def next_to(L, own, e, u, v, t, reach=1.3):
    """the first thing one meets from e in direction u: distance, thing"""
    best = None
    for o in (-.3, 0, .3):
        ray = LineString([e + v * o * t - u * .02, e + v * o * t + u * reach])
        for k, q, P in L:
            if q[0] is own or not P.intersects(ray):
                continue
            g = P.intersection(ray)
            d = min(float((np.array(z) - e) @ u) for x in getattr(g, 'geoms', [g]) for z in x.coords)
            if best is None or d < best[0]:
                best = (max(d, 0), k, q, P)
    return best


def joined(fl):
    """each door and window as drawn, with the ends that touch something"""
    L, out = pieces(fl), []
    for key in ('doors', 'windows'):
        for i, poly in enumerate(fl.get(key) or []):
            if len(poly[0]) - (poly[0][0] == poly[0][-1]) == 4:
                c, u, w, t = oblong(poly[0][:4])
                v = np.array([-u[1], u[0]])
                hit = {sg: next_to(L, poly[0], c + u * sg * w / 2, u * sg, v, t, .5) for sg in (1, -1)}
                out.append((key, i, poly[0], u, {sg: bool(h) for sg, h in hit.items()}))
    return out


def mend(fl, held, moved=()):
    """Where the true opening is narrower than the drawn one and the wall beside it did not come along: the wall is drawn up to it, or a piece added."""
    n = 0
    for key, i, ring, u0, touch in held:
        c, u, w, t = lying(ring[:4], u0)
        v = np.array([-u[1], u[0]])
        for sg in (1, -1):
            e, d = c + u * sg * w / 2, u * sg
            hit = next_to(pieces(fl), ring, e, d, v, t)
            if not hit or hit[0] < .012 or hit[0] > (2.4 if any(np.hypot(*(c - z)) < .15 for z in moved) else 1.25 if touch[sg] else .3):
                continue
            g, k, q, P = hit
            n += 1
            if k == 'walls' or k == 'soft' and g < .12:
                R = [np.array(z, float) for z in q[0]]
                at = [j for j, z in enumerate(R) if g - .06 < (z - e) @ d < g + .14 and abs((z - e) @ v) < t / 2 + .12]
                side = [float((R[j] - e) @ v) for j in at]
                beyond = across(P, e + d * (g + .2), v, e)
                if len(at) > 1 and max(side) - min(side) > .6 * t and beyond and beyond[1] - beyond[0] < .75:
                    new = [z - d * ((z - e) @ d) if j in at else z for j, z in enumerate(R)]
                    N = Polygon(new)
                    if N.is_valid and 0 < N.area - P.area < (g + .2) * .8:
                        q[0][:] = [[round(float(x), 3) for x in z] for z in new]
                        continue
            far = [float((np.array(z) - c) @ d) > 0 for z in ring]
            new = [[round(float(x), 3) for x in np.array(z) + d * ((w / 2 + (g if f else 0)) - (np.array(z) - c) @ d)] for z, f in zip(ring, far)]
            fl['walls'].append([new])
            for flags in (fl.get('out'), fl.get('glow'), (fl.get('skin') or {}).get('at')):       # it looks like the wall over the opening
                if flags and 'walls' in flags and key in flags:
                    flags['walls'].append(json.loads(json.dumps(flags[key][i])))
    return n


def recut(fl, key, poly, left):
    """A wall is replaced by what is left of it; every new side keeps what was known of the old side it lies on (outer face, skin, light)."""
    flags = [f for f in (fl.get('out'), fl.get('glow'), (fl.get('skin') or {}).get('at')) if f]
    i = next(k for k, q in enumerate(fl[key]) if q is poly)
    n = len(fl[key])
    olds = [[list(z) for z in ring] for ring in poly]
    E = [(j, k, np.array(r[k], float), np.array(r[(k + 1) % len(r)], float)) for j, r in enumerate(olds) for k in range(len(r))]
    ccw = Polygon(olds[0]).exterior.is_ccw

    def look(r, turn):                                          # the new outline, and which old side each of its sides was
        z = np.array(r.coords)[:-1]
        if turn != r.is_ccw:
            z = z[::-1]
        was = []
        for k in range(len(z)):
            m = Point(*(z[k] + z[(k + 1) % len(z)]) / 2)
            d = [LineString([a, b]).distance(m) if np.hypot(*(b - a)) > 1e-6 else 9 for _, _, a, b in E]
            was.append(E[int(np.argmin(d))][:2] if min(d) < .003 else None)
        s = [[round(float(x), 3), round(float(y), 3)] for x, y in z]
        return s + ([list(s[0])] if olds[0][0] == olds[0][-1] else []), was

    def seen(row, was):
        some = next((r for r in row if r), None)
        if not some:
            return []
        none = '0' if isinstance(some, str) else type(some[0])(0) if isinstance(some[0], (int, float)) else some[0]
        s = [row[w[0]][w[1]] if w and w[0] < len(row) and row[w[0]] and w[1] < len(row[w[0]]) else none for w in was]
        return ''.join(s) if isinstance(some, str) else s
    new = [[look(g.exterior, ccw)] + [look(h, not ccw) for h in g.interiors] for g in left]
    for f in flags:
        row = f.get(key) or []
        if len(row) == n:
            r0 = row[i]
            row[i:i + 1] = [[seen(r0, was) for _, was in g] if r0 else [] for g in new]
    fl[key][i:i + 1] = [[s for s, _ in g] for g in new]


def shave(fl, r=.006):
    """Skins and spurs of a wall thinner than 2 r, left where something was cut out of it, go."""
    n = 0
    for key in ('walls', 'soft'):
        for poly in list(fl.get(key) or []):
            P = Polygon(poly[0], poly[1:])
            whole = P.is_valid                                  # an outline that runs back over itself is cleaned too
            P = P if whole else P.buffer(0)
            if P.area < .004:
                continue
            Q = P.buffer(-r, join_style=2, mitre_limit=9).buffer(r, join_style=2, mitre_limit=9)
            off = [np.ptp(np.array(g.bounds).reshape(2, 2), axis=0).max() for D in [P - Q.buffer(.002)] for g in getattr(D, 'geoms', [D]) if not g.is_empty]
            if whole and max(off, default=0) < .06:             # nothing longer than 6 cm would go
                continue
            left = [g.simplify(.001) for g in getattr(Q, 'geoms', [Q]) if g.geom_type == 'Polygon' and g.area > .004]
            if left:
                recut(fl, key, poly, left)
                n += 1
    return n


def reach(fl, solid, gone=(), far=.7):
    """The drawing's walls are too thick. Now that they are thinner, what ended at them (breakable walls, beams, other walls) ends too early:
    it goes on to the wall it touched in the drawing. Beside a door or window a piece of wall fills the slit. solid: the walls as drawn."""
    flags = [f for f in (fl.get('out'), fl.get('glow'), (fl.get('skin') or {}).get('at')) if f]
    near, n = solid.buffer(.12), 0
    body = [[key, poly, Polygon(poly[0], poly[1:]).buffer(0)] for key in ('walls', 'soft', 'doors', 'windows') for poly in fl.get(key) or []]

    def slit(a, b, out, own):                                   # how far it is from the end a-b to the next wall, if the drawing has wall there
        got = []
        for f in (.2, .5, .8):
            p = a + (b - a) * f
            ray = LineString([p - out * .001, p + out * far])
            d = min((float(np.min((shapely.get_coordinates(x) - p) @ out)) for _, poly, P in body if poly is not own and P.intersects(ray) for x in [P.intersection(ray)]), default=9.)
            got.append(d)
        g, at = min(got), (a + b) / 2
        if max(got) > far or max(got) - g > .2 or not .008 < g:
            return 0
        if np.mean([near.contains(Point(*(at + out * g * f))) for f in (.1, .3, .5, .7, .9)]) < .75:
            return 0
        gap = Polygon([a, b, b + out * g, a + out * g])
        return 0 if any(gap.intersection(q).area > .2 * gap.area for q in gone) else g

    for key in ('walls', 'soft', 'headers'):
        for poly in fl.get(key) or []:
            closed = poly[0][0] == poly[0][-1]
            z = [np.array(q, float) for q in poly[0][:len(poly[0]) - closed]]
            m, turn = len(z), 1 if Polygon(poly[0]).exterior.is_ccw else -1
            if m < 4:
                continue
            went = False
            for k in range(m):
                a, b, e0, e1 = z[k], z[(k + 1) % m], z[k - 1], z[(k + 2) % m]
                L = np.hypot(*(b - a))
                if not .06 < L < .8:
                    continue
                out = np.array([(b - a)[1], -(b - a)[0]]) / L * turn
                if (a - e0) @ out < .98 * np.hypot(*(a - e0)) or (b - e1) @ out < .98 * np.hypot(*(b - e1)) or min((a - e0) @ out, (b - e1) @ out) < .1:
                    continue
                g = slit(a, b, out, poly)
                if g:
                    a += out * g
                    b += out * g
                    went = True
                    n += 1
            if went:
                pts = [[round(float(x), 3), round(float(y), 3)] for x, y in z]
                poly[0][:] = pts + ([list(pts[0])] if closed else [])
                for row in body:
                    if row[1] is poly:
                        row[2] = Polygon(poly[0], poly[1:]).buffer(0)
    for key in ('doors', 'windows'):
        for i, poly in enumerate(fl.get(key) or []):
            ring = poly[0]
            if len(ring) - (ring[0] == ring[-1]) != 4:
                continue
            c, u, w, t = oblong(ring[:4])
            v = np.array([-u[1], u[0]])
            if w < .5 or t < .05:
                continue
            for by in (-1, 1):
                a, b = c + u * by * w / 2 - v * t / 2, c + u * by * w / 2 + v * t / 2
                g = slit(a, b, u * by, poly)
                if not g:
                    continue
                q = [np.array(z, float) for z in ring[:4]]      # the same corners in the same order, so each side looks as the opening's does
                q = [[round(float(x), 3), round(float(y), 3)] for x, y in ((z + u * by * (w if (z - c) @ u * by < 0 else g)) for z in q)]
                q += [list(q[0])] if ring[0] == ring[-1] else []
                for f in flags:
                    if len(f.get('walls') or []) == len(fl['walls']):
                        row = f.get(key) or []
                        f['walls'].append(json.loads(json.dumps(row[i])) if i < len(row) and row[i] else [])
                fl['walls'].append([q])
                body.append(['walls', fl['walls'][-1], Polygon(q).buffer(0)])
                n += 1
    return n


def carve(fl, shut=(), moved=()):
    """A wall that still reaches into a doorway or window ends at it: what stands in the opening goes, if the opening stays the larger part.
    shut: middles of doors that nobody can pass; the wall behind them stays."""
    flags = [f for f in (fl.get('out'), fl.get('glow'), (fl.get('skin') or {}).get('at')) if f]
    n, scraps = 0, []
    for own in ('doors', 'windows'):
        for ring in [p[0] for p in fl.get(own) or [] if len(p[0]) - (p[0][0] == p[0][-1]) == 4]:
            c, u, w, t = oblong(ring[:4])
            v = np.array([-u[1], u[0]])
            if w < .5 or t < .05 or any(np.hypot(*(c - z)) < .6 for z in shut):
                continue
            hole, wide = (Polygon([c + u * a * (w / 2 - .001) + v * b * (t / 2 + more) for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))]) for more in (.004, .035))
            for key in ('walls', 'soft'):
                for i, poly in enumerate(fl.get(key) or []):
                    P = Polygon(poly[0], poly[1:])
                    if not P.is_valid or not P.intersects(hole):
                        continue
                    bite = P & hole
                    q = [np.array(g.exterior.coords) - c for g in getattr(bite, 'geoms', [bite]) if g.geom_type == 'Polygon' and g.area > .004]
                    if not q or bite.area > (2 if any(np.hypot(*(c - z)) < .15 for z in moved) else .6) * hole.area or all(np.ptp(z @ u) < .04 or np.ptp(z @ v) < .04 for z in q):
                        continue
                    if P.area < .06 and (P - wide).area < .02:                              # a scrap of a wall within the opening
                        scraps.append((key, poly))
                        continue
                    R = P - (wide if any(np.ptp(z @ u) > .62 * w for z in q) else hole)     # a skin left all along the opening goes with it
                    more = []
                    if R.geom_type == 'MultiPolygon' and len(poly) == 1:                    # cut in two: the other piece becomes a wall of its own
                        R, *more = sorted((g for g in R.geoms if g.area > .004), key=lambda g: -g.area)
                    if R.geom_type != 'Polygon' or len(R.interiors) != len(P.interiors) or R.area < .02 or any(len(g.interiors) for g in more):
                        continue
                    olds = [list(z) for z in poly]

                    def look(r, old):                       # the new outline, and which old side each of its sides was
                        E = [(np.array(old[k], float), np.array(old[(k + 1) % len(old)], float)) for k in range(len(old))]
                        z = np.array(r.coords)[:-1]
                        if Polygon(old).exterior.is_ccw != r.is_ccw:
                            z = z[::-1]
                        was = []
                        for k in range(len(z)):
                            m = Point(*(z[k] + z[(k + 1) % len(z)]) / 2)
                            d = [LineString([a, b]).distance(m) if np.hypot(*(b - a)) > 1e-6 else 9 for a, b in E]
                            was.append(int(np.argmin(d)) if min(d) < .003 else None)
                        s = [[round(float(x), 3), round(float(y), 3)] for x, y in z]
                        return s + ([list(s[0])] if old[0] == old[-1] else []), was

                    def seen(r, was):
                        s = [r[k] if k is not None and k < len(r) else '0' if isinstance(r, str) else type(r[0])(0) if isinstance(r[0], (int, float)) else r[0] for k in was]
                        return ''.join(s) if isinstance(r, str) else s
                    new = [look(R.exterior if j == 0 else R.interiors[j - 1], old) for j, old in enumerate(olds)]
                    extra = [look(g.exterior, olds[0]) for g in more]
                    for f in flags:
                        row = f.get(key) or []
                        if i < len(row):
                            r0 = row[i]
                            if r0:
                                row[i] = [seen(r0[j], was) if j < len(r0) and r0[j] else [] for j, (_, was) in enumerate(new)]
                            if len(row) == len(fl[key]):
                                row.extend([seen(r0[0], was)] if r0 and r0[0] else [] for _, was in extra)
                    for j, (s, _) in enumerate(new):
                        poly[j][:] = s
                    fl[key].extend([s] for s, _ in extra)
                    n += 1
    for key, poly in scraps:
        if any(q is poly for q in fl[key]):
            recut(fl, key, poly, [])
            n += 1
    return n


def tidy(fl):
    """Two measured faces that meet at a corner can cross there and leave a thin spike or slit: that corner goes."""
    flags = [f for f in (fl.get('out'), fl.get('glow'), (fl.get('skin') or {}).get('at')) if f]
    n = 0
    for key in ('walls', 'soft'):
        for i, poly in enumerate(fl.get(key) or []):
            for j, ring in enumerate(poly):
                closed = ring[0] == ring[-1]
                while len(ring) - closed > 4:
                    m = len(ring) - closed
                    q = np.array(ring[:m], float)
                    a, b = np.roll(q, 1, 0) - q, np.roll(q, -1, 0) - q
                    la, lb = np.hypot(*a.T), np.hypot(*b.T)
                    cos = (a * b).sum(1) / np.maximum(la * lb, 1e-9)
                    area = np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) / 2
                    bad = [k for k in range(m) if (cos[k] > .62 and area[k] < (.1 if max(la[k], lb[k]) < .8 else .035) and min(la[k], lb[k]) < .6) or min(la[k], lb[k]) < .004]
                    for k in sorted(bad, key=lambda k: area[k]):
                        P = Polygon(np.delete(q, k, 0))
                        if P.is_valid and P.area > .5 * Polygon(q).buffer(0).area:
                            break
                    else:
                        break
                    for f in flags:                       # the two edges become one: the longer one's look
                        row = (f.get(key) or [])
                        if i < len(row) and row[i] and j < len(row[i]) and row[i][j] and len(row[i][j]) >= m:
                            r = list(row[i][j])
                            r[(k - 1) % m] = r[(k - 1) % m] if la[k] >= lb[k] else r[k]
                            del r[k]
                            row[i][j] = ''.join(r) if isinstance(row[i][j], str) else r
                    del ring[k]
                    if closed:
                        ring[-1] = list(ring[0])
                    n += 1
    return n


def follow(S, x, y, reach=.12):
    """how far the wall face at (x, y) has moved"""
    best = None
    for s in S:
        e = np.array([x, y]) - s.a
        along, off = float(e @ s.t), float(e @ s.n)
        if -.05 < along < s.L + .05 and -.03 - s.th / 2 < off < reach and (best is None or abs(off) < best[0]):
            best = (abs(off), s.n * s.by)
    return best[1] if best else None


def drifted(drift, x, y):
    """[dx, dy] or [dx, dy, x0, y0, sx, sy]: a point painted at x, y (metres) belongs dx + (x - x0) * sx further along."""
    dx, dy, x0, y0, sx, sy = [*(drift or (0, 0)), 0, 0, 0, 0][:6]
    return np.array([dx + (x - x0) * sx, dy + (y - y0) * sy], float)


def up(it):
    return ((it[9] if len(it) > 9 else 0) or 0) > .05


def foot(it):
    a = math.radians(-(it[5] or 0)) if len(it) > 5 else 0.
    u, v = np.array([math.cos(a), math.sin(a)]) * it[3] / 2, np.array([-math.sin(a), math.cos(a)]) * it[4] / 2
    return Polygon([np.array(it[1:3], float) + p * u + q * v for p, q in ((-1, -1), (1, -1), (1, 1), (-1, 1))])


def painting(fl, drift, S=()):
    """The painted floor itself, and what was read from it (counters, clean patches, cloths, the pictures of the stairs), goes the same way."""
    at = lambda x, y: [round(float(v), 3) for v in np.array([x, y], float) + drifted(drift, x, y)]
    x, y, w, h = fl['tex_rect']
    (x0, y0), (x1, y1) = at(x, y), at(x + w, y + h)
    fl['tex_rect'] = [x0, y0, round(x1 - x0, 3), round(y1 - y0, 3)]
    for q in (fl.get('clean') or {}).get('q', []):
        q[:2] = at(*q[:2])
    for c in fl.get('cloths', []):
        c['uv'] = [at(*p) for p in c['uv']]
    for p in fl['props'].get('paths', []):
        for q in p['pts']:
            go = drifted(drift, *q[:2])
            for s in S:                                         # an end at a wall stays at it
                off, along = float((np.array(q[:2], float) - s.a) @ s.n), float((np.array(q[:2], float) - s.a) @ s.t)
                if -.3 < off < .12 + p.get('w', 0) / 2 and -.05 < along < s.L + .05:
                    go = go + s.n * (s.by - float(go @ s.n))
                    break
            q[:2] = [round(float(v + g), 3) for v, g in zip(q[:2], go)]
    for s in fl['props'].get('stairs', []):
        s['pic'] = [*at(*(s.get('pic') or (s['x'], s['y']))[:2]), *(s['pic'][2:] if s.get('pic') else [s[k] for k in ('w', 'l') if k in s] + ([s['r1']] * 2 if 'r1' in s else []))]


def things(items, S, drift=None, own=()):
    """Furniture that stood against a drawn wall reaches the true one: what the thick paint hid is part of it. Flat things move along.
    drift: how far the painting of this floor lies off its walls (see `drifted`), own: [x, y, dx, dy] of things measured one by one, on top of that;
    a thing at a wall stays there, and what stands on another goes with it."""
    n = 0
    goes, moved = [None] * len(items), {}
    if drift or own:
        goes = [drifted(drift, *it[1:3]) if drift else None for it in items]
        held = []
        for x, y, dx, dy in own:                                  # x, y: where it stands without that
            near = [i for i in range(len(items)) if not up(items[i])]
            place = lambda i: np.array(items[i][1:3], float) + (0 if goes[i] is None else goes[i])
            i = min(near, key=lambda i: math.dist(place(i), (x, y)), default=None)
            if i is not None and math.dist(place(i), (x, y)) < .3:
                goes[i] = (np.zeros(2) if goes[i] is None else goes[i]) + (dx, dy)
                held.append((i, foot(items[i])))
                moved[i] = (dx, dy)
        for i, it in enumerate(items):
            on = next((j for j, area in held if j != i and up(it) and area.contains(Point(it[1:3]))), None)
            goes[i] = goes[i] if on is None else goes[on]
    for i, (it, go) in enumerate(zip(items, goes)):
        if go is not None and (len(it) < 5 or not isinstance(it[3], (int, float)) or max(it[3], it[4]) > 9):
            it[1:3] = [round(float(q + g), 3) for q, g in zip(it[1:3], go)]
        if len(it) < 5 or not isinstance(it[3], (int, float)) or max(it[3], it[4]) > 9:
            continue
        a = math.radians(-(it[5] or 0)) if len(it) > 5 else 0.
        ax = np.array([math.cos(a), math.sin(a)]), np.array([-math.sin(a), math.cos(a)])
        for k in (0, 1):
            u, v, half = ax[k], ax[1 - k], it[4 - k] / 2 if False else it[3 + k] / 2
            ends = []
            for sg in (1, -1):
                p = np.array(it[1:3], float) + u * sg * half
                best = None
                for s in S:
                    if s.n @ u * sg > -.98 or i in moved and abs(u @ moved[i]) > .03 or not (.004 if go is None else -1) < abs(s.by) < .5:
                        continue
                    off = float((p - s.a) @ s.n)                # distance in front of the drawn face
                    lo, hi = sorted((float((s.a - p) @ v), float((s.b - p) @ v)))
                    if -.12 < off < .09 and min(hi, it[4 - k] / 2) - max(lo, -it[4 - k] / 2) > .4 * it[4 - k]:
                        best = min(best or (9, 0), (abs(off), s.by))
                ends.append(best)
            if go is not None:
                along = float(go @ u)
                ends = [e and (e[0], e[1] + sg * along) for sg, e in zip((1, -1), ends)]
                it[1], it[2] = it[1] + u[0] * along, it[2] + u[1] * along
                if sum(1 for e in ends if e) == 1:              # it would stand in the wall: it stays in front of it
                    sg, e = next((sg, e) for sg, e in zip((1, -1), ends) if e)
                    if e[1] > 0:
                        it[1], it[2] = it[1] - u[0] * sg * e[1], it[2] - u[1] * sg * e[1]
                        ends = [None, None]
            for sg, e in zip((1, -1), ends):
                if not e:
                    continue
                by = -e[1]                                      # the wall steps back by that much
                if it[3 + k] < .16 and not (ends[0] and ends[1]):
                    it[1], it[2] = it[1] + u[0] * sg * by, it[2] + u[1] * sg * by
                    n += 1
                    continue
                by = min(by, max(.1, min(.25, .33 * it[3 + k])))        # no more than the paint can have hidden
                if it[3 + k] + by > .1:
                    it[3 + k] = it[3 + k] + by
                    it[1], it[2] = it[1] + u[0] * sg * by / 2, it[2] + u[1] * sg * by / 2
                n += 1
        it[1:5] = [round(float(q), 3) for q in it[1:5]]
    return n


def flights(stairs, rows):
    """Flights of stairs at their measured places: rows [x, y, width, length, degrees, from, to] in metres. The picture on them still comes from where they are drawn."""
    n = 0
    for x, y, w, l, deg, lo, hi in rows:
        near = [s for s in stairs if s['kind'] == 'flight' and abs((s.get('rot', 0) - deg + 180) % 360 - 180) < 8 and math.dist((s['x'], s['y']), (x, y)) < 1.3 and abs(s['from'] - lo) + abs(s['to'] - hi) < .6]
        if not near:
            continue
        s = min(near, key=lambda s: math.dist((s['x'], s['y']), (x, y)))
        s.setdefault('pic', [s['x'], s['y'], s['w'], s['l']])
        s.update({'x': x, 'y': y, 'w': w, 'l': l, 'from': lo, 'to': hi})
        n += 1
    return n


def faced(floors):
    """A wall's side that has none of its storey's floor in front of it and lies outside everything its walls enclose is a facade: it wears that and not the
    look of a room (where a wide strip of dark paint or the storey above hid from the drawing that this is outdoors). floors: a storey's parts."""
    union = lambda keys: unary_union([Polygon(p[0]).buffer(0) for fl in floors for key in keys for p in fl.get(key) or [] if len(p[0]) > 3])
    body, slab, n = union(('walls', 'soft', 'windows', 'doors')), union(('slab', 'softfloor')), 0
    shell = body.buffer(.05)
    shell = unary_union([Polygon(g.exterior) for g in getattr(shell, 'geoms', [shell])] + [slab])
    for fl in floors:
        at = (fl.get('skin') or {}).get('at') or {}
        for key in ('walls', 'soft'):
            for i, looks in enumerate((fl.get('out') or {}).get(key) or []):
                for j, look in enumerate(looks):
                    ring = np.array(fl[key][i][j], float)
                    turn = (1 if shapely.LinearRing(ring).is_ccw else -1) * (1 if j == 0 else -1)
                    for k, was in enumerate(look):
                        a, b = ring[k], ring[(k + 1) % len(ring)]
                        L = np.hypot(*(b - a))
                        if was == '1' or L < .3:
                            continue
                        o = np.array([(b - a)[1], -(b - a)[0]]) / L * turn
                        if any(shell.contains(Point(*(a + (b - a) * f + o * q))) for f in (.1, .3, .5, .7, .9) for q in (.12, .5)):
                            continue
                        looks[j] = looks[j][:k] + '1' + looks[j][k + 1:]
                        if at.get(key) and at[key][i] and at[key][i][j]:
                            at[key][i][j][k] = -1
                        n += 1
    return n


def lowered(fl, above):
    """Walls under a part of the floor above that lies lower ("split") end there: they are cut at its edge, and the viewer builds that piece less high.
    above: [[outline, how much lower], ...] in metres."""
    fl['lowered'] = [[[[round(float(v), 3) for v in q] for q in ring], z] for ring, z in above]
    flags = [f for f in (fl.get('out'), fl.get('glow'), (fl.get('skin') or {}).get('at')) if f]
    for ring, _ in above:
        R = Polygon(ring).buffer(0)
        for key in ('walls', 'soft', 'headers'):
            rows = [f[key] for f in flags if f.get(key)]
            todo, polys = fl.get(key) or [], []
            keep = [[] for _ in rows]
            for i, poly in enumerate(todo):
                P = Polygon(poly[0], poly[1:]).buffer(0)
                parts = [g for G in (P & R, P - R) for g in getattr(G, 'geoms', [G]) if g.geom_type == 'Polygon' and g.area > .002]
                if len(parts) < 2 or min((P & R).area, (P - R).area) < .01:
                    polys.append(poly)
                    for k, row in zip(keep, rows):
                        k.append(row[i])
                    continue
                edges = [(j, n, np.array(r[n], float), np.array(r[(n + 1) % len(r)], float)) for j, r in enumerate(poly) for n in range(len(r))]
                turn = Polygon(poly[0]).exterior.is_ccw
                for g in parts:
                    new, look = [], [[] for _ in rows]
                    for j, r in enumerate((g.exterior, *g.interiors)):
                        q = np.array(r.coords)[:-1]
                        if r.is_ccw != (turn if j == 0 else not turn):
                            q = q[::-1]
                        new.append([[round(float(x), 3), round(float(y), 3)] for x, y in q])
                        own = []
                        for a, b in zip(q, np.roll(q, -1, 0)):
                            m = (a + b) / 2
                            hit = [(jj, n) for jj, n, c, d in edges if np.hypot(*(d - c)) > 1e-6 and abs((d - c)[0] * (m - c)[1] - (d - c)[1] * (m - c)[0]) / np.hypot(*(d - c)) < .004 and -.001 <= (m - c) @ (d - c) / ((d - c) @ (d - c)) <= 1.001]
                            own.append(hit[0] if hit else None)
                        for k, row in zip(look, rows):
                            src = row[i]
                            cells = [src[h[0]][h[1]] if h and src and h[0] < len(src) and src[h[0]] and h[1] < len(src[h[0]]) else None for h in own]
                            k.append(''.join(c or '0' for c in cells) if src and isinstance(src[0], str) else cells)
                    polys.append(new)
                    for k, l in zip(keep, look):
                        k.append(l)
            if key in fl:
                fl[key][:] = polys
            for k, row in zip(keep, rows):
                row[:] = k
