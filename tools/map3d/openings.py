"""Every door and window of a built floor, drawn over the art, to check them by eye:
    python3 tools/map3d/openings.py <work-dir> <map id> <floor> <out.png> [columns]
A numbered crop per opening: D door (green), W window (blue). In the art a door is a dark line in the
wall with two short white ticks across it; a window is dark lines without ticks. A door on an upper
floor with nothing to stand on beyond it is marked DROP: it is almost surely a window. M (orange) is
a line in a white wall where the model has no opening."""
import json, os, sys
import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import r6calls  # noqa: E402


def openings(model, n):
    """(kind, number, centre, direction along the wall, length, 'in'/'out'/'drop' per side), in floor-picture pixels."""
    M = model['metres_per_px']
    f = next(f for f in model['floors'] if f['n'] == n)
    H = model['size'][1]
    k, dx, dy = f.get('fit', [1, 0, 0])
    px = lambda ring: np.array([[(x / M - dx) / k, ((H - y) / M - dy) / k] for x, y in ring], np.float32)
    w, h = (int(v / M / k) + 400 for v in model['size'])
    slab = np.zeros((h, w), np.uint8)
    for p in f['slab']:
        cv2.fillPoly(slab, [px(p[0]).astype(np.int32)], 1)
        for q in p[1:]:
            cv2.fillPoly(slab, [px(q).astype(np.int32)], 0)
    out = []
    for kind in ('doors', 'windows'):
        for p in f[kind]:
            (cx, cy), (a, b), ang = cv2.minAreaRect(px(p[0]))
            if a < b:
                a, b, ang = b, a, ang + 90
            u = np.array([np.cos(np.radians(ang)), np.sin(np.radians(ang))])
            nrm = np.array([-u[1], u[0]])
            side = []
            for s in (1, -1):
                hits = [slab[int(np.clip(y, 0, h - 1)), int(np.clip(x, 0, w - 1))]
                        for t in (0.5, 0.9) for x, y in [np.array([cx, cy]) + s * nrm * (b / 2 + t / M)]]
                side.append('in' if any(hits) else 'out' if n == 1 else 'drop')
            out.append((kind, len(out) + 1, (cx, cy), u, a, side))
    return out


def symbols(pic, z):
    """Dark lines set in a white wall, which is how the art draws openings. pic: the floor art,
    z: its pixels per floor-picture pixel. [(centre, direction, length)], in floor-picture pixels."""
    img = pic[..., :3].astype(np.int16)
    white = ((img.min(-1) > 243) & (pic[..., 3] > 200)).astype(np.uint8)
    found = []
    for ang in range(0, 180, 15):                       # along each direction a wall can run
        u = np.array([np.cos(np.radians(ang)), np.sin(np.radians(ang))])
        bar = np.zeros((41, 41), np.uint8)              # across the wall: close gaps up to ~8 px wide
        r = 4.2 * z
        cv2.line(bar, tuple(np.round(20 + r * np.array([u[1], -u[0]])).astype(int).tolist()), tuple(np.round(20 - r * np.array([u[1], -u[0]])).astype(int).tolist()), 1, 1)
        dark = cv2.morphologyEx(white, cv2.MORPH_CLOSE, bar) & (1 - white)
        run = np.zeros((61, 61), np.uint8)              # and a straight run of at least ~8 px along it
        r = 4 * z
        cv2.line(run, tuple(np.round(30 + r * u).astype(int).tolist()), tuple(np.round(30 - r * u).astype(int).tolist()), 1, 1)
        dark = cv2.morphologyEx(dark, cv2.MORPH_OPEN, run)
        n, lab, st, _ = cv2.connectedComponentsWithStats(dark, 8)
        for i in range(1, n):
            if st[i, 4] < 12 * z * z:
                continue
            x, y, w, h = st[i, :4]
            ys, xs = np.nonzero(lab[y:y + h, x:x + w] == i)
            pts = np.c_[xs + x, ys + y].astype(np.float32)
            (cx, cy), (a, b), t = cv2.minAreaRect(pts)
            if a < b:
                a, b, t = b, a, t + 90
            if a / z < 9 or b / z > 8 or abs((t - ang + 90) % 180 - 90) > 9:
                continue
            found.append([np.array([cx, cy]) / z, np.array([np.cos(np.radians(t)), np.sin(np.radians(t))]), a / z, b / z])
    # the same line found twice, the two bars of a thick wall, the two halves beside the ticks
    found.sort(key=lambda f: -f[2])
    groups = []
    for c, u, l, b in found:
        for g in groups:
            if abs(np.dot(u, g['u'])) < 0.97:
                continue
            d = c - g['c']
            along, off = abs(np.dot(d, g['u'])), abs(d[0] * -g['u'][1] + d[1] * g['u'][0])
            if off < 13 and along < (l + g['l']) / 2 + 13:
                t = [np.dot(d, g['u']) - l / 2, np.dot(d, g['u']) + l / 2, -g['l'] / 2, g['l'] / 2]
                v = [d[0] * -g['u'][1] + d[1] * g['u'][0], g['o0'], g['o1']]
                lo, hi = min(t), max(t)
                if along < min(l, g['l']) / 2 or along > max(l, g['l']) / 2:
                    if along >= min(l, g['l']) / 2 and along - (l + g['l']) / 2 > 9:    # two windows side by side
                        continue
                    g['c'] = g['c'] + g['u'] * (lo + hi) / 2
                    g['l'] = hi - lo
                    g['o0'], g['o1'] = min(v), max(v)
                    break
        else:
            groups.append(dict(c=c, u=u, l=l, o0=0.0, o1=0.0))
    out = []
    H, W = white.shape
    at = lambda q: white[np.clip((q[..., 1] * z).round().astype(int), 0, H - 1), np.clip((q[..., 0] * z).round().astype(int), 0, W - 1)] > 0
    for g in groups:
        if g['l'] < 24:
            continue
        nrm = np.array([-g['u'][1], g['u'][0]])
        mid = g['c'] + nrm * (g['o0'] + g['o1']) / 2
        ts, os_ = np.arange(-g['l'] / 2 - 4, g['l'] / 2 + 4.1, 0.5), np.arange(-20, 20.1, 0.5)
        band = at(mid + g['u'] * ts[:, None, None] + nrm * os_[None, :, None])     # along x across
        inner = np.abs(ts) < g['l'] / 2 - 2
        # the wall has a clean white face on each side of the line, all along
        edge, faces = abs(g['o1'] - g['o0']) / 2, []
        for sgn in (1, -1):
            half = band[:, os_ >= 0] if sgn > 0 else band[:, os_ <= 0][:, ::-1]
            far = []
            for row in half[:, int(edge / 0.5):]:           # out of the dark line, then to the end of the white
                a = int(np.argmax(row)) if row[:9].any() else -1
                far.append(0 if a < 0 else edge + (a + (int(np.argmin(row[a:])) or len(row) - a)) / 2)
            faces.append(np.array(far, float))
        f = [np.median(v[inner]) for v in faces]
        solid = min((v[inner] > edge).mean() for v in faces)
        if solid < 0.6 or not (3 < f[0] + f[1] < 34):
            continue
        out.append((tuple(mid), g['u'], g['l']))
    return out


def main(work, mid, n, dest, cols=8):
    n = int(n)
    model = json.load(open(os.path.join(work, 'model', r6calls.MAPS[mid][0], 'model.json')))
    raw = cv2.imread(os.path.join(work, 'layers-hd', mid, f'f{n}-pic.png'), cv2.IMREAD_UNCHANGED)
    pic = raw[..., :3]
    lay = cv2.imread(os.path.join(work, 'layers', mid, f'f{n}-pic.png'))
    z = pic.shape[1] / lay.shape[1]
    tiles, T, half = [], 240, 2.2 / model['metres_per_px']
    ours = openings(model, n)
    free = [(c, u, l) for c, u, l in symbols(raw, z)
            if not any(abs(np.dot(o[3], u)) > 0.8 and np.hypot(o[2][0] - c[0], o[2][1] - c[1]) < max(l, o[4]) / 2 + 6 for o in ours)]
    for kind, i, (cx, cy), u, l, side in ours + [('missing', i + 1, c, u, l, []) for i, (c, u, l) in enumerate(free)]:
        s = T / (2 * half)
        A = np.float32([[s / z, 0, (half - cx) * s], [0, s / z, (half - cy) * s]])
        t = cv2.convertScaleAbs(cv2.warpAffine(pic, A, (T, T), flags=cv2.INTER_AREA), alpha=1.4, beta=10)
        c = {'doors': (90, 220, 90), 'windows': (255, 170, 60), 'missing': (0, 150, 255)}[kind]
        for e in (-1, 1):                    # ticks at both ends, so the symbol itself stays visible
            q = np.array([half, half]) + e * u * l / 2
            nrm = np.array([-u[1], u[0]]) * 14
            cv2.line(t, tuple(((q - nrm) * s).astype(int).tolist()), tuple(((q + nrm) * s).astype(int).tolist()), c, 2)
        bad = kind == 'doors' and 'drop' in side
        cv2.rectangle(t, (0, 0), (T - 1, T - 1), (0, 0, 255) if bad else c, 3)
        text = f"{kind[0].upper()}{i} {round(cx)},{round(cy)}" + (' DROP' if bad else ' ' + '/'.join(side) if 'in' in side and side != ['in', 'in'] else '')
        cv2.putText(t, text, (5, 17), 0, .47, (0, 0, 0), 4)
        cv2.putText(t, text, (5, 17), 0, .47, (0, 255, 255), 1)
        tiles.append(t)
    cols = int(cols)
    while len(tiles) % cols:
        tiles.append(np.zeros((T, T, 3), np.uint8))
    cv2.imwrite(dest, np.vstack([np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)]))


if __name__ == '__main__':
    main(*sys.argv[1:])
