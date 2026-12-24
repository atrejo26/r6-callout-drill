"""Ground that is not flat: the "hills" of a map's street props.

{"points": [[x, y, height], ...], "rest": height} gives the ground's height in metres above 1F's floor where
the art tells it (steps, doors, ladders), on 1F's pixels. Above 1F's floor it is held back along 1F's edge;
"covers" are outlines of paving that runs on over rooms of 1F, a storey up. A smooth surface runs through the points and settles
at "rest" towards the picture's edge. "open": outlines of stairwells outside 1F's floor, left without ground. Everything here is in metres, x east and y north.
"""
import numpy as np
from shapely import STRtree, delaunay_triangles
from shapely.geometry import MultiPoint, Point, Polygon, box
from shapely.ops import unary_union

SLAB, DOOR_TOP = 0.35, 2.4            # as in viewer.html
GROWS = ('pine', 'tree', 'palm', 'bush', 'rock')


class Hills:
    def __init__(self, points, rest, rect, step=1.0):
        P = np.asarray(points, float)
        self.rect, self.rest = rect, rest
        self.nx, self.ny = int(np.ceil(rect[2] / step)), int(np.ceil(rect[3] / step))
        self.dx, self.dy = rect[2] / self.nx, rect[3] / self.ny
        gx, gy = np.meshgrid(rect[0] + np.arange(self.nx + 1) * self.dx, rect[1] + np.arange(self.ny + 1) * self.dy)
        spline = lambda r2: 0.5 * r2 * np.log(np.maximum(r2, 1e-9))
        K = spline(((P[:, None, :2] - P[None, :, :2]) ** 2).sum(-1))
        A = np.block([[K, np.ones((len(P), 1)), P[:, :2]], [np.ones((1, len(P))), np.zeros((1, 3))], [P[:, :2].T, np.zeros((2, 3))]])
        w = np.linalg.solve(A, np.r_[P[:, 2], 0, 0, 0])
        z = sum(w[i] * spline((gx - x) ** 2 + (gy - y) ** 2) for i, (x, y, _) in enumerate(P))
        z = np.clip(z + w[-3] + w[-2] * gx + w[-1] * gy, P[:, 2].min(), P[:, 2].max())
        # away from the points, and at the picture's edge, settle
        lo, hi = P[:, :2].min(0), P[:, :2].max(0)
        out = np.hypot(np.maximum(np.maximum(lo[0] - gx, gx - hi[0]), 0), np.maximum(np.maximum(lo[1] - gy, gy - hi[1]), 0))
        rim = np.minimum(np.minimum(gx - rect[0], rect[0] + rect[2] - gx), np.minimum(gy - rect[1], rect[1] + rect[3] - gy))
        t = np.minimum(np.clip(1 - out / 15, 0, 1), np.clip(rim / 8, 0, 1))
        t = t * t * (3 - 2 * t)
        self.z = np.round(rest + (z - rest) * t, 2)

    def at(self, x, y):
        u = np.clip((x - self.rect[0]) / self.dx, 0, self.nx - 1e-6)
        v = np.clip((y - self.rect[1]) / self.dy, 0, self.ny - 1e-6)
        i, j = int(u), int(v)
        u, v, z = u - i, v - j, self.z
        return float((z[j, i] * (1 - u) + z[j, i + 1] * u) * (1 - v) + (z[j + 1, i] * (1 - u) + z[j + 1, i + 1] * u) * v)

    def cells(self, footprint):
        """'1' for each whole cell outside the footprint, row by row, and the cut ones as polygons."""
        full, cut = [], []
        near = footprint.buffer(0)
        for j in range(self.ny):
            for i in range(self.nx):
                x, y = self.rect[0] + i * self.dx, self.rect[1] + j * self.dy
                c = box(x, y, x + self.dx, y + self.dy)
                if not near.intersects(c):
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


def settle(street, hills):
    """Put what stands in the street on the ground: things that touch each other share one height."""
    items = street['items']
    def foot(i):
        a = np.radians(-i[5])
        u, v = np.array([np.cos(a), np.sin(a)]) * i[3] / 2, np.array([-np.sin(a), np.cos(a)]) * i[4] / 2
        c = np.array(i[1:3])
        return Polygon([c + u + v, c - u + v, c - u - v, c + u - v]).buffer(0.02)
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
    paths = []
    for p in street['paths']:
        P = [np.array(q[:2], float) for q in p['pts']]
        z = [hills.at(*q) for q in P]
        for a, b in zip(P, P[1:]):
            m = max(1, int(np.hypot(*(b - a)) / 1.5))
            z += [hills.at(*(a + (b - a) * k / m)) for k in range(1, m)]
        if p['type'] == 'girder':
            g = round(min(z), 3)
            paths.append(dict(p, z=g, pts=[[*q[:2], round(q[2] + g, 3)] for q in p['pts']]))
            continue
        if p['type'] in ('pergola', 'platform') or max(z) - min(z) < 0.2:
            paths.append(dict(p, z=round(min(z) + (p.get('z') or 0), 3), **({'g': round(min(z), 3)} if p['type'] == 'platform' and p.get('z') else {})))
            continue
        for a, b in zip(P, P[1:]):        # down a slope in short lengths
            m = max(1, int(np.ceil(np.hypot(*(b - a)) / 1.5)))
            for k in range(m):
                c, d = a + (b - a) * k / m, a + (b - a) * (k + 1) / m
                h = sorted((hills.at(*c), hills.at(*d)))
                paths.append(dict(p, pts=[[round(float(v), 3) for v in q] for q in (c, d)], z=round(h[0] - 0.05, 3),
                                  h=round((p['h'] or 1.0) + (h[1] - h[0]) / 2 + 0.05, 3)))
    street['paths'] = paths


def apply(model, spec, to_m):
    """Add the hills to a built model."""
    points = [[*to_m(x, y), h] for x, y, h in spec['points']]
    ground, first = model['ground'], next(f for f in model['floors'] if f['n'] == 1)
    hills = Hills(points, spec.get('rest', 0), ground['rect'])
    rings, parts = first.get('outer') or [p[0] for p in first['slab']], first.get('parts', [])
    pits = [[to_m(*q) for q in r] for r in spec.get('open', [])]
    full, cut = hills.cells(unary_union([Polygon(r).buffer(0) for r in rings + pits]))
    below = next((f for f in model['floors'] if f['n'] == 0), {})
    ground['hills'] = dict(nx=hills.nx, ny=hills.ny, rest=hills.rest, z=[int(v) for v in np.round(hills.z * 100).ravel()], full=full, cut=cut,
                           base=base_walls(hills, rings, model['storey'], below.get('doors', []), below.get('soft', []),
                                           [p for f in (first, *parts) for k in ('walls', 'soft', 'windows', 'doors') for p in f[k]], parts))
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
    if 'street' in model:
        settle(model['street'], hills)
    model['spawns'] = [[*s[:4], round(hills.at(s[2], s[3]), 2)] for s in model.get('spawns', [])]
