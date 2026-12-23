"""Build a 3D model of one map from its R6Calls SVG (work in progress, not used by the app yet).

Usage: python3 -I tools/map3d/build_model.py <work-dir> <map id> [svg path]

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
"""
import json, os, re, subprocess, sys, urllib.request
import cv2
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from shapely.geometry import Polygon
from lxml import etree
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import r6calls  # noqa: E402

PX = 6.0             # render pixels per SVG unit
M_PER_UNIT = 0.16    # metres per SVG unit (door, pillar and wall sizes put it at 0.15-0.18)
M = M_PER_UNIT / PX  # metres per pixel
OVERLAYS = ['ld', 'dt']  # drawn onto the floor texture
LAYERS = ['pic', 'bw', 'losw', 'losf', 'fh', 'ch', 'sl', 'dt', 'ld']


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


def render(svg, out, box, floors, bg_box):
    env = dict(os.environ, NODE_PATH=os.environ.get('NODE_PATH', '/opt/node-tools/node_modules'))
    js = os.path.join(HERE, 'layers.js')
    for n in floors:
        if all(os.path.exists(os.path.join(out, f'f{n}-{l}.png')) for l in LAYERS):
            continue
        subprocess.run(['node', js, svg, out, *map(str, box), str(round(box[2] * PX)), str(n), *LAYERS],
                       check=True, env=env, stdout=subprocess.DEVNULL)
    if not os.path.exists(os.path.join(out, 'bg.png')):
        subprocess.run(['node', js, svg, out, *map(str, bg_box), str(round(bg_box[2] * 2.5)), '1', 'bg'],
                       check=True, env=env, stdout=subprocess.DEVNULL)
        os.replace(os.path.join(out, 'f1-bg.png'), os.path.join(out, 'bg.png'))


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
        ang.append(s45 if abs((a - s45 + 90) % 180 - 90) < snap_deg else None)
    # absorb short jogs between two edges of the same snapped direction
    for i in range(n):
        if ln[i] < jog and ang[i - 1] is not None and ang[i - 1] == ang[(i + 1) % n]:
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


def polys(mask, eps=1.4, min_area=30, clean=True):
    """Mask -> [[outer, hole, ...], ...] with rings as [[x, y], ...] in pixels."""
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
        raw = [cv2.approxPolyDP(r, eps, True).reshape(-1, 2).astype(float) for r in rings]
        raw = [r for r in raw if len(r) >= 3]
        if not raw:
            continue
        fixed = [regularize(r) if clean else r for r in raw]
        if clean:
            try:   # keep the cleaned shape only if it is valid and close to the trace
                a, b = Polygon(raw[0], raw[1:]), Polygon(fixed[0], fixed[1:])
                if not b.is_valid or abs(b.area - a.area) > 0.12 * a.area + 20:
                    fixed = raw
            except Exception:
                fixed = raw
        out.append([np.round(r, 2).tolist() for r in fixed if len(r) >= 3])
    return out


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
    keep = st[:, 4] > 30 / (M * M)
    keep[0] = False
    return cv2.morphologyEx(keep[lab].astype(np.uint8), cv2.MORPH_CLOSE, k(15))


def floor_masks(d, n):
    pic = rgba(os.path.join(d, f'f{n}-pic.png')).astype(np.int16)
    a = pic[..., 3]
    mx, mn = pic[..., :3].max(-1), pic[..., :3].min(-1)
    white = ((a > 200) & (mn > 215) & (mx - mn < 30)).astype(np.uint8)
    k = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (r, r))
    walls = cv2.morphologyEx(white, cv2.MORPH_OPEN, k(7))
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
    walls = keep[lab].astype(np.uint8)
    lay = lambda l: rgba(os.path.join(d, f'f{n}-{l}.png'))[..., 3] > 60
    soft = cv2.dilate(lay('bw').astype(np.uint8), k(5))
    windows = cv2.dilate(lay('losw').astype(np.uint8), k(3))
    # doorways: gaps of up to ~2.5 m in a straight wall that hold R6Calls' thin
    # white door symbol. Closing the walls along each axis fills such a gap with
    # a wall-thick band; that band is the lintel over the door.
    faint = ((a > 200) & (mn > 170) & (mx - mn < 40)).astype(np.uint8)
    sym = cv2.dilate(faint & (1 - cv2.dilate(walls, k(3))), k(7))
    L = int(2.5 / M)
    gap = (cv2.morphologyEx(walls, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (L, 1))) |
           cv2.morphologyEx(walls, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (1, L))))
    gap = gap & (1 - walls) & (1 - soft) & (1 - windows)
    num, lab, st, _ = cv2.connectedComponentsWithStats(gap, 4)
    hit = np.bincount(lab.ravel(), weights=sym.ravel().astype(float), minlength=num)
    # a lintel is a wall-thick band; wider fills are gaps between two parallel walls
    thin_band = np.minimum(st[:, 2], st[:, 3]) <= 0.6 / M
    keep = (hit / np.maximum(st[:, 4], 1) > 0.25) & (st[:, 4] > 40) & thin_band
    keep[0] = False
    doors = keep[lab].astype(np.uint8)
    walls = walls & (1 - soft) & (1 - windows)
    slab = (a > 40).astype(np.uint8)
    slab = cv2.morphologyEx(slab, cv2.MORPH_CLOSE, k(9))
    sf = lay('losf').astype(np.uint8)  # breakable floor (red stripes on R6Calls)
    softfloor = cv2.morphologyEx(cv2.dilate(sf, k(9)), cv2.MORPH_CLOSE, k(15)) & slab
    return dict(walls=walls, soft=soft, windows=windows, doors=doors & (1 - soft), slab=slab, softfloor=softfloor)


def finish(d, n, mk, void, upper, roof, extra):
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
    for x, y, r in extra.get('pillars', []):   # round pillars the photo hides
        cv2.circle(mk['walls'], (x, y), r, 1, -1)
    for x0, y0, x1, y1 in extra.get('erase', []):   # white trim that isn't wall height
        mk['walls'][y0:y1, x0:x1] = mk['doors'][y0:y1, x0:x1] = 0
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
            hw, hh = (size / M / 2, size / M / 2) if size else (w / 2 - 6, h / 2 - 6)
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
    if roof:
        s = s & (1 - cut) if void is None else s & (1 - cut) & (1 - void)
        sky = boxes('sl') & s
        mk['skylight'], mk['skylight_rim'] = sky, ring(sky, 7) & s
        mk['parapet'] = s & (1 - cv2.erode(s, k(int(0.35 / M))))
        mk['slab'] = s & (1 - sky)
        mk['walls'] = z
    else:
        hatch = boxes('fh', 1.45) & s if n >= 1 else z
        mk['hatch'], mk['hatch_rim'] = hatch, ring(hatch, 7) & s & (1 - hatch)
        mk['slab'] = s & (1 - hatch)
        if n >= 1:   # outer walls get the facade material
            band = cv2.dilate(outside, k(int(0.9 / M)))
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
    keep = np.maximum(st[:, 2], st[:, 3]) > 0.6 / M      # no stray bits
    keep[0] = False
    mk['rail'] = keep[lab].astype(np.uint8)
    return mk


def texture(d, n, out, mk=None):
    base = Image.open(os.path.join(d, f'f{n}-pic.png')).convert('RGBA')
    for l in OVERLAYS:
        base.alpha_composite(Image.open(os.path.join(d, f'f{n}-{l}.png')).convert('RGBA'))
    if mk is not None:   # soft contact shadow where walls meet the floor
        solid = (mk['walls'] | mk['facade'] | mk['soft'] | mk['windows'] | mk['parapet']).astype(np.float32)
        ao = cv2.GaussianBlur(solid, (0, 0), 0.22 / M) * 0.55 + cv2.GaussianBlur(solid, (0, 0), 0.8 / M) * 0.3
        f = np.clip(1 - ao, 0.45, 1)[..., None]
        a = np.array(base).astype(np.float32)
        a[..., :3] *= f
        base = Image.fromarray(a.clip(0, 255).astype(np.uint8), 'RGBA')
    bb = base.getchannel('A').getbbox()
    base.crop(bb).save(out, 'WEBP', quality=84, method=6)
    return bb


def furniture(d, n, extra, H):
    """Items from props/<map>.json -> metres, each tinted with the colour the
    floor photo shows inside its footprint (lifted, as the photos are dark)."""
    pic = rgba(os.path.join(d, f'f{n}-pic.png'))[..., :3]
    def tint(box):
        m = np.zeros(pic.shape[:2], np.uint8)
        cv2.fillPoly(m, [np.round(box).astype(np.int32)], 1)
        px = pic[m > 0].astype(float)
        c = np.median(px, axis=0) if len(px) else np.array([128.] * 3)
        c = c.mean() + (c - c.mean()) * 1.1
        top = max(c.max(), 1)
        return [int(v) for v in np.clip(c * min(max(top, 95), 215) / top, 0, 255)]
    pt = lambda x, y: [round(x * M, 3), round((H - y) * M, 3)]
    items = []
    for t, x, y, w, l, *r in extra.get('items', []):
        r = r[0] if r else 0
        core = cv2.boxPoints(((float(x), float(y)), (w * .8, l * .8), float(r)))
        items.append([t, *pt(x, y), round(w * M, 3), round(l * M, 3), r, tint(core)])
    paths = [dict(type=t, w=round(w * M, 3), pts=[pt(*q) for q in pts],  # colour from its first point
                 
                  color=tint(cv2.boxPoints(((float(pts[0][0]), float(pts[0][1])), (w * .6, w * .6), 0.))))
             for t, w, pts in extra.get('paths', [])]
    stairs = []
    for q in extra.get('stairs', []):
        q = dict(q)
        q['x'], q['y'] = pt(q['x'], q['y'])
        for key in ('w', 'l', 'r0', 'r1'):
            if key in q:
                q[key] = round(q[key] * M, 3)
        stairs.append(q)
    return dict(items=items, paths=paths, stairs=stairs)


def label_points(data_map, root, box_svg, floor_name_to_n):
    """Room names at their callout spots, in this model's pixel grid."""
    vb = [float(v) for v in root.get('viewBox').split()]
    pics = r6calls.floor_pics(root)
    ns = list(floor_name_to_n.values())
    ppu = max(r6calls.png(pics[n][0], True)[0] / float(pics[n][0].get('width')) for n in ns)
    k = round(vb[2] * ppu) / vb[2]
    boxes = []
    for n in ns:  # same crop box as tools/r6calls.py
        el, (tx, ty) = pics[n]
        im = r6calls.png(el)
        bb = im.getchannel('A').getbbox()
        x, y, w, h = (float(el.get(a) or 0) for a in ('x', 'y', 'width', 'height'))
        sx, sy = w / im.size[0], h / im.size[1]
        boxes.append([(tx + x + bb[0] * sx - vb[0]) * k, (ty + y + bb[1] * sy - vb[1]) * k,
                      (tx + x + bb[2] * sx - vb[0]) * k, (ty + y + bb[3] * sy - vb[1]) * k])
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    mg = 0.08 * max(x1 - x0, y1 - y0)
    bx, by = max(0, int(x0 - mg)), max(0, int(y0 - mg))
    out = {}
    for f in data_map['floors']:
        n = floor_name_to_n.get(f['name'])
        if n is None or 'game' not in f:
            continue
        g = f['game']
        cx, cy = g['crop'][0], g['crop'][1]
        pts = []
        for c in f['callouts']:
            if 'gx' not in c:
                continue
            sxu = vb[0] + (bx + cx + c['gx'] * g['w']) / k
            syu = vb[1] + (by + cy + c['gy'] * g['h']) / k
            pts.append(dict(name=c['name'], room=bool(c.get('room')),
                            x=(sxu - box_svg[0]) * PX, y=(syu - box_svg[1]) * PX))
        out[n] = pts
    return out


def main(work, mid, svg=None):
    folder, floors = r6calls.MAPS[mid]
    svg = svg or os.path.join(work, 'svg', mid + '.svg')
    if not os.path.exists(svg):
        os.makedirs(os.path.dirname(svg), exist_ok=True)
        urllib.request.urlretrieve(f'https://www.r6calls.com/img/maps/{mid}.svg', svg)
    root = etree.parse(svg, etree.XMLParser(huge_tree=True)).getroot()
    pics = r6calls.floor_pics(root)
    ns = sorted(n for n in pics if pics[n][0] is not None)  # includes the roof
    box = frame(root, ns)
    bg_box = [box[0] - box[2] * 0.35, box[1] - box[3] * 0.35, box[2] * 1.7, box[3] * 1.7]
    layer_dir = os.path.join(work, 'layers', mid)
    out_dir = os.path.join(work, 'model', folder)
    os.makedirs(out_dir, exist_ok=True)
    render(svg, layer_dir, box, ns, bg_box)

    H = round(box[3] * PX)
    to_m = lambda ring: [[round(x * M, 3), round((H - y) * M, 3)] for x, y in ring]  # y up = north
    names = {name: r6calls.FLOOR_NUMBER[name] for name in floors}
    data = json.load(open(os.path.join(os.path.dirname(os.path.dirname(HERE)), 'src', 'callouts.json')))
    dmap = next((m for m in data['maps'] if m['id'] == folder), None)
    labels = label_points(dmap, root, box, names) if dmap else {}
    pf = os.path.join(HERE, 'props', mid + '.json')
    extras = json.load(open(pf))['floors'] if os.path.exists(pf) else {}
    model = dict(map=folder, name=dmap['name'] if dmap else folder, metres_per_px=M,
                 size=[round(box[2] * PX * M, 3), round(H * M, 3)], floors=[])
    def build_floor(n):
        mk = floor_masks(layer_dir, n)
        is_roof = n not in names.values()
        extra = extras.get(str(n), {})
        auto = n - 1 in ns and n >= 2 and 'void_polys' not in extra
        void = void_mask(layer_dir, n, n - 1) if auto else None
        mk = finish(layer_dir, n, mk, void, n >= 2, is_roof, extra)
        tex = f'floor{n}.webp'
        bb = texture(layer_dir, n, os.path.join(out_dir, tex), mk)
        fl = dict(n=n, name=next((k for k, v in names.items() if v == n), 'Roof'),
                  texture=tex, tex_rect=[bb[0] * M, (H - bb[3]) * M, (bb[2] - bb[0]) * M, (bb[3] - bb[1]) * M])
        for key, mask in mk.items():
            fl[key] = [[to_m(r) for r in p] for p in polys(mask, min_area=200 if key in ('slab', 'softfloor') else 30,
                                                       clean=key not in ('softfloor',))]
        fl['props'] = furniture(layer_dir, n, extra, H)
        fl['labels'] = [dict(name=p['name'], room=p['room'], x=round(p['x'] * M, 2), y=round((H - p['y']) * M, 2))
                        for p in labels.get(n, [])]
        print(f"{folder} floor {n}: " + ', '.join(f"{k} {len(fl[k])}" for k in mk) + f", labels {len(fl['labels'])}")
        return fl

    with ThreadPoolExecutor() as ex:   # OpenCV and numpy release the GIL
        model['floors'] = list(ex.map(build_floor, ns))
    bg = Image.open(os.path.join(layer_dir, 'bg.png')).convert('RGB')
    bg.save(os.path.join(out_dir, 'ground.webp'), 'WEBP', quality=78, method=6)
    model['ground'] = dict(texture='ground.webp',
                           rect=[(bg_box[0] - box[0]) * PX * M, (box[1] + box[3] - bg_box[1] - bg_box[3]) * PX * M,
                                 bg_box[2] * PX * M, bg_box[3] * PX * M])
    json.dump(model, open(os.path.join(out_dir, 'model.json'), 'w'), separators=(',', ':'))
    print('wrote', out_dir)


if __name__ == '__main__':
    main(*sys.argv[1:])
