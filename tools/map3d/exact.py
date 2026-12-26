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

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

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


def apply(fl, data, name=''):
    """Moves the faces of floor fl. data: this floor's entry; returns the openings as (old, new) oblongs and the moved faces."""
    arms(fl, data.get('soft', []))
    S = sides(fl)
    thin, thick = data.get('thin', .17), data.get('thick', .34)
    F = [(np.array(f[:2]), *f[2:5]) for f in data.get('faces', [])]
    free = [s for s in S if not s.inner]
    usual = [s.th for s in free if s.th < .9 and not s.out and s.key == 'walls' and s.L > .8]
    excess = max(0., (float(np.median(usual)) - thin) / 2) if usual else 0.
    before = [(key, *oblong(poly[0][:4]), poly[0]) for key in ('doors', 'windows') for poly in fl.get(key) or [] if len(poly[0]) - (poly[0][0] == poly[0][-1]) == 4]
    held = joined(fl)
    opened = []
    # openings: their two ends
    for key in ('doors', 'windows'):
        real = data.get(key, [])
        for poly in fl.get(key) or []:
            if len(poly[0]) - (poly[0][0] == poly[0][-1]) != 4:
                continue
            c, u, w, t = oblong(poly[0][:4])
            best = None
            for x, y, deg, W, *_ in real:
                e = np.array([x, y]) - c
                v = np.array([math.cos(math.radians(deg)), math.sin(math.radians(deg))])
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
                if abs(turn) > .985 and on > .6 * s.L and abs(d * np.sign(turn) + T / 2 - s.d) < 1:
                    s.by, s.sure = float(d * np.sign(turn) + T / 2 - s.d), 3
                    break
    # faces with marks of their own
    for s in free:
        if s.by is not None or s.L < .08:
            continue
        best = None
        for n, d, s0, s1 in F:
            if n @ s.n > .985 and abs(d - s.d) < .45:
                on = min(s.s1, s1) - max(s.s0, s0)
                if on > .3 * s.L or on > .6:
                    r = (on - 2 * abs(d - s.d), d - s.d)
                    best = max(best or r, r)
        if best:
            s.by, s.sure = float(best[1]), 2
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
    # the rest: from the other side of the wall, or as thick as such walls are
    for s in free:
        if s.by is None and s.th < 1.2:
            u = np.array([-s.n[1], s.n[0]])
            for q in free:
                if q.sure in (1, 2) and q.n @ s.n < -.985 and abs(-q.d - (s.d - s.th)) < .05 and min(s.s1, -q.s0) - max(s.s0, -q.s1) > .3 * min(s.L, q.L):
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
            if q.n @ s.n > .997 and abs(q.d - s.d) < max(.2, excess * 1.5 + .08):
                gap = max(s.s0 - q.s1, q.s0 - s.s1)
                if gap < .12:
                    near.append((q.L * (1 + q.sure), q.d + q.by - s.d))
        if near and not (s.key == 'soft' and s.sure == 2 and abs(max(near)[1] - s.by) > .08):
            s.by, s.sure = max(near)[1], max(s.sure, 1)
    # thinner than a wall can be: marks of two different things
    # new rings
    moved, bad, rings = [], 0, {}
    for s in S:
        rings.setdefault(id(s.ring), []).append(s)
    for key in KEYS:
        for poly in fl.get(key) or []:
            new = []
            for ring in poly:
                E = rings[id(ring)]
                closed = len(ring) > 1 and ring[0] == ring[-1]
                for scale in (1, .5, 0):
                    for _ in range(30):                         # a short piece between two that move towards each other keeps a little
                        q = corner(E, scale)
                        turned = [i for i, e in enumerate(E) if e.L > .04 and (q[(i + 1) % len(q)] - q[i]) @ e.t < .012]
                        if not turned:
                            break
                        for i in turned:
                            for e in (E[i - 1], E[(i + 1) % len(E)]):
                                e.by *= .8
                    if scale == 0 or fits(q, E):
                        break
                bad += scale < 1
                new.append((ring, q, closed))
            for ring, q, closed in new:
                pts = [[round(float(x), 3), round(float(y), 3)] for x, y in q]
                ring[:] = pts + ([list(pts[0])] if closed else [])
    align(fl)
    spikes = tidy(fl)
    mended = mend(fl, held)
    done = [(k, c, u, w, t, *oblong(ring[:4])) for k, c, u, w, t, ring in before]
    n = sum(s.L for s in free if s.sure == 2), sum(s.L for s in free if s.sure == 1), sum(s.L for s in free)
    print(f'{name}: real walls: {n[0] / max(n[2], 1):.0%} of the faces measured, {n[1] / max(n[2], 1):.0%} in line with such; {len(opened)} of {len(done)} openings set, {mended} gaps beside them closed, {spikes} spikes cut' + (f'; {bad} outlines kept back' if bad else ''))
    return done, [s for s in free if s.L > .1]


def corner(E, scale):
    """the ring's points once each side has moved outwards by its .by"""
    out = []
    for p, q in zip([E[-1]] + E[:-1], E):                       # the point where p ends and q starts
        x = q.a
        cross = p.t[0] * q.t[1] - p.t[1] * q.t[0]
        if abs(cross) > .12:
            a, b = x + p.n * p.by * scale, x + q.n * q.by * scale
            k = ((b - a)[0] * q.t[1] - (b - a)[1] * q.t[0]) / cross
            y = a + p.t * k
            if np.hypot(*(y - x)) > 1.6:
                y = x + (p.n * p.by + q.n * q.by) * scale / 2
        else:
            y = x + ((p.n * p.by * p.L + q.n * q.by * q.L) / max(p.L + q.L, 1e-6)) * scale
        out.append(y)
    return np.array(out)


def fits(q, E):
    """still an outline, and no side has turned round"""
    for i, s in enumerate(E):
        if s.L > .04 and (q[(i + 1) % len(q)] - q[i]) @ s.t < .004:
            return False
    return len(q) < 3 or Polygon(q).is_valid


def slabs(fl, faces):
    """The floor (or the roof) ends where the outer walls under its edge end."""
    outer = [f for f in faces if f.out and abs(f.by) > .004 and f.L > .3]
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
            for scale in (1, .5):
                q = corner(E, scale)
                if fits(q, E):
                    pts = [[round(float(x), 3), round(float(y), 3)] for x, y in q]
                    ring[:] = pts + ([list(pts[0])] if closed else [])
                    break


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


def align(fl):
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
            c, u, w, t = oblong(ring[:4])
            b = band(ring, c, u, w, solid) if t < 1 else None
            if b:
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
            if w < .02 or w > .8:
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
                hit = {sg: next_to(L, poly[0], c + u * sg * w / 2, u * sg, v, t, .12) for sg in (1, -1)}
                out.append((key, i, poly[0], u, {sg: bool(h) for sg, h in hit.items()}))
    return out


def mend(fl, held):
    """Where the true opening is narrower than the drawn one and the wall beside it did not come along: the wall is drawn up to it, or a piece added."""
    n = 0
    for key, i, ring, u0, touch in held:
        c, u, w, t = oblong(ring[:4])
        if u @ u0 < 0:
            u = -u
        v = np.array([-u[1], u[0]])
        for sg in (1, -1):
            if not touch[sg]:
                continue
            e, d = c + u * sg * w / 2, u * sg
            hit = next_to(pieces(fl), ring, e, d, v, t)
            if not hit or hit[0] < .012 or hit[0] > 1.25:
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


def things(items, S):
    """Furniture that stood against a drawn wall reaches the true one: what the thick paint hid is part of it. Flat things move along."""
    n = 0
    for it in items:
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
                    if s.n @ u * sg > -.98 or not .004 < abs(s.by) < .5:
                        continue
                    off = float((p - s.a) @ s.n)                # distance in front of the drawn face
                    lo, hi = sorted((float((s.a - p) @ v), float((s.b - p) @ v)))
                    if -.12 < off < .09 and min(hi, it[4 - k] / 2) - max(lo, -it[4 - k] / 2) > .4 * it[4 - k]:
                        best = min(best or (9, 0), (abs(off), s.by))
                ends.append(best)
            for sg, e in zip((1, -1), ends):
                if not e:
                    continue
                by = -e[1]                                      # the wall steps back by that much
                if it[3 + k] < .16 and not (ends[0] and ends[1]):
                    it[1], it[2] = it[1] + u[0] * sg * by, it[2] + u[1] * sg * by
                elif it[3 + k] + by > .1:
                    it[3 + k] = it[3 + k] + by
                    it[1], it[2] = it[1] + u[0] * sg * by / 2, it[2] + u[1] * sg * by / 2
                n += 1
        it[1:5] = [round(float(q), 3) for q in it[1:5]]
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
