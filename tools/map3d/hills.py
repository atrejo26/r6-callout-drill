"""Ground that is not flat: the "hills" of a map's street props.

{"points": [[x, y, height], ...], "rest": height} gives the ground's height in metres above 1F's floor where
the art tells it (steps, doors, ladders), on 1F's pixels. Above 1F's floor it is held back along 1F's edge;
"covers" are outlines of paving that runs on over rooms of 1F, a storey up. A smooth surface runs through the points and settles
at "rest" towards the picture's edge. With "lands" too, [[outline, height], ...], the ground is level inside each
outline (null: as the points tell; a list of points of its own: a smooth surface through these) and falls or climbs over bare rock between them, out to the end of the far picture. "decks", [[outline, hole, ...], ...], are
paved level with 1F and end in a wall down to the land, or are "deck_thick" metres thick with the land running on below, in the colours of "below": [box of clean sloping ground, box of the lowest]; "hang" are outlines whose things belong to a deck though they stick out over
its edge. "measured": [[x, y, height], ...] are heights known for sure (props/ground/<map>.json,
where players of recorded matches walked), which the ground takes over whatever the rest says. "open": outlines of stairwells outside 1F's floor, left without ground. Everything here is in metres, x east and y north.
"""
from collections import Counter

import cv2
import numpy as np
from shapely import STRtree, delaunay_triangles, prepare
from shapely.geometry import MultiPoint, Point, Polygon, box
from shapely.ops import unary_union
from shapely.prepared import prep

SLAB, DOOR_TOP = 0.35, 2.4            # as in viewer.html
GROWS = ('pine', 'tree', 'bare', 'palm', 'bush', 'rock', 'boulder', 'gull')


def spread(P, rest, rect, gx, gy):
    """The smooth surface through the points, at the places gx, gy. Without a rect it does not settle at "rest"."""
    spline = lambda r2: 0.5 * r2 * np.log(np.maximum(r2, 1e-9))
    K = spline(((P[:, None, :2] - P[None, :, :2]) ** 2).sum(-1))
    A = np.block([[K, np.ones((len(P), 1)), P[:, :2]], [np.ones((1, len(P))), np.zeros((1, 3))], [P[:, :2].T, np.zeros((2, 3))]])
    w = np.linalg.solve(A, np.r_[P[:, 2], 0, 0, 0])
    z = sum(w[i] * spline((gx - x) ** 2 + (gy - y) ** 2) for i, (x, y, _) in enumerate(P))
    z = np.clip(z + w[-3] + w[-2] * gx + w[-1] * gy, P[:, 2].min(), P[:, 2].max())
    if rect is None:
        return z
    # away from the points, and at the picture's edge, settle
    lo, hi = P[:, :2].min(0), P[:, :2].max(0)
    out = np.hypot(np.maximum(np.maximum(lo[0] - gx, gx - hi[0]), 0), np.maximum(np.maximum(lo[1] - gy, gy - hi[1]), 0))
    rim = np.minimum(np.minimum(gx - rect[0], rect[0] + rect[2] - gx), np.minimum(gy - rect[1], rect[1] + rect[3] - gy))
    t = np.minimum(np.clip(1 - out / 15, 0, 1), np.clip(rim / 8, 0, 1))
    return rest + (z - rest) * t * t * (3 - 2 * t)


def lay(lands, smooth, rect, step=1.0, rock=1.0):
    """Heights on a grid over rect: each land level, what lies between them stretched like a skin and roughened where it is steep.
    Later lands lie on top of earlier ones. A land without a height (null) keeps the smooth
    surface, one called "free" is bare rock up or down to what lies on or beside it. A third value makes the
    ground roll, so many metres up and down."""
    nx, ny = int(round(rect[2] / step)), int(round(rect[3] / step))
    z = None
    for n in (8, 4, 2, 1):                                  # from coarse to fine
        w, h = nx // n + 1, ny // n + 1
        to = lambda x, y: ((x - rect[0]) / rect[2] * (w - 1), (y - rect[1]) / rect[3] * (h - 1))
        held, at = np.zeros((h, w), np.uint8), np.zeros((h, w))
        for ring, height, *_ in lands:
            m = np.zeros((h, w), np.uint8)
            cv2.fillPoly(m, [np.int32(np.round([[16 * v for v in to(*q)] for q in ring]))], 1, shift=4)
            if height == 'free':
                held[m > 0] = 0
                continue
            held |= m
            if height is None or isinstance(height, list):
                gx, gy = np.meshgrid(rect[0] + np.arange(w) * rect[2] / (w - 1), rect[1] + np.arange(h) * rect[3] / (h - 1))
                height = (smooth(gx, gy) if height is None else spread(np.asarray(height, float), 0, None, gx, gy))[m > 0]
            at[m > 0] = height
        z = np.full((h, w), float(at[held > 0].mean())) if z is None else cv2.resize(z, (w, h), interpolation=cv2.INTER_LINEAR)
        for _ in range(1500 if n == 8 else 400):
            q = np.pad(z, 1, mode='edge')
            z = np.where(held, at, (q[:-2, 1:-1] + q[2:, 1:-1] + q[1:-1, :-2] + q[1:-1, 2:]) / 4)
    steep = np.clip(np.hypot(*np.gradient(z)) / step - 0.25, 0, 1) * (held == 0)
    rng = np.random.default_rng(7)
    rolls = np.zeros(z.shape, np.uint8)
    for ring, _, *bumps in lands:                           # rolling ground: a third value says how high
        cv2.fillPoly(rolls, [np.int32(np.round([[16 * v for v in to(*q)] for q in ring]))], int(20 * bumps[0]) if bumps else 0, shift=4)
    soft = lambda s: (lambda b: b / (np.abs(b).max() + 1e-9))(cv2.GaussianBlur(rng.standard_normal(z.shape), (0, 0), s))
    z = z + cv2.GaussianBlur(rolls / 20.0, (0, 0), 2.5) * (soft(5 / step) + 0.45 * soft(2.2 / step))
    rough = sum(k * cv2.GaussianBlur(rng.standard_normal(z.shape), (0, 0), s) * s * 3.5 for s, k in ((0.7 / step, 0.35), (1.8 / step, 0.7)))
    return z + rough * steep * rock


def sample(z, rect, gx, gy):
    """The grid z over rect at the places gx, gy."""
    u = np.clip((gx - rect[0]) / rect[2], 0, 1) * (z.shape[1] - 1)
    v = np.clip((gy - rect[1]) / rect[3], 0, 1) * (z.shape[0] - 1)
    return cv2.remap(np.float32(z), np.float32(u), np.float32(v), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


class Hills:
    decks = level = eye = wide = None

    def __init__(self, points, rest, rect, step=1.0, lands=None, far=None, rock=1.0):
        P = np.asarray(points, float)
        self.rect, self.rest, self.far = rect, rest, None
        self.nx, self.ny = int(np.ceil(rect[2] / step)), int(np.ceil(rect[3] / step))
        self.dx, self.dy = rect[2] / self.nx, rect[3] / self.ny
        if lands:
            z, wide = lay(lands, lambda gx, gy: spread(P, rest, rect, gx, gy), far, step, rock), 2.0
            grid = lambda r, nx, ny: np.meshgrid(r[0] + np.arange(nx + 1) * r[2] / nx, r[1] + np.arange(ny + 1) * r[3] / ny)
            self.z = np.round(sample(z, far, *grid(rect, self.nx, self.ny)), 2)
            nx, ny = int(np.ceil(far[2] / wide)), int(np.ceil(far[3] / wide))
            gx, gy = grid(far, nx, ny)
            within = lambda e: (gx > rect[0] + e) & (gx < rect[0] + rect[2] - e) & (gy > rect[1] + e) & (gy < rect[1] + rect[3] - e)
            fz = sample(z, far, gx, gy) - 0.6 * within(0.1)       # tucked under the near ground where they meet
            self.wide = far, nx, ny, sample(z, far, gx, gy)
            q = within(0)
            full = ~(q[:-1, :-1] & q[1:, :-1] & q[:-1, 1:] & q[1:, 1:])
            self.far = dict(nx=nx, ny=ny, z=[int(v) for v in np.round(fz * 100).ravel()], full=''.join('01'[int(v)] for v in full.ravel()), cut=[])
            return
        gx, gy = np.meshgrid(rect[0] + np.arange(self.nx + 1) * self.dx, rect[1] + np.arange(self.ny + 1) * self.dy)
        self.z = np.round(spread(P, rest, rect, gx, gy), 2) if len(P) else np.full(gx.shape, float(rest))

    def measure(self, P, reach=14.0):
        """Take over measured heights P (n x 3): the ground runs through them, and what lies around is moved along with
        the nearest of them, less and less up to "reach" metres away, where the old shape is left as it was."""
        P = np.asarray(P, float)
        r = P[:, 2] - np.array([self.at(x, y, bare=True) for x, y, _ in P])
        gx, gy = np.meshgrid(self.rect[0] + np.arange(self.nx + 1) * self.dx, self.rect[1] + np.arange(self.ny + 1) * self.dy)
        G, move = np.c_[gx.ravel(), gy.ravel()], []
        for part in np.array_split(G, len(G) // 2000 + 1):
            d = ((part[:, None] - P[None, :, :2]) ** 2).sum(-1)
            w = 1 / (d + 0.05) ** 2
            t = np.clip((reach - np.sqrt(d.min(1))) / (reach - 3.0), 0, 1)
            move.append((w @ r) / w.sum(1) * t * t * (3 - 2 * t))
        self.z = np.round(self.z + np.concatenate(move).reshape(gx.shape), 2)

    def stand(self, x, y):
        """Where a thing drawn at x, y has its foot."""
        q = (x, y)
        for _ in range(6):
            t = 1 - self.at(*q) / self.eye[2]
            q = [e + (v - e) * t for v, e in zip((x, y), self.eye)]
        return q

    def at(self, x, y, bare=False):
        if not bare and self.level is not None and self.level.contains(Point(x, y)):
            return 0.0
        rect, nx, ny, z = self.rect, self.nx, self.ny, self.z
        if self.wide and not (rect[0] <= x <= rect[0] + rect[2] and rect[1] <= y <= rect[1] + rect[3]):
            rect, nx, ny, z = self.wide                      # off the fine grid: the coarse one
        u = np.clip((x - rect[0]) / rect[2] * nx, 0, nx - 1e-6)
        v = np.clip((y - rect[1]) / rect[3] * ny, 0, ny - 1e-6)
        i, j = int(u), int(v)
        u, v = u - i, v - j
        return float((z[j, i] * (1 - u) + z[j, i + 1] * u) * (1 - v) + (z[j + 1, i] * (1 - u) + z[j + 1, i + 1] * u) * v)

    def cells(self, footprint, floor=None):
        """'1' for each whole cell outside the footprint, row by row, and the cut ones as polygons."""
        full, cut = [], []
        near = footprint.buffer(0)
        under = prep(self.decks.buffer(-0.3)) if self.decks is not None else None
        for j in range(self.ny):
            for i in range(self.nx):
                x, y = self.rect[0] + i * self.dx, self.rect[1] + j * self.dy
                c = box(x, y, x + self.dx, y + self.dy)
                if under and self.z[j:j + 2, i:i + 2].max() > -1.6 and under.contains(c):
                    full.append('0')
                    continue
                if not near.intersects(c) or floor is not None and self.z[j:j + 2, i:i + 2].max() < floor:
                    full.append('1')
                    continue
                full.append('0')
                d = c.difference(near)
                for p in getattr(d, 'geoms', [d]):
                    if p.geom_type == 'Polygon' and p.area > 1e-4:
                        cut.append([[[round(a, 3), round(b, 3)] for a, b in list(r.coords)[:-1]] for r in (p.exterior, *p.interiors)])
        return ''.join(full), cut


def base_walls(hills, rings, storey, doors, soft, above, parts=()):
    """Where the ground lies below the building's edge: outer wall pieces [x1, y1, x2, y2, bottom1, bottom2,
    1 under the house or 0 under a terrace], seen from outside only. Left open at the Basement's doors and breakable walls.
    parts: lower parts of 1F, whose own walls go down to their floor."""
    shape = lambda ps: [Polygon(p[0]).buffer(0) for p in ps if len(p[0]) > 2]
    ways, gates, house, out = STRtree(shape(doors)), STRtree(shape(soft)), STRtree(shape(above)), []
    deep = [(p['dz'], STRtree(shape(p['slab']))) for p in parts]
    for ring in rings:
        P = np.asarray(ring, float)
        if Polygon(P).exterior.is_ccw is False:
            P = P[::-1]
        Q = np.roll(P, -1, 0)          # outdoors is on the right hand
        for p, q in zip(P, Q):
            d = q - p
            ln = np.hypot(*d)
            if ln < 1e-3:
                continue
            nv = np.array([d[1], -d[0]]) / ln
            m = max(1, int(np.ceil(ln / 0.25)))
            run = None
            for k in range(m):
                a, b = p + d * k / m, p + d * (k + 1) / m
                mid = (a + b) / 2
                kind = 2 if gates.query(Point(mid), 'dwithin', 0.7).size else 1 if ways.query(Point(mid), 'dwithin', 0.7).size else 0
                held = int(house.query(Point(mid), 'dwithin', 0.5).size > 0)
                za, zb = (hills.at(*(v + nv * 0.15)) - 0.15 for v in (a, b))
                if kind == 1:
                    za, zb = max(za, DOOR_TOP - storey), max(zb, DOOR_TOP - storey)
                floor = min((z for z, t in deep if t.query(Point(mid), 'dwithin', 0.25).size), default=0)
                if kind == 2 or min(za, zb) > floor - SLAB:
                    run = None
                    continue
                if run and run[0] == (kind, held) and k % 6:
                    run[1][2:4], run[1][5] = b, zb
                else:
                    run = ((kind, held), [*a, *b, za, zb, held])
                    out.append(run[1])
    return [[round(float(v), 3) for v in s] for s in out]


def deck_walls(hills, house, thick=99):
    """The walls that decks end in, [x1, y1, x2, y2, bottom1, bottom2, 3, top1, top2]; a deck on pillars is only so thick."""
    out = []
    for g in getattr(hills.decks, 'geoms', [hills.decks]):
        for ring, turn in ((g.exterior, 1), *((r, -1) for r in g.interiors)):
            P = np.asarray(ring.coords[:-1], float)[::1 if ring.is_ccw == (turn > 0) else -1]     # outdoors on the right hand
            for p, q in zip(P, np.roll(P, -1, 0)):
                d = q - p
                ln = np.hypot(*d)
                if ln < 1e-3 or house.contains(Point((p + q) / 2)):
                    continue
                nv, m = np.array([d[1], -d[0]]) / ln, max(1, int(np.ceil(ln / 1.5)))
                for k in range(m):
                    a, b = p + d * k / m, p + d * (k + 1) / m
                    za, zb = (max(min(hills.at(*(v + nv * o), bare=True) for o in (0.05, 0.8)) - 0.3, -thick) for v in (a, b))
                    if min(za, zb) < -0.45:
                        out.append([round(float(v), 3) for v in (*a, *b, min(za, -0.05), min(zb, -0.05), 3, 0, 0)])
    return out


def rims(hills, rings):
    """Where the ground lies above 1F's floor: the faces that hold it back along 1F's edge, [x1, y1, x2, y2, bottom1,
    bottom2, 2, top1, top2], seen from inside only. 1F's own walls end a slab below the next floor and hide the rest."""
    out = []
    for ring in rings:
        P = np.asarray(ring, float)
        if Polygon(P).exterior.is_ccw is False:
            P = P[::-1]
        for p, q in zip(P, np.roll(P, -1, 0)):
            d = q - p
            ln = np.hypot(*d)
            if ln < 1e-3:
                continue
            m = max(1, int(np.ceil(ln / 1.5)))
            for k in range(m):
                a, b = p + d * k / m, p + d * (k + 1) / m
                za, zb = hills.at(*a), hills.at(*b)
                if max(za, zb) > 0.3:
                    out.append([round(float(v), 3) for v in (*b, *a, 0, 0, 2, max(zb, 0), max(za, 0))])
    return out


def shell(ring, points, lip, cliffs, step=1.3):
    """Rock over a yard or passage, for the view of the whole map: a rough surface through the points [x, y, height], and
    its edge, which hangs down by "lip", or to the ground inside the boxes "cliffs"."""
    area, P = Polygon(ring).buffer(0), np.asarray(points, float)
    spline = lambda r2: 0.5 * r2 * np.log(np.maximum(r2, 1e-9))
    K = spline(((P[:, None, :2] - P[None, :, :2]) ** 2).sum(-1))
    A = np.block([[K, np.ones((len(P), 1)), P[:, :2]], [np.ones((1, len(P))), np.zeros((1, 3))], [P[:, :2].T, np.zeros((2, 3))]])
    w = np.linalg.solve(A, np.r_[P[:, 2], 0, 0, 0])
    rough = lambda x, y: (np.sin(x * 12.9898 + y * 78.233) * 43758.5453) % 1 - 0.5
    def top(x, y):
        z = sum(w[i] * spline((x - a) ** 2 + (y - b) ** 2) for i, (a, b, _) in enumerate(P)) + w[-3] + w[-2] * x + w[-1] * y
        return float(np.clip(z, P[:, 2].min(), P[:, 2].max()) + 0.9 * rough(round(x, 2), round(y, 2)))
    line = area.exterior
    n = max(8, int(line.length / step))
    edge = [line.interpolate(i / n, normalized=True) for i in range(n)]
    edge = [(q.x, q.y) for q in edge]
    x0, y0, x1, y1 = area.bounds
    inner = area.buffer(-step * 0.55)
    inside = [(x + 0.8 * step * rough(x, y), y + 0.8 * step * rough(y, x)) for x in np.arange(x0, x1, step) for y in np.arange(y0, y1, step)]
    V = edge + [q for q in inside if inner.contains(Point(q))]
    V = [(round(x, 2), round(y, 2)) for x, y in V]
    at = {q: i for i, q in enumerate(V)}
    shape, T = Polygon(edge).buffer(0.02), []
    for t in delaunay_triangles(MultiPoint(V)).geoms:
        if shape.contains(t.representative_point()):
            c = [at[(round(x, 2), round(y, 2))] for x, y in list(t.exterior.coords)[:3]]
            T += c if t.exterior.is_ccw else c[::-1]
    Z = [round(top(x, y), 2) for x, y in V]
    foot = [0 if any(a <= x <= c and b <= y <= d for a, b, c, d in cliffs) else round(z - lip * (1 + 0.5 * rough(y, x)), 2) for (x, y), z in zip(V[:n], Z)]
    return dict(v=[v for (x, y), z in zip(V, Z) for v in (x, y, z)], t=T, foot=foot)


WHEELS = ('car', 'swat', 'van', 'estate', 'pickup', 'truck', 'ambulance', 'stepvan', 'snub', 'lorry', 'trailer', 'cart', 'helicopter')


def settle(street, hills, leaning=(), slopes=(), lifted=False):
    """Put what stands in the street on the ground: things that touch each other share one height, and those inside one of
    the outlines "leaning" lean with the ground together, as a bus made of boxes does."""
    items = street['items']
    def foot(i):
        a = np.radians(-i[5])
        u, v = np.array([np.cos(a), np.sin(a)]) * i[3] / 2, np.array([-np.sin(a), np.cos(a)]) * i[4] / 2
        c = np.array(i[1:3])
        return Polygon([c + u + v, c - u + v, c - u - v, c + u - v]).buffer(0.02)
    for i in items:                                          # on low land seen from above: where it stands, not where it is drawn
        if i[0] in GROWS and hills.eye:
            if i[0] == 'boulder':                            # wears the picture of the spot where it is painted
                i += [None, 0, 0, 0][len(i) - 7:] + [i[1:3]]
            i[1:3] = [round(v, 3) for v in hills.stand(*i[1:3])]
        elif lifted:                                         # and so does everything else, where raised ground is in plain view
            i[1:3] = [round(v, 3) for v in hills.stand(*i[1:3])]
    feet = [foot(i) for i in items]
    group = list(range(len(items)))
    def root(i):
        while group[i] != i:
            i = group[i]
        return i
    solid = [n for n, i in enumerate(items) if i[0] not in GROWS]
    tree = STRtree([feet[n] for n in solid])
    for n in solid:
        for m in tree.query(feet[n], 'intersects'):
            group[root(solid[m])] = root(n)
    lows = {}
    for n, i in enumerate(items):
        pts = [i[1:3]] if i[0] in GROWS else [i[1:3], *list(feet[n].exterior.coords)[::4]]
        lows[root(n)] = min(lows.get(root(n), 99), *(hills.at(*p) for p in pts))
    for n, i in enumerate(items):
        i += [None, 0, 0][len(i) - 7:]
        i[9] = round((0 if i[0] == 'tree' else i[9]) + lows[root(n)], 3)
        i[10:11] = [round(lows[root(n)], 3)]                 # the ground it stands on
    alone = Counter(root(n) for n in range(len(items)))
    for n, i in enumerate(items):                            # a vehicle by itself stands on its four wheels and leans with the ground
        if i[0] in WHEELS and alone[root(n)] == 1:
            a, (p, q) = np.radians(-i[5]), (0.12, 0.15) if i[0] == 'helicopter' else (0.42, 0.31)
            u, v = np.array([np.cos(a), np.sin(a)]) * i[3] * p, np.array([-np.sin(a), np.cos(a)]) * i[4] * q
            P = [q for q in (u + v, u - v, -u - v, v - u)]
            (sx, sy, z), *_ = np.linalg.lstsq(np.array([[*q, 1] for q in P]), np.array([hills.at(*(q + i[1:3])) for q in P]), rcond=None)
            if max(abs(z - i[10]), *(abs(sx * q[0] + sy * q[1]) for q in P)) > 0.02:
                i[9:11] = [round(i[9] - i[10] + float(z), 3), round(float(z), 3)]
                if max(abs(sx), abs(sy)) > 0.005:
                    i += [None] * (14 - len(i)) + [[round(float(sx), 3), round(float(sy), 3)]]
    for ring in leaning:
        inside = [n for n in solid if ring.contains(Point(items[n][1:3]))]
        P = np.array([q for n in inside for q in list(feet[n].exterior.coords)[:4]])
        (sx, sy, z), *_ = np.linalg.lstsq(np.c_[P, np.ones(len(P))], np.array([hills.at(*q) for q in P]), rcond=None)
        for n in inside:
            i, g = items[n], float(sx * items[n][1] + sy * items[n][2] + z)
            i[9:11] = [round(i[9] - i[10] + g, 3), round(g, 3)]
            i[14:] = []
            i += [None] * (14 - len(i)) + [[round(float(sx), 3), round(float(sy), 3)]]
    for ring, east, north in slopes:                         # and what slopes by itself, such as the roof over a flight of steps
        for n in solid:
            if ring.contains(Point(items[n][1:3])):
                items[n][14:] = []
                items[n] += [None] * (14 - len(items[n])) + [[east, north]]
    paths = []
    for p in street['paths']:
        P = [np.array(q[:2], float) for q in p['pts']]
        z = [hills.at(*q) for q in P]
        for a, b in zip(P, P[1:]):
            m = max(1, int(np.hypot(*(b - a)) / 1.5))
            z += [hills.at(*(a + (b - a) * k / m)) for k in range(1, m)]
        if p['type'] in ('girder', 'garland', 'flag'):
            tall = [q[2] for q in p['pts']]
            if p['type'] == 'flag':          # on the ground of the pole it flies from
                near = [(np.hypot(*(np.array(q[:2]) + np.subtract(r[:2], q[:2]) * t - P[0])), o['z']) for o in paths if o['type'] == 'girder'
                        for q, r in zip(o['pts'], o['pts'][1:]) for t in np.linspace(0, 1, 41)]
                z = [min(near)[1]] if near and min(near)[0] < 0.15 else z
            elif max(tall) - min(tall) > 1:  # it leans: the ground at its foot counts, not what it reaches over
                z = [hills.at(*q[:2]) for q in p['pts'] if q[2] < min(tall) + 0.3]
            g = round(min(z), 3)
            paths.append(dict(p, z=g, pts=[[*q[:2], round(q[2] + g, 3)] for q in p['pts']]))
            continue
        if p['type'] in ('pergola', 'platform', 'roofed', 'woods') or max(z) - min(z) < 0.2:
            paths.append(dict(p, z=round(min(z) + (p.get('z') or 0), 3), **({'g': round(min(z), 3)} if p.get('z') else {})))
            continue
        for a, b in zip(P, P[1:]):        # down a slope in short lengths
            m = max(1, int(np.ceil(np.hypot(*(b - a)) / 1.5)))
            for k in range(m):
                c, d = a + (b - a) * k / m, a + (b - a) * (k + 1) / m
                h = sorted((hills.at(*c), hills.at(*d)))
                paths.append(dict(p, pts=[[round(float(v), 3) for v in q] for q in (c, d)], z=round(h[0] - 0.05 + (p.get('z') or 0), 3),
                                  h=round((p['h'] or 1.0) + (h[1] - h[0]) / 2 + 0.05, 3), **({'g': round(h[0], 3)} if p.get('z') else {})))
    street['paths'] = paths


def off_things(P, items, hills, reach=.35):
    """The measured heights without those of players on top of what stands in the street, such as the roof of a hut."""
    left = np.ones(len(P), bool)
    Q = np.asarray(P, float).reshape(-1, 3)
    for i in items:
        if i[0] in GROWS or not isinstance(i[7] if len(i) > 7 else None, (int, float)) or i[7] + ((i[9] if len(i) > 9 else 0) or 0) < 1.2:
            continue
        a = np.radians(-(i[5] or 0))
        d = (Q[:, :2] - i[1:3]) @ np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
        top = hills.at(*i[1:3]) + ((i[9] if len(i) > 9 else 0) or 0) + i[7]
        left &= ~((np.abs(d[:, 0]) < i[3] / 2 + .1) & (np.abs(d[:, 1]) < i[4] / 2 + .1) & (np.abs(Q[:, 2] - top) < reach))
    if not left.all():
        print(f'{(~left).sum()} of {len(Q)} measured heights lie on things')
    return Q[left].tolist()


def apply(model, spec, to_m, painted=None):
    """Add the hills to a built model. to_m: metres from the drawing's units; painted: the same for what is given as painted in the
    surroundings, where those lie off the building (stray.py)."""
    true, to_m = to_m, painted or to_m
    points = [[*to_m(x, y), h] for x, y, h in spec.get('points', [])]
    lands = [[[to_m(*q) for q in ring], [[*to_m(x, y), z] for x, y, z in h] if isinstance(h, list) else h, *more] for ring, h, *more in spec.get('lands', [])]
    ground, first = model['ground'], next(f for f in model['floors'] if f['n'] == 1)
    eye = ground.get('camera') if lands else None
    if eye:                                                  # outlines are given as drawn: what lies lower is drawn nearer to the camera's foot
        lands = [[[[e + (v - e) * (1 - (h if isinstance(h, (int, float)) else 0) / eye[2]) for v, e in zip(q, eye)] for q in ring], h, *more] for ring, h, *more in lands]
    hills = Hills(points, spec.get('rest', 0), ground['rect'], step=spec.get('step', 1.0), lands=lands, far=ground['far']['rect'], rock=spec.get('rock', 1.0))
    hills.eye = eye
    if spec.get('measured'):
        hills.measure(off_things([[*true(x, y), h] for x, y, h in spec['measured']], model.get('street', {}).get('items', []), hills))
    rings, parts = first.get('outer') or [p[0] for p in first['slab']], first.get('parts', [])
    pits = [[true(*q) for q in r] for r in spec.get('open', [])] + (ground.pop('open', []) if 'decks' in spec else [])
    whole = Polygon()
    if 'decks' in spec:
        house = unary_union([Polygon(r).buffer(b) for q, b in ((rings, -0.02), (pits, 0.02)) for r in q])      # reaches a little under the house, or the sky shows through the seam in the cellar's ceiling
        whole = unary_union([Polygon([to_m(*q) for q in d[0]], [[to_m(*q) for q in h] for h in d[1:]]).buffer(0) for d in spec['decks']])
        hills.decks = whole
        paved = whole.difference(house)
    if 'decks' in spec or 'hang' in spec:                    # there, heights count from 1F's level
        hills.level = unary_union([*(Polygon(g.exterior) for g in getattr(whole, 'geoms', [whole]) if not g.is_empty), *(Polygon([to_m(*q) for q in r]).buffer(0) for r in spec.get('hang', []))]).buffer(0.15)
        prepare(hills.level)
    deep = -model.get('heights', {}).get(0, -model['storey'])
    full, cut = hills.cells(unary_union([Polygon(r).buffer(0) for r in rings + pits]), -deep - 0.6 if 'decks' in spec else None)
    below = next((f for f in model['floors'] if f['n'] == 0), {})
    ground['hills'] = dict(nx=hills.nx, ny=hills.ny, rest=hills.rest, z=[int(v) for v in np.round(hills.z * 100).ravel()], full=full, cut=cut,
                           base=base_walls(hills, rings, deep, below.get('doors', []), below.get('soft', []),
                                           [p for f in (first, *parts) for k in ('walls', 'soft', 'windows', 'doors') for p in f[k]], parts))
    if hills.far:
        ground['hills']['far'] = hills.far
    if hills.decks is not None:
        ground['hills']['base'] += deck_walls(hills, unary_union([Polygon(r).buffer(0.3) for r in rings + pits]), spec.get('deck_thick', 99))
        if 'below' in spec:
            ground['hills']['below'] = [[*to_m(b[0], b[3]), *to_m(b[2], b[1])] for b in spec['below']]
        ground['hills']['over'] = [[[[round(x, 2), round(y, 2)] for x, y in list(r.coords)[:-1]] for r in (p.exterior, *(q for q in p.interiors if Polygon(q).area > 30 and 'seen' not in spec), *(Polygon([to_m(*c) for c in q]).exterior for q in spec.get('seen', [])))]
                                   for p in (lambda w: getattr(w, 'geoms', [w]))(whole.buffer(spec['over'], join_style=2) if 'over' in spec else whole)]          # through a small gap the picture shows beams, not land
        ground['hills']['decks'] = [[[[round(x, 3), round(y, 3)] for x, y in list(r.coords)[:-1]] for r in (p.exterior, *p.interiors)]
                                    for p in getattr(paved, 'geoms', [paved]) if p.geom_type == 'Polygon' and p.area > 0.01]
    rim = rims(hills, rings)
    if rim:
        ground['hills']['base'] += rim
    if 'covers' in spec:                                     # paving over rooms of 1F, level with 2F
        up = unary_union([Polygon(p[0], p[1:]).buffer(0) for f in model['floors'] if f['n'] == 2 for p in f['slab']])
        roof = unary_union([Polygon([to_m(*q) for q in r]).buffer(0) for r in spec['covers']]).difference(up)
        ground['covers'] = [[[[round(x, 3), round(y, 3)] for x, y in list(r.coords)[:-1]] for r in (p.exterior, *p.interiors)]
                            for p in getattr(roof, 'geoms', [roof]) if p.geom_type == 'Polygon' and p.area > 0.05]
    if 'caves' in spec:
        ground['caves'] = [shell([to_m(*q) for q in c['pts']], [[*to_m(x, y), h] for x, y, h in c['z']], c.get('lip', 2.0),
                                 [[*to_m(b[0], b[3]), *to_m(b[2], b[1])] for b in c.get('cliffs', [])]) | ({'edge': c['edge']} if 'edge' in c else {})
                           for c in spec['caves']]
    if spec.get('lifted'):
        ground['lifted'] = True
        for s in model.get('spawns', []):
            s[2:4] = [round(v, 2) for v in hills.stand(*s[2:4])]
    if 'street' in model:
        settle(model['street'], hills, [Polygon([to_m(*q) for q in r]) for r in spec.get('lean', [])],
               [(Polygon([to_m(*q) for q in r]), a, b) for r, a, b in spec.get('slopes', [])], spec.get('lifted'))
    model['spawns'] = [[*s[:4], round(hills.at(s[2], s[3]), 2)] for s in model.get('spawns', [])]
