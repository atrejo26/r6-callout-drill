"""Floors painted in perspective: put what the picture shows where it stands.

On some maps the floors are painted as seen by a camera high above one point, F. What is tall then leans away from F:
the white wall lines lie where the tops of the walls are seen, each wall's face is a strip beside its line, and furniture
is drawn where its top is seen. "lean": [c, Fx, Fy] of a floor in props/<map>.json gives F on that floor's picture and
c = height of the wall tops / height of the camera. Seen at p, a thing of height h stands at

    F + (p - F) * (1 - c * h / top)

"upright": [[x0, y0, x1, y1], ...] are parts of such a picture that are seen straight from above: nothing moves there. With
a fifth value [sx, sy, dx, dy] such a part has its own place in 1F's picture: x * sx + dx, y * sy + dy.

Everything else in build_model.py works on pictures seen straight from above, and this module makes one of the other:
walls, doors and windows go to their feet (Lean.warp), items, stairs and paths too (stand), the picture of an item's top
goes under the item and the floor that the painting hides behind walls and furniture is filled in from the floor beside
it (flatten).
"""
import hashlib
import os

import cv2
import numpy as np

LAMP = 'lamp'    # a wide chandelier: only its bulbs, arms and hub hide the floor
BARE = ()        # in place of "round" in a pair: a path in its own colour, which does not wear its picture
SOLID = ('walls', 'soft', 'windows', 'doors')
# height of what is seen of each kind of item from above, as viewer.html builds it (metres)
TOPS = dict(half=.75, desk=.75, table=.75, round=.74, counter=.75, bench=.46, sofa=.8, armchair=.8, chair=.6, tub=.8, stool=.44, bed=.65,
            pooltable=.64, piano=.75, cabinet=.75, shelf=1.99, rack=2.05, locker=1.9, tall=1.9, crate=.55, pallet=.13, folded=2.5, chandelier=2.1, globe=2.3, globes=2.3, pendant=2.2, vault=1.8, barrel=.9, pot=.5,
            partition=1.38, box=.9, toilet=.5, sink=.76, bath=.55, monitor=1.1, screen=1.7, plant=.8, bush=.5, tree=3, pine=2.5,
            palm=4, car=1.1, estate=1.5, pickup=1.4, van=1.8, swat=1.8, truck=2.6, ambulance=2.4, stepvan=2.4, snub=2.4, lorry=2.6, bike=.8, parasol=2.3, rubble=.2, helicopter=1.6, trailer=.9, bicycle=.9, drum=1, dome=.8, ramp=.5, lowwall=1, pergola=2.5, trestle=1, cone=.7)
OVER = dict(beam=.3, canopy=.12)                     # their height is the underside
ROUND = {'bin', 'chandelier', 'folded', 'globe', 'globes', 'pendant', 'round', 'barrel', 'pot', 'drum', 'dome', 'parasol', 'tree', 'bare', 'pine', 'palm', 'stool'}
OWN_SIZE = ROUND | {'chair', 'armchair', 'monitor', 'toilet', 'car', 'estate', 'pickup', 'van', 'swat', 'truck', 'ambulance', 'stepvan', 'snub', 'lorry', 'bike', 'pooltable', 'dish', 'antenna', 'mast', 'rubble', 'rock', 'bush', 'potted', 'heap', 'boat', 'forklift', 'leaves', 'helicopter', 'trailer', 'bicycle', 'trestle', 'cone', 'boulder', 'gull'}
OFF = {'chandelier', 'folded', 'globe', 'globes', 'leaves', 'palm', 'parasol', 'pendant'}                       # painted across the floor below them: only filled in, never laid under them
HANGS = {'screen', 'ladder'}                         # on a wall, or up it


def top_of(kind, h=None, lift=None):
    return (h if h is not None and kind != 'ladder' else TOPS.get(kind, .9) if kind not in OVER else 2.6) + OVER.get(kind, 0) + (lift or 0)


class Lean:
    def __init__(self, c, x, y, top, upright=()):
        self.c, self.F, self.top, self.upright = c, np.array([x, y], float), top, [u[:4] for u in upright]
        self.fits = [u[4] if len(u) > 4 else None for u in upright]     # their own place in 1F's picture
        self.moves = [None] * len(self.upright)

    def join(self, fit):
        """fit: this floor's own, between the feet of the walls (settle). Upright parts with their own fit then go to where
        that puts them on this floor: moves holds scale and shift."""
        k, dx, dy = fit
        self.moves = [f and (np.array(f[:2], float) / k, (np.array(f[2:], float) - [dx, dy]) / k) for f in self.fits]
        return self

    def k(self, h=None):
        return 1 - self.c * (1 if h is None else min(max(h, 0) / self.top, 1.3))

    def still(self, p):
        p = np.asarray(p, float)
        out = np.zeros(p.shape[:-1], bool)
        for x0, y0, x1, y1 in self.upright:
            out |= (p[..., 0] >= x0) & (p[..., 0] <= x1) & (p[..., 1] >= y0) & (p[..., 1] <= y1)
        return out

    def _in(self, p, i):
        x0, y0, x1, y1 = self.upright[i]
        return ((p[..., 0] >= x0) & (p[..., 0] <= x1) & (p[..., 1] >= y0) & (p[..., 1] <= y1))[..., None]

    def stands(self, p):
        """Like still(), for a point where it stands."""
        p = np.asarray(p, float)
        out = np.zeros(p.shape[:-1], bool)
        for i, m in enumerate(self.moves):
            out |= self._in((p - m[1]) / m[0] if m else p, i)[..., 0]
        return out

    def foot(self, p, h=None, k=None):
        p = np.asarray(p, float)
        out = np.where(self.still(p)[..., None], p, self.F + (p - self.F) * (k or self.k(h)))
        for i, m in enumerate(self.moves):
            if m:
                out = np.where(self._in(p, i), p * m[0] + m[1], out)
        return out

    def drawn(self, p, h=None):
        """Back from where something h metres tall stands to where it is drawn."""
        p = np.asarray(p, float)
        out = np.where(self.stands(p)[..., None], p, self.F + (p - self.F) / self.k(h))
        for i, m in enumerate(self.moves):
            if m:
                q = (p - m[1]) / m[0]
                out = np.where(self._in(q, i), q, out)
        return out

    def own_box(self, box):
        """A box [x, y, w, d, deg] drawn in a part with its own fit, where it stands; None for any other."""
        for i, m in enumerate(self.moves):
            if m and self._in(np.array(box[:2], float), i)[..., 0]:
                turned = round(box[4] / 90) % 2
                return [*(np.array(box[:2]) * m[0] + m[1]), box[2] * m[0][turned], box[3] * m[0][1 - turned], box[4]]

    def move_point(self, x, y):
        there = self.own_box([x, y, 0, 0, 0])
        return there[:2] if there else (x, y)

    def move(self, a, K=1):
        """A picture or mask, K times the layer's size, with only the parts that have their own fit moved."""
        if not any(self.moves):
            return a.copy()
        out = a.copy()
        for (x0, y0, x1, y1), m in zip(self.upright, self.moves):
            if m:
                out[max(y0, 0) * K:y1 * K, max(x0, 0) * K:x1 * K] = 0
        for i, m in enumerate(self.moves):
            if m:
                x0, y0, x1, y1 = (max(v, 0) * K for v in self.upright[i])
                part = np.zeros_like(a)
                part[y0:y1, x0:x1] = a[y0:y1, x0:x1]
                A = np.float32([[m[0][0], 0, m[1][0] * K], [0, m[0][1], m[1][1] * K]])
                part = cv2.warpAffine(part, A, a.shape[1::-1], flags=cv2.INTER_NEAREST if a.ndim == 2 else cv2.INTER_LINEAR)
                out = out | part if a.ndim == 2 else np.where(part[..., 3:] > 200, part, out)
        return out

    def warp(self, m, k=None):
        k, rest, keep = self.k() if k is None else k, m, 0
        if self.upright:
            rest = m.copy()
            for x0, y0, x1, y1 in self.upright:
                rest[max(y0, 0):y1, max(x0, 0):x1] = 0
            keep = self.move(m - rest)
        return cv2.warpAffine(rest, np.float32([[k, 0, self.F[0] * (1 - k)], [0, k, self.F[1] * (1 - k)]]), m.shape[::-1], flags=cv2.INTER_NEAREST) | keep

    def sweep(self, m):
        """Everything from where a mask is drawn to its foot: what the painting hides behind the walls."""
        h, w = m.shape
        far = max(np.hypot(*(np.array(q) - self.F)) for q in ((0, 0), (w, 0), (0, h), (w, h))) * self.c
        n, out = max(1, int(np.ceil(far / 2.5))), self.move(m)
        for i in range(1, n + 1):
            out |= self.warp(m, 1 - self.c * i / n)
        return out


def on_art(model, floor):
    """For the tools that compare a built floor with the art: px(points, h) takes points in metres on that floor to pixels
    of its picture, to where something h metres tall there is painted (without h: a wall, by its top)."""
    M, H, top = model['metres_per_px'], model['size'][1], model.get('storey', 3.4) - 0.35
    k, dx, dy = floor.get('fit', [1, 0, 0])
    lean = Lean(*floor['lean'], top, floor.get('upright', ())).join([k, dx, dy]) if 'lean' in floor else None

    def px(points, h=None):
        p = np.asarray(points, float)
        p = (np.stack([p[..., 0] / M, (H - p[..., 1]) / M], -1) - [dx, dy]) / k
        return lean.drawn(p, h) if lean else p
    return px


def settle(fit, lean, first):
    """"fit" lines up the drawn walls of a floor with 1F's. The same between their feet."""
    k, *d = fit
    d = np.array(d, float)
    if lean:
        k, d = k / (1 - lean.c), d - k * lean.c * lean.F / (1 - lean.c)
    if first:
        k, d = k * (1 - first.c), d * (1 - first.c) + first.c * first.F
    return [k, *d]


def openings(solid, wide):
    """The gaps of up to wide pixels between two ends of one wall: archways, which have no symbol of their own. A strip
    of floor between the faces of two walls is none: on both sides a wall has to run on and stand free. No wider than a
    door, it may end at a corner, or on one side at the face of a wall."""
    out = np.zeros_like(solid)
    for turn in (False, True):
        m = solid.T if turn else solid
        fill = cv2.morphologyEx(cv2.copyMakeBorder(m, 0, 0, wide, wide, cv2.BORDER_CONSTANT), cv2.MORPH_CLOSE, np.ones((1, wide), np.uint8))[:, wide:-wide] & (1 - m)
        num, lab, st, _ = cv2.connectedComponentsWithStats(np.ascontiguousarray(fill), connectivity=4)
        good = np.r_[False, (st[1:, 3] <= 17) & (st[1:, 3] >= 5) & (st[1:, 2] >= 24)]
        for i in np.nonzero(good)[0]:
            x, y, w, h = st[i, :4]
            free, on = [], True
            for line in (m[:, max(x - 16, 0):x][:, ::-1], m[:, x + w:x + w + 16]):      # outwards from the gap
                on &= line.shape[1] == 16 and bool(line[y + h // 2].all())
                free += [line[r, 6:8].mean() < .3 for r in (slice(max(y - 14, 0), max(y - 3, 1)), slice(min(y + h + 3, len(m) - 1), y + h + 14))]
            good[i] = on and sum(free) >= (2 if w <= 66 else 4)
        got = good[lab].astype(np.uint8)
        out |= got.T if turn else got
    return out


def stand_walls(mk, lean, clean, wide):
    """Move the walls, doors and windows of a floor's masks to their feet. The edge of the floor goes along where the
    walls hid it. Adds 'drawn' (walls as drawn), 'swept' (hidden by them, with the walls) and returns a function that
    moves the edges of any other mask along. 'core': the walls without their soft edges, by which things are found to stand against them."""
    mk['drawn'] = np.maximum.reduce([mk[k] for k in SOLID])
    mk['core'] = mk['core'] & mk['drawn'] | cv2.morphologyEx(mk['drawn'] & (1 - mk['whole']), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))    # what was added by hand, too
    mk['core_now'] = lean.warp(mk['core'])
    swept = lean.sweep(np.maximum.reduce([mk[k] for k in SOLID[:3]]))
    mk['through'] = lean.sweep(mk['doors'] | openings(np.maximum.reduce([mk[k] for k in SOLID]), wide))    # there the painting shows frames and lintels
    for k in SOLID:
        mk[k] = lean.warp(mk[k])
    mk['ticks'], mk['trim'] = lean.move(mk['ticks']), lean.move(mk['trim'])
    zone = (swept | lean.sweep(mk['ticks'])) > 0
    mk['swept'] = swept
    edges = lambda m: np.where(zone, lean.warp(m), lean.move(m)).astype(np.uint8)
    s = edges(mk['slab'])
    # what is left of the drawn outline outside the walls
    thin = s & (1 - cv2.morphologyEx(s, cv2.MORPH_OPEN, np.ones((clean, clean), np.uint8)))
    num, lab = cv2.connectedComponents(thin, connectivity=8)
    near = cv2.dilate(zone.astype(np.uint8), np.ones((9, 9), np.uint8))
    hit = np.unique(lab[near > 0])
    mk['slab'] = s & (1 - (np.isin(lab, hit[hit > 0])).astype(np.uint8))
    mk['softfloor'] = edges(mk['softfloor'])
    return edges


# ---------- items ----------
def axes(deg):
    a = np.radians(deg)
    return np.array([np.cos(a), np.sin(a)]), np.array([-np.sin(a), np.cos(a)])    # across, and towards the front


def ahead(solid, o, u, v, half, lo, hi):
    """Where a side meets a wall: rays along u from points of the side through o (v along the side). The distance to the
    first wall face after lo, the median of the rays, or None when less than half of them meet one before hi."""
    ts, got = np.arange(lo, hi, 1.0), []
    h, w = solid.shape
    for s in np.linspace(-.8, .8, 9) * half:
        q = np.round(o + v * s + u * ts[:, None]).astype(int)
        ok = (q >= 0).all(1) & (q[:, 0] < w) & (q[:, 1] < h)
        b = np.zeros(len(ts), bool)
        b[ok] = solid[q[ok, 1], q[ok, 0]] > 0
        i = np.flatnonzero(b[1:] & ~b[:-1])
        if len(i):
            got.append(ts[i[0] + 1])
        elif b.all():
            got.append(lo)
    return float(np.median(got)) if len(got) > 4 else None


def arrive(s, solid, reach=45):
    """A flight that ends on the floor above: carry its top end to the edge of that floor. solid(points): where the floor
    above is there, on this floor's pixels."""
    U, V = axes(s.get('rot', 0))
    end = np.array([s['x'], s['y']]) - V * s['l'] / 2
    ts, got = np.arange(-reach, reach + 1.0), []
    for a in np.linspace(-.7, .7, 7) * s['w'] / 2:
        b = solid(end + U * a - V * ts[:, None])
        i = np.flatnonzero(b[1:] & ~b[:-1])
        if len(i):
            got.append(ts[i[np.argmin(np.abs(ts[i]))]] + .5)
    if len(got) < 4:
        return None
    t = float(np.median(got))
    s['l'] = round(s['l'] + t, 2)
    s['x'], s['y'] = (round(float(v), 2) for v in np.array([s['x'], s['y']]) - V * t / 2)
    return t


def settle_box(box, tops, lean, walls, drawn, now, own_size=False, hang=False, snap=5, face=None):
    """A box [x, y, w, d, deg] as drawn -> where it stands. tops: height of the picture at its sides (left, right, back,
    front). A side drawn against a wall stays against it, none ends up inside a wall. face: the walls with their soft edges."""
    x, y, w, d, deg = box
    c0 = np.array([x, y], float)
    if lean and lean.still(c0):
        lean = None
    U, V = axes(deg)
    foot = lambda p, h: lean.foot(p, h) if lean else np.asarray(p, float)
    mid = foot(c0, sum(tops) / 4)
    new, fixed = [], []
    for u, v, e, f, h in ((-U, V, w / 2, d / 2, tops[0]), (U, V, w / 2, d / 2, tops[1]), (-V, U, d / 2, w / 2, tops[2]), (V, U, d / 2, w / 2, tops[3])):
        side = c0 + u * e
        g = ahead(drawn, side, u, v, f, -min(14, 1.6 * e), 7)
        if g is not None:                                   # drawn against a wall
            at, fix = (walls.foot(side + u * g) - mid) @ u, 2
        else:
            at, fix = (foot(side, h) - mid) @ u, 0
            g = ahead(now, mid, u, v, f, 0, at + snap)
            if g is not None:
                at, fix = g, 1
        g = ahead(face, mid, u, v, f, at - 4, at + 1) if fix and face is not None else None
        if g is not None and at - 4 < g < at:
            at = g
        new.append(at); fixed.append(fix)
    out = []
    for (a, b), (fa, fb), size in (((new[0], new[1]), (fixed[0], fixed[1]), w), ((new[2], new[3]), (fixed[2], fixed[3]), d)):
        size = size * (lean.k(sum(tops) / 4) if lean else 1)
        a = -a                                              # a..b along the axis, from mid
        if own_size or hang or b - a < .6 * size:
            if fa and not fb:
                b = a + size
            elif fb and not fa:
                a = b - size
            elif not (fa and fb) or own_size:
                m = (a + b) / 2
                a, b = m - size / 2, m + size / 2
            elif b - a < .6 * size:                         # no room left between two walls: the item reaches into one of them
                a, b = -size / 2, size / 2
        out.append((a, b))
    (a, b), (p, q) = out
    c = mid + U * (a + b) / 2 + V * (p + q) / 2
    return [float(c[0]), float(c[1]), float(b - a), float(q - p), deg], max(fixed)


def off(it):
    """Hangs clear of the floor, which shows its picture: the picture is only filled in."""
    own = len(it) > 7 and it[7]             # in its own colour: does not need its picture
    over = own and (it[6] or 0) >= 1.9 if it[0] in ('beam', 'canopy') else own and len(it) > 8 and (it[8] or 0) >= 1.9
    return it[0] in OFF or bool(over) or it[0] == 'bush' and len(it) > 8 and (it[8] or 0) > 0.3


def stand(extra, lean, mk, storey, ground=False):
    """Items, paths and stairs of a floor as drawn -> where they stand, and for each item the pair of boxes (drawn, standing,
    height, round) that flatten() needs. ground: the street's, seen straight from above, but against walls that moved."""
    own = None if ground else lean
    drawn, now, face = mk['core'], mk['core_now'], np.maximum.reduce([mk[k] for k in SOLID])
    out, pairs = dict(extra), []
    items = []
    for it in extra.get('items', []):
        t, x, y, w, d, deg, h, col, lift = (list(it) + [None] * 9)[:9]
        if ground and t == 'pilaster':                      # part of the outer wall: given at its true place
            items.append(['box', *it[1:]])
            continue
        top = 0 if ground else top_of(t, h, lift)
        there = own and own.own_box([x, y, w, d, deg or 0])
        if there:
            new = there
        elif ground and (lift or 0) > 1.8:                    # hangs on the house: goes with its wall
            new, hit = settle_box([x, y, w, d, deg or 0], [0] * 4, None, lean, drawn, now, True, True, face=face)
            new = [*lean.foot([x, y]), w, d, deg or 0] if hit == 2 else [x, y, w, d, deg or 0]
        else:
            new, hit = settle_box([x, y, w, d, deg or 0], [top] * 4, own, lean, drawn, now, t in OWN_SIZE, t in HANGS, face=face)
        if t in ROUND:
            new[2] = new[3] = min(new[2:4])
        items.append([t, *(round(v, 2) for v in new[:4]), *it[5:]])
        box = [x, y, w, d, deg or 0]
        pairs.append((box, new if there else box, top, hung(it)) if off(it) else (box, new, top, t in ROUND))
    out['items'] = items
    paths = []
    for t, w, pts, *r in extra.get('paths', []):
        if t in ('girder', 'garland', 'flag'):                      # points with heights
            paths.append([t, w, [[*(round(float(v), 2) for v in (own.foot(p[:2], p[2]) if own else p[:2])), p[2]] for p in pts], *r])
            for p, q in zip(pts, pts[1:]) if t == 'garland' else ():      # it hangs clear of the floor: is only taken out of its picture
                box = [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2, w + 4, float(np.hypot(q[0] - p[0], q[1] - p[1])) + 4, float(np.degrees(np.arctan2(q[1] - p[1], q[0] - p[0]))) - 90]
                pairs.append((box, box, 3, None))
            continue
        if t == 'board':                                    # closes a window: given on the wall as drawn, and stays in it
            paths.append([t, w, [[round(float(a), 2) for a in (lean.foot(p) if lean else p)] for p in pts], *r])
            continue
        h = 0 if ground or t == 'earth' else 2.5 + (r[2] if len(r) > 2 else 0) if t == 'pergola' else top_of(t, *(r[i] if len(r) > i else None for i in (0, 2)))
        P = [own.foot(p, h) if own else np.array(p, float) for p in pts]
        if t not in ('pergola', 'platform', 'earth'):
            for i, j in ((0, 1), (-1, -2)):                 # ends drawn against a wall reach it
                p, q = np.array(pts[i], float), np.array(pts[j], float)
                u = (p - q) / max(np.hypot(*(p - q)), 1e-6)
                v = np.array([-u[1], u[0]])
                g = ahead(drawn, p, u, v, w / 2, -min(14, np.hypot(*(p - q)) * .6), 7)
                if g is not None:
                    P[i] = P[i] + u * ((lean.foot(p + u * g) - P[i]) @ u)
        paths.append([t, w, [[round(float(a), 2) for a in p] for p in P], *r])
        if t == 'platform' and not ground:
            a, b = ((*np.min(q, axis=0), *np.max(q, axis=0)) for q in (np.array(pts, float), np.array(P)))
            pairs.append((*([(x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0, 0] for x0, y0, x1, y1 in (a, b)), h, BARE if len(r) > 1 and r[1] else False))
        elif t not in ('pergola', 'earth') and not ground:                   # each stretch is a box of its own
            for (p, q), (p1, q1) in zip(zip(pts, pts[1:]), zip(P, P[1:])):
                box = lambda a, b: [*(np.add(a, b) / 2), w, float(np.hypot(*np.subtract(b, a))) + w * .6, float(np.degrees(np.arctan2(b[1] - a[1], b[0] - a[0]))) - 90]
                pairs.append((box(p, q), box(p1, q1), h, BARE if len(r) > 1 and r[1] else False))
        out['paths'] = paths
    stairs = []
    for s in extra.get('stairs', []):
        s = dict(s)
        s.setdefault('drawn', [s['x'], s['y'], s.get('w', s.get('r1')), s.get('l', s.get('r1'))])
        if s['kind'] == 'arc':
            z = (s['from'] + s['to']) / 2 * storey
            if own and not own.still([s['x'], s['y']]):
                s['x'], s['y'] = (round(float(v), 2) for v in own.foot([s['x'], s['y']], z))
                s['r0'], s['r1'] = (round(s[k] * own.k(z), 2) for k in ('r0', 'r1'))
        else:
            z0, z1 = (s['at'], s['at']) if s['kind'] == 'landing' else (s['from'], s['to'])
            m = (z0 + z1) / 2
            tops = [0] * 4 if ground else [m * storey, m * storey, z1 * storey, z0 * storey]       # climbs towards its back
            box = [s['x'], s['y'], s['w'], s['l'], s.get('rot', 0)]
            new = own and own.own_box(box) or settle_box(box, tops, own, lean, drawn, now, face=face)[0]
            s.update(zip(('x', 'y', 'w', 'l'), (round(v, 2) for v in new[:4])))
        stairs.append(s)
    if stairs:
        out['stairs'] = stairs
    return out, pairs


# ---------- pictures ----------
def nearest(need, known, block, reach=110):
    """For every pixel of need: the way to the nearest known place that can be seen from there, never through a wall (block),
    and the way to its mirror image behind that place's edge."""
    y, x = np.nonzero(need)
    h, w = need.shape
    best, off = np.full(len(x), 1e9), np.zeros((len(x), 2))
    inside = block[y, x] > 0                                # under a wall anything may be looked through
    for ang in np.arange(16) * np.pi / 8:
        dx, dy = np.cos(ang), np.sin(ang)
        live = np.arange(len(x))
        for t in range(1, reach):
            live = live[best[live] > t]
            if not len(live):
                break
            X, Y = np.round(x[live] + dx * t).astype(int), np.round(y[live] + dy * t).astype(int)
            ok = (X >= 0) & (Y >= 0) & (X < w) & (Y < h)
            live, X, Y = live[ok], X[ok], Y[ok]
            hit = known[Y, X] > 0
            best[live[hit]] = t
            off[live[hit]] = np.c_[X[hit] - x[live[hit]], Y[hit] - y[live[hit]]]
            live = live[~hit & ((block[Y, X] == 0) | inside[live])]
    lost = best > 1e8
    if lost.any() and known.any():
        near = cv2.distanceTransformWithLabels(1 - known, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)[1]
        sy, sx = np.nonzero(known)
        at = np.zeros((near.max() + 1, 2), np.int64)
        at[near[sy, sx]] = np.c_[sx, sy]
        off[lost] = at[near[y[lost], x[lost]]] - np.c_[x[lost], y[lost]]
    off = off.astype(int)
    twice = np.c_[x, y] + 2 * off
    ok = (twice >= 0).all(1) & (twice[:, 0] < w) & (twice[:, 1] < h)
    ok[ok] = known[twice[ok, 1], twice[ok, 0]] > 0
    far = off.copy()
    far[ok] *= 2
    return off, far


def quilt(img, need, known, block, near, far, cell=14):
    """Where each hidden pixel of the floor takes its picture from (x and y offsets, as two maps): cell by cell from the
    edge inwards, each the piece of the same room's floor that goes on best from what lies round the cell already."""
    h, w = need.shape
    y, x = np.nonzero(need)
    guide = img.copy()
    guide[y, x] = img[y + far[:, 1], x + far[:, 0]]
    way, out = np.zeros((h, w, 2), np.int32), np.zeros((h, w, 2), np.int32)
    way[y, x], out[y, x] = near, far
    room = cv2.connectedComponents((block == 0).astype(np.uint8), connectivity=4)[1]
    see = ((need > 0) & (block == 0)).astype(np.uint8)
    done, used = known.copy(), np.zeros((h, w), np.float32)
    img = np.where(done[..., None] > 0, img, cv2.GaussianBlur(guide, (0, 0), 5))
    dist = cv2.distanceTransform(1 - known, cv2.DIST_L2, 5)
    sizes = (30, 18, 10)                                    # of the piece compared, its cell in the middle
    tone = cv2.blur(img, (cell, cell), anchor=(0, 0), borderType=cv2.BORDER_REPLICATE)       # mean colour of the cell that starts here
    calm = cv2.erode(known, np.ones((7, 7), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0)       # not from right beside a wall: its shadow line would come along
    whole = {b: cv2.erode(np.pad(k, ((0, b), (0, b))), np.ones((b, b), np.uint8), anchor=(0, 0), borderType=cv2.BORDER_CONSTANT, borderValue=0)[:h, :w] for b, k in zip(sizes, (calm, calm, known))}
    cells = sorted((dist[i:i + cell, j:j + cell][see[i:i + cell, j:j + cell] > 0].mean(), i, j)
                   for i in range(0, h, cell) for j in range(0, w, cell) if see[i:i + cell, j:j + cell].any())
    for _, i, j in cells:
        cy, cx = np.nonzero(see[i:i + cell, j:j + cell])
        cy, cx = cy + i, cx + j
        here = np.bincount(room[cy, cx]).argmax()
        fx, fy = np.median(way[cy, cx], 0) * (1 + 15 / max(np.hypot(*np.median(way[cy, cx], 0)), 1))
        best = 1e18
        for b, r in ((30, 64), (30, 110), (18, 64), (18, 120), (10, 64), (10, 120)):
            t, l = i - max(b - cell, 0) // 2, j - max(b - cell, 0) // 2
            y0, x0, y1, x1 = max(int(t + fy) - r, 0), max(int(l + fx) - r, 0), min(int(t + fy) + r, h - b), min(int(l + fx) + r, w - b)
            if min(t, l) < 0 or t + b > h or l + b > w or y1 <= y0 or x1 <= x0:
                continue
            fits = (whole[b][y0:y1, x0:x1] > 0) & (room[y0 + b // 2:y1 + b // 2, x0 + b // 2:x1 + b // 2] == here)
            weigh = np.where(done[t:t + b, l:l + b] > 0, 1, .01) * (room[t:t + b, l:l + b] == here)
            has = (done[t:t + b, l:l + b] > 0) & (room[t:t + b, l:l + b] == here)
            m = i - t, j - l                                # only pieces in the colour of what lies round the cell, or of its mirror image
            here_tone = tone[y0 + m[0]:y1 + m[0], x0 + m[1]:x1 + m[1]]
            fits &= np.any([np.abs(here_tone - c).max(-1) < 32 for c in [guide[cy, cx].mean(0)] + ([img[t:t + b, l:l + b][has].mean(0)] if has.sum() > 20 else [])], 0)
            if not fits.any() or weigh.sum() < 1:
                continue
            cost = cv2.matchTemplate(img[y0:y1 + b - 1, x0:x1 + b - 1], img[t:t + b, l:l + b], cv2.TM_SQDIFF, mask=np.repeat(np.sqrt(weigh).astype(np.float32)[..., None], 3, -1)) / weigh.sum() / 3
            seen = img[t:t + b, l:l + b][has] if has.sum() > 20 else guide[cy, cx]
            lo, hi = np.percentile(seen, (2, 98), 0).astype(np.float32)
            part = img[y0 + m[0]:y1 + m[0] + cell, x0 + m[1]:x1 + m[1] + cell]
            new = cv2.blur((np.maximum(part - hi, 0) + np.maximum(lo - part, 0)).max(-1), (cell, cell), anchor=(0, 0))[:y1 - y0, :x1 - x0]
            worn = cv2.blur(used[y0 + m[0]:y1 + m[0] + cell, x0 + m[1]:x1 + m[1] + cell], (cell, cell), anchor=(0, 0))[:y1 - y0, :x1 - x0]
            v, u = divmod(int(np.where(fits, cost + 40 * new + 120 * worn, 1e18).argmin()), cost.shape[1])     # colours not found round the cell, places copied before
            fault, v, u = np.sqrt(max(cost[v, u], 0)) + 3 * new[v, u], y0 + v - t, x0 + u - l
            if fault < best - 8:
                best = fault
                ok = (cy + v >= 0) & (cx + u >= 0) & (cy + v < h) & (cx + u < w)
                ok[ok] = known[cy[ok] + v, cx[ok] + u] > 0
                out[cy[ok], cx[ok]] = u, v
            if best < 26:
                break
        src = cy + out[cy, cx, 1], cx + out[cy, cx, 0]
        img[cy, cx] = np.where(known[src][:, None] > 0, img[src], guide[cy, cx])
        used[src] += 1
        done[cy, cx] = 1
    return out


def even(img, see, known, off, rounds=220):
    """What to add to the copied floor so that its pieces meet without a step in brightness: a smooth field, 0 at the edge of
    what is known (solved with conjugate gradients). A step too big for light is a pattern's and stays."""
    h, w = see.shape
    y, x = np.nonzero(see)
    n = len(x)
    idx = np.full((h + 2, w + 2), -1, np.int64)
    idx[y + 1, x + 1] = np.arange(n)
    fixed = np.pad(known > 0, 1)
    off = off * (see > 0)[..., None]
    full = img.copy()
    full[y, x] = here = img[y + off[y, x, 1], x + off[y, x, 0]]
    b, deg, ends = np.zeros((n, 3), np.float32), np.zeros((n, 1), np.float32), []
    for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
        j = idx[y + 1 + dy, x + 1 + dx]
        on = (j >= 0) | fixed[y + 1 + dy, x + 1 + dx]
        Y, X = np.clip(y + dy, 0, h - 1), np.clip(x + dx, 0, w - 1)
        a = np.clip(y + off[y, x, 1] + dy, 0, h - 1), np.clip(x + off[y, x, 0] + dx, 0, w - 1)         # the step as each source has it
        c = np.clip(Y + off[Y, X, 1] - dy, 0, h - 1), np.clip(X + off[Y, X, 0] - dx, 0, w - 1)
        ka, kc = known[a][:, None] > 0, known[c][:, None] > 0
        jump = full[Y, X] - here
        step = np.where(ka | kc, ((img[a] - here) * ka + (full[Y, X] - img[c]) * kc) / np.maximum(ka * 1. + kc, 1), jump) - jump
        step *= np.exp(-(np.abs(step).max(-1, keepdims=True) / 45) ** 2)
        b -= np.where(on[:, None], step, 0)
        deg += on[:, None]
        ends.append(np.where(j >= 0, j, n))
    deg += .0006                                            # the field dies away within some 40 pixels: without it it could drift anywhere
    c, inv = np.zeros((n, 3), np.float32), 1 / np.maximum(deg, 1)
    r = b
    p = z = r * inv
    rz = (r * z).sum(0)
    for _ in range(rounds):
        e = np.vstack([p, np.zeros((1, 3), np.float32)])
        q = p * deg - e[ends[0]] - e[ends[1]] - e[ends[2]] - e[ends[3]]
        k = rz / np.maximum((p * q).sum(0), 1e-9)
        c, r = c + k * p, r - k * q
        z = r * inv
        was, rz = rz, (r * z).sum(0)
        if rz.max() < 1e-5 * n:
            break
        p = z + rz / np.maximum(was, 1e-9) * p
    out = np.zeros((h, w, 3), np.float32)
    out[y, x] = np.clip(c, -60, 60)
    return out


def refill(a, need, known, block, K=1):
    """Paint the floor where need is set like the floor of the same room that is known, its pattern carried on. The masks have
    the layer's size, the picture K times that."""
    y, x = np.nonzero(need)
    if not len(x) or not known.any():
        return a
    need, known, block = ((m > 0).astype(np.uint8) for m in (need, known, block))
    img = (a[..., :3] if K == 1 else cv2.resize(a[..., :3], need.shape[::-1], interpolation=cv2.INTER_AREA)).astype(np.float32)
    kept = os.environ.get('MAP3D_CACHE')            # a folder: floors that did not change since the last build are taken from there
    if kept:
        kept = os.path.join(kept, hashlib.sha1(b''.join([open(__file__, 'rb').read(), *(m.tobytes() for m in (img, need, known, block))])).hexdigest() + '.npz')
    if kept and os.path.exists(kept):
        off, add = np.load(kept).values()
    else:
        off = quilt(img, need, known, block, *nearest(need, known, block))
        add = even(img, need & (1 - block), known, off)[y, x]
        if kept:
            np.savez(kept, off, add)
    src = a.copy()
    for i in range(K):
        for j in range(K):
            v = src[(y + off[y, x, 1]) * K + j, (x + off[y, x, 0]) * K + i]
            v[..., :3] = np.clip(v[..., :3] + add, 0, 255)
            a[y * K + j, x * K + i] = v
    return a


def corners(box):
    x, y, w, d, deg = box
    U, V = axes(deg)
    return np.array([np.array([x, y]) + U * a * w / 2 + V * b * d / 2 for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))])


def hung(it):
    return LAMP if it[0] in ('chandelier', 'globes') and min(it[3:5]) > 34 else None


def unlamp(a, box, K):
    """Wipe a chandelier out of a picture: the small bright spots in its box."""
    x, y, r = box[0], box[1], max(box[2:4]) * .8
    x0, y0, x1, y1 = max(int(x - r) * K, 0), max(int(y - r) * K, 0), int(x + r) * K, int(y + r) * K
    part = a[y0:y1, x0:x1, :3].copy()
    base = cv2.medianBlur(part, (int(r * .8) * K) | 1)
    spots = ((part.astype(int) - base).max(-1) > 24).astype(np.uint8)
    num, lab, st, _ = cv2.connectedComponentsWithStats(spots, connectivity=8)
    few = np.r_[False, st[1:, 4] < 420 * K * K][lab].astype(np.uint8)
    a[y0:y1, x0:x1, :3] = cv2.inpaint(part, cv2.dilate(few, np.ones((5 * K,) * 2, np.uint8)), 4 * K, cv2.INPAINT_TELEA)


def shape(size, box, round_, K=1):
    m = np.zeros(size, np.uint8)
    if round_:
        cv2.ellipse(m, (tuple(float(v) * K for v in box[:2]), (box[2] * K, box[3] * K), box[4]), 1, -1)
    else:
        cv2.fillPoly(m, [np.round(corners(box) * K).astype(np.int32)], 1)
    return m


def covers(extra, K=1):
    """Outlines, in picture pixels, of the big things that hang over a floor: beams, plates and the crowns of palms;
    and of those that stand on it as high as they hang."""
    out, high = [], []
    for it in extra.get('items', []):
        box = [*it[1:5], (it[5] if len(it) > 5 else 0) or 0]
        if (off(it) or it[0] == 'tree' and len(it) > 7 and it[7]) and max(box[2:4]) > 34 and min(box[2:4]) > 14:
            out.append(cv2.ellipse2Poly((round(it[1] * K), round(it[2] * K)), (round(it[3] * K * .56),) * 2, 0, 0, 360, 15) if it[0] in ('palm', 'tree') else
                       np.round(corners([*box[:2], box[2] + 10, box[3] + 10, box[4]]) * K).astype(np.int32))
    for q in extra.get('paths', []):
        if q[0] == 'pergola' or q[0] == 'platform' and len(q) > 5 and q[4] and (q[5] or 0) >= 1.9:
            out.append(np.round(np.array(q[2], float) * K).astype(np.int32))
    for it in extra.get('items', []):
        if len(it) > 6 and (it[6] or 0) >= 2.5 and not off(it):
            high.append(np.round(corners([*it[1:5], it[5] or 0]) * K).astype(np.int32))
    return out, high


def flatten(a, mk, pairs, K=1, lean=None, deck=None, over=((), ())):
    """The floor's picture as seen straight from above: see the top of this file. deck: a box of clean floor that holds whole
    tiles, laid under the things whose outlines are in over (covers())."""
    a, size = a.copy(), mk['slab'].shape
    for p in pairs:
        if p[3] is LAMP:
            unlamp(a, p[0], K)
    pairs = [p for p in pairs if p[3] is not LAMP]
    art = a.copy()
    a = lean.move(a, K) if lean else a
    if deck:
        m = np.zeros(a.shape[:2], np.uint8)
        for q in over[0]:
            cv2.fillPoly(m, [q], 1)
        m = cv2.dilate(m, np.ones((8 * K + 1,) * 2, np.uint8)) & (a[..., 3] > 8)
        for q in over[1]:
            cv2.fillPoly(m, [q], 0)
        fx0, fy0, fx1, fy1 = (v * K for v in deck)
        y, x = np.nonzero(m)
        a[y, x, :3] = art[fy0 + (y - fy0) % (fy1 - fy0), fx0 + (x - fx0) % (fx1 - fx0), :3]
    small = lambda box: max(box[2:4]) <= 34 or min(box[2:4]) <= 14
    for box, _, _, round_ in pairs:
        if round_ is None and small(box):                    # hangs over something: what is below shows its own picture
            x, y, r = box[0] * K, box[1] * K, max(box[2:4]) * K * .62
            x0, y0, x1, y1 = max(int(x - r) - 9, 0), max(int(y - r) - 9, 0), int(x + r) + 10, int(y + r) + 10
            m = np.zeros(art[y0:y1, x0:x1].shape[:2], np.uint8)
            if max(box[2:4]) < 1.3 * min(box[2:4]):
                cv2.ellipse(m, ((x - x0, y - y0), (box[2] * K * 1.24, box[3] * K * 1.24), box[4]), 1, -1)
            else:
                m = shape(m.shape, [x / K - x0 / K, y / K - y0 / K, box[2] + 4, box[3] + 4, box[4]], False, K)
            if m.any():
                art[y0:y1, x0:x1, :3] = cv2.inpaint(art[y0:y1, x0:x1, :3].copy(), m, 5, cv2.INPAINT_TELEA)
    now = np.maximum.reduce([mk[k] for k in SOLID])
    grow = lambda m, r: cv2.dilate(m, np.ones((r, r), np.uint8))
    tiny = a[K // 2::K, K // 2::K]
    ticks = mk['ticks']
    if 'swept' not in mk:                                    # an archway has no symbol: its floor stays as painted
        num, lab = cv2.connectedComponents(ticks, connectivity=8)
        n = np.bincount(lab.ravel(), minlength=num)
        white = np.bincount(lab.ravel(), (tiny[..., :3].min(-1) > 235).ravel(), num)
        ticks = (ticks & (white > .15 * n)[lab]).astype(np.uint8)
    need = grow(ticks, 11) | grow(mk['trim'], 7) | grow(now, 7)      # the walls' white paint reaches past their edges
    if 'headers' in mk:                                     # the beam over an archway, painted on the floor below it
        need |= grow(mk['headers'], 9)
    num, lab, st, _ = cv2.connectedComponentsWithStats((tiny[..., :3].min(-1) > 215).astype(np.uint8), connectivity=8)
    by = np.unique(lab[grow(ticks, 25) > 0])                 # bits of a door symbol beside the door as built
    need |= grow(np.isin(lab, [i for i in by if i and st[i, 4] < 260]).astype(np.uint8), 5)
    if 'drawn' in mk:                                       # all the walls' paint, also where the wall now stands beside it
        need |= grow(mk['drawn'] & (tiny[..., :3].min(-1) > 205).astype(np.uint8), 7)
    if 'tall' in mk:                                        # walls outdoors given as paths: their white paint
        need |= grow(mk['tall'] & (tiny[..., :3].min(-1) > 205).astype(np.uint8), 5)
    if 'swept' in mk:
        need |= grow(mk['swept'] | mk['through'], 17)       # with the shadow along the wall
    for box, _, _, round_ in pairs:
        if round_ is None and not small(box) and not deck:   # a big one: the floor below is laid anew
            under = shape(size, [*box[:2], box[2] + 8, box[3] + 8, box[4]], False)
            need |= under & (1 - grow(now, 5))
    lost = lambda box: (need[shape(size, box, False) > 0]).mean() > .02
    moved = [p for p in pairs if p[3] is None and small(p[0]) or p[3] is not None and np.abs(corners(p[0]) - corners(p[1])).max() > 1.5 or p[3] is not None and lost(p[1])]
    things = np.zeros(size, np.uint8)
    for box, new, top, round_ in pairs:
        if top > .3:
            things |= shape(size, box, round_)
    for box, new, top, round_ in moved:
        cv2.fillConvexPoly(need, cv2.convexHull(np.round(np.r_[corners(box), corners(new)]).astype(np.int32)), 1)
    paint = ((tiny[..., :3].min(-1) > 215)).astype(np.uint8)
    known = ((tiny[..., 3] > 230) & (mk['slab'] > 0) & (need == 0) & (now == 0) & (grow(things, 5) == 0) & (grow(paint, 5) == 0)).astype(np.uint8)
    a = refill(a, need & grow(mk['slab'] | now, 5), known, now, K)
    lines = grow((((mk['drawn'] | grow(mk['ticks'], 15)) > 0) & (art[K // 2::K, K // 2::K, :3].min(-1) > 190)).astype(np.uint8), 5) if 'drawn' in mk else None
    for box, new, top, round_ in sorted((p for p in moved if p[3] is not None and p[3] is not BARE), key=lambda p: p[2]):
        A, B = corners(box)[:3] * K, corners(new)[:3] * K
        x0, y0 = np.maximum(np.floor(corners(new).min(0) * K).astype(int) - 2, 0)
        x1, y1 = np.minimum(np.ceil(corners(new).max(0) * K).astype(int) + 3, a.shape[1::-1])
        if x1 <= x0 or y1 <= y0:
            continue
        if lines is not None:                               # a wall's white line across the item's picture
            u0, v0 = np.maximum(np.floor(corners(box).min(0)).astype(int) - 8, 0)
            u1, v1 = np.minimum(np.ceil(corners(box).max(0)).astype(int) + 9, lines.shape[::-1])
            m = lines[v0:v1, u0:u1]
            if m.size and (m & shape(m.shape, [box[0] - u0, box[1] - v0, *box[2:5]], round_)).any() and m.mean() < .5:
                win = np.s_[v0 * K:v1 * K, u0 * K:u1 * K]
                art[win][..., :3] = cv2.inpaint(art[win][..., :3].copy(), np.repeat(np.repeat(m, K, 0), K, 1), 4, cv2.INPAINT_TELEA)
        T = cv2.getAffineTransform(np.float32(A), np.float32(B - [x0, y0]))
        patch = cv2.warpAffine(art, T, (int(x1 - x0), int(y1 - y0)), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        m = shape((y1 - y0, x1 - x0), [new[0] - x0 / K, new[1] - y0 / K, *(max(v - 1.4 / K, 1 / K) for v in new[2:4]), new[4]], round_, K) > 0
        a[y0:y1, x0:x1][m] = patch[m]
    return a
