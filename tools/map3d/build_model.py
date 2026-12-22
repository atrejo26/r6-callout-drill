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
import numpy as np
from lxml import etree
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import r6calls  # noqa: E402

PX = 6.0             # render pixels per SVG unit
M_PER_UNIT = 0.16    # metres per SVG unit (door, pillar and wall sizes put it at 0.15-0.18)
M = M_PER_UNIT / PX  # metres per pixel
OVERLAYS = ['fh', 'ld', 'dt']  # drawn onto the floor texture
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


def polys(mask, eps=0.9, min_area=30):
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
        rings = [cv2.approxPolyDP(r, eps, True).reshape(-1, 2) for r in rings]
        if len(rings[0]) >= 3:
            out.append([r.tolist() for r in rings if len(r) >= 3])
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
    # drop blobs that aren't walls (lamps, papers, glare): keep wall networks and
    # anything convex and solid (pillars, short straight wall stubs)
    num, lab, st, _ = cv2.connectedComponentsWithStats(walls, 8)
    keep = np.zeros(num, bool)
    for i in range(1, num):
        x, y, w, h, area = st[i]
        if area < 300:
            continue
        if area > 6000:
            keep[i] = True
            continue
        c, _ = cv2.findContours((lab[y:y + h, x:x + w] == i).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        hull = cv2.contourArea(cv2.convexHull(max(c, key=cv2.contourArea)))
        keep[i] = hull > 0 and area / hull > 0.93 and area / float(w * h) > 0.6
    # light glare on the floor photo is a bright spot fading into bright floor;
    # a real pillar or wall stub has a clearly darker floor right around it
    for i in np.nonzero(keep)[0]:
        x, y, w, h, area = st[i]
        if area > 6000:
            continue
        x0, y0 = max(x - 8, 0), max(y - 8, 0)
        b = (lab[y0:y + h + 8, x0:x + w + 8] == i).astype(np.uint8)
        ring = (cv2.dilate(b, k(9)) & (1 - cv2.dilate(b, k(3)))).astype(bool)
        ring &= (a[y0:y + h + 8, x0:x + w + 8] > 200) & (white[y0:y + h + 8, x0:x + w + 8] == 0)
        if ring.any():
            g = np.median(mn[y0:y + h + 8, x0:x + w + 8][ring])
            keep[i] = not (185 <= g < 250)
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


def finish(mk, void, upper):
    """Cut the void out of the slab; on upper floors put a railing on open edges."""
    k = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (r, r))
    if void is not None:
        mk['slab'] = mk['slab'] & (1 - void)
        mk['softfloor'] = mk['softfloor'] & mk['slab']
    if upper:
        s = mk['slab']
        edge = s & (1 - cv2.erode(s, k(9)))
        solid = mk['walls'] | mk['soft'] | mk['windows'] | mk['doors']
        mk['rail'] = edge & (1 - cv2.dilate(solid, k(11)))
    else:
        mk['rail'] = np.zeros_like(mk['slab'])
    return mk


def texture(d, n, out):
    base = Image.open(os.path.join(d, f'f{n}-pic.png')).convert('RGBA')
    for l in OVERLAYS:
        base.alpha_composite(Image.open(os.path.join(d, f'f{n}-{l}.png')).convert('RGBA'))
    bb = base.getchannel('A').getbbox()
    base.crop(bb).save(out, 'WEBP', quality=82, method=6)
    return bb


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
    model = dict(map=folder, name=dmap['name'] if dmap else folder, metres_per_px=M,
                 size=[round(box[2] * PX * M, 3), round(H * M, 3)], floors=[])
    for n in ns:
        mk = floor_masks(layer_dir, n)
        void = void_mask(layer_dir, n, n - 1) if n - 1 in ns and n >= 2 else None
        mk = finish(mk, void, n >= 2 and n in names.values())
        tex = f'floor{n}.webp'
        bb = texture(layer_dir, n, os.path.join(out_dir, tex))
        fl = dict(n=n, name=next((k for k, v in names.items() if v == n), 'Roof'),
                  texture=tex, tex_rect=[bb[0] * M, (H - bb[3]) * M, (bb[2] - bb[0]) * M, (bb[3] - bb[1]) * M])
        for key, mask in mk.items():
            fl[key] = [[to_m(r) for r in p] for p in polys(mask, min_area=200 if key in ('slab', 'softfloor') else 30)]
        fl['labels'] = [dict(name=p['name'], room=p['room'], x=round(p['x'] * M, 2), y=round((H - p['y']) * M, 2))
                        for p in labels.get(n, [])]
        model['floors'].append(fl)
        print(f"{folder} floor {n}: " + ', '.join(f"{k} {len(fl[k])}" for k in mk) + f", labels {len(fl['labels'])}")
    bg = Image.open(os.path.join(layer_dir, 'bg.png')).convert('RGB')
    bg.save(os.path.join(out_dir, 'ground.webp'), 'WEBP', quality=78, method=6)
    model['ground'] = dict(texture='ground.webp',
                           rect=[(bg_box[0] - box[0]) * PX * M, (box[1] + box[3] - bg_box[1] - bg_box[3]) * PX * M,
                                 bg_box[2] * PX * M, bg_box[3] * PX * M])
    json.dump(model, open(os.path.join(out_dir, 'model.json'), 'w'), separators=(',', ':'))
    print('wrote', out_dir)


if __name__ == '__main__':
    main(*sys.argv[1:])
