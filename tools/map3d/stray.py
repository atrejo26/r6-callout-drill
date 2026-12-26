"""The surroundings of a map are painted a little off: shifted and stretched against the building by up to a metre or two.
Footsteps tell by how much (props/exact, "street"). This moves the finished street - what stands there and the picture of the
ground - to where it belongs. The building stands still, and so does what touches it: the shift grows from nothing at its
walls to its full size over a seam a few metres wide. The heights of the land were measured by footsteps, too: they stay."""
import math

import cv2
import numpy as np
from shapely import contains_xy
from shapely.geometry import Polygon
from shapely.ops import unary_union

STEP = .25


class Stray:
    def __init__(self, drift, seam, still, frame, most=4.):
        """drift: [dx, dy, x0, y0, sx, sy], metres; still: what does not move; frame: x, y, width and height of the whole picture."""
        self.drift, self.most = drift, most
        self.x0, self.y0, w, h = frame
        nx, ny = math.ceil(w / STEP) + 1, math.ceil(h / STEP) + 1
        x, y = np.meshgrid(self.x0 + np.arange(nx) * STEP, self.y0 + np.arange(ny) * STEP)
        off = (~contains_xy(still, x, y)).astype(np.uint8)
        t = np.clip(cv2.distanceTransform(off, cv2.DIST_L2, 5) * STEP / seam, 0, 1)
        self.part = (t * t * (3 - 2 * t)).astype(np.float32)

    def full(self, x, y):
        dx, dy, x0, y0, sx, sy = self.drift
        g = np.stack([dx + (np.asarray(x, float) - x0) * sx, dy + (np.asarray(y, float) - y0) * sy], -1)
        return g * np.minimum(1, self.most / np.maximum(np.linalg.norm(g, axis=-1, keepdims=True), 1e-9))

    def at(self, x, y):
        x, y = np.atleast_1d(np.asarray(x, np.float32)), np.atleast_1d(np.asarray(y, np.float32))
        shape = x.shape
        flat = lambda v: v.reshape(len(v), -1) if v.ndim > 1 else v[None]
        k = cv2.remap(self.part, flat((x - self.x0) / STEP).astype(np.float32), flat((y - self.y0) / STEP).astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        return self.full(x, y) * k.reshape(shape)[..., None]

    def one(self, p):
        return self.at([p[0]], [p[1]])[0]

    def picture(self, img, rect):
        """The painted ground, each place taken from where it was painted."""
        h, w = img.shape[:2]
        x0, y0, dx, dy = rect
        out = np.empty_like(img)
        for lo in range(0, h, 512):                               # in strips: the sharp pictures are large
            x, y = np.meshgrid(x0 + (np.arange(w) + .5) / w * dx, y0 + dy - (np.arange(lo, min(lo + 512, h)) + .5) / h * dy)
            px, py = x, y
            for _ in range(5):
                g = self.at(px, py)
                px, py = x - g[..., 0], y - g[..., 1]
            out[lo:lo + 512] = cv2.remap(img, ((px - x0) / dx * w - .5).astype(np.float32), ((y0 + dy - py) / dy * h - .5).astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT_101)
        return out


def still(model):
    """The building with its terraces and stairs, and the holes in the street around it."""
    ring = lambda r: Polygon(r).buffer(0)
    parts = [ring(p[0]) for f in model['floors'] if f['n'] in (1, 2) for g in (f, *f.get('parts', [])) for k in ('slab', 'walls') for p in g.get(k) or []]
    parts += [ring(r) for f in model['floors'] if f['n'] in (1, 2) for r in f.get('outer') or [] if len(r) > 2]
    return unary_union(parts + [ring(r) for r in model['ground'].get('open') or []]).buffer(.05)


def street(model, row, s):
    """Move the street; row: {"drift": [...], "seam": metres, "own": [[x, y, dx, dy], ...]} with own: things measured one by one; s: the shift."""
    ground, st = model['ground'], model['street']
    r3 = lambda p: [round(float(v), 3) for v in p]
    eye = ground.get('camera')
    if eye:
        eye[:2] = [round(float(v), 2) for v in np.array(eye[:2]) + s.full(*eye[:2])]
    own = list(row.get('own', []))
    items = st['items']
    held = {min(range(len(items)), key=lambda i: math.dist(items[i][1:3], o[:2])): np.array(o[2:4], float) for o in own}
    feet = [(i, Polygon(cv2.boxPoints(((items[i][1], items[i][2]), (items[i][3], items[i][4]), -(items[i][5] or 0)))).buffer(.05)) for i in held]
    for i, it in enumerate(items):
        p = np.array(it[1:3], float)
        go = held.get(i)
        if go is None:                                            # what stands on a thing goes with it
            on = next((j for j, area in feet if ((it[9] if len(it) > 9 else 0) or 0) > .05 and contains_xy(area, *p)), None)
            go = s.one(p) if on is None else held[on]
        it[1:3] = r3(p + go)
        pic = it[11] if len(it) > 11 else None
        if pic and len(pic) == 2:                                 # the place in the painting it takes its picture from
            pic[:] = r3(np.array(pic) + s.one(pic))
        elif pic and len(pic) in (3, 11):                         # a house: where it was painted from, and what its own picture shows
            pic[:2] = r3(np.array(pic[:2]) + (go if len(pic) == 11 else s.full(*pic[:2])))
            if len(pic) == 11:
                pic[7:9] = r3(np.array(pic[7:9]) + go)
    for p in st['paths']:
        q = np.array([v[:2] for v in p['pts']], float)
        for v, g in zip(p['pts'], s.at(q[:, 0], q[:, 1])):
            v[:2] = r3(np.array(v[:2], float) + g)
    for q in ground.get('patches', []):
        r, d = np.array(q[0], float), np.array(q[1], float)
        c = r.mean(0)
        a, b = s.one(c), s.one(c + d)
        q[0], q[1] = [r3(v) for v in r + a], r3(d + b - a)
    for q in ground.get('cleaned', []):
        r = np.array(q, float)
        q[:] = [r3(v) for v in r + s.at(r[:, 0], r[:, 1])]
