"""Build a 3D model of one map from its R6Calls SVG (work in progress, not used by the app yet).

Usage: python3 -I tools/map3d/build_model.py <work-dir> <map id> [svg path] [--hd]

R6Calls' floor art is Ubisoft's top-down render of each floor with the walls
painted white on top, plus vector layers for breakable walls (yellow), windows
(red, "line of sight wall"), floor hatches, ladders and so on. This script
renders every layer of every floor alone on the same pixel grid, then:

  walls   white paint, opened to drop the thin door symbols and small specks
  doors   the door symbols that opening removed, widened to fill their gap:
          shown as a lintel over the doorway
  soft    the breakable-wall layer
  windows the line-of-sight-wall layer: a sill, glass and a lintel
  slab    the floor art's footprint

Each mask is traced to polygons (outer ring + holes) in metres. Writes
<work-dir>/model/<map>/model.json and one texture per floor (the floor art with
hatches and ladders drawn on), plus the street around the building.

--hd writes the same model with sharper pictures to <work-dir>/model-hd/<map>: hatches
and ladders drawn at twice the size, photos sharpened, 2560 px on the long side. Larger
gains nothing, since the art itself holds 1024 px a floor.
"""
import base64, hashlib, io, json, math, os, re, subprocess, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
from shapely.geometry import LineString, Point, Polygon, box as box_
from shapely.affinity import rotate, translate
from shapely.ops import nearest_points, unary_union
from lxml import etree
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
cv2.setNumThreads(1)     # floors are built side by side already
sys.path.insert(0, os.path.dirname(HERE))
import r6calls  # noqa: E402
sys.path.insert(0, HERE)
import exact  # noqa: E402
import hills  # noqa: E402
import houses  # noqa: E402
import lean as tilt  # noqa: E402
import rooms  # noqa: E402
import skins  # noqa: E402
import stray  # noqa: E402
import under as beneath  # noqa: E402

PX = 6.0             # render pixels per SVG unit
M_PER_UNIT = 0.16    # metres per SVG unit (door, pillar and wall sizes put it at 0.15-0.18)
M = M_PER_UNIT / PX  # metres per pixel
DM = M                 # the scale by which shapes are recognised in the art; the size limits below were tuned to it
ALPHA = 150          # floor art fainter than this is shadow, not floor
FACADE = 27          # outer layer of an outer wall (kernel size: about half that in px)
LINTEL = 36          # thickest wall a door or window can sit in, px
THIN = True          # keep partition walls thinner than 7 px
TRIM = True          # no slivers of plain wall behind the outer layer
FACES = True         # tell indoor from outdoor wall by wall face, instead of by an outer layer
HD, HD_SIDE = 2, 2560   # --hd: render scale, and the finished picture's long side
LAYERS = ['pic', 'bw', 'losw', 'losf', 'fh', 'ch', 'sl', 'dt']


def frame(root, floors):
    """SVG-unit box around every floor's art, with a margin."""
    pics = r6calls.floor_pics(root)
    xs, ys = [], []
    for n in floors:
        el, (tx, ty) = pics[n]
        x, y, w, h = (float(el.get(a) or 0) for a in ('x', 'y', 'width', 'height'))
        xs += [tx + x, tx + x + w]; ys += [ty + y, ty + y + h]
    m = 8
    return [min(xs) - m, min(ys) - m, max(xs) - min(xs) + 2 * m, max(ys) - min(ys) + 2 * m]


def render(svg, out, box, floors, k=1, layers=LAYERS):
    env = dict(os.environ, NODE_PATH=os.environ.get('NODE_PATH', '/opt/node-tools/node_modules'))
    js = os.path.join(HERE, 'layers.js')
    for n in floors:
        if all(os.path.exists(os.path.join(out, f'f{n}-{l}.png')) for l in layers):
            continue
        subprocess.run(['node', js, svg, out, *map(str, box), str(round(box[2] * PX) * k), str(n), *layers],
                       check=True, env=env, stdout=subprocess.DEVNULL)


def drawing(svg, out):
    """The street picture as it was drawn, without the lettering on it, and where the drawing puts
    its symbols (marks.js), both kept in the layer folder."""
    mf, art = os.path.join(out, 'marks.json'), os.path.join(out, 'street.png')
    if not os.path.exists(mf):
        env = dict(os.environ, NODE_PATH=os.environ.get('NODE_PATH', '/opt/node-tools/node_modules'))
        text = subprocess.run(['node', os.path.join(HERE, 'marks.js'), svg], check=True, env=env, stdout=subprocess.PIPE).stdout
        json.loads(text)
        open(mf, 'wb').write(text)
    if not os.path.exists(art):
        root = etree.parse(svg, etree.XMLParser(huge_tree=True)).getroot()
        group = next(e for e in root if e.get('id') == 'Background')
        img = next(e for e in group if str(e.tag).endswith('image'))
        data = img.get('{http://www.w3.org/1999/xlink}href') or img.get('href')
        Image.open(io.BytesIO(base64.b64decode(data.split(',', 1)[1]))).convert('RGB').save(art + '.tmp', 'PNG', compress_level=1)
        os.replace(art + '.tmp', art)
    return art, json.load(open(mf))


def spread(img, known, levels=9):
    """Fill the unknown part of a picture smoothly from the known part around it."""
    c, w = [img * known[..., None]], [known.astype(np.float32)]
    for _ in range(levels):
        if min(w[-1].shape) < 4:
            break
        c.append(cv2.pyrDown(c[-1])); w.append(cv2.pyrDown(w[-1]))
    f = c[-1] / np.maximum(w[-1], 1e-4)[..., None]
    for a, b in zip(c[-2::-1], w[-2::-1]):
        f = cv2.pyrUp(f, dstsize=b.shape[::-1])
        t = np.clip(b * 1.0, 0, 1)[..., None]
        f = f * (1 - t) + a / np.maximum(b, 1e-4)[..., None] * t
    return f


def blackout(img, house, core, m):
    """What the art blacks out under the building and round it: dark, smooth, and joined to the middle of the house (core).
    Shadows on the ground have a texture and stay. m = pixels per metre; worked out on a smaller picture."""
    f = min(1, 12 / m)
    h, w = house.shape
    small = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA).astype(np.float32).max(-1)
    m *= f
    size = small.shape[::-1]
    H, C = (cv2.resize(x.astype(np.uint8), size, interpolation=cv2.INTER_NEAREST) for x in (house, core))
    far = lambda x: cv2.distanceTransform(1 - x.astype(np.uint8), cv2.DIST_L2, 5) / m
    blur = lambda x, s: cv2.GaussianBlur(x, (0, 0), s * m)
    lum = blur(small, .12)
    mid = np.median(lum[C > 0])
    if mid > 55:                                             # a roof or bare ground (Lair, Fortress): nothing is
        hole = far(H) <= .3
    else:
        rough = np.sqrt(blur((small - blur(small, .35)) ** 2, .35))
        r = rough[C > 0]
        dark = ((lum < mid * 1.15 + 6) & (rough < max(2.0, np.percentile(r, 75) * 1.3))).astype(np.uint8)
        dark = (far(far(1 - dark) > .4) <= .4) & (far(H) < 16)       # opened: no thin strips
        lab = cv2.connectedComponents((dark | (C > 0)).astype(np.uint8))[1]
        hole = np.isin(lab, np.unique(lab[C > 0])) & (dark | (C > 0))
        hole = (far(hole) <= 1.2) | (far(H) <= .3)
    return cv2.resize(hole.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST)


def relight(img, hole, m, reach=2.8):
    """How much light the ground beside the blacked-out part gets back: there the black still fades out, and leaves a dark rim.
    Compared with the ground a little further out, step by step; 1 = as painted."""
    f = min(1, 12 / m)
    small = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA).astype(np.float32)
    m *= f
    size = small.shape[1::-1]
    d = cv2.distanceTransform(1 - cv2.resize(hole, size, interpolation=cv2.INTER_NEAREST), cv2.DIST_L2, 5) / m
    way = cv2.GaussianBlur(d, (0, 0), .5 * m)
    out = (d > 0).astype(np.float32)
    tone = cv2.GaussianBlur(small * out[..., None], (0, 0), .3 * m) / np.maximum(cv2.GaussianBlur(out, (0, 0), .3 * m), .02)[..., None]
    gy, gx = np.gradient(way)
    n = np.hypot(gx, gy) + 1e-6
    y, x = np.mgrid[0:size[1], 0:size[0]].astype(np.float32)
    there = np.median([cv2.remap(tone, x + gx / n * r * m, y + gy / n * r * m, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE) for r in (1.5, 2, 2.5)], axis=0)
    here, there = np.maximum(tone, 3), np.maximum(there, 3)
    a, b = here.mean(-1, keepdims=True), there.mean(-1, keepdims=True)
    gain = np.clip(b / a, 1, 2)
    hue = np.clip((there / b) / (here / a), .7, 1.4) ** np.clip((gain - 1) / .3, 0, 1)      # what the black tinted takes the colour from there too
    gain = 1 + (cv2.GaussianBlur((gain * hue).astype(np.float32), (0, 0), .25 * m) - 1) * np.clip((reach - d) / 1.6, 0, 1)[..., None]
    return cv2.resize(gain, img.shape[1::-1], interpolation=cv2.INTER_LINEAR)


def melt(img, far, ground, wide=2.5):
    """The street's sharp picture runs into the far one over its last `wide` metres, so that no line shows where it ends."""
    w, h = img.size
    (x0, y0, dx, dy), (X0, Y0, DX, DY) = ground['rect'], ground['far']['rect']
    x, y = x0 + (np.arange(w) + .5) / w * dx, y0 + dy - (np.arange(h) + .5) / h * dy
    under = cv2.remap(np.asarray(far), *np.float32(np.meshgrid((x - X0) / DX * far.size[0] - .5, (Y0 + DY - y) / DY * far.size[1] - .5)), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    hl, eye, t = ground.get('hills'), ground.get('camera'), np.full((h, w), 1e9)

    def end(axis, side):       # how far inside the picture its edge is worn, where land lies deep under the camera
        at, along = (x0, x0 + dx)[side] if axis == 0 else (y0, y0 + dy)[side], (y, x)[axis]
        if not (hl and eye):
            return np.zeros(len(along))
        z = np.array(hl['z'], float).reshape(hl['ny'] + 1, hl['nx'] + 1) / 100
        z = (z[:, -side] if axis == 0 else z[-side]) if side else (z[:, 0] if axis == 0 else z[0])
        k = np.where(z < -.2, eye[2] / (eye[2] - z), 1)
        run = np.linspace(y0, y0 + dy, len(z)) if axis == 0 else np.linspace(x0, x0 + dx, len(z))
        o = np.argsort(q := eye[1 - axis] + (run - eye[1 - axis]) * k)
        return np.interp(along, q[o], np.maximum((eye[axis] + (at - eye[axis]) * k - at)[o] * (1 - 2 * side), 0))
    if x0 > X0 + .1: t = np.minimum(t, x[None] - x0 - end(0, 0)[:, None])
    if x0 + dx < X0 + DX - .1: t = np.minimum(t, x0 + dx - x[None] - end(0, 1)[:, None])
    if y0 > Y0 + .1: t = np.minimum(t, y[:, None] - y0 - end(1, 0)[None])
    if y0 + dy < Y0 + DY - .1: t = np.minimum(t, y0 + dy - y[:, None] - end(1, 1)[None])
    t = np.clip(t / wide, 0, 1)[..., None]
    t = t * t * (3 - 2 * t)
    return Image.fromarray((np.asarray(img) * t + under * (1 - t)).round().clip(0, 255).astype(np.uint8))


def street_picture(art, rect, box, pic_dir, mk, hd, keep=(), blank=(), trees=(), cars=(), clone=(), shots=(), lens=(0.5, 1.7), solid=(), behind=()):
    """The ground around the building. The art is blacked out under the building, with a soft dark
    rim that shows: 1F's own picture covers it where that reaches, and the rest is filled in from
    the ground around it. Returns the picture and its box in drawing units, and the whole art,
    smaller, for the distance. Boxes on 1F's picture: keep = the street's art shows, not 1F's (a roof
    over a 1F room); blank = painted things to fill in with the ground around them. trees: items whose
    painted crowns are taken off the ground; the fourth result is one sheet of those crowns and, for
    each tree, its part of it. cars: [x, y, width, length, degrees, light bar, keeps its picture] of the vehicles:
    they go off the ground with their painted edges and the flares of police lights, and wear a cut-out of
    their own, last in the sheet. solid: the same first five of what stands beside them and wears the ground's picture. clone: [outline,
    [dx, dy]]: what is painted there gives way to the ground dx, dy away. shots: [corners at the foot, corners of
    the roof as painted] of the houses that keep a picture of their own, after the trees' in the sheet: they go
    off the ground as well."""
    img = np.asarray(Image.open(art)).astype(np.float32)
    for side in (img, img[:, ::-1], img.transpose(1, 0, 2), img.transpose(1, 0, 2)[:, ::-1]):      # an empty strip along the edge of the painting
        k = next((k for k in range(40) if side[:, k].std(0).max() > .5), 0)
        side[:, :k] = side[:, k:2 * k][:, ::-1].copy()
    s = img.shape[1] / rect[2]                                       # picture pixels per drawing unit
    # the art darkens towards its edges, as seen through a lens: lift that, gently (lens: how fully, and the most)
    t = 1 / 8
    tiny = cv2.resize(img.max(-1), None, fx=t, fy=t, interpolation=cv2.INTER_AREA)
    kt = s * t * box[2] / mk['slab'].shape[1]
    under = cv2.warpAffine(mk['slab'] | mk['walls'], np.float32([[kt, 0, (box[0] - rect[0]) * s * t], [0, kt, (box[1] - rect[1]) * s * t]]),
                           tiny.shape[::-1], flags=cv2.INTER_AREA)
    free = 1 - cv2.dilate(under, np.ones((25, 25), np.uint8)).astype(np.float32)
    wide = tiny.shape[1] * 0.11
    level = cv2.GaussianBlur(tiny * free, (0, 0), wide) / np.maximum(cv2.GaussianBlur(free, (0, 0), wide), 0.02)
    aim = np.percentile(level, 85)
    lift = np.clip((aim / np.maximum(level, 1)) ** lens[0], 1, lens[1])
    img = img * cv2.resize(lift, img.shape[1::-1], interpolation=cv2.INTER_LINEAR)[..., None]
    everything = None
    for ring_, (dx, dy) in (*clone, (None, (0, 0)), *behind):
        if ring_ is None:                                            # what stands there keeps its picture as it is up to here
            everything = img.copy() if behind else img; continue
        f = s * box[2] / mk['slab'].shape[1]
        q = np.array(ring_ if isinstance(ring_[0], (list, tuple)) else [[ring_[0], ring_[1]], [ring_[2], ring_[1]], [ring_[2], ring_[3]], [ring_[0], ring_[3]]], float)
        q = q * f + (np.array(box[:2]) - rect[:2]) * s
        e = max(2, int(0.12 / DM * f))
        (u, v), (u1, v1) = np.maximum(q.min(0).astype(int) - 3 * e, 0), np.minimum(q.max(0).astype(int) + 3 * e, img.shape[1::-1])
        m = np.zeros((v1 - v, u1 - u), np.float32)
        cv2.fillPoly(m, [np.int32(np.round(q - [u, v]))], 1)
        m = cv2.GaussianBlur(m, (0, 0), e / 2)[..., None]
        img[v:v1, u:u1] = img[v:v1, u:u1] * (1 - m) + m * cv2.warpAffine(img, np.float32([[1, 0, u + dx * f], [0, 1, v + dy * f]]), (u1 - u, v1 - v), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REFLECT)
    far = limit(Image.fromarray(img.clip(0, 255).astype(np.uint8)), 2880 if hd else 1600)
    cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
    x0, x1 = max(rect[0], cx - box[2] * 1.15), min(rect[0] + rect[2], cx + box[2] * 1.15)
    y0, y1 = max(rect[1], cy - box[3] * 1.15), min(rect[1] + rect[3], cy + box[3] * 1.15)
    X0, X1, Y0, Y1 = (int(round(v)) for v in ((x0 - rect[0]) * s, (x1 - rect[0]) * s, (y0 - rect[1]) * s, (y1 - rect[1]) * s))
    img = img[Y0:Y1, X0:X1]
    crop = [rect[0] + X0 / s, rect[1] + Y0 / s, img.shape[1] / s, img.shape[0] / s]
    h, w = img.shape[:2]
    pic = rgba(os.path.join(pic_dir, 'f1-pic.png'))
    k = s * box[2] / pic.shape[1]                                    # floor picture pixels to street pixels
    A = np.float32([[k, 0, (box[0] - crop[0]) * s], [0, k, (box[1] - crop[1]) * s]])
    small = cv2.GaussianBlur(pic, (0, 0), max(0.01, 0.45 / k)) if k < 1 else pic
    pic = cv2.warpAffine(small, A, (w, h), flags=cv2.INTER_LINEAR).astype(np.float32)
    km = s * box[2] / mk['slab'].shape[1]
    B = np.float32([[km, 0, A[0, 2]], [0, km, A[1, 2]]])
    on = lambda m: cv2.warpAffine(m.astype(np.uint8), B, (w, h), flags=cv2.INTER_NEAREST)
    m_px = km / M                                                    # street pixels per metre
    ring = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(r * m_px) * 2 + 1,) * 2)
    def boxes(list_):
        m = np.zeros((h, w), np.uint8)                               # may lie outside 1F's picture
        for q in list_:
            if isinstance(q, np.ndarray):                            # an outline
                cv2.fillPoly(m, [np.int32(np.round(q * km + B[:, 2]))], 1)
                continue
            if len(q) == 2:                                          # [width, points]: a band along a line
                cv2.polylines(m, [np.int32(np.round(np.array(q[1], float) * km + B[:, 2]))], False, 1, max(1, int(round(q[0] * km))))
                continue
            x0, y0, x1, y1 = q
            (u0, v0), (u1, v1) = (np.round([x * km + B[0, 2], y * km + B[1, 2]]).astype(int) for x, y in ((x0, y0), (x1, y1)))
            m[max(v0, 0):max(v1, 0), max(u0, 0):max(u1, 0)] = 1
        return m
    keep, blank = boxes(keep), boxes(blank)
    crowns, frames, wide = [], [], np.asarray(far)
    shot_box = lambda q: (np.floor(q.min(0) - 0.05 * np.ptp(q, 0)), np.ceil(q.max(0) + 0.05 * np.ptp(q, 0)))
    kf, gone = wide.shape[1] / rect[2], np.zeros(wide.shape[:2], np.uint8)
    for t, x, y, tw, td, foot in trees:
        c, r = np.array([x * km + B[0, 2], y * km + B[1, 2]]), np.array([tw, td]) * km / 2
        if not (0 <= c[0] < w and 0 <= c[1] < h):                    # further out: on the coarse picture
            c, r = (c / s + [crop[0] - rect[0], crop[1] - rect[1]]) * kf, r / s * kf
            crowns.append(cv2.warpAffine(wide, np.float32([[1, 0, r[0] - c[0]], [0, 1, r[1] - c[1]]]), tuple(np.ceil(2 * r).astype(int)), borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
                          if t == 'tree' else None)
            cv2.ellipse(gone, (tuple(map(float, c)), tuple(map(float, r * 2.2)), 0), 1, -1)
            continue
        crowns.append(cv2.warpAffine(img, np.float32([[1, 0, r[0] - c[0]], [0, 1, r[1] - c[1]]]), tuple(np.ceil(2 * r).astype(int)), borderMode=cv2.BORDER_REPLICATE)
                      if t == 'tree' else None)
        cv2.ellipse(blank, (tuple(map(float, c)), tuple(map(float, r * 2.2)), 0), 1, -1)
        if foot:                                                     # and the trunk down to there
            cv2.line(blank, tuple(np.int32(c)), tuple(int(round(v * km + b)) for v, b in zip(foot, B[:, 2])), 1, int(0.8 * m_px))
    tints = palm_tints(everything, [(x * km + B[0, 2] + X0, y * km + B[1, 2] + Y0, tw * km * 0.32) for t, x, y, tw, td, foot in trees if t == 'palm'])
    for foot, roof, wash in shots:
        q = np.vstack([foot, roof]) * km + B[:, 2]
        near_, part = (q.min(0) >= 0).all() and (q.max(0) < [w, h]).all(), (q.max(0) > 0).all() and (q.min(0) < [w, h]).all()
        lo, hi = shot_box(q)
        crowns.append(cv2.warpAffine(everything, np.float32([[1, 0, -lo[0] - X0], [0, 1, -lo[1] - Y0]]), tuple(int(v) for v in hi - lo), borderMode=cv2.BORDER_REPLICATE))
        if not wash:
            frames.append(((lo - B[:, 2]) / km, (hi - B[:, 2]) / km)); continue
        frames.append(((lo - B[:, 2]) / km, (hi - B[:, 2]) / km))
        for off, onto, wide_ in [(blank, q, m_px)] * int(part) + [(gone, (q / s + [crop[0] - rect[0], crop[1] - rect[1]]) * kf, m_px * kf / s)] * int(not near_):      # over the edge between the two: off both
            hull = [cv2.convexHull(np.int32(np.round(onto)))]
            cv2.fillConvexPoly(off, hull[0], 1)
            cv2.polylines(off, hull, True, 1, max(1, int(0.5 * wide_)))
    stands, under_, cuts = np.zeros((h, w), np.uint8), np.zeros((h, w), np.uint8), []
    def area(q, x0, x1, y0, y1):                                     # part of a thing's box, x across it and y along it from its middle; in street pixels
        a_, c = np.radians(q[4]), np.array([q[0], q[1]], float)
        U, V = np.array([np.cos(a_), np.sin(a_)]), np.array([-np.sin(a_), np.cos(a_)])
        return np.array([c + U * i + V * j for i, j in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]) * km + B[:, 2]
    for q in cars:
        cw, cl, e = q[2], q[3], 0.32 * m_px / km
        rows = [area(q, -cw / 2 - e, cw / 2 + e, -cl / 2 - e, cl / 2 + e)] + ([area(q, -cw * 0.95, cw * 0.95, -cl * 0.36, cl * 0.24)] if q[5] else [])
        near_ = (rows[0].max(0) > 0).all() and (rows[0].min(0) < [w, h]).all()
        for t in rows:
            if near_:
                cv2.fillPoly(under_, [np.int32(np.round(t))], 1)
            else:
                cv2.fillPoly(gone, [np.int32(np.round((t / s + [crop[0] - rect[0], crop[1] - rect[1]]) * kf))], 1)
        t = area(q, -cw / 2, cw / 2, -cl / 2, cl / 2)
        lo, hi = shot_box(t)
        crowns.append(cv2.warpAffine(everything, np.float32([[1, 0, -lo[0] - X0], [0, 1, -lo[1] - Y0]]), tuple(int(v) for v in hi - lo), borderMode=cv2.BORDER_REPLICATE) if q[6] else None)
        if q[5] and q[6]:                                            # the painted flares of its light bar: that is built
            crowns[-1] = unlit(crowns[-1], area(q, -cw / 2, cw / 2, -cl / 2, cl / 2) - lo, m_px)
        cuts.append((crowns[-1], (lo - B[:, 2]) / km, km))
        frames.append(((lo - B[:, 2]) / km - q[:2], (hi - B[:, 2]) / km - q[:2]))
    for q in solid:
        cv2.fillPoly(stands, [np.int32(np.round(area(q, -q[2] / 2, q[2] / 2, -q[3] / 2, q[3] / 2)))], 1)
    blank |= under_ & (1 - stands)
    if gone.any():
        far = Image.fromarray(cv2.inpaint(wide, gone, 5, cv2.INPAINT_TELEA))
    house = on(mk['slab'] | mk['walls']) & (1 - keep)
    # stairwells and shafts inside the building are not ground to copy from; a real courtyard is
    num, lab, st, _ = cv2.connectedComponentsWithStats(1 - house)
    house |= (st[:, 4] < 25 * m_px ** 2)[lab].astype(np.uint8)
    paint = cv2.dilate(((pic[..., :3].min(-1) > 205) & (pic[..., 3] > 60)).astype(np.uint8), ring(0.12))
    a = pic[..., 3] / 255 * (1 - cv2.dilate(house & on(mk['walls']), ring(0.1))) * (1 - paint) * (1 - keep)
    if 'swept' in mk:
        a = a * (1 - cv2.dilate(on(mk['swept'] | mk['through']), ring(0.12)))
    core = cv2.erode(house, ring(1.5))
    hole = blackout(img.clip(0, 255).astype(np.uint8), house, core, m_px) if core.any() else house
    if core.any() and np.median(img[core > 0].max(-1)) <= 55:
        img = img * relight(img.clip(0, 255).astype(np.uint8), hole, m_px)
    img = img * (1 - a[..., None]) + pic[..., :3] * a[..., None]
    need = ((((hole > 0) & (a < 0.85)) | (house > 0) | (paint > 0)) & (keep < 1)) | (blank > 0)
    known = (1 - need.astype(np.uint8)) & (1 - stands)
    need &= stands == 0
    near = cv2.distanceTransformWithLabels(1 - known, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)[1]
    sy, sx = np.nonzero(known)
    at = np.zeros((near.max() + 1, 2), np.int32)
    at[near[sy, sx]] = np.c_[sy, sx]
    y, x = np.nonzero(need)
    q = at[near[y, x]]
    m = np.clip(2 * q - np.c_[y, x], 0, [h - 1, w - 1])
    ok = known[m[:, 0], m[:, 1]] > 0
    q[ok] = m[ok]
    smooth = spread(img, known.astype(np.float32))
    grain = img - cv2.GaussianBlur(img, (0, 0), 0.5 * m_px)          # fine texture of the ground nearby
    full = img.copy()
    fade = np.exp(-np.hypot(*(q - np.c_[y, x]).T) / (4 * m_px))[:, None]
    full[y, x] = smooth[y, x] + 0.7 * fade * np.clip(grain[q[:, 0], q[:, 1]], -18, 18)
    soft = cv2.GaussianBlur(need.astype(np.float32), (0, 0), 0.15 * m_px)[..., None]
    img = np.where(need[..., None], full, img * (1 - soft) + cv2.GaussianBlur(full, (0, 0), 0.1 * m_px) * soft)
    gap = cv2.distanceTransform(1 - house, cv2.DIST_L2, 5) / m_px    # contact shadow along the building
    img = img * (1 - 0.42 * np.exp(-gap / 0.7))[..., None]
    img = Image.fromarray(img.clip(0, 255).astype(np.uint8))
    side = 3072 if hd else 2048
    return (img if max(img.size) <= side else limit(img, side)), crop, far, (*crown_sheet(crowns, most=[200] * len(trees) + [420] * len(shots) + [240 if hd else 180] * len(cars)), frames, tints, cuts, everything.clip(0, 255).astype(np.uint8))


def palm_tints(img, palms):
    """What colour the palms' leaves are painted, img: the whole art, palms: [x, y, radius] on it. The bright leaves
    of a crown count, half its own and half those of the map's palms that stand in the light."""
    got = []
    for x, y, r in palms:
        p = img[max(int(y - r), 0):int(y + r) + 1, max(int(x - r), 0):int(x + r) + 1].reshape(-1, 3)
        green = p[p[:, 1] >= p[:, 0] * 0.93]
        got.append(green[green.sum(1) >= np.percentile(green.sum(1), 70)].mean(0) * 1.15 if len(green) > 0.15 * len(p) and len(green) > 4 else None)
    lit = [g for g in got if g is not None]
    if not lit:
        return [None] * len(palms)
    lit = np.array(lit); lit = lit[lit.sum(1) >= np.percentile(lit.sum(1), 60)].mean(0)
    out = []
    for g in got:                                                    # neither darker nor brighter than leaves in daylight
        g = lit if g is None else (g + lit) / 2
        g = g * np.clip(g.max(), 82, 100) / g.max()
        out.append('#%02x%02x%02x' % tuple(int(v) for v in np.maximum(g, g.max() * 0.5)))
    return out


def unlit(cut, ring_, m_px):
    """A police car's cut-out without the red and blue flares of its lights: they are filled in along the car, from the roof before
    and behind them. ring_: the car's corners in it, the nose first."""
    lo, hi, (a, b, _, d) = cut.min(-1), cut.max(-1), np.float32(ring_)
    w, l, by = np.linalg.norm(b - a), np.linalg.norm(d - a), 0.35 * m_px
    u, v = (b - a) / w, (d - a) / l
    A = np.float32([[u[0], v[0], a[0] - u[0] * by], [u[1], v[1], a[1] - u[1] * by]])        # the car upright, a little room beside it
    size, how = (int(w + 2 * by), int(l)), cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP
    tinted = cut[..., 1] < 1.12 * cut[..., ::2].max(-1)                                    # not the green of a car
    flare, pale = (cv2.warpAffine((tinted & (hi > dim) & (hi - lo > d_) & (hi > f * lo + 12)).astype(np.uint8) * 255, A, size, flags=how) > 100 for d_, f, dim in ((38, 1.55, 0), (26, 1.12, 120)))
    flare[:int(0.1 * l)] = flare[int(0.8 * l):] = pale[:int(0.1 * l)] = pale[int(0.8 * l):] = False      # those of the car behind, tail lights
    if not 0.004 < flare.mean() < 0.45 or cv2.warpAffine(hi - lo, A, size, flags=how)[flare].max() < 100:
        return cut
    _, part = cv2.connectedComponents((flare | pale).astype(np.uint8))
    if np.isin(part, np.unique(part[flare])).mean() < 0.45:                                # with the pale middle and rim that belong to it
        flare = np.isin(part, np.unique(part[flare]))
    hot = cv2.morphologyEx(flare.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((int(0.7 * m_px) | 1,) * 2, np.uint8))
    hot = cv2.dilate(hot, np.ones((max(3, int(0.22 * m_px)) | 1,) * 2, np.uint8)) > 0
    car, y = cv2.warpAffine(cut, A, size, flags=how, borderMode=cv2.BORDER_REPLICATE), np.arange(size[1])
    for x in np.flatnonzero(hot.any(0) & ~hot.all(0)):
        for c in range(3):
            car[hot[:, x], x, c] = np.interp(y[hot[:, x]], y[~hot[:, x]], car[~hot[:, x], x, c])
    back = lambda p: cv2.warpAffine(p, A, cut.shape[1::-1], flags=cv2.INTER_LINEAR)
    m = back(cv2.GaussianBlur(hot.astype(np.float32), (0, 0), 1))[..., None]
    return cut * (1 - m) + back(car) * m


def crown_sheet(crowns, side=1024, most=()):
    """The pictures side by side in one, at most so many pixels each, and where each is: [left, bottom, width, height] of 1."""
    at, x, y, row, small = [], 0, 0, 0, []
    for c, top in zip(crowns, most):
        if c is not None:
            f = min(1, top / max(c.shape[:2]))
            c = cv2.resize(c, None, fx=f, fy=f, interpolation=cv2.INTER_AREA) if f < 1 else c
            h, w = c.shape[:2]
            if x + w > side:
                x, y, row = 0, y + row, 0
            small.append((c, x, y)); at.append((x, y, w, h)); x, row = x + w, max(row, h)
        else:
            at.append(None)
    if not small:
        return None, at
    W, H_ = max(x + c.shape[1] for c, x, y in small), y + row
    sheet = np.zeros((H_, W, 3), np.float32)
    for c, x, y in small:
        sheet[y:y + c.shape[0], x:x + c.shape[1]] = c
    return Image.fromarray(sheet.clip(0, 255).astype(np.uint8)), [a and [round(v, 4) for v in (a[0] / W, 1 - (a[1] + a[3]) / H_, a[2] / W, a[3] / H_)] for a in at]


def rgba(path):
    return np.asarray(Image.open(path).convert('RGBA'))


def regularize(ring, snap_deg=12, jog=4.0, max_move=11.0):
    """Straighten a traced ring: edges within snap_deg of a multiple of 45 degrees
    are snapped to it, runs of same-direction edges (pixel stair steps, tiny jogs)
    are merged into one straight line, and corners are rebuilt where the lines
    meet. Curved walls (no near-45 edges) are left as traced."""
    P = np.asarray(ring, float)
    n = len(P)
    if n < 4:
        return P
    E = [(P[i], P[(i + 1) % n]) for i in range(n)]
    ang, ln = [], []
    for p, q in E:
        d = q - p
        ln.append(float(np.hypot(*d)))
        a = np.degrees(np.arctan2(d[1], d[0])) % 180
        s45 = round(a / 45) * 45 % 180
        off45 = abs((a - s45 + 90) % 180 - 90)
        ang.append(s45 if off45 < (snap_deg if ln[-1] < 45 else 8) else None)     # a long edge that slants is meant to
    # absorb short jogs between two edges of the same snapped direction, running the same way:
    # the end of a thin strip has them running opposite ways
    run = [q - p for p, q in E]
    for i in range(n):
        if ln[i] < jog and ang[i - 1] is not None and ang[i - 1] == ang[(i + 1) % n] and run[i - 1] @ run[(i + 1) % n] > 0:
            ang[i] = ang[i - 1]
    # group consecutive edges into lines
    start = next((i for i in range(n) if ang[i] != ang[i - 1] or ang[i] is None), None)
    if start is None:
        return P
    groups, cur = [], [start]
    for k in range(1, n):
        i = (start + k) % n
        if ang[i] is not None and ang[i] == ang[cur[-1]]:
            cur.append(i)
        else:
            groups.append(cur); cur = [i]
    groups.append(cur)
    # a short diagonal between two long square edges is a blurred corner
    glen = lambda g: sum(ln[i] for i in g)
    if len(groups) > 4:
        sq = lambda g: ang[g[0]] is not None and ang[g[0]] % 90 == 0
        m = len(groups)
        groups = [g for i, g in enumerate(groups)
                  if not (not sq(g) and glen(g) < 11 and sq(groups[i - 1]) and sq(groups[(i + 1) % m])
                          and ang[groups[i - 1][0]] != ang[groups[(i + 1) % m][0]]
                          and min(glen(groups[i - 1]), glen(groups[(i + 1) % m])) > 1.6 * glen(g))]
    if len(groups) < 3:
        return P
    lines = []   # (point, direction)
    for g in groups:
        a = ang[g[0]]
        if a is None:
            p, q = E[g[0]]
            lines.append((p, (q - p) / max(np.hypot(*(q - p)), 1e-9), g))
            continue
        d = np.array([np.cos(np.radians(a)), np.sin(np.radians(a))])
        nrm = np.array([-d[1], d[0]])
        w = np.array([max(ln[i], 0.5) for i in g])
        mids = np.array([(E[i][0] + E[i][1]) / 2 for i in g])
        off = float((mids @ nrm * w).sum() / w.sum())
        lines.append((nrm * off, d, g))
    out = []
    for k in range(len(lines)):
        (p1, d1, g1), (p2, d2, g2) = lines[k - 1], lines[k]
        orig = E[g2[0]][0]                       # traced corner between them
        cr = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(cr) < 0.08:                      # (nearly) parallel: keep traced corner
            v = orig
        else:
            t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / cr
            v = p1 + d1 * t
            if np.hypot(*(v - orig)) > max_move:
                v = orig
        out.append(v)
    return np.array(out)


def polys(mask, eps=1.4, min_area=30, clean=True, edge=False):
    """Mask -> [[outer, hole, ...], ...] with rings as [[x, y], ...] in pixels, through the middle of the outermost ones, or with edge along their outer side."""
    cs, hier = cv2.findContours(mask.astype(np.uint8), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    if hier is None:
        return out
    hier = hier[0]
    for i, c in enumerate(cs):
        if hier[i][3] != -1 or cv2.contourArea(c) < min_area:
            continue
        rings = [c]
        j = hier[i][2]
        while j != -1:
            if cv2.contourArea(cs[j]) >= min_area / 2:
                rings.append(cs[j])
            j = hier[j][0]
        (x, y), rad = cv2.minEnclosingCircle(c)
        if clean and len(rings) == 1 and 8 < rad < 30 and cv2.contourArea(c) > 0.78 * np.pi * rad * rad:
            t = np.linspace(0, 2 * np.pi, 24, endpoint=False)   # a round pillar
            r = np.sqrt(cv2.contourArea(c) / np.pi) + 0.5
            out.append([np.round(np.c_[x + r * np.cos(t), y + r * np.sin(t)], 2).tolist()])
            continue
        for e in (eps, eps / 2, eps / 4, 0):   # a thin bent strip can cross itself when simplified: follow it closer
            raw = [cv2.approxPolyDP(r, e, True).reshape(-1, 2).astype(float) for r in rings]
            raw = [r for r in raw if len(r) >= 3]
            if not raw or Polygon(raw[0], raw[1:]).is_valid:
                break
        if not raw:
            continue
        fixed = [regularize(r) if clean else r for r in raw]
        if clean:
            try:   # keep the cleaned shape only if it is valid, not pinched, and close to the trace
                a, b = Polygon(raw[0], raw[1:]), Polygon(fixed[0], fixed[1:])
                parts = lambda q: len(getattr(q.buffer(-0.1), 'geoms', [0]))
                if not b.is_valid or parts(b) > parts(a) or abs(b.area - a.area) > 0.12 * a.area + 20:
                    fixed = raw
            except Exception:
                fixed = raw
        rings = [np.asarray(r, float) for r in fixed if len(r) >= 3]
        if edge:
            wide = [r + .5 * mitre(r, i > 0) for i, r in enumerate(rings)]
            if Polygon(wide[0], wide[1:]).is_valid:
                rings = wide
        out.append([np.round(r, 2).tolist() for r in rings])
    return out


def oblong(p):
    """A door or window with a corner too many that is as good as an oblong: the oblong."""
    q = Polygon(p[0])
    if len(p) > 1 or len(p[0]) == 4 or not q.is_valid:
        return p
    box = q.minimum_rotated_rectangle
    if q.area < .9 * box.area:
        return p
    r = list(box.exterior.coords)[:4]
    return [[[round(x, 2), round(y, 2)] for x, y in (r if box.exterior.is_ccw == q.exterior.is_ccw else r[::-1])]]


def mitre(ring, hole):
    """For every corner the way outwards that moves both its sides by 1."""
    d = np.roll(ring, -1, 0) - ring
    n = np.stack([d[:, 1], -d[:, 0]], 1) / np.maximum(np.hypot(*d.T), 1e-9)[:, None]
    if (np.sum(ring[:, 0] * np.roll(ring[:, 1], -1) - np.roll(ring[:, 0], -1) * ring[:, 1]) < 0) != hole:
        n = -n
    before = np.roll(n, 1, 0)
    return (before + n) / np.maximum(1 + np.sum(before * n, 1), .5)[:, None]


def void_mask(d, n, below):
    """Where floor n's art shows the floor below (an atrium, or open sky over a
    terrace on the roof): high local correlation between the two photos over a
    large area. Those parts of the slab are cut away."""
    A, B = rgba(os.path.join(d, f'f{n}-pic.png')), rgba(os.path.join(d, f'f{below}-pic.png'))
    both = (A[..., 3] > 200) & (B[..., 3] > 200)
    g = lambda x: cv2.cvtColor(np.ascontiguousarray(x[..., :3]), cv2.COLOR_RGB2GRAY).astype(np.float32)
    a, b = g(A), g(B)
    bl = lambda x: cv2.GaussianBlur(x, (0, 0), 12)
    ma, mb = bl(a), bl(b)
    va, vb = bl(a * a) - ma * ma, bl(b * b) - mb * mb
    c = (bl(a * b) - ma * mb) / np.sqrt(np.maximum(va * vb, 1e-3))
    v = ((c > 0.8) & both & (va > 60)).astype(np.uint8)
    k = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (r, r))
    v = cv2.morphologyEx(v, cv2.MORPH_OPEN, k(31))
    num, lab, st, _ = cv2.connectedComponentsWithStats(v, 8)
    keep = st[:, 4] > 30 / (DM * DM)
    keep[0] = False
    return cv2.morphologyEx(keep[lab].astype(np.uint8), cv2.MORPH_CLOSE, k(15))


def to_edge(walls, mn, a):
    """The core of a wall is pure white, its edge in the picture a few pixels soft: it ends where it is half as bright as beside it."""
    beside = (cv2.dilate(walls, np.ones((7, 7), np.uint8)) == 0).astype(np.float32)
    near = lambda m: cv2.boxFilter(m, -1, (17, 17), normalize=False, borderType=cv2.BORDER_CONSTANT)
    floor = near(mn.astype(np.float32) * beside) / np.maximum(near(beside), 1)
    bright = ((a > 200) & (mn > (255 + floor) / 2)).astype(np.uint8)
    for _ in range(3):
        walls = walls | cv2.dilate(walls, np.ones((3, 3), np.uint8)) & bright
    return walls


def floor_masks(d, n):
    pic = rgba(os.path.join(d, f'f{n}-pic.png')).astype(np.int16)
    a = pic[..., 3]
    mx, mn = pic[..., :3].max(-1), pic[..., :3].min(-1)
    white = ((a > 200) & (mn > 215) & (mx - mn < 30)).astype(np.uint8)
    k = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (r, r))
    walls = cv2.morphologyEx(white, cv2.MORPH_OPEN, k(7))
    if THIN:      # long straight strips 5 px wide or more are thin partition walls
        for r in ((5, 31), (31, 5)):
            walls |= cv2.morphologyEx(white, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, r))
    # Walls are flat pure white with a clearly darker floor around them. Lamps,
    # papers and light glare on the photo are off-white or fade into the floor.
    num, lab, st, _ = cv2.connectedComponentsWithStats(walls, 8)
    keep = np.zeros(num, bool)
    for i in range(1, num):
        x, y, w, h, area = st[i]
        if area < 120:
            continue
        if area > 6000:
            keep[i] = True
            continue
        box = np.s_[max(y - 8, 0):y + h + 8, max(x - 8, 0):x + w + 8]
        b = (lab[box] == i).astype(np.uint8)
        ring = (cv2.dilate(b, k(11)) & (1 - cv2.dilate(b, k(7)))).astype(bool)
        pure = (mn[box][b > 0] >= 252).mean()
        edge = np.median(mn[box][ring])
        keep[i] = pure > 0.9 or (pure > 0.6 and edge < 118) or (pure > 0.4 and edge < 60)
        if not keep[i] and area > 300 and pure > 0.7 and edge < 185:   # pillar on a pale floor
            c = max(cv2.findContours(b, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0], key=cv2.contourArea)
            keep[i] = area > 0.93 * cv2.contourArea(cv2.convexHull(c))
    core = keep[lab].astype(np.uint8)
    lay = lambda l: rgba(os.path.join(d, f'f{n}-{l}.png'))[..., 3] > 60
    soft = cv2.dilate(lay('bw').astype(np.uint8), k(5))
    panes = cv2.dilate(lay('losw').astype(np.uint8), k(3))
    slim = open_walls(core, soft, panes, mn, mx, a, n)
    # which gaps are doors and windows is told from the cores; then they grow to the walls' full thickness, too. The white
    # lines along a door's symbol are thinner than any wall.
    walls = (cv2.morphologyEx(to_edge(core, mn, a), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)) | slim[0]) & (1 - soft) & (1 - slim[1])
    L = int(2.5 / DM)
    band = cv2.morphologyEx(walls | soft, cv2.MORPH_CLOSE, np.ones((1, L), np.uint8)) | cv2.morphologyEx(walls | soft, cv2.MORPH_CLOSE, np.ones((L, 1), np.uint8))
    windows = thicken(slim[1], band) & (1 - soft) & (1 - slim[2]) & (1 - walls)
    doors = thicken(slim[2], band) & (1 - soft) & (1 - windows) & (1 - walls)
    core, whole = (np.maximum.reduce([soft, *m]) for m in (slim, (walls, windows, doors)))
    slab = (a > ALPHA).astype(np.uint8)
    slab = cv2.morphologyEx(slab, cv2.MORPH_CLOSE, k(9))
    sf = lay('losf').astype(np.uint8)  # breakable floor (red stripes on R6Calls)
    softfloor = cv2.morphologyEx(cv2.dilate(sf, k(9)), cv2.MORPH_CLOSE, k(15)) & slab
    return dict(walls=walls, soft=soft, windows=windows, doors=doors & (1 - soft), slab=slab, softfloor=softfloor, core=core, whole=whole)


def thicken(m, band, by=3):
    """Doors or windows grown across their wall, as far as band goes. What is only a line or two wide is none."""
    out = np.zeros_like(m)
    num, lab, st, _ = cv2.connectedComponentsWithStats(m, connectivity=4)
    for i in range(1, num):
        x, y, w, h = st[i, :4]
        if min(w, h) < 3:
            continue
        x0, y0 = max(x - by, 0), max(y - by, 0)
        at = np.s_[y0:y + h + by, x0:x + w + by]
        one = (lab[at] == i).astype(np.uint8)
        if not cv2.morphologyEx(one, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)).any():
            continue
        size = (1, 2 * by + 1) if w > 1.5 * h else (2 * by + 1, 1) if h > 1.5 * w else (5, 5)
        out[at] |= one | cv2.dilate(one, np.ones(size[::-1], np.uint8)) & band[at]
    return out


def open_walls(walls, soft, windows, mn, mx, a, n):
    """The walls, the windows and the doors in them."""
    k = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (r, r))
    # doorways: gaps of up to ~2.5 m in a straight wall that hold R6Calls' thin
    # white door symbol. Closing the walls along each axis fills such a gap with
    # a wall-thick band; that band is the lintel over the door.
    faint = ((a > 200) & (mn > 170) & (mx - mn < 40)).astype(np.uint8)
    sym = cv2.dilate(faint & (1 - cv2.dilate(walls, k(3))), k(7))
    L = int(2.5 / DM)
    gap = (cv2.morphologyEx(walls, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (L, 1))) |
           cv2.morphologyEx(walls, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (1, L))))
    gap = gap & (1 - walls) & (1 - soft) & (1 - windows)
    num, lab, st, _ = cv2.connectedComponentsWithStats(gap, 4)
    hit = np.bincount(lab.ravel(), weights=sym.ravel().astype(float), minlength=num)
    # a lintel is a wall-thick band; wider fills are gaps between two parallel walls
    thin_band = np.minimum(st[:, 2], st[:, 3]) <= LINTEL
    keep = (hit / np.maximum(st[:, 4], 1) > 0.25) & (st[:, 4] > 40) & thin_band
    keep[0] = False
    doors = keep[lab].astype(np.uint8)
    if n >= 1 and cv2.connectedComponents(windows)[0] < 4:     # most maps have no real window layer
        windows = windows | split_windows(walls, doors, mn, a)
        doors = doors & (1 - windows)
    return walls & (1 - soft) & (1 - windows), windows, doors


def finish(d, n, mk, void, upper, roof, extra, lean=None):
    """Cut voids and hatches out of the slab, split off the outer (facade) walls,
    put railings on open upper edges, a parapet and skylights on the roof."""
    k = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (r, r))
    # shapes the furniture file says are not walls (white table tops, sun patches)
    for x, y in extra.get('not_wall', []):
        num, lab = cv2.connectedComponents(mk['walls'], connectivity=8)
        near = np.unique(lab[y - 12:y + 13, x - 12:x + 13])
        for i in near[near > 0]:
            if (lab == i).sum() < 4000:
                mk['walls'][lab == i] = 0
    mk['trim'] = np.zeros_like(mk['walls'])
    for x0, y0, x1, y1 in extra.get('erase', []):   # white trim that isn't wall height
        mk['trim'][y0:y1, x0:x1] = mk['walls'][y0:y1, x0:x1] | mk['doors'][y0:y1, x0:x1]
        for key in ('walls', 'doors', 'soft', 'windows'):
            mk[key][y0:y1, x0:x1] = 0
    for x, y, r in extra.get('pillars', []):   # round pillars the photo hides
        cv2.circle(mk['walls'], (x, y), r, 1, -1)
    # hand-added straight pieces: {"walls"|"soft"|"windows"|"doors": [[x0, y0, x1, y1, thickness], ...]}
    for key in ('walls', 'soft', 'windows', 'doors'):
        for x0, y0, x1, y1, t in extra.get('add', {}).get(key, []):
            a, b = np.array([x0, y0], float), np.array([x1, y1], float)
            nv = np.array([a[1] - b[1], b[0] - a[0]]) / max(np.hypot(*(b - a)), 1e-6) * t / 2
            piece = np.zeros_like(mk['walls'])
            cv2.fillPoly(piece, [np.round([a + nv, b + nv, b - nv, a - nv]).astype(np.int32)], 1)
            for other in ('walls', 'soft', 'windows', 'doors'):
                mk[other] = mk[other] | piece if other == key else mk[other] & (1 - piece)
    if 'slab_polys' in extra:      # floor outline traced by hand (roofs, mostly)
        hand = np.zeros_like(mk['slab'])
        for poly in extra['slab_polys']:
            cv2.fillPoly(hand, [np.array(poly, np.int32)], 1)
        mk['slab'] = hand
    mk['ticks'] = mk['doors'].copy()                # door symbols, painted on the floor
    if 'headers' in extra:         # beams over open archways, drawn as an even strip between two wall ends
        mk['headers'] = np.zeros_like(mk['walls'])
        for x0, y0, x1, y1 in extra['headers']:
            mk['headers'][y0:y1, x0:x1] = 1
        mk['headers'] &= 1 - (mk['walls'] | mk['soft'] | mk['windows'] | mk['doors'])
    along = tilt.stand_walls(mk, lean, 11, 125) if lean else lambda m: m
    s = mk['slab']
    # outside = everything not enclosed by this floor's slab
    filled = s.copy()
    cs, _ = cv2.findContours(s, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(filled, cs, -1, 1, -1)
    outside = 1 - filled
    lay = lambda l: rgba(os.path.join(d, f'f{n}-{l}.png'))[..., 3] > 60
    def boxes(l, size=None):
        m = np.zeros_like(s)
        num, lab, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(lay(l).astype(np.uint8), k(5)), 8)
        for x, y, w, h, area in st[1:]:
            if area < 100:
                continue
            cx, cy = x + w / 2, y + h / 2
            hw, hh = (size / DM / 2, size / DM / 2) if size else (w / 2 - 6, h / 2 - 6)
            m[int(cy - hh):int(cy + hh), int(cx - hw):int(cx + hw)] = 1
        return m
    ring = lambda m, r: cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_RECT, (r, r))) & (1 - m)
    z = np.zeros_like(s)
    mk.update(facade=z, hatch=z, hatch_rim=z, parapet=z, skylight=z, skylight_rim=z)
    cut = z.copy()
    for x0, y0, x1, y1 in extra.get('voids', []):   # stairwells, small atria
        cut[y0:y1, x0:x1] = 1
    for poly in extra.get('void_polys', []):   # large openings, traced by hand
        cv2.fillPoly(cut, [np.array(poly, np.int32)], 1)
    cut = along(cut)
    mk['cover'] = s & (1 - cut) if void is None else s & (1 - cut) & (1 - void)    # roof over the floor below
    if roof:
        s = s & (1 - cut) if void is None else s & (1 - cut) & (1 - void)
        sky = boxes('sl') & s
        mk['skylight'], mk['skylight_rim'] = sky, ring(sky, 7) & s
        mk['parapet'] = s & (1 - cv2.erode(s, k(int(0.35 / DM))))
        for x0, y0, x1, y1 in extra.get('norail', []):   # a way onto the roof
            mk['parapet'][y0:y1, x0:x1] = 0
        mk['hatch'] = boxes('fh', 1.45) & s & (1 - sky)      # lids on a kerb
        mk['hatch_rim'] = ring(mk['hatch'], 7) & s
        mk['slab'] = s & (1 - sky) & (1 - mk['hatch'])
        mk['walls'] = z
        if 'raise' in extra:           # "raise": [height, polygon]: part of the roof lies higher
            up = z.copy()
            cv2.fillPoly(up, [np.array(extra['raise'][1], np.int32)], 1)
            mk['raised'] = mk['slab'] & up
            for key in ('parapet', 'skylight', 'skylight_rim'):
                mk[key + '_up'], mk[key] = mk[key] & up, mk[key] & (1 - up)
    else:
        hatch = boxes('fh', 1.45) if n >= 1 else z.copy()
        if 'hatches' in extra:         # centres by hand, where a wall hides part of the symbol
            hatch[:] = 0
            for x, y in extra['hatches']:
                r = round(1.45 / DM / 2)
                hatch[y - r:y + r, x - r:x + r] = 1
        hatch &= s
        mk['hatch'], mk['hatch_rim'] = hatch, ring(hatch, 7) & s & (1 - hatch)
        mk['slab'] = s & (1 - hatch)
        if n >= 1 and not FACES:   # outer walls get the facade material
            band = cv2.dilate(outside, k(FACADE))
            inner = mk['walls'] & (1 - band)      # what is left must be a wall, not a sliver
            if TRIM:
                inner = inner & cv2.dilate(cv2.morphologyEx(inner, cv2.MORPH_OPEN, k(5)), k(9))
                band = cv2.dilate(band, k(9)) & (1 - inner)
            mk['facade'] = mk['walls'] & band
            mk['walls'] = mk['walls'] & (1 - mk['facade'])
    if void is not None:
        mk['slab'] = mk['slab'] & (1 - void)
    solid = mk['walls'] | mk['facade'] | mk['soft'] | mk['windows'] | mk['doors']
    mk['slab'] = mk['slab'] & (1 - cut)
    mk['softfloor'] = mk['softfloor'] & mk['slab']
    # walls standing over an opening have no slab under them; fill that gap
    mk['plug'] = z if roof or n < 2 else (solid | mk['walls']) & (1 - mk['slab'])
    if roof or n < 1:
        mk['rail'] = z
        return mk
    sl = mk['slab'] | mk['hatch']
    e = sl & (1 - cv2.erode(sl, k(7)))
    if not upper:   # ground floor: only around the stairwells
        e &= cv2.dilate(cut, k(15))
    for x0, y0, x1, y1 in extra.get('norail', []):   # where stairs arrive or leave
        e[y0:y1, x0:x1] = 0
    rail = e & (1 - cv2.dilate(solid, k(11)))
    num, lab, st, _ = cv2.connectedComponentsWithStats(rail, 8)
    keep = np.maximum(st[:, 2], st[:, 3]) > 0.6 / DM      # no stray bits
    keep[0] = False
    mk['rail'] = keep[lab].astype(np.uint8)
    return mk


def save_webp(img, out, **kw):
    """Save only if the pixels changed: encoding is most of a build's time."""
    key = hashlib.blake2b(img.tobytes() + repr((img.size, img.mode, sorted(kw.items()))).encode()).hexdigest()
    if os.path.exists(out) and os.path.exists(out + '.key') and open(out + '.key').read() == key:
        return
    img.save(out, 'WEBP', **kw)
    open(out + '.key', 'w').write(key)


def open_air(mk, covered):
    """Where this floor is outdoors: spaces joined to the picture's edge by more than a doorway,
    and closed-in ones with nothing built above. Worked out at half size."""
    solid = mk['walls'] | mk['soft'] | mk['windows'] | mk['doors']
    h, w = solid.shape
    half = lambda m: cv2.resize(m, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
    free = 1 - (half(solid * 255) > 90).astype(np.uint8)
    bare = (half(covered * 255) < 128).astype(np.uint8)
    free = cv2.copyMakeBorder(free, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=1)
    bare = cv2.copyMakeBorder(bare, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=1)
    r = 1.2 / DM / 2                    # a gap under 2.4 m is a doorway
    core = (cv2.distanceTransform(cv2.copyMakeBorder(free, 1, 1, 1, 1, cv2.BORDER_REPLICATE), cv2.DIST_L2, 5)[1:-1, 1:-1] > r).astype(np.uint8)
    core[0], core[-1], core[:, 0], core[:, -1] = 1, 1, 1, 1
    def vote(m, edge):
        num, lab = cv2.connectedComponents(m, connectivity=4)
        size = np.maximum(np.bincount(lab.ravel(), minlength=num), 1)
        out = np.bincount(lab.ravel(), bare.ravel(), minlength=num) / size > 0.5
        if edge:
            out[lab[0, 0]] = True
        out[0] = False
        return out[lab].astype(np.uint8)
    out = vote(core, True)
    within = core & (1 - out)
    cross = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
    for _ in range(int(r * 2.5)):      # grow back to the walls and into corners, both kinds at the same pace
        out, within = cv2.dilate(out, cross) & free & (1 - within), cv2.dilate(within, cross) & free & (1 - out)
    out |= vote(free & (1 - out) & (1 - within), False)       # narrow spaces no core reaches
    return cv2.resize(out[1:-1, 1:-1], (w, h), interpolation=cv2.INTER_NEAREST), solid


def face_sides(ring, hole, out, solid):
    """Cut a wall outline where it goes from indoors to outdoors: the new ring, and '1' (outdoors)
    or '0' for the face from each point to the next."""
    P = np.asarray(ring, float)
    if len(P) > 1 and np.allclose(P[0], P[-1]):
        P = P[:-1]
    Q = np.roll(P, -1, 0)
    sign = np.sign((P[:, 0] * Q[:, 1] - Q[:, 0] * P[:, 1]).sum()) * (-1 if hole else 1)
    pts, flags, unknown = [], [], []
    h, w = out.shape
    for p, q in zip(P, Q):
        d = q - p
        ln = np.hypot(*d)
        if ln < 1e-6:
            continue
        d /= ln
        nv = np.array([d[1], -d[0]]) * sign
        m = max(1, int(ln * DM / 0.15))
        t = (np.arange(m) + 0.5) / m * ln
        see = np.full(m, -1)
        for off in (0.45, 0.25):
            xy = np.round(p + d * t[:, None] + nv * off / DM).astype(int)
            x, y = np.clip(xy[:, 0], 0, w - 1), np.clip(xy[:, 1], 0, h - 1)
            ok = solid[y, x] == 0
            see[ok] = out[y, x][ok]
        known = np.flatnonzero(see >= 0)
        if not len(known):
            pts.append(p); flags.append(0); unknown.append(len(flags) - 1)
            continue
        see = see[known[np.abs(np.arange(m)[:, None] - known).argmin(1)]]
        runs = np.flatnonzero(np.diff(see)) + 1
        cuts = [0, *runs, m]
        parts = [[a, b, see[a]] for a, b in zip(cuts, cuts[1:])]
        i = 0
        while len(parts) > 1 and i < len(parts):      # drop bits shorter than 0.4 m
            if (parts[i][1] - parts[i][0]) * ln / m * DM < 0.4:
                j = i - 1 if i else 1
                parts[j] = [min(parts[i][0], parts[j][0]), max(parts[i][1], parts[j][1]), parts[j][2]]
                parts.pop(i)
                i = max(j - 1, 0)
            else:
                i += 1
        for a, b, v in parts:
            if a and flags and flags[-1] == v and pts and a != 0:
                continue
            pts.append(p + d * (a / m * ln)); flags.append(int(v))
    for i in unknown:                  # ends at doors and windows take their neighbour's side
        flags[i] = flags[i - 1]
    return pts, ''.join(map(str, flags))


def limit(img, side=HD_SIDE):
    big = max(img.size)
    return img if big <= side else img.resize([round(v * side / big) for v in img.size], Image.LANCZOS)


def sharpen(rgb, size, amount):
    """Unsharp mask at the photo's own pixel size, held within the local range so edges get no halo."""
    f = rgb.astype(np.float32)
    out = f.copy()
    for sigma, am in ((size, amount), (size * 2.2, amount * 0.35)):
        out += am * (f - cv2.GaussianBlur(f, (0, 0), sigma))
    k = np.ones((int(size * 2) | 1,) * 2, np.uint8)
    return np.clip(out, cv2.erode(f, k) - 5, cv2.dilate(f, k) + 5).clip(0, 255).astype(np.uint8)


def heal(a, art, hole, box, K, near=45):
    """Fill a hole with even ground: the grain of a clean box of it, on the light of the same ground round the hole."""
    fx0, fy0, fx1, fy1 = (v * K for v in box)
    ys, xs = np.nonzero(hole)
    g = 60 * K
    at = np.s_[max(ys.min() - g, 0):ys.max() + g, max(xs.min() - g, 0):xs.max() + g]
    b, m, tile = a[at].astype(np.float32), hole[at] > 0, art[fy0:fy1, fx0:fx1, :3].astype(np.float32)
    mean = tile.mean((0, 1))
    grain = tile - cv2.GaussianBlur(tile, (0, 0), 5 * K, borderType=cv2.BORDER_REFLECT)
    grain = np.block([[[grain], [grain[:, ::-1]]], [[grain[::-1]], [grain[::-1, ::-1]]]])          # mirrored: no seams
    good = (~m & (b[..., 3] > 230) & (np.abs(b[..., :3] - mean).max(-1) < near)).astype(np.float32)
    est = np.broadcast_to(mean, b[..., :3].shape).astype(np.float32).copy()
    for r in (30, 14, 6, 2.5):
        w = cv2.GaussianBlur(good, (0, 0), r * K)
        v = cv2.GaussianBlur(b[..., :3] * good[..., None], (0, 0), r * K) / np.maximum(w, 1e-4)[..., None]
        c = np.clip(w * 5 - 0.1, 0, 1)[..., None]
        est = est * (1 - c) + v * c
    y, x = np.nonzero(m)
    b[y, x, :3] = np.clip(est[y, x] + grain[y % grain.shape[0], x % grain.shape[1]], 0, 255)
    b[y, x, 3] = 255
    a[at] = b.astype(np.uint8)


def lift_cloths(a, cloths, K, paint=()):
    """Awnings are painted over the floor they hang above: keep each one's picture in an empty part of the
    image, for the cloth itself, and lay the ground pattern ("fill", a box holding whole tiles) underneath.
    paint: other shapes to cover with ground, such as the top of a tall tank drawn beside its foot."""
    art = a.copy()
    for c in cloths:
        if 'from' in c:
            c['uv'] = c['from']
            continue
        pts = np.array(c['pts'], np.float32)
        (x0, y0), (x1, y1) = (pts.min(0) - 6).astype(int), (pts.max(0) + 6).astype(int)
        sx, sy, s = c['store']       # top left corner there, and how much smaller it is kept
        w, h = int((x1 - x0) * s), int((y1 - y0) * s)
        spot = a[sy * K:(sy + h) * K, sx * K:(sx + w) * K]
        assert spot[..., 3].max() < 8, f'cloth kept at {sx},{sy} would cover something'
        spot[:] = cv2.resize(art[y0 * K:y1 * K, x0 * K:x1 * K], (w * K, h * K), interpolation=cv2.INTER_AREA)
        c['uv'] = [(sx + (x - int(x0)) * w / (x1 - x0), sy + (y - int(y0)) * h / (y1 - y0)) for x, y in c['pts']]
    for c in paint:
        if 'color' in c:             # a plain floor where the art shows nothing
            cv2.fillPoly(a, [np.int32(np.array(c['pts']) * K)], (*c['color'], 255))
    for c in [*cloths, *paint]:
        if c.get('over'):            # a line drawn on what was filled before it
            cv2.fillPoly(a, [np.int32(np.array(c['pts']) * K)], (*c['color'], 255), cv2.LINE_AA)
        if 'fill' in c:
            m = np.zeros(a.shape[:2], np.uint8)
            if 'pts' in c:
                cv2.fillPoly(m, [np.int32(np.array(c['pts']) * K)], 1)
            for x, y, r in c.get('circles', []):
                cv2.circle(m, (int(x * K), int(y * K)), int(r * K), 1, -1)
            grow = c.get('grow', 12)
            y, x = np.nonzero(cv2.dilate(m, np.ones((2 * grow * K + 1,) * 2, np.uint8)))
            if c.get('heal'):
                hole = np.zeros_like(m)
                hole[y, x] = 1
                heal(a, art, hole, c['fill'], K, c.get('near', 45))
                continue
            fx0, fy0, fx1, fy1 = (v * K for v in c['fill'])
            a[y, x] = art[fy0 + (y - fy0) % (fy1 - fy0), fx0 + (x - fx0) % (fx1 - fx0)]
    for c in paint:
        if 'shade' in c:             # a shadow from one point to another, soft at its edge
            x0, y0, f0, x1, y1, f1 = c['shade']
            m = cv2.GaussianBlur(cv2.fillPoly(np.zeros(a.shape[:2], np.float32), [np.int32(np.array(c['pts']) * K)], 1), (0, 0), c.get('soft', 4) * K)
            y, x = np.nonzero(m > .003)
            t = np.clip(((x / K - x0) * (x1 - x0) + (y / K - y0) * (y1 - y0)) / ((x1 - x0) ** 2 + (y1 - y0) ** 2), 0, 1)
            a[y, x, :3] = np.clip(a[y, x, :3] * (1 + m[y, x] * (f0 + (f1 - f0) * t - 1))[:, None], 0, 255)
    return a


def brighter(a):
    """The exponent that brings the middle tone of a dark floor picture nearer to that of the other maps; 1 = bright enough."""
    lum = (a[..., :3] @ np.array([.2126, .7152, .0722]))[a[..., 3] > 200]
    return float(np.clip(np.log(56 / 255) / np.log(np.clip(np.median(lum), 1, 250) / 255), .8, 1)) if len(lum) else 1.


def texture(d, n, out, mk=None, mirror=False, hd=False, cloths=(), paint=(), pairs=(), lean=None, extra={}, own=None, keep=None):
    """The floor's picture; returns its box in layer pixels. hd: d holds layers HD times the size.
    pairs: items as drawn and as they stand (lean.py)."""
    base = Image.open(os.path.join(d, f'f{n}-pic.png')).convert('RGBA')
    K = HD if hd else 1
    if hd:
        a = np.array(base)
        x0, y0, x1, y1 = base.getchannel('A').getbbox()
        a[y0:y1, x0:x1, :3] = sharpen(a[y0:y1, x0:x1, :3], 1.5 * K, 1.1)
        base = Image.fromarray(a, 'RGBA')
    if cloths or paint:
        base = Image.fromarray(lift_cloths(np.array(base), cloths, K, paint), 'RGBA')
    if 'ticks' in mk:    # what the painting hides behind walls and furniture, and the door symbols on the floor
        base = Image.fromarray(tilt.flatten(np.array(base), mk, pairs, K, lean, extra.get('deck'), tilt.covers(extra, K) if 'deck' in extra else ((), ())), 'RGBA')
    if extra.get('mend'):    # what the repair above got wrong
        base = Image.fromarray(lift_cloths(np.array(base), (), K, extra['mend']), 'RGBA')
    if mirror:           # floor drawn by hand past the edge of the art: mirror the art outwards
        a = np.array(base)
        solid = cv2.erode((a[..., 3] > 230).astype(np.uint8), np.ones((4 * K + 1,) * 2, np.uint8))
        slab = cv2.resize(mk['slab'], base.size, interpolation=cv2.INTER_NEAREST)
        need = cv2.dilate(slab, np.ones((4 * K + 1,) * 2, np.uint8)) & (1 - solid)
        # copy ground only, not the white paint of the walls
        paint = (a[..., :3].min(-1) > 225).astype(np.uint8)
        solid &= 1 - cv2.dilate(paint, np.ones((6 * K + 1,) * 2, np.uint8))
        if need.any() and solid.any():
            _, near = cv2.distanceTransformWithLabels(1 - solid, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
            sy, sx = np.nonzero(solid)
            at = np.zeros((near.max() + 1, 2), np.int32)
            at[near[sy, sx]] = np.c_[sy, sx]
            y, x = np.nonzero(need)
            q = at[near[y, x]]
            m = np.clip(2 * q - np.c_[y, x], 0, [a.shape[0] - 1, a.shape[1] - 1])
            ok = solid[m[:, 0], m[:, 1]] > 0
            q[ok] = m[ok]
            a[y, x] = a[q[:, 0], q[:, 1]]
            base = Image.fromarray(a, 'RGBA')
    if mk is not None:   # soft contact shadow where walls meet the floor
        solid = (mk['walls'] | mk['facade'] | mk['soft'] | mk['windows'] | mk['parapet'] | mk.get('parapet_up', 0)).astype(np.float32)
        ao = cv2.GaussianBlur(solid, (0, 0), 0.22 / DM) * 0.55 + cv2.GaussianBlur(solid, (0, 0), 0.8 / DM) * 0.3
        f = np.clip(1 - ao, 0.45, 1)
        f = (cv2.resize(f, base.size) if hd else f)[..., None]
        a = np.array(base).astype(np.float32)
        a[..., :3] *= f
        base = Image.fromarray(a.clip(0, 255).astype(np.uint8), 'RGBA')
    if own is not None:  # one part of a floor
        a = np.array(base)
        a[cv2.resize(cv2.dilate(own, np.ones((9, 9), np.uint8)), base.size, interpolation=cv2.INTER_NEAREST) == 0] = 0
        base = Image.fromarray(a, 'RGBA')
    a = np.array(base)   # floors that are painted much darker than most get a little more light in their shadows
    g = brighter(a[::4 * K, ::4 * K])
    if g < 1:
        a[..., :3] = (255 * ((np.arange(256) / 255 + .012) / 1.012) ** g).round().astype(np.uint8)[a[..., :3]]
        base = Image.fromarray(a, 'RGBA')
    if keep is not None:
        keep['art'], keep['gamma'] = (np.array(base), K), g
    bb = base.getchannel('A').getbbox()
    save_webp(limit(base.crop(bb)) if hd else base.crop(bb), out, quality=82 if hd else 84, method=6)
    return [v / K for v in bb] if hd else bb


def drone_holes(mark, solid):
    """Mouths of the drone tunnels: (x, y, bearing it faces, width) in layer pixels. A mark is a strip
    through one wall, or a longer duct drawn from mouth to mouth across whatever is above it: either
    way a mouth is a short edge of the strip with wall behind it and open space in front."""
    out = []
    for c in cv2.findContours(mark, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]:
        area = cv2.contourArea(c)
        if area < 60:
            continue
        P = cv2.approxPolyDP(c, 2.0, True).reshape(-1, 2).astype(float)
        around = cv2.arcLength(c, True) / 2                       # length + width of the strip
        wide = (around - np.sqrt(max(around ** 2 - 4 * area, 0))) / 2
        long = area / wide > 2.2 * wide
        x, y = P.T
        turn = np.sign(x @ np.roll(y, -1) - y @ np.roll(x, -1))
        def mouths(short):
            for i in range(len(P)):
                a, b = P[i], P[(i + 1) % len(P)]
                l = np.hypot(*(b - a))
                if l < 7 or l > 45 or short and not 0.7 * wide < l < 1.4 * wide:
                    continue
                u = (b - a) / l
                n = np.array([u[1], -u[0]]) * turn                # outwards
                back, front = a - P[i - 1], P[(i + 2) % len(P)] - b    # both sides run back from an end
                if any(np.hypot(*v) < 5 or v @ w < 0.8 * np.hypot(*v) for v, w in ((back, n), (front, -n))):
                    continue
                q = lambda t, o: solid[tuple(np.clip(np.round((a + b) / 2 + n * t + u * o * l).astype(int), 0, np.array(solid.shape)[::-1] - 1)[::-1])] > 0
                sees = lambda t: sum(q(t, o) for o in (-0.3, 0, 0.3))
                if sees(5) + sees(7) <= 1 and max(sees(-t) for t in (3, 5, 7)) >= 2:
                    yield (*((a + b) / 2), np.degrees(np.arctan2(n[0], -n[1])) % 360, l)
        # through a thin wall the strip is wider than it is long, and its long edges are the mouths
        out += (long and list(mouths(True))) or list(mouths(False))
    return out


def symbols(model, marks, box, H, fits, masks, layer_dir, extras, leans):
    """Cameras, extinguishers, gas pipes, bomb sites and spawns where the drawing marks them.
    Things that hang on a wall come with the way they face, in degrees clockwise from north."""
    def px(e):
        return (e['x'] - box[0]) * PX, (e['y'] - box[1]) * PX
    def wall(e, solid, lean, shut):
        """Foot of the nearest wall face, seen from the open side of the symbol, and its direction. shut: doors and
        windows, where it cannot hang."""
        x, y = lean.foot(px(e)) if lean else px(e)      # drawn beside the wall's line
        h, w = solid.shape
        best = None
        for d in np.arange(0, 360, 7.5):
            dx, dy = np.sin(np.radians(d)), -np.cos(np.radians(d))
            t = np.arange(0, 5 / DM, 2)
            X, Y = np.clip((x + dx * t).astype(int), 0, w - 1), np.clip((y + dy * t).astype(int), 0, h - 1)
            free = solid[Y, X] == 0
            if not free.any():
                continue
            i0 = int(np.argmax(free))                   # out of the wall, if it starts in one
            blocked = np.flatnonzero(~free[i0:])
            run = (blocked[0] if len(blocked) else len(t) - i0) * 2 * DM
            score = run - 3 * i0 * 2 * DM
            if best is None or score > best[0]:
                best = (score, d, x + dx * t[i0], y + dy * t[i0])
        if best is None:
            return x, y, 0
        _, d, x, y = best
        dist, lab = cv2.distanceTransformWithLabels((solid == 0).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
        for r in (int(1.6 / DM), int(3.5 / DM)):          # no wall that near: rather a long way off than in mid-air
            X0, Y0 = max(0, int(x) - r), max(0, int(y) - r)
            ys, xs = np.nonzero((solid & (1 - shut))[Y0:Y0 + 2 * r, X0:X0 + 2 * r])
            if len(xs):
                break
        if len(xs):
            i = np.argmin((xs + X0 - x) ** 2 + (ys + Y0 - y) ** 2)
            wx, wy = xs[i] + X0, ys[i] + Y0
            if np.hypot(wx - x, wy - y) > 2:
                d = np.degrees(np.arctan2(x - wx, -(y - wy)))
            else:                                       # drawn on the wall itself: away from it, not along it
                r = int(.4 / DM)
                Y, X = np.mgrid[max(0, wy - r):min(h, wy + r + 1), max(0, wx - r):min(w, wx + r + 1)]
                free = (solid[Y, X] == 0) & (np.hypot(X - wx, Y - wy) <= r)
                if free.any() and np.hypot(X[free].mean() - wx, Y[free].mean() - wy) > .15 * r:
                    d = np.degrees(np.arctan2(X[free].mean() - wx, wy - Y[free].mean()))
            x, y = wx, wy
        return x, y, d
    def m(n, x, y):
        k, fx, fy = fits.get(n, [1, 0, 0])
        return [round((x * k + fx) * M, 2), round((H - y * k - fy) * M, 2)]
    def hangs(f, x, y, d):
        near = Point(x + 0.55 * np.sin(d), y + 0.55 * np.cos(d))
        return not any(Polygon(p[0], p[1:]).buffer(0).contains(near) for g in (f, *f.get('parts', [])) for p in g['slab'])
    built = []           # a camera seen from two floors is drawn on both: build it once, on the lowest
    for f in model['floors']:
        got, mk = marks.get(str(f['n']), {}), masks.get(f['n'])
        solid = mk['walls'] | mk['soft'] | mk.get('facade', 0) | mk['windows'] | mk['doors'] | mk['parapet'] | mk.get('parapet_up', 0)
        out = {}
        for kind, name in (('cam', 'cameras'), ('fe', 'extinguishers'), ('gp', 'pipes')):
            for e in got.get(kind, []):
                x, y, d = wall(e, solid, leans.get(f['n']), (mk['windows'] | mk['doors']) if kind != 'cam' else np.zeros_like(solid))
                for what, u, v, t in extras.get(str(f['n']), {}).get('hang', []):       # seen in the art itself
                    if what == kind and np.hypot(u - x, v - y) * M < 2:
                        x, y, d = u, v, t
                if kind == 'fe' and hangs(f, *m(f['n'], x, y), np.radians(d)):         # over a void: it is the floor below's
                    continue
                it = [*m(f['n'], x, y), round(float(d) % 360, 1)]
                if not any(np.hypot(it[0] - u, it[1] - v) < .5 and abs((it[2] - t + 180) % 360 - 180) < 60 for u, v, t in out.get(name, [])):       # drawn twice
                    out.setdefault(name, []).append(it)
        for c in out.pop('cameras', []):
            again = any(np.hypot(c[0] - x, c[1] - y) < 1.2 for x, y in built)
            built.append(c[:2])
            if not (again and f['name'] == 'Roof'):
                out.setdefault('cameras', []).append(c + [1] if again else c)      # 1: label only
        rings = [np.array(r) for g in (f, *f.get('parts', [])) for key in ('walls', 'soft') for p in g[key] for r in p]
        A = np.concatenate(rings or [np.zeros((1, 2))])
        B = np.concatenate([np.roll(r, -1, 0) for r in rings] or [np.zeros((1, 2))])
        art = os.path.join(layer_dir, f"f{f['n']}-dt.png")
        tunnel = np.zeros_like(solid)
        if os.path.exists(art):                                   # purple only: arrows on it are another symbol
            a = rgba(art).astype(int)
            tunnel = ((a[..., 3] > 100) & (a[..., 0] > 70) & (a[..., 2] > 70) & (a[..., 1] < 60)).astype(np.uint8)
            if f['n'] in leans:
                tunnel = leans[f['n']].warp(tunnel)
        thick = cv2.dilate(mk['walls'] | mk['soft'] | mk.get('facade', 0), np.ones((5, 5), np.uint8))
        for x, y, d, w in drone_holes(tunnel, thick):
            if any(np.hypot(x - u, y - v) < 15 for u, v in extras.get(str(f['n']), {}).get('no_drone', [])):
                continue
            o, n = np.array(m(f['n'], x, y)), np.array([np.sin(np.radians(d)), np.cos(np.radians(d))])
            e, r = B - A, A - o                                   # onto the face of the wall as built
            det = n[0] * e[:, 1] - n[1] * e[:, 0]
            with np.errstate(divide='ignore', invalid='ignore'):
                t, s = (r[:, 0] * e[:, 1] - r[:, 1] * e[:, 0]) / det, (r[:, 0] * n[1] - r[:, 1] * n[0]) / det
            t = t[(np.abs(det) > 1e-6) & (s >= 0) & (s <= 1) & (np.abs(t) < 0.4)]
            if len(t):
                o = o + n * t[np.argmin(np.abs(t))]
                out.setdefault('drones', []).append([*(round(float(v), 2) for v in o), round(float(d), 1), round(float(np.clip(w * M * fits.get(f['n'], [1])[0], 0.4, 0.7)), 2)])
        for x, y, d in extras.get(str(f['n']), {}).get('drones', []):      # by hand, in a wall that is only a prop
            out.setdefault('drones', []).append([*(round(float(v), 2) for v in m(f['n'], x, y)), d, .5])
        sites = {}
        for e in got.get('bmb', []):
            sites.setdefault(e['text'][:1], []).append([*m(f['n'], *px(e)), e['text'][1:]])
        if sites:
            out['sites'] = sites
        moved = [q for g in (f, *f.get('parts', [])) for q in g.get('faces', [])]
        for name in ('cameras', 'extinguishers', 'pipes', 'drones'):      # they hang on the wall's true face
            for it in out.get(name, []) if moved else []:
                by = exact.follow(moved, it[0], it[1], .25)
                if by is not None:
                    it[:2] = [round(float(it[0] + by[0]), 2), round(float(it[1] + by[1]), 2)]
        if out:
            f['marks'] = out
    spawns = [e for g in ('bg', '1') for e in marks.get(g, {}).get('ip', []) if e['id'].startswith('spawn-')]
    model['spawns'] = [[e['text'][:-1].strip().title(), e['id'][6:7], *m(1, *px(e))] for e in spawns]
    model['cameras'] = [m(1, *px(e)) for e in marks['bg'].get('cam', [])]


def split_off(extra, pts, lean=None):
    """The things of a floor ("items", "paths", "stairs") that stand on a part of it, with everything else it says."""
    inside = Polygon(pts).buffer(0)
    mean = lambda p: Point(*np.mean([q[:2] for q in p], axis=0))
    where = dict(items=lambda i: Point(*(lean.foot(i[1:3], tilt.top_of(i[0], *(i[j] if len(i) > j else None for j in (6, 8)))) if lean else i[1:3])), paths=lambda p: mean(p[2]), stairs=lambda s: Point(s['x'], s['y']), cloths=lambda c: mean(c['pts']))
    part = {key: v for key, v in extra.items() if key not in ('split', 'levels')}
    for key, at in where.items():
        if key in extra:
            here = [bool(inside.contains(at(i))) for i in extra[key]]
            part[key] = [i for i, h in zip(extra[key], here) if h]
            extra[key] = [i for i, h in zip(extra[key], here) if not h]
    return part


def share_out(masks, fits, whole, parts):
    """Which of the parts of a floor each wall, door and piece of floor belongs to: a wall goes with the lowest room beside
    it and stands on that one's floor, a door with the highest, which has its threshold. parts: {number: "split" entry} ("z" may be above 0 too),
    its "pts" in the whole floor's picture, by the feet of walls. Adds 'own' to each part's masks, and 'under': the wall below a door that belongs to a higher part."""
    size = masks[whole]['slab'].shape
    ell = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1,) * 2)
    def carry(m, a, b):                                       # from a's picture to b's
        (k, x, y), (k2, x2, y2) = fits[a], fits[b]
        return cv2.warpAffine(m, np.float32([[k / k2, 0, (x - x2) / k2], [0, k / k2, (y - y2) / k2]]), size[::-1], flags=cv2.INTER_NEAREST)
    solid = lambda mk: mk['walls'] | mk['facade'] | mk['soft'] | mk['windows'] | mk['doors']
    mk, rooms = masks[whole], {}
    for q, p in parts.items():
        m = np.zeros(size, np.uint8)
        cv2.fillPoly(m, [np.round(p['pts']).astype(np.int32)], 1)
        rooms[q] = m & carry(1 - solid(masks[q]), q, whole)          # stairwells too
    taken = np.maximum.reduce(list(rooms.values()))
    rooms[whole] = mk['slab'] & (1 - solid(mk)) & (1 - taken)
    height = {whole: 0, **{q: p['z'] for q, p in parts.items()}}
    owner = np.zeros(size, np.float32) + whole
    left = (mk['walls'] | mk['facade'] | mk['soft']) > 0
    for q in sorted(height if max(height.values()) > 0 or any(p.get('less') for p in parts.values()) else parts, key=height.get):
        owner[rooms[q] > 0] = q
        near = left & (cv2.dilate(rooms[q], ell(round(parts.get(q, {}).get('reach', .5) / DM))) > 0)
        owner[near] = q
        left &= ~near
    core = cv2.morphologyEx(rooms[whole], cv2.MORPH_OPEN, ell(round(.2 / DM)))          # slivers of floor along a wall go with it
    sliver = (rooms[whole] > 0) & (cv2.dilate(core, ell(round(.1 / DM))) == 0)
    if sliver.any():
        far = (sliver | (mk['slab'] == 0)).astype(np.uint8)
        _, lab = cv2.distanceTransformWithLabels(far, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
        by = np.zeros(lab.max() + 1, np.float32)
        by[lab[far == 0]] = owner[far == 0]
        owner[sliver] = by[lab[sliver]]
        rooms[whole] = rooms[whole] * (1 - sliver.astype(np.uint8))
    under = {q: np.zeros(size, np.uint8) for q in height}
    num, lab = cv2.connectedComponents((mk['doors'] | mk['windows']), connectivity=8)
    for i in range(1, num):
        ys, xs = np.nonzero(lab == i)
        y0, y1, x0, x1 = max(ys.min() - 30, 0), ys.max() + 31, max(xs.min() - 30, 0), xs.max() + 31
        c = (lab[y0:y1, x0:x1] == i).astype(np.uint8)
        for r in (6, 12, 24):                                 # its room's edge can lie a little away
            ring = cv2.dilate(c, ell(r)) > 0
            by = [q for q in height if (rooms[q][y0:y1, x0:x1][ring] > 0).sum() > 12]
            if by:
                break
        else:
            continue
        top = max(by, key=height.get)
        owner[y0:y1, x0:x1][c > 0] = top
        for q in by:
            if q != top:
                under[q][y0:y1, x0:x1] |= c
    for q in height:
        own = (owner == np.float32(q)).astype(np.uint8)
        masks[q]['own'] = own if q == whole else carry(own, whole, q)
        if q != whole:
            masks[q]['under'] = carry(under[q], whole, q)
        elif under[q].any():
            masks[q]['under'] = under[q]


def edges_open(fl, parts):
    """Where a higher part of a floor ends beside a lower one without a wall: lines for the viewer to close below the slab."""
    levels = [(0, fl)] + [(p['dz'], p) for p in parts]
    walls = unary_union([region(f[key]) for _, f in levels for key in ('walls', 'soft', 'windows', 'doors')] + [region(p.get('under', [])) for _, p in levels]).buffer(.04)
    for z, p in levels:
        for z2, higher in levels:
            if z2 > z:
                line = region(higher['slab']).boundary.intersection(region(p['slab']).buffer(.12)).difference(walls)
                for g in getattr(line, 'geoms', [line]):
                    if g.geom_type == 'LineString' and g.length > .1:
                        p.setdefault('sides', []).append([[[round(x, 3), round(y, 3)] for x, y in g.simplify(.03).coords], round(z2 - z, 3)])


def region(ps):
    return unary_union([Polygon(p[0], p[1:]).buffer(0) for p in ps])


def poly_rings(g):
    return [[[[round(x, 3), round(y, 3)] for x, y in list(q.coords)[:-1]] for q in (p.exterior, *p.interiors)]
            for p in getattr(g, 'geoms', [g]) if p.geom_type == 'Polygon' and p.area > 0.02]


def sink(fl, lv, ring):
    """A part of a floor that lies lower or higher ("levels"): cut from the slab and kept apart, with its height."""
    whole = unary_union([Polygon(p[0], p[1:]).buffer(0) for p in fl['slab']])
    part = Polygon(ring).buffer(0)
    rings = poly_rings
    fl.setdefault('outer', [p[0] for p in fl['slab']])         # where the ground outside ends
    fl.setdefault('levels', []).append(dict(r=rings(whole & part), z=lv['z'], **({'c': lv['side']} if lv.get('side') else {}), **({'s': lv['slope']} if lv.get('slope') else {})))
    if lv['z'] < 0:                                            # its walls go down to it: outer faces, inner faces
        foot = region([p for key in ('walls', 'soft', 'windows', 'facade') for p in fl.get(key, [])]) & part.buffer(.05, join_style=2)
        edge = foot - unary_union([Polygon(r).buffer(0) for r in fl['outer']]).buffer(-.12, join_style=2)
        fl['levels'][-1]['foot'] = [rings(edge), rings(foot - edge), lv.get('wall')]
        inner = [g for g in getattr(whole & part - foot, 'geoms', [whole & part - foot]) if g.area > .3 or not g.intersects(edge)]
        fl['levels'][-1]['r'] = rings(unary_union([*inner, (foot - edge).buffer(.01)]) & whole)      # no edge of it shows outside
    fl['slab'] = rings(whole - part)
    for q in fl.get('clean', {}).get('q', []):
        if part.contains(Point(q[0], q[1])):
            q[9:] = [lv['z']]
    if lv.get('items'):                                        # what stands there goes along
        for it in fl['props']['items']:
            if part.contains(Point(it[1], it[2])):
                it += [None] * (10 - len(it))
                it[8] = it[8] or 0
                z = lv['z']
                if lv.get('slope'):
                    a, b = np.array(lv['slope'])
                    z = a[2] + (b[2] - a[2]) * np.clip((np.array(it[1:3]) - a[:2]) @ (b - a)[:2] / ((b - a)[:2] @ (b - a)[:2]), 0, 1)
                it[9] = round((it[9] or 0) + float(z), 3)


def hold(fl):
    """Lamps and the like high up: a bracket to the wall for what is close to one, else a rod up to the ceiling."""
    solid = unary_union([Polygon(p[0], p[1:]).buffer(0) for key in ('walls', 'soft', 'facade', 'doors', 'windows', 'headers') for p in fl.get(key, [])])
    items, add = fl['props']['items'], []
    foot = lambda i: rotate(box_(i[1] - i[3] / 2, i[2] - i[4] / 2, i[1] + i[3] / 2, i[2] + i[4] / 2), -(i[5] or 0))
    for i in items:
        low = i[9] if len(i) > 9 and i[9] else 0
        if i[0] not in ('box', 'ball', 'drum', 'bush', 'lampion') or low < 1.8:
            continue
        me, top = foot(i), low + (i[7] if len(i) > 7 and i[7] else min(i[3:5]) if i[0] == 'ball' else .4)
        gap = me.distance(solid)
        if gap < .04 or any(j is not i and j[0] not in ('pendant', 'chandelier', 'plant') and me.distance(foot(j)) < .06 and (j[9] if len(j) > 9 and j[9] else 0) + (j[7] if len(j) > 7 and j[7] else 1.9) > low - .1 for j in items):
            continue
        dark = [48, 50, 54]
        if gap < .48:
            (x0, y0), (x1, y1) = (p.coords[0] for p in nearest_points(me, solid))
            x0, y0 = (x0 + i[1]) / 2, (y0 + i[2]) / 2             # from inside the thing
            add.append(['box', round((x0 + x1) / 2, 3), round((y0 + y1) / 2, 3), .035, round(np.hypot(x1 - x0, y1 - y0), 3), round(float(np.degrees(np.arctan2(x1 - x0, y1 - y0))), 1), dark, .035, 1, round((low + top) / 2, 3)])
        elif top < 2.95:
            L, a = max(i[3:5]), np.radians(i[5] or 0)
            along = (np.cos(a), -np.sin(a)) if i[3] >= i[4] else (np.sin(a), np.cos(a))
            for s in ((-.36, .36) if L > .8 else (0,)):
                add.append(['box', round(i[1] + along[0] * L * s, 3), round(i[2] + along[1] * L * s, 3), .022, .022, 0, dark, round(3 - top, 3), 1, round(top, 3)])
    items += add
    if add:
        print(f"  floor {fl['n']}: {len(add)} rods and brackets")


HAUL = dict(truck=(.08, .2), lorry=(.06, .18), ambulance=(.05, .15), stepvan=(.02, .05), snub=(.05, .17))      # where a truck shows the colour of its cab, along its length
METAL = dict(car=((.05, .21), (.45, .74), (.92, .97)), estate=((.05, .24), (.45, .85), (.9, .95)), pickup=((.05, .17), (.32, .45), (.55, .95)),
             van=((.02, .1), (.27, .92), (.94, .97)), swat=((.04, .2), (.37, .92), (.94, .97)))      # bonnet, roof and boot of a car: painted metal without glass


def fronts_seen(lean, box, kind, h, others):
    """The parts of the picture where the sides of a thing show, on a floor seen at an angle: what faces the middle, away from what is drawn over it."""
    x, y, w, l, r = box
    low = h[2] if len(h) > 2 and h[2] else 0
    high = tilt.top_of(kind, h[0] if h else None, low)
    P, out = cv2.boxPoints(((float(x), float(y)), (float(w), float(l)), float(r))), []
    hide = unary_union([Polygon(cv2.boxPoints(((float(b[0]), float(b[1])), (b[2] + 2., b[3] + 2.), float(b[4] if len(b) > 4 and b[4] else 0)))) for b in others if math.hypot(b[0] - x, b[1] - y) < 260])
    for p, q in zip(P, np.roll(P, -1, 0)):
        n = (p + q) / 2 - (x, y)
        n = n / max(np.hypot(*n), 1e-6)
        if (lean.F - (p + q) / 2) @ n <= 0:
            continue
        p, q = p + (q - p) * .08, q + (p - q) * .08
        a, b, c, d = (lean.drawn(v, low + (high - low) * f) for v, f in ((p, .94), (q, .94), (q, .08), (p, .08)))
        if abs(((c + d) / 2 - (a + b) / 2) @ n) < 4:
            continue
        g = Polygon([a, b, c, d]).buffer(0) - hide
        if g.area > .45 * abs(Polygon([a, b, c, d]).area):
            out += [np.array(v.exterior.coords) for v in getattr(g, 'geoms', [g]) if v.geom_type == 'Polygon']
    return out


FRONTED = {'box', 'cabinet', 'counter', 'shelf', 'locker', 'rack', 'crate', 'partition', 'barrel', 'drum'}


def leaning_tops(street):
    """Where a street with `tops` shows its raised things: what is painted of them leans away from the point under the camera.
    Returns the outlines to take off the ground, and by item (or 'path n') that point and how much further out its top is drawn."""
    if not street.get('tops'):
        return [], {}
    c, up, out, at = np.array(street['camera'][:2], float), street['camera'][2], [], {}
    def put(key, foot, z, h):
        k = up / (up - z - h)
        if np.abs((foot - c) * (k - 1)).max() * M > .15:
            at[key] = (c, k)
            if z + h > .9:
                out.append(cv2.convexHull(np.float32(np.vstack([c + (foot - c) * up / (up - z), c + (foot - c) * k])))[:, 0].astype(float))
    for i, t in enumerate(street.get('items', [])):
        if t[0] in hills.GROWS or t[0] in ('house', 'ball') or t[0] in ('car', 'estate', 'pickup', 'van', 'swat', *HAUL):
            continue
        h, z = (t[6] if len(t) > 6 else 0) or .9, (t[8] if len(t) > 8 else 0) or 0
        put(i, cv2.boxPoints(((float(t[1]), float(t[2])), (float(t[3]), float(t[4])), float((t[5] if len(t) > 5 else 0) or 0))), z, h)
    for j, (t, w, pts, *h) in enumerate(street.get('paths', [])):
        if t == 'lowwall':
            for a, b in zip(pts, pts[1:]):
                put(f'path {j}', np.array(LineString([a, b]).buffer(w / 2, cap_style=3, join_style=2).exterior.coords[:-1]), (h[2] if len(h) > 2 else 0) or 0, h[0] or 1)
    return out, at


def furniture(pic, extra, H, fit=lambda x, y: (x, y), k=1.0, on_pic=lambda box: box, drawn=None, wide=None, cuts={}, lean=None):
    """Items from props/<map>.json -> metres, each tinted with the colour the
    floor photo shows inside its footprint (lifted, as the photos are dark), or with
    a colour of its own. on_pic takes layer pixels to the photo's; drawn: the boxes the
    items are drawn in, where that is not where they stand. cuts: by the item's number, a picture of
    its own and how to find a place on it."""
    def seen(box, cut=None):
        src, to = cut or (pic, on_pic)
        m = np.zeros(src.shape[:2], np.uint8)
        cv2.fillPoly(m, [np.round(to(np.asarray(box))).astype(np.int32)], 1)
        return src[m > 0].astype(float)
    def tint(box, cut=None):
        px = box if isinstance(box, np.ndarray) and box.shape[-1] == 3 else seen(box, cut)
        if not len(px) and wide:                               # further out: from the coarse picture
            m = np.zeros(wide[0].shape[:2], np.uint8)
            cv2.fillPoly(m, [np.round(wide[1](np.asarray(box))).astype(np.int32)], 1)
            px = wide[0][m > 0].astype(float)
        c = np.median(px, axis=0) if len(px) else np.array([128.] * 3)
        top = max(c.max(), 1)
        c = c.mean() + (c - c.mean()) * (1.1 if not FACES or top > 70 else 0.5 + 0.6 * top / 70)   # near-black has no true hue
        c = (c + (1 if top < 8 else 0)) * (min(top, 215) if top > 95 else 22 + .768 * top) / max(c.max(), 1)     # what is dark stays dark, but no hole
        return [int(v) for v in np.clip(c, 0, 255)]
    hexed = lambda s: [int(s[i:i + 2], 16) for i in (1, 3, 5)]
    px = M * k     # metres per pixel on this floor
    def pt(x, y):
        x, y = fit(x, y)
        return [round(x * M, 3), round((H - y) * M, 3)]
    items = []
    for i, (t, x, y, w, l, *r) in enumerate(extra.get('items', [])):
        r, h = (r[0] or 0) if r else 0, r[1:]   # optional: degrees, height in metres, colour
        X, Y, W, L = drawn[i][:4] if drawn else (x, y, w, l)
        core = cv2.boxPoints(((float(X), float(Y)), (W * .8, L * .8), float(r)))
        own = len(h) > 1 and h[1]      # height, colour, lift off the floor
        side = own and own.endswith('+') and own                # a colour for its sides only: it still wears its picture
        if side:
            own = h[1] = None
        items.append([t, *pt(x, y), round(w * px, 3), round(l * px, 3), r, hexed(own or side) if own or side else tint(core, cuts.get(i)), *h[:1], *([int(bool(own)), *h[2:]] if len(h) > 1 else [])])
        if lean and t in FRONTED and not own and not side:      # seen at an angle: the tone of the front that shows, not of its top
            q = fronts_seen(lean, (x, y, w, l, r), t, h, [drawn[j] for j in range(len(drawn)) if j != i])
            q = [v for v in (v[v.max(1) > 0] for v in map(seen, q)) if len(v) > 60]
            if q:
                items[-1][6] = tint(np.vstack(q))
        a = np.radians(float(r))
        across = lambda p, q, v: np.array([[X + u * W * v * np.cos(a) - (z - .5) * L * np.sin(a), Y + u * W * v * np.sin(a) + (z - .5) * L * np.cos(a)] for u, z in ((-1, p), (1, p), (1, q), (-1, q))])
        if t in METAL and not own and not side:                 # a car in the colour of its metal
            q = [v for v in (seen(across(*b, .3), cuts.get(i)) for b in METAL[t]) if len(v)]
            if len(q) == 3:
                mid = np.array([np.median(v, 0) for v in q])
                hue = np.hstack([mid * .3, mid / np.maximum(mid.max(1, keepdims=True), 1) * 100])      # its hue counts for more than its brightness
                off = np.abs(hue[:, None] - hue[None]).sum(2)
                if len(h) and h[0] in (1, 2) and t == 'car':     # a police car: the lit half of its roof, as its doors
                    q[1], best = q[1][q[1].sum(1) >= np.median(q[1].sum(1))], 1
                elif t in ('van', 'swat'):                      # the one most like the others, or its roof where that is the brightest
                    best = 1 if mid[1].sum() > 1.25 * mid[off.sum(1).argmin()].sum() else int(off.sum(1).argmin())
                else:                                           # its bonnet instead of its roof only where the boot is clearly like that
                    best = int(off[1, 2] - 40 <= off[0, 2])
                items[-1][6] = tint(q[best])
        if t in HAUL and not own:                               # the cab in its own colour, and the box
            strip = lambda p, q, v: tint(across(p, q, v), cuts.get(i))
            it = items[-1]
            it += [None, 0, 0][len(it) - 7:]
            it[9] = it[9] or 0
            it += [0, None, [strip(*HAUL[t], .28), strip(.5, .94, .36)]]
        if t in ('house', 'hip') and len(items[-1]) > 10:       # painted from a place of its own
            x, y, up = items[-1].pop()
            items[-1] += [None, [*pt(x, y), up]]
    paths = []
    for j, (t, w, pts, *h) in enumerate(extra.get('paths', [])):       # colour from its first point (a platform: from all of it), or its own
        p = dict(type=t, w=round(w * px, 3), pts=[[*pt(*q[:2]), *q[2:]] for q in pts], h=h[0] if h else None,
                 color=hexed(h[1]) if len(h) > 1 and h[1] else tint([q[:2] for q in pts] if t in ('platform', 'earth', 'roofed', 'woods') else cv2.boxPoints(((float(pts[0][0]), float(pts[0][1])), (w * .6, w * .6), 0.)), cuts.get(f'path {j}')))
        if len(h) > 1 and h[1]:
            p['plain'] = 1
        if len(h) > 2:       # lift off the floor
            p['z'] = h[2]
        if len(h) > 3:       # its ridge over its eaves
            p['rise'] = h[3]
        if len(h) > 4:       # a house painted from a place of its own: its outline as drawn, brought to its foot
            x, y, up = h[4]
            p['eye'] = [*pt(x, y), up]
            f = 1 - ((p['h'] or 0) + (p.get('z') or 0)) / up
            p['pts'] = [[round(e + (v - e) * f, 3) for v, e in zip(q, p['eye'])] for q in p['pts']]
        paths.append(p)
    stairs = []
    for e in extra.get('stairs', []):
        q = dict(e)
        q['x'], q['y'] = pt(e['x'], e['y'])
        for key in ('w', 'l', 'r0', 'r1'):
            if key in q:
                q[key] = round(q[key] * px, 3)
        # where the picture shows it, if it stands elsewhere, and the colour of its sides
        d = q.pop('drawn', None) or [e[key] for key in ('x', 'y', 'w', 'l') if key in e] + ([e['r1']] * 2 if 'r1' in e else [])
        if d[:2] != [e['x'], e['y']]:
            q['pic'] = [*pt(*d[:2]), round(d[2] * px, 3), round(d[3] * px, 3)]
        if q['kind'] != 'arc':
            box = cv2.boxPoints(((float(d[0]), float(d[1])), (d[2] * .8, d[3] * .8), float(q.get('rot', 0))))
            m = np.zeros(pic.shape[:2], np.uint8)
            cv2.fillPoly(m, [np.round(on_pic(np.asarray(box))).astype(np.int32)], 1)
            if not m.any() or (pic[m > 0].max(axis=1) > 6).mean() < .5:
                q['out'] = 1       # not on this floor's picture: outside, on the street's
            elif 'color' not in q:
                q['color'] = tint(box)
        stairs.append(q)
    return dict(items=items, paths=paths, stairs=stairs)


def white_walls(img, alpha=None):
    mn, mx = img.min(-1).astype(int), img.max(-1).astype(int)
    w = ((mn > 215) & (mx - mn < 30))
    return (w if alpha is None else w & (alpha > 200)).astype(np.float32)


def label_points(data_map, layer_dir, floor_name_to_n, src, sure=0.7):
    """Callout spots of the app's floor images, in this model's pixel grid. The
    app's image is found on the floor art by its white walls (R6Calls redraws
    maps now and then, so the two can differ in crop, scale and photo)."""
    f0 = [f for f in data_map['floors'] if f['name'] in floor_name_to_n and 'game' in f]
    Q, pad, fits = 4, 130, []
    for f in f0:
        g = f['game']
        im = cv2.imread(os.path.join(src, g['image']))
        pic = rgba(os.path.join(layer_dir, f"f{floor_name_to_n[f['name']]}-pic.png"))
        A = cv2.resize(white_walls(pic[..., :3], pic[..., 3]), None, fx=1 / Q, fy=1 / Q, interpolation=cv2.INTER_AREA)
        A = cv2.GaussianBlur(cv2.copyMakeBorder(A, pad, pad, pad, pad, cv2.BORDER_CONSTANT), (0, 0), 1.2)
        W = white_walls(im)
        base = PX / 2.8346 * (g['crop'][2] - g['crop'][0]) / g['w'] / Q    # layer px per app-image px
        best = (-1,)
        def look(zs):
            nonlocal best
            for z in zs:
                t = cv2.resize(W, None, fx=base * z, fy=base * z, interpolation=cv2.INTER_AREA)
                h, w = t.shape
                y0, x0 = h // 8, w // 8
                t = cv2.GaussianBlur(t[y0:h - y0, x0:w - x0], (0, 0), 1.2)
                if t.shape[0] > A.shape[0] or t.shape[1] > A.shape[1]:
                    continue
                r = cv2.matchTemplate(A, t, cv2.TM_CCOEFF_NORMED)
                # blank background scores as a perfect match; ask for about as much wall as the image has
                mass = cv2.boxFilter(A, -1, t.shape[::-1], anchor=(0, 0), borderType=cv2.BORDER_CONSTANT)[:r.shape[0], :r.shape[1]]
                r[mass < 0.5 * t.mean()] = -1
                _, v, _, (x, y) = cv2.minMaxLoc(np.nan_to_num(r, nan=-1, posinf=-1))
                if v > best[0]:
                    best = (v, z, x - x0 - pad, y - y0 - pad)
        look([1.0])
        if best[0] < 0.6:
            look(np.arange(0.7, 1.4, 0.02))
            look(best[1] + np.arange(-0.015, 0.016, 0.005))
        fits.append((best, base))
    best_fit = max(fits, key=lambda q: q[0][0])    # floors share one frame
    (v, z, x, y), base = best_fit
    print(f"{data_map['id']} labels: wall match {v:.2f} at scale {z:.3f}; all " + ' '.join(f'{q[0][0]:.2f}@{q[0][1]:.2f}' for q in fits))
    out = {}
    for f, ((v1, z1, x1, y1), base1) in zip(f0, fits):
        g = f['game']
        if FACES and v1 > sure:         # its own place, where that is certain
            z, x, y, base = z1, x1, y1, base1
        else:
            (_, z, x, y), base = best_fit
        out[floor_name_to_n[f['name']]] = [
            dict(name=c['name'], room=bool(c.get('room')), x=(x + c['gx'] * g['w'] * base * z) * Q, y=(y + c['gy'] * g['h'] * base * z) * Q)
            for c in f['callouts'] if 'gx' in c]
    return out


# a door symbol has two small ticks across its middle; a window's plain lines have none
def split_windows(walls, gaps, mn, a):
    """Lintel bands without door ticks are windows."""
    num, lab, st, _ = cv2.connectedComponentsWithStats(gaps, 8)
    win = np.zeros(num, bool)
    white = (a > 200) & (mn > 190)
    for i in range(1, num):
        x, y, w, h, area = st[i]
        if max(w, h) < 1.3 * min(w, h):
            continue
        # white pixels across the wall at each point along the gap: flat for a
        # window's lines, two narrow peaks where a door has its ticks
        box = white[max(y - 7, 0):y + h + 7, x:x + w] if w >= h else white[y:y + h, max(x - 7, 0):x + w + 7].T
        n = box.shape[1]
        prof = box[:, n // 8:n - n // 8].sum(0).astype(int)
        runs = np.diff(np.flatnonzero(np.diff(np.r_[0, (prof >= np.median(prof) + 3).astype(int), 0])))[::2]
        tick = int(((runs >= 3) & (runs <= 16)).sum())
        win[i] = tick == 0
    return win[lab].astype(np.uint8)


def slits(mk):
    """What is left open between two pieces of wall, soft wall, door or window, a line or two wide: no one can look through there."""
    solid = np.maximum.reduce([(mk[q] > 0).astype(np.uint8) for q in ('walls', 'facade', 'soft', 'doors', 'windows') if q in mk])
    gap = cv2.morphologyEx(solid, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)) & (1 - solid)
    num, lab, stat, _ = cv2.connectedComponentsWithStats(gap, connectivity=8)
    return (np.maximum(stat[:, 2], stat[:, 3]) > 4)[lab].astype(np.uint8) & gap


def square(mk):
    """Doors and windows are oblongs: where the wall's end reaches into one as a little point, or stands back in one corner, it is cut flush."""
    mk = dict(mk)
    for key in ('doors', 'windows'):
        mk[key] = cv2.morphologyEx(mk[key].astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))       # without whiskers along the wall
        num, lab, stat, _ = cv2.connectedComponentsWithStats(mk[key], connectivity=8)
        for i in range(1, num):
            x, y, w, h, area = stat[i]
            if min(w, h) < 5 and max(w, h) > 15:            # a sliver along a wall or a window
                mk[key] = mk[key] & (lab != i)
                continue
            if min(w, h) > 60 or area < 30 or len(next(iter(polys(lab[y:y + h, x:x + w] == i)), [[0] * 4])[0]) == 4:
                continue
            box = np.zeros(mk[key].shape, np.uint8)
            if area > .82 * w * h:
                box[y:y + h, x:x + w] = 1
            else:
                rect = cv2.minAreaRect(np.argwhere(lab == i)[:, ::-1].astype(np.float32))
                if area < .82 * (rect[1][0] + 1) * (rect[1][1] + 1):
                    continue                                # two in one, or round a corner
                cv2.fillPoly(box, [np.round(cv2.boxPoints(rect)).astype(np.int32)], 1)
            box &= 1 - np.maximum.reduce([mk[q] for q in ('soft', 'doors', 'windows') if q in mk]) | (lab == i)
            mk[key] = mk[key] | box
            for q in ('walls', 'facade'):
                if q in mk:
                    mk[q] = mk[q] & (1 - box)
    return mk


def meet(fl, reach=.16):
    """Doors and windows end exactly where the walls beside them end: the pictures give both to a pixel or two."""
    ends = [(r[i - 1], r[i]) for key in ('walls', 'facade') for poly in fl.get(key) or [] for r in poly for i in range(len(r)) if math.dist(r[i - 1], r[i]) < 1.2]
    for r in (poly[0] for key in ('doors', 'windows') for poly in fl.get(key) or [] if len(poly[0]) == 4):
        across = math.dist(r[0], r[1]) + math.dist(r[2], r[3]) < math.dist(r[1], r[2]) + math.dist(r[3], r[0])
        for i in (0, 2) if across else (1, 3):
            p, q = r[i], r[(i + 1) % 4]
            far, v, u = min(((max(math.dist(p, v), math.dist(q, u)), v, u) for u, v in ends), default=(9, p, q))
            if far < reach and math.dist(u, v) > .05:
                r[i], r[(i + 1) % 4] = list(v), list(u)
                for j, o in ((i, r[(i + 3) % 4]), ((i + 1) % 4, r[(i + 2) % 4])):    # 6 mm into the wall: where two only touch, light shines through
                    l = math.dist(r[j], o) or 1
                    r[j] = [round(a + (a - b) / l * .006, 3) for a, b in zip(r[j], o)]
            else:                                          # no such end: on until it touches what stands there
                o, l = r[(i + 3) % 4], math.dist(p, r[(i + 3) % 4]) or 1
                rest = unary_union([Polygon(w[0], w[1:]).buffer(0) for key in ('walls', 'facade', 'soft', 'doors', 'windows', 'headers') for w in fl.get(key) or [] if w[0] is not r])
                for step in np.arange(0, .4, .01):
                    dx, dy = ((a - b) / l * step for a, b in zip(p, o))
                    if rest.buffer(.003).contains(LineString([(p[0] + dx, p[1] + dy), (q[0] + dx, q[1] + dy)]).centroid):
                        r[i], r[(i + 1) % 4] = [round(p[0] + dx, 3), round(p[1] + dy, 3)], [round(q[0] + dx, 3), round(q[1] + dy, 3)]
                        break


def close(fl):
    """Slits of a few centimetres that the smoothing of the outlines leaves beside a soft wall, a door or a window: its side moves up to the wall."""
    solid = unary_union([Polygon(p[0], p[1:]).buffer(0) for key in ('walls', 'facade', 'soft', 'doors', 'windows') for p in fl.get(key) or []])
    if solid.is_empty:
        return
    gaps = solid.buffer(.045, join_style=2).buffer(-.045, join_style=2).difference(solid.buffer(.002))
    for g in getattr(gaps, 'geoms', [gaps]):
        if g.is_empty or g.length < .3 or g.area < .0015:
            continue
        near = []
        for r in (p[0] for key in ('soft', 'windows', 'doors') for p in fl.get(key) or [] if len(p[0]) == 4):
            q = Polygon(r)
            for i in range(4):
                side = LineString([r[i], r[(i + 1) % 4]])
                on = side.buffer(.012, cap_style=2).intersection(g).area
                if on > 0 and q.distance(g) < .01 and side.buffer(.012, cap_style=2).intersection(g.boundary).length > .25 * g.length:
                    near.append((on, i, r))
        if near:
            _, i, r = max(near, key=lambda v: v[0])
            a, b, c = np.array(r[i]), np.array(r[(i + 1) % 4]), np.mean(r, 0)
            n = np.array([b[1] - a[1], a[0] - b[0]]) / (math.dist(a, b) or 1)
            n = n if (a - c) @ n > 0 else -n
            by = min(max((np.array(v) - a) @ n for v in g.exterior.coords) + .006, .08)
            r[i], r[(i + 1) % 4] = (np.round(v + n * by, 3).tolist() for v in (a, b))


def pin(fl):
    """A flat box in mid-air that nothing carries hangs on the wall behind it: closes the gap (up to 0.3 m) that the estimate
    of its height has left. What hangs higher than 1.8 m gets a bracket or rods in the viewer."""
    wall = unary_union([Polygon(p[0], p[1:]).buffer(0) for key in ('walls', 'soft', 'facade', 'windows') for p in fl.get(key, [])])
    if wall.is_empty:
        return []
    items = fl['props'].get('items', [])
    area = lambda it: rotate(box_(it[1] - it[3] / 2, it[2] - it[4] / 2, it[1] + it[3] / 2, it[2] + it[4] / 2), -(it[5] or 0))
    lift = lambda it: (it[9] or 0) if len(it) > 9 else 0
    high = lambda it: tilt.top_of(it[0], it[7] if len(it) > 7 else None, lift(it))
    solid = [(area(it), lift(it), high(it), it) for it in items]
    solid += [(LineString(p['pts']).buffer(max(p.get('w') or 0, .05) / 2), 0, 9, None) for p in fl['props'].get('paths', []) if len(p['pts']) > 1 and len(p['pts'][0]) == 2]
    done = []
    for g, lo, hi, it in solid:
        if it is None or it[0] != 'box' or not .3 <= lo < 1.8 or min(it[3:5]) > .4 or max(it[3:5]) < .25:
            continue
        if any(o is not it and a - .1 < lo < b + .12 and g.distance(q) < .05 for q, a, b, o in solid):
            continue                                        # stands on something, or is part of it
        t = np.radians(-(it[5] or 0)) + (0 if it[3] < it[4] else np.pi / 2)
        best = None
        for u in ((np.cos(t), np.sin(t)), (-np.cos(t), -np.sin(t))):
            for d in np.arange(.02, .31, .01):
                if translate(g, u[0] * d, u[1] * d).intersection(wall).area > .5 * max(it[3:5]) * .01:
                    best = min(best or (9,), (d - .01, *u))
                    break
        if best and best[0] > .03:
            it[1], it[2] = round(it[1] + best[1] * best[0], 3), round(it[2] + best[2] * best[0], 3)
            done.append((it[0], round(best[0], 2)))
    return done


def signs(model, fl, pic):
    """How the drawing marks each door and window on top of its wall, for a floor seen from above: [x, y, degrees, length,
    thickness, dark slots along it as [offset, width], ticks across a door as places along it], in metres."""
    px, out = tilt.on_art(model, fl), []
    white = lambda q: cv2.remap(pic, *np.float32(px(q)).transpose(2, 0, 1), cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    runs = lambda on: np.flatnonzero(np.diff(np.r_[0, on.astype(int), 0])).reshape(-1, 2)
    for key in ('doors', 'windows'):
        for ring, *_ in fl.get(key, []):
            (x, y), (w, t), deg = cv2.minAreaRect(np.float32(ring))
            if t > w:
                w, t, deg = t, w, deg + 90
            new, was = (x, y, w, t), min((o for o in fl.get('set') or [] if o[0] == key), key=lambda o: math.dist(o[5], (x, y)), default=None)
            if key == 'doors' and any(math.hypot(q[0] - x, q[1] - y) < .3 for q in fl.get('arch', []) + fl.get('low', [])):
                continue
            if was and math.dist(was[5], (x, y)) < .03 and abs(was[2][0] * math.cos(math.radians(deg)) + was[2][1] * math.sin(math.radians(deg))) < .7:
                w, t, deg = t, w, deg + 90                     # deeper than wide
                new = (x, y, w, t)
            c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
            if was and math.dist(was[5], (x, y)) < .03:         # look where it is drawn, not where it really is
                (x, y), w, t = was[1], was[3], was[4]
            at = lambda u, v: np.stack([x + u * c - v * s, y + u * s + v * c], -1)
            u, v = np.arange(-w * .3, w * .3, .02), np.arange(-t / 2, t / 2, .01)
            dark = (white(at(*np.meshgrid(u, v))) < 205).mean(1) > .6
            slots = [[round(float(v[i] + v[j - 1]) / 2, 3), round((j - i) * .01, 3)] for i, j in runs(dark) if j - i > 2 and i and j < len(v)]
            if key == 'windows' and not slots and any(math.hypot(q[0] - x, q[1] - y) < .3 for q in fl.get('fixed', [])):
                continue                                # the drawing shows plain wall over it
            ticks = []
            if key == 'doors':
                u = np.arange(-w * .45, w * .45, .01)
                lit = [(white(at(*np.meshgrid(u, d * (t / 2 + np.arange(.05, .09, .01))))) > 215).mean(0) > .5 for d in (-1, 1)]
                for i, j in runs(lit[0] | lit[1]):
                    if 5 <= j - i <= 32 and i and j < len(u):
                        ticks.append(round(float(u[i] + u[j - 1]) / 2, 2))
                ticks = ticks or ([0] if w < 1.6 else [round(-w * .12, 2), round(w * .12, 2)])
            slots, (x, y, w1, t1) = slots or [[0, float(t) * .32]], new
            out.append([round(float(x), 3), round(float(y), 3), round(float(deg), 1), round(float(w1), 3), round(float(t1), 3), [[round(a * t1 / t, 3), round(b * t1 / t, 3)] for a, b in slots], [round(a * w1 / w, 2) for a in ticks[:3]]])
    return out


def main(work, mid, svg=None, hd=False):
    folder, floors = r6calls.MAPS[mid]
    svg = svg or os.path.join(work, 'svg', mid + '.svg')
    if not os.path.exists(svg):
        os.makedirs(os.path.dirname(svg), exist_ok=True)
        urllib.request.urlretrieve(f'https://www.r6calls.com/img/maps/{mid}.svg', svg)
    root = etree.parse(svg, etree.XMLParser(huge_tree=True)).getroot()
    pics = r6calls.floor_pics(root)
    ns = sorted(n for n in pics if pics[n][0] is not None)  # includes the roof
    box = frame(root, ns)
    pf = os.path.join(HERE, 'props', mid + '.json')
    props = json.load(open(pf)) if os.path.exists(pf) else {}
    extras = props.get('floors', {})
    real = exact.load(HERE, mid)
    gf = os.path.join(HERE, 'props', 'ground', mid + '.json')
    if os.path.exists(gf) and 'street' in extras:            # the ground as measured
        extras['street'].setdefault('hills', {'rest': 0, 'points': []})['measured'] = json.load(open(gf))
    global M, DM, ALPHA, FACADE, LINTEL, TRIM, THIN, FACES
    M = props.get('metres_per_px', M)      # the floor art's zoom differs between maps
    DM = props.get('drawn_per_px', M)
    ALPHA, FACADE = props.get('alpha', ALPHA), props.get('facade', FACADE)
    LINTEL, TRIM = props.get('lintel', LINTEL), props.get('facade_trim', TRIM)
    THIN, FACES = props.get('thin_walls', THIN), props.get('faces', FACES)
    layer_dir = os.path.join(work, 'layers', mid)
    pic_dir = os.path.join(work, 'layers-hd', mid) if hd else layer_dir
    out_dir = os.path.join(work, 'model-hd' if hd else 'model', folder)
    os.makedirs(out_dir, exist_ok=True)
    render(svg, layer_dir, box, ns)
    if hd:
        render(svg, pic_dir, box, ns, HD, ['pic'])

    H = round(box[3] * PX)
    names = {name: r6calls.FLOOR_NUMBER[name] for name in floors}
    data = json.load(open(os.path.join(os.path.dirname(os.path.dirname(HERE)), 'src', 'callouts.json')))
    dmap = next((m for m in data['maps'] if folder.startswith(m['id'])), None)
    labels = label_points(dmap, layer_dir, names, os.path.join(os.path.dirname(os.path.dirname(HERE)), 'src'), props.get('label_match', 0.7)) if dmap else {}
    model = dict(map=folder, name=dmap['name'] if dmap else folder, metres_per_px=M, storey=props.get('storey', 3.4),
                 size=[round(box[2] * PX * M, 3), round(H * M, 3)], floors=[])
    if real:
        model['real'] = 1                                             # walls and openings where the replays have them
    for key in ('style', 'light'):
        if key in props:
            model[key] = props[key]
    top = model['storey'] - 0.35                                      # wall height in viewer.html
    leans = {n: tilt.Lean(*extras[str(n)]['lean'], top, extras[str(n)].get('upright', ())) for n in ns if 'lean' in extras.get(str(n), {})}
    # "split": parts of a floor that lie lower are built as floors of their own (1.9, 1.8, ... for the 2F's) and then joined
    # "heights": how high each floor really lies over 1F, for the storeys of a building differ
    rise = {int(n): z for n, z in props.get('heights', {}).items()}
    lies = lambda n: rise.get(n, (n - 1) * model['storey'] - (props.get('sunk', 0) if n < 1 else 0))
    if rise:
        model['heights'] = rise
    parts, storeys = {}, {n: lies(n + 1) - lies(n) for n in ns if n + 1 in ns}
    for n in ns:
        for i, p in enumerate(extras.get(str(n), {}).get('split', []), 1):
            q = round(n - i / 10, 1)
            parts[q], storeys[q] = p, storeys.get(n, model['storey']) - p['z'] - p.get('less', 0)      # "less": a ceiling that much lower
            extras[str(q)] = split_off(extras[str(n)], p['pts'], leans.get(n))
            if n in leans:                                   # their floor is farther from the camera, their walls are taller
                c, *F = extras[str(n)]['lean']
                extras[str(q)]['lean'] = [(top - p['z']) / (top / c - p['z']), *F]
                leans[q] = tilt.Lean(*extras[str(q)]['lean'], top - p['z'], extras[str(n)].get('upright', ()))
    base = lambda n: int(np.ceil(n))
    masks, fits = {}, {n: tilt.settle(extras.get(str(n), {}).get('fit', [1.0, 0, 0]), leans.get(n), leans.get(1)) for n in [*ns, *parts]}
    for n in leans:
        leans[n].join(fits[n])
    def cut_floor(n):
        extra, own, n = extras.get(str(n), {}), n, base(n)
        mk = floor_masks(layer_dir, n)
        auto = n - 1 in ns and n >= 2 and 'void_polys' not in extra and 'slab_polys' not in extra
        void = void_mask(layer_dir, n, n - 1) if auto else None
        masks[own] = finish(layer_dir, n, mk, void, n >= 2, n not in names.values(), extra, leans.get(own))
    def covered(n):
        """What is built above floor n, in floor n's own picture."""
        k, fx, fy = fits[n]
        c = np.zeros_like(masks[n]['slab'])
        for m in masks:
            if base(m) > base(n) and m not in parts:
                k2, fx2, fy2 = fits[m]
                A = np.float32([[k2 / k, 0, (fx2 - fx) / k], [0, k2 / k, (fy2 - fy) / k]])
                c |= cv2.warpAffine(masks[m]['cover'], A, c.shape[::-1], flags=cv2.INTER_NEAREST)
        return c
    def build_floor(n):
        mk = {key: m for key, m in masks[n].items() if key not in ('cover', 'drawn', 'swept', 'through', 'ticks', 'trim', 'own', 'core', 'core_now', 'whole')}
        is_roof, own, solids = base(n) not in names.values(), masks[n].get('own'), masks[n]
        extra, pairs = extras.get(str(n), {}), None
        if own is not None:
            wide = own if n == base(n) else cv2.dilate(own, np.ones((7, 7), np.uint8))        # a part's walls lie a pixel or two off the whole floor's
            mk = {key: m & (wide if key in ('walls', 'soft') else own) if key != 'under' else m for key, m in mk.items()}
        if n in leans:
            extra, pairs = tilt.stand(extra, leans[n], masks[n], storeys.get(n, model['storey']))
            if base(n) + 1 in masks:
                (k1, x1, y1), (k2, x2, y2), up = fits[n], fits[base(n) + 1], masks[base(n) + 1]['slab']
                def above(p):
                    q = np.round((p * k1 + [x1 - x2, y1 - y2]) / k2).astype(int)
                    return up[np.clip(q[:, 1], 0, up.shape[0] - 1), np.clip(q[:, 0], 0, up.shape[1] - 1)] > 0
                for s in extra.get('stairs', []):
                    if s['kind'] == 'flight' and s['to'] == 1:
                        t = tilt.arrive(s, above)
                        print(f"{folder} floor {n}: stairs at {s['x']:.0f},{s['y']:.0f} " + ('end nowhere near the edge above' if t is None else f'moved {t:.0f} px to the edge above'))
        # "fit": [scale, dx, dy]: on some maps higher floors are painted larger, as seen from one camera
        # above; this brings the floor into 1F's frame: x * scale + dx, y * scale + dy
        k, fx, fy = fits[n]
        fit = lambda x, y: (x * k + fx, y * k + fy)
        def to_m(ring):
            return [[round(x * M, 3), round((H - y) * M, 3)] for x, y in (fit(*q) for q in ring)]  # y up = north
        tag = str(n).replace('.', '_')
        tex = f'floor{tag}.webp'
        cloths = [dict(c) for c in extra.get('cloths', [])]
        high = [p for p in extras.get(str(n), {}).get('paths', []) if p[0] == 'lowwall' and len(p) > 3 and (p[3] or 0) >= 2.5]
        if high and 'ticks' in masks[n]:
            tall = masks[n]['tall'] = np.zeros(masks[n]['slab'].shape, np.uint8)
            for p in high:
                cv2.polylines(tall, [np.int32(np.round(p[2]))], False, 1, int(p[1]) + 12)
        bb = texture(pic_dir, base(n), os.path.join(out_dir, tex), masks[n] if own is None else dict(masks[n], slab=mk['slab']), 'slab_polys' in extra, hd, cloths, extra.get('paint', []), pairs or [(i[1:6] if len(i) > 5 else [*i[1:5], 0], i[1:6] if len(i) > 5 else [*i[1:5], 0], 1, tilt.hung(i) if tilt.off(i) else i[0] in tilt.ROUND) for i in extra.get('items', [])], leans.get(n), extras.get(str(n), {}), own, kept := {})
        bb = [*fit(bb[0], bb[1]), *fit(bb[2], bb[3])]
        fl = dict(n=n, name=next((k for k, v in names.items() if v == base(n)), 'Roof'),
                  texture=tex, tex_rect=[bb[0] * M, (H - bb[3]) * M, (bb[2] - bb[0]) * M, (bb[3] - bb[1]) * M])
        low = None if is_roof else beneath.patches(*kept['art'], masks[n] if own is None else dict(masks[n], slab=mk['slab']), extra, M * k, extra.get('lean'))
        if low:              # clean floor under tables and chairs
            fl['clean'] = dict(texture=f'clean{tag}.webp', q=[[*to_m([q[:2]])[0], round(q[2] * M * k, 3), round(q[3] * M * k, 3), *q[4:]] for q in low[1]])
            save_webp(Image.fromarray(low[0], 'RGBA'), os.path.join(out_dir, fl['clean']['texture']), quality=78, method=6)
        if cloths:           # outline, the same outline in the picture, heights of the four corners
            fl['cloths'] = [dict(pts=to_m(c['pts']), uv=to_m(c['uv']), h=c['h'], sag=c.get('sag', 0.3), **({'ropes': [[i, *to_m([(x, y)])[0], z] for i, x, y, z in c['ropes']]} if 'ropes' in c else {})) for c in cloths]
        if fits[n] != [1, 0, 0]:
            fl['fit'] = [round(v, 5) for v in fits[n]]
        if n in leans:
            fl.update({q: extra[q] for q in ('lean', 'upright') if q in extra})      # for the tools that compare it with the art
        if is_roof and 'raise' in extra:
            fl['raise'] = extra['raise'][0]
        outside = FACES and not is_roof and (base(n) >= 1 or 'hills' in extras.get('street', {}))    # a Basement on a slope shows
        air = open_air(solids, covered(n)) if outside else None
        inner = {}
        if not is_roof:                      # blocks closed off for good are drawn as solid wall: their tops get a field inside the outline
            ring = lambda r: np.ones((int(r / DM / k) * 2 + 1,) * 2, np.uint8)
            closed = polys(cv2.dilate(cv2.erode(mk['walls'], ring(.62)), ring(.42)), min_area=1.2 / (DM / k) ** 2)
            if closed:
                fl['closed'] = [[to_m(r) for r in p] for p in closed]
        if not is_roof:                      # an outline runs through its outermost pixels: without this every door, window and
            mk = square(mk)
            near = lambda key, r, *into: cv2.dilate(mk[key], np.ones((r, r), np.uint8)) & np.maximum.reduce([mk[q] for q in into if q in mk])   # soft wall
            mk = {**mk, 'walls': mk['walls'] | near('walls', 5, 'doors', 'windows') | near('walls', 3, 'soft', 'headers', 'walls'),            # leaves a slit
                  'doors': mk['doors'] | near('doors', 3, 'soft', 'windows'), 'windows': mk['windows'] | near('windows', 3, 'soft')}
            mk['walls'] = mk['walls'] | slits(mk)
        for key, mask in mk.items():
            if key == 'slab':                    # no whiskers a single line wide
                mask = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
            shapes = polys(mask, min_area=200 if key in ('slab', 'softfloor') else 30, clean=key not in ('softfloor',), edge=key in ('walls', 'facade', 'soft', 'windows', 'doors', 'headers'))
            if key in ('doors', 'windows'):
                shapes = [oblong(p) for p in shapes]
            if outside and key in ('walls', 'windows', 'doors', 'soft', 'headers') and shapes:
                sides = [[face_sides(r, i > 0, *air) for i, r in enumerate(p)] for p in shapes]
                shapes = [[pts for pts, _ in p] for p in sides]
                fl.setdefault('out', {})[key] = [[s for _, s in p] for p in sides]
            fl[key] = [[to_m(r) for r in p] for p in shapes]
            if key in ('walls', 'windows', 'doors', 'soft', 'headers') and shapes:
                inner[key] = shapes
        if inner:
            art = np.asarray(Image.open(os.path.join(pic_dir, f'f{base(n)}-pic.png')).convert('RGBA'))
            fl['glow'] = skins.glow(leans[n].move(art, art.shape[0] // mk['slab'].shape[0]) if n in leans else art, art.shape[0] // mk['slab'].shape[0], inner, fl.get('out', {}), masks[n], M * k)
        if n in leans and inner:
            sheet, skin = skins.straighten(art, art.shape[0] // mk['slab'].shape[0], leans[n], inner, fl.get('out', {}), masks[n], M * k)
            if skin:
                fl['skin'] = dict(texture=f'walls{tag}.webp', **skin)
                save_webp(Image.fromarray(sheet), os.path.join(out_dir, fl['skin']['texture']), quality=80, method=6)
        fl['props'] = furniture(rgba(os.path.join(layer_dir, f'f{base(n)}-pic.png'))[..., :3], extra, H, fit, k, drawn=[p[0] for p in pairs] if pairs else None, lean=leans.get(n) if pairs else None)
        if kept.get('gamma', 1) < 1:                       # the sides of things are as bright as their tops
            for it in fl['props']['items']:
                if len(it) < 9 or not it[8]:
                    it[6] = [int(round(255 * ((v / 255 + .012) / 1.012) ** kept['gamma'])) for v in it[6]]
        hold(fl)
        meet(fl)
        close(fl)
        true = (real or {}).get('floors', {}).get(str(base(n)))
        if true and not is_roof:
            opened, faces = exact.apply(fl, true, f'{folder} floor {n}', [to_m(p['pts']) for q, p in parts.items() if base(q) == base(n)])
            exact.things(fl['props']['items'], faces, true.get('drift'), true.get('objects', []))
            exact.flights(fl['props'].get('stairs', []), true.get('flights', []))
            if true.get('drift'):
                exact.painting(fl, true['drift'], faces)
            for key, into, usual in (('doors', 'low', 4), ('windows', 'sash', 4)):       # heights of their own: [head] or [sill, head]
                for o in true.get(key, []):
                    if len(o) > usual and any(math.dist(np.mean(p[0][:4], 0), o[:2]) < .06 for p in fl.get(key, [])):
                        fl.setdefault(into, []).append([*o[:2], *o[4:]])
            fl['set'], fl['faces'] = opened, faces                # both taken out again before the model is written
        over = [([[x * M, (H - y) * M] for x, y in p['pts']], p['z']) for q, p in parts.items() if base(q) == base(n) + 1 and p['z'] < -.3] if not is_roof else []
        if not is_roof and base(n) + 1 in fits:                    # and under a sunken place in it
            k2, x2, y2 = fits[base(n) + 1]
            over += [([[(x * k2 + x2) * M, (H - y * k2 - y2) * M] for x, y in lv['pts']], lv['z']) for lv in extras.get(str(base(n) + 1), {}).get('levels', []) if lv['z'] < -.3 and 'slope' not in lv]
        if over:
            exact.lowered(fl, over)
        for key in ('low', 'arch', 'fixed', 'sash'):               # an opening lower than a door, such as a hearth one looks through; one without a door in it; a window nobody gets through
            mids = [[(min(v) + max(v)) / 2 for v in zip(*p[0])] for p in fl['windows' if key in ('fixed', 'sash') else 'doors']]
            for x, y, *h in extra.get(key, []):
                x, y = fit(*(leans[n].foot((x, y)) if key == 'sash' and n in leans else leans[n].move_point(x, y) if n in leans else (x, y)))
                near = min(mids, key=lambda c: np.hypot(c[0] - x * M, c[1] - (H - y) * M))
                if np.hypot(near[0] - x * M, near[1] - (H - y) * M) > 1:
                    if not any(base(q) == base(n) for q in parts):
                        print(f'  !! {folder} floor {n}: no opening at the {key} place {x:.0f},{y:.0f}')
                    continue
                fl[key] = [q for q in fl.get(key, []) if math.dist(q[:2], near) > .05] + [[*(round(v, 3) for v in near), *h]]      # one given by hand goes first
        fl['labels'] = [dict(name=p['name'], room=p['room'], x=round(x * M, 2), y=round((H - y) * M, 2))
                        for p in labels.get(base(n), []) if own is None or part_at(p['x'], p['y'], base(n)) == n for x, y in [fit(*(leans[n].move_point(p['x'], p['y']) if n in leans else (p['x'], p['y'])))]]
        print(f"{folder} floor {n}: " + ', '.join(f"{k} {len(fl[k])}" for k in mk) + f", labels {len(fl['labels'])}")
        return fl

    def part_at(x, y, n):
        """The part of floor n at a point of its picture."""
        return min((q for q, p in parts.items() if base(q) == n and Polygon(p['pts']).buffer(0).contains(Point(x, y))), key=lambda q: parts[q]['z'], default=n)

    with ThreadPoolExecutor(2 if hd else None) as ex:   # OpenCV and numpy release the GIL
        used = [n for n in ns if not extras.get(str(n), {}).get('skip')]
        list(ex.map(cut_floor, [*used, *parts]))
        for n in sorted({base(q) for q in parts}):
            share_out(masks, fits, n, {q: p for q, p in parts.items() if base(q) == n})
        model['floors'] = list(ex.map(build_floor, used))
        for fl in ex.map(build_floor, parts):
            whole = next(f for f in model['floors'] if f['n'] == base(fl['n']))
            whole.setdefault('parts', []).append(dict(fl, dz=parts[fl['n']]['z'], storey=round(storeys[fl['n']], 3)))
    for fl in model['floors']:
        if 'parts' in fl:                                  # where the ground outside ends
            fl['outer'] = [[[round(x, 3), round(y, 3)] for x, y in list(g.exterior.coords)[:-1]] for u in [unary_union([Polygon(p[0]).buffer(.03, join_style=2) for f in (fl, *fl['parts']) for p in f['slab']]).buffer(-.03, join_style=2)] for g in getattr(u, 'geoms', [u])]
            edges_open(fl, fl['parts'])
    if props.get('sunk'):                                  # the Basement lies that much deeper than a storey
        model['sunk'] = props['sunk']
    art, marks = drawing(svg, layer_dir)
    whole = marks['bg']['pic']
    around = extras.get('street', {}).get('items', [])
    trees = [i for i, t in enumerate(around) if t[0] == 'palm' or t[0] == 'tree' and not (len(t) > 7 and t[7])]
    crowned = [(t[0], *(t[9] if len(t) > 9 else t[1:3]), *t[3:5], t[1:3] if len(t) > 9 else None) for t in (around[i] for i in trees)]
    for i in trees:
        del around[i][9:]
    cars = [i for i, t in enumerate(around) if t[0] in ('car', 'estate', 'pickup', 'van', 'swat', *HAUL)]
    kept, shots = [], []           # houses with a picture of their own: the fourth figure of their camera is 1
    for i, t in enumerate(around):
        if t[0] == 'house' and len(t) > 9 and t[9] and len(t[9]) > 3 and (own := t[9].pop()):
            foot, eye = cv2.boxPoints(((float(t[1]), float(t[2])), (float(t[3]), float(t[4])), float(t[5] or 0))), np.array(t[9][:2], float)
            kept.append(i); shots.append((foot, eye + (foot - eye) * t[9][2] / (t[9][2] - t[6] - (t[8] if len(t) > 8 and t[8] else 0)), own < 2))
    leaning, lifted_at = leaning_tops(extras.get('street', {}))
    def drawn_car(t):                      # a vehicle's middle as painted: its roof leans out
        if not extras['street'].get('tops'):
            return t[1:3]
        (x, y, up), h = extras['street']['camera'], t[6] if len(t) > 6 and t[6] and t[6] > 2 else dict(car=1.4, estate=1.45, pickup=1.6, van=2.1, swat=2.5).get(t[0], 2.6)
        return [x + (t[1] - x) * up / (up - h), y + (t[2] - y) * up / (up - h)]
    if leaning:
        extras['street']['blank'] = [*extras['street'].get('blank', []), *leaning]
    bg, bg_box, far, (sheet, crowns, frames, tints, cuts, painted) = street_picture(art, whole, box, pic_dir, masks[1], hd, *(extras.get('street', {}).get(k, []) for k in ('art', 'blank')), crowned, [(*drawn_car(t), *t[3:5], (t[5] if len(t) > 5 else 0) or 0, t[0] not in HAUL and len(t) > 6 and t[6], not (len(t) > 7 and t[7])) for t in (around[i] for i in cars)],
                                                                  extras.get('street', {}).get('clone', []), shots, extras.get('street', {}).get('lens', (0.5, 1.7)),
                                                                  [(*t[1:5], (t[5] if len(t) > 5 else 0) or 0) for i, t in enumerate(around) if i not in cars and i not in lifted_at and t[0] not in hills.GROWS and not (len(t) > 7 and t[7]) and not (len(t) > 8 and (t[8] or 0) > 2.2)],
                                                                  extras.get('street', {}).get('behind', []))
    for t, tint in zip((around[i] for i in trees if around[i][0] == 'palm'), tints):      # palms in the colour they are painted
        if tint and not (len(t) > 7 and t[7]):
            t += [0, None, None][len(t) - 5:]; t[7:8] = [tint]
    save_webp(far, os.path.join(out_dir, 'far.webp'), quality=74, method=6)
    metres = lambda b: [round(v * PX * M, 3) for v in (b[0] - box[0], box[1] + box[3] - b[1] - b[3], b[2], b[3])]
    model['ground'] = dict(texture='ground.webp', rect=metres(bg_box), far=dict(texture='far.webp', rect=metres(whole)))
    symbols(model, marks, box, H, fits, masks, layer_dir, extras, leans)
    for fl in model['floors']:                             # what hangs or stands in a lower part goes with it
        for p in fl.get('parts', []):
            area = unary_union([Polygon(q[0]).buffer(0) for q in p['slab']])
            for kind, got in fl.get('marks', {}).items():
                if kind != 'sites':
                    here = [area.contains(Point(m[0] + .5 * np.sin(np.radians(m[2])), m[1] + .5 * np.cos(np.radians(m[2])))) for m in got]
                    if any(here):
                        p.setdefault('marks', {})[kind] = [m for m, h in zip(got, here) if h]
                        got[:] = [m for m, h in zip(got, here) if not h]
    if 'street' in extras:             # vehicles, trees and walls around the building, on 1F's pixels
        s = bg.size[0] / bg_box[2]
        to_bg = lambda p: ((p / PX + np.array(box[:2])) - np.array(bg_box[:2])) * s
        around = tilt.stand(extras['street'], leans[1], masks[1], model['storey'], ground=True)[0] if 1 in leans else extras['street']
        sf = far.size[0] / whole[2]
        coarse = (np.asarray(far), lambda p: ((p / PX + np.array(box[:2])) - np.array(whole[:2])) * sf)
        below = unary_union([rotate(box_(t[1] - t[3] / 2, t[2] - t[4] / 2, t[1] + t[3] / 2, t[2] + t[4] / 2), t[5] if len(t) > 5 and t[5] else 0) for t in (around['items'][i] for i in cars)] or [Polygon()])
        over = {i: coarse for i, t in enumerate(around['items']) if len(t) > 8 and (t[8] or 0) > 2.2 and i not in cars and below.contains(Point(t[1], t[2]))}      # above a vehicle: nothing left of it on the ground
        car_at = {i: np.array(drawn_car(around['items'][i])) - around['items'][i][1:3] for i in cars}
        over |= {i: (coarse[0], lambda p, k=k, c=c: coarse[1](c + (p - c) * k)) for i, (c, k) in lifted_at.items()}
        model['street'] = furniture(np.asarray(bg), around, H, on_pic=to_bg, wide=coarse, cuts={**{i: (c, lambda p, lo=lo, f=f, d=car_at[i]: (p + d - lo) * f) for i, (c, lo, f) in zip(cars, cuts) if c is not None}, **over})
        ring = lambda q: q if len(q) != 3 or isinstance(q[0], list) else [[q[0] + q[2] * np.cos(a), q[1] + q[2] * np.sin(a)] for a in np.arange(20) * np.pi / 10]
        if sheet:                          # a tree's own picture, last in its item
            save_webp(sheet, os.path.join(out_dir, 'crowns.webp'), quality=80, method=6)
            model['street']['crowns'] = 'crowns.webp'
            for i, at in zip(trees, crowns):
                if at:
                    it = model['street']['items'][i]
                    it += [None, None, 0, None][len(it) - 7:] + [at]      # an item without a height of its own is one shorter
            for i, at, (lo, hi) in zip(cars, crowns[len(trees) + len(kept):], frames[len(kept):]):      # a vehicle's cut-out, and what it shows from its middle
                if at:
                    it = model['street']['items'][i]
                    it += [None, 0, 0, 0, None][len(it) - 7:]
                    it[9], it[11] = it[9] or 0, [*at, *(round(v, 3) for v in (lo[0] * M, -hi[1] * M, (hi[0] - lo[0]) * M, (hi[1] - lo[1]) * M))]
            for i, at, (lo, hi) in zip(kept, crowns[len(trees):], frames):
                model['street']['items'][i][11] += [*at, *(round(v, 3) for v in (lo[0] * M, (H - hi[1]) * M, (hi[0] - lo[0]) * M, (hi[1] - lo[1]) * M))]
        if extras['street'].get('open'):       # holes in the street: outlines, or circles [x, y, radius]
            model['ground']['open'] = [[[round(x * M, 3), round((H - y) * M, 3)] for x, y in ring(q)] for q in extras['street']['open']]
        if extras['street'].get('rim'):        # how wide the world fades into the haze at its edge, metres
            model['ground']['rim'] = extras['street']['rim']
        if extras['street'].get('camera'):     # where the street picture was taken from: x, y and height
            x, y, up = extras['street']['camera']
            model['ground']['camera'] = [round(x * M, 2), round((H - y) * M, 2), up]
            if extras['street'].get('tops'):
                model['ground']['tops'] = 1
            row = [it for it in model['street']['items'] if it[0] == 'house' and len(it) <= 11]
            for it, own in zip(row, houses.sides(row, model['ground']['camera'])):
                it += [None, None, 0, None, None][len(it) - 7:] + [own]
        if extras['street'].get('patch'):      # ground to take from beside it: outline or box, and how far away
            quad = lambda q: q if isinstance(q[0], list) else [[q[0], q[1]], [q[2], q[1]], [q[2], q[3]], [q[0], q[3]]]
            model['ground']['patches'] = [[[[round(x * M, 2), round((H - y) * M, 2)] for x, y in quad(q)], [round(dx * M, 2), round(-dy * M, 2)]] for q, (dx, dy) in extras['street']['patch']]
        row = [model['street']['items'][i] for i in kept]
        for it, own in zip(row, houses.sides(row, row[0][11][:3]) if row else []):
            it += [own]
        if extras['street'].get('blank') or shots or cars:      # what hangs over a cleaned place keeps its picture
            bands = [Polygon(q) if isinstance(q, np.ndarray) else box_(*q) if len(q) == 4 else LineString(q[1]).buffer(q[0] / 2, cap_style=2, join_style=2) for q in extras['street'].get('blank', [])] + [Polygon(np.vstack(q[:2])).convex_hull for q in shots if q[2]] + [rotate(box_(x - w_ / 2, y - l_ / 2, x + w_ / 2, y + l_ / 2), (r_ or 0)) for _, x, y, w_, l_, r_ in ((*t[:5], t[5] if len(t) > 5 else 0) for t in (extras['street']['items'][i] for i in cars))]
            model['ground']['cleaned'] = [[[round(x * M, 2), round((H - y) * M, 2)] for x, y in b.exterior.coords[:-1]] for b in bands]
    for fl in model['floors']:
        if fl.get('props'):
            pin(fl)
    for lo, hi in zip(model['floors'], model['floors'][1:]):
        if hi['n'] == lo['n'] + 1:
            moved = exact.flush((lo, *lo.get('parts', [])), (hi, *hi.get('parts', [])))
            if moved:
                print(f"{folder} floors {lo['n']} and {hi['n']}: {moved} outer walls brought into one plane")
    faces = {fl['n']: [f for g in (fl, *fl.get('parts', [])) for f in g.pop('faces', [])] for fl in model['floors']}
    for fl in model['floors']:
        for g in (fl, *fl.get('parts', [])):
            exact.slabs(g, faces[fl['n']] or faces.get(fl['n'] - 1, []))
            if g.get('plug') and faces[fl['n']]:       # the strip between two storeys lies over the walls where they stand now; blocks stay
                blocks = region(g['plug']).buffer(-.36, join_style=2).buffer(.38, join_style=2)
                now = unary_union([region(g.get(key, [])) for key in ('walls', 'soft', 'windows', 'doors')])
                g['plug'] = poly_rings((now | blocks) - region(g.get('slab', [])))
        turned = exact.faced((fl, *fl.get('parts', []))) if fl['n'] >= 1 and fl.get('out') else 0
        if turned:
            print(f"{folder} floor {fl['n']}: {turned} outer sides given the facade's finish")
    row = (real or {}).get('street') if model.get('street') else None      # the surroundings lie a little off as painted
    field, eye = row and stray.Stray(row['drift'], row.get('seam', 4), stray.still(model), model['ground']['far']['rect']), model['ground'].get('camera')
    if row:
        eye = eye and list(eye)
        stray.street(model, row, field)
    to_m = lambda x, y: (x * M, (H - y) * M)
    as_painted = field and (lambda x, y: tuple(float(v) for v in np.array(to_m(x, y)) + field.one(to_m(x, y))))
    if 'hills' in extras.get('street', {}):
        hills.apply(model, extras['street']['hills'], to_m, as_painted)
    bg = melt(bg, far, model['ground'] | ({'camera': eye} if eye else {}))
    if row:
        bg, far = (Image.fromarray(field.picture(np.asarray(img), part['rect'])) for img, part in ((bg, model['ground']), (far, model['ground']['far'])))
        painted = field.picture(painted, model['ground']['far']['rect'])
        save_webp(far, os.path.join(out_dir, 'far.webp'), quality=74, method=6)
    save_webp(bg, os.path.join(out_dir, 'ground.webp'), quality=80 if hd else 76, method=6)
    if model.get('street'):                    # the painted fronts of the houses, each laid flat
        row, (gx, gy, gw, gh) = [it for it in model['street']['items'] if it[0] == 'house'], model['ground']['far']['rect']
        near = lambda x, y: min(range(len(row)), key=lambda i: math.dist(row[i][1:3], (as_painted or to_m)(x, y)))
        panes = {(near(x, y), 'senw'.index(s)): rest for x, y, s, *rest in extras['street'].get('panes', [])}
        for n, j in panes:                     # a side described by hand is worn, though the painting shows little of it
            if len(row[n]) > 12 and row[n][12]:
                row[n][12] = [j if i == j else v for i, v in enumerate(row[n][12])]
        sheet, parts = houses.fronts(row, model['ground'].get('camera'), painted, [gx, gy + gh, painted.shape[1] / gw], panes)
        if sheet is not None:
            save_webp(Image.fromarray(sheet), os.path.join(out_dir, 'fronts.webp'), quality=76, method=6)
            model['street']['fronts'] = 'fronts.webp'
            for it, part in zip(row, parts):
                if any(part):
                    it += [None, None, 0, None, None, None][len(it) - 7:] + [part]
    for fl in model['floors']:
        n = fl['n']
        k, fx, fy = fits[n]
        for lv in extras.get(str(n), {}).get('levels', []):
            if 'slope' in lv:                  # [[x, y, height], [x, y, height]]: a ramp, "z" its lower end
                lv = lv | {'slope': [[round((x * k + fx) * M, 3), round((H - y * k - fy) * M, 3), z] for x, y, z in lv['slope']]}
            sink(fl, lv, [((x * k + fx) * M, (H - y * k - fy) * M) for x, y in lv['pts']])
            under = [g for f in model['floors'] if f['n'] == n - 1 for g in (f, *f.get('parts', []))]
            if lv['z'] < -.35 and under and 'slope' in lv:       # the wall tops of the floor below look out of it: they wear its picture
                over = unary_union([region(g.get(key, [])) for g in under for key in ('walls', 'soft', 'windows', 'doors')])
                fl['levels'][-1]['ledge'] = poly_rings(over & region(fl['levels'][-1]['r']) - region(fl['levels'][-1]['foot'][1]))
    for lo, fl in zip(model['floors'], model['floors'][1:]):      # the same round stairs and open halls
        if fl['n'] == lo['n'] + 1 and fl.get('slab'):
            over = unary_union([region(g.get(key, [])) for g in (lo, *lo.get('parts', [])) for key in ('walls', 'soft', 'windows', 'doors', 'headers')])
            hole = unary_union([Polygon(p[0]).buffer(0) for p in fl['slab']]) - region(fl['slab'])
            tops = poly_rings((over & hole).buffer(-.03, join_style=2).buffer(.03, join_style=2))
            if tops:
                fl['tops'] = tops
    for fl in model['floors']:
        art = cv2.imread(os.path.join(work, 'layers', mid, f"f{fl['n']}-pic.png"), cv2.IMREAD_UNCHANGED)
        for g in (fl, *fl.get('parts', [])):
            if art is not None and (g.get('doors') or g.get('windows')):
                g['signs'] = signs(model, {**fl, 'set': [], **g}, np.where(art[..., 3] > 128, art[..., :3].min(-1), 0).astype(np.uint8))
            g.pop('set', None)
    rooms.apply(model, props)
    json.dump(model, open(os.path.join(out_dir, 'model.json'), 'w'), separators=(',', ':'))
    print('wrote', out_dir)


if __name__ == '__main__':
    main(*(a for a in sys.argv[1:] if a != '--hd'), hd='--hd' in sys.argv)
