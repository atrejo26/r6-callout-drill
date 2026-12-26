"""Neighbouring houses: what their hidden sides wear.

The street picture shows of a house only the sides that face its camera. The others, and those hidden or painted as too
thin a strip, borrow the picture of a side that is seen well: the one opposite, else one beside it. Without such a side,
or in a colour of its own, a house is plain there. sides(items, eye) gives for every house four numbers, south, east, north
and west in its own frame: the side whose picture it wears, or -1 for its plain colour.
Items as furniture() writes them: metres, y up, [type, x, y, w, d, degrees clockwise, colour, height, own colour?, lift]."""
import cv2
import numpy as np


def corners(it):
    a = -np.radians(it[5]); c, s = np.cos(a), np.sin(a)
    return np.array([[it[1] + i * it[3] / 2 * c + j * it[4] / 2 * s, it[2] + i * it[3] / 2 * s - j * it[4] / 2 * c] for i, j in ((-1, 1), (1, 1), (1, -1), (-1, -1))])


def hits(eye, P, box):
    """which of the lines from the eye to the points P pass through the box (corners, bottom, top)"""
    C, lo, hi = box
    D = P - eye
    u, v = np.zeros(len(P)), np.full(len(P), 1 - 1e-3)
    planes = [((0, 0, 1), hi), ((0, 0, -1), -lo)]
    for p, q in zip(C, np.roll(C, -1, 0)):
        n = np.array([q[1] - p[1], p[0] - q[0]]); planes.append(((*n, 0), n @ p))      # outward, corners run counter-clockwise
    for n, at in planes:
        d, k = D @ np.array(n, float), at - eye @ np.array(n, float)
        with np.errstate(divide='ignore', invalid='ignore'):
            t = k / d
        v = np.where(d > 1e-9, np.minimum(v, t), v); u = np.where(d < -1e-9, np.maximum(u, t), u)
        u = np.where((np.abs(d) <= 1e-9) & (k < 0), 2, u)
    return u < v - 1e-4


def sides(items, eye):
    eye = np.array(eye, float)
    lift = lambda it: (it[9] if len(it) > 9 else 0) or 0
    boxes = [(corners(it), lift(it), lift(it) + it[7]) for it in items]
    out = []
    for n, it in enumerate(items):
        C, lo, hi = boxes[n]
        free = []
        for i in range(4):
            a, b = C[i], C[(i + 1) % 4]
            if (eye[0] - a[0]) * (b[1] - a[1]) - (eye[1] - a[1]) * (b[0] - a[0]) <= 0:
                free.append(0); continue                       # turned away from the camera
            P = np.array([[*(a + (b - a) * u), lo + (hi - lo) * v] for u in np.linspace(.04, .96, 9) for v in np.linspace(.08, .96, 9)])
            hid = np.zeros(len(P), bool)
            for m, box in enumerate(boxes):
                if m != n:
                    hid |= hits(eye, P, box)
            top = eye[2] / (eye[2] - hi) - eye[2] / (eye[2] - lo)      # how wide a strip of the picture shows how high a wall
            n_ = np.array([b[1] - a[1], a[0] - b[0]]) / max(np.hypot(*(b - a)), 1e-6)
            free.append(1 - hid.mean() if abs((a - eye[:2]) @ n_) * top > .05 * (hi - lo) else 0)
        own = len(it) > 8 and it[8]
        out.append([i if free[i] > .4 else -1 if own else next((j % 4 for j in (i + 2, i + 1, i + 3) if free[j % 4] > .75), -1) for i in range(4)])
    return out


def filled(t, hid):
    """A front laid flat, its hidden places filled with what is seen of it elsewhere: the shift that fits best where both are
    seen, so that storeys and windows run on; the rest in the colours of its rows."""
    f = max(1, min(t.shape[:2]) // 48, max(t.shape[:2]) // 90)
    size = (max(2, t.shape[1] // f), max(2, t.shape[0] // f))
    s, m = cv2.resize(t, size, interpolation=cv2.INTER_AREA).astype(np.float32).mean(-1), cv2.resize(hid.astype(np.float32), size, interpolation=cv2.INTER_AREA) > .02
    h, w = s.shape
    s = s - cv2.GaussianBlur(s, (0, 0), 6)
    t, hid, seen = t.copy(), hid.copy(), ~m
    cut = lambda a, dx, dy: (a[max(0, -dy):h - max(0, dy), max(0, -dx):w - max(0, dx)], a[max(0, dy):h - max(0, -dy), max(0, dx):w - max(0, -dx)])      # a place, and what lies dx, dy from it
    for _ in range(5):
        if m.sum() < .01 * m.size:
            break
        best = None
        for dy in range(-h + 3, h - 2):
            for dx in range(-w + 3, w - 2):
                (a, b), (ga, gb), need = cut(s, dx, dy), cut(seen, dx, dy), cut(m, dx, dy)[0]
                got = (need & gb).sum()
                if got < .12 * m.sum():
                    continue
                both = ga & gb
                n = both.sum()
                if n < .12 * m.size and n < 60:
                    continue
                c = np.abs(a - b)[both].mean() / 9 - got / m.sum() + .15 * (abs(dx) > w * .5)
                if best is None or c < best[0]:
                    best = c, dx, dy
        if best is None:
            break
        _, dx, dy = best
        m[max(0, -dy):h - max(0, dy), max(0, -dx):w - max(0, dx)] &= ~cut(seen, dx, dy)[1]
        dx, dy = dx * f, dy * f
        H, W = hid.shape
        A = slice(max(0, -dy), H - max(0, dy)), slice(max(0, -dx), W - max(0, dx)); B = slice(max(0, dy), H - max(0, -dy)), slice(max(0, dx), W - max(0, -dx))
        if hid[B].size:
            put = hid[A] & ~hid[B]
            t[A][put] = t[B][put]; hid[A] &= ~put
    if hid.any():
        free = (~hid).astype(np.float32)[..., None]
        k = (0, 0), .6 * t.shape[1] + 1, .02 * t.shape[0] + 1
        lo = cv2.GaussianBlur(t * free, *k) / np.maximum(cv2.GaussianBlur(free, *k), 1e-3)[..., None]
        e = cv2.GaussianBlur(hid.astype(np.float32), (0, 0), 1.5)[..., None] * hid[..., None]
        t = np.where(free.any(1, keepdims=True), t * (1 - e) + lo * e, np.median(t[~hid], 0) if (~hid).any() else t)
    return t


def glazed(t, cols, rows, shades=None, parts=(), h=0, L=0, P=14):
    """A front painted at so flat an angle that its storeys run into each other: its dark panes set there again with clean edges,
    in the colours painted. cols from the left and rows from the top, [from, to] in hundredths. shades: the wall's colours
    as [hundredths from the top, colour], where so much hangs in front of it that they can't be found by themselves.
    parts: what else is set in clean, [from, to, upper, lower edge, colour], in hundredths too: bands, piers, panels."""
    W, H = int(L * P), int(h * P)
    a = cv2.resize(t, (W, H), interpolation=cv2.INTER_CUBIC)
    box = [[round(v / 100 * n) for v in q] for q, n in [(q, W) for q in cols] + [(q, H) for q in rows]]
    cols, rows = box[:len(cols)], box[len(cols):]
    free = np.ones((H, W), np.uint8)
    for x0, x1 in cols:
        for y0, y1 in rows:
            free[y0:y1, x0:x1] = 0
    free = cv2.erode(free, np.ones((5, 5), np.uint8)).astype(np.float32)
    k = dict(ksize=(0, 0), sigmaX=.35 * P, sigmaY=.5 * P)
    wall = cv2.GaussianBlur(a * free[..., None], **k) / np.maximum(cv2.GaussianBlur(free, **k), .02)[..., None]
    if shades:
        at, rgb = np.array([q[0] for q in shades], float) / 100 * H, np.array([[int(q[1][i:i + 2], 16) for i in (1, 3, 5)] for q in shades], np.float32)
        grain = cv2.GaussianBlur(np.random.default_rng(1).normal(0, 9, (H, W, 1)).astype(np.float32), (0, 0), 1)
        wall = np.stack([np.interp(np.arange(H), at, c) for c in rgb.T], -1)[:, None] + grain[..., None] * 2
        a, free = np.zeros_like(wall) + (44, 50, 56), np.ones_like(free)      # dark glass
    out = np.where(cv2.dilate(1 - free, np.ones((3, 3)))[..., None] > 0, wall, a * .5 + wall * .5)
    for y0, y1 in rows:
        for x0, x1 in cols:
            c, n = a[y0:y1, x0:x1].mean((0, 1)), max(1, round((x1 - x0) / P / 1.4))
            cv2.rectangle(out, (x0 - 1, y0 - 1), (x1, y1), (out[y0:y1, max(x0 - 4, 0):x1 + 4].mean((0, 1)) * 1.12).tolist(), -1)
            for i in range(n):
                u, v = x0 + round(i * (x1 - x0) / n) + (i > 0), x0 + round((i + 1) * (x1 - x0) / n) - 1 - (i < n - 1)
                for top, f in ((0, .8), (.55, .9)):
                    cv2.rectangle(out, (u, y0 + int(top * (y1 - y0))), (v, y1 - 1), (c * f).tolist(), -1)
                cv2.rectangle(out, (u, y0), (v, y0 + 1), (c * .5).tolist(), -1)
    for x0, x1, y0, y1, c in parts:
        (u, v), (y, z), c = (int(x0 / 100 * W), max(int(x1 / 100 * W) - 1, 0)), (int(y0 / 100 * H), max(int(y1 / 100 * H) - 1, 0)), np.array([int(c[i:i + 2], 16) for i in (1, 3, 5)], float)
        u, y = min(u, W - 1), min(y, H - 1)
        v, z = max(u, v), max(y, z)                              # at least a pixel
        out[y:z + 1, u:v + 1] = c + (out[y:z + 1, u:v + 1] - cv2.GaussianBlur(out[y:z + 1, u:v + 1], (0, 0), 3)) * .7
        for q, f in (((u, y, v, y), 1.25), ((u, z, v, z), .6)):          # light on its upper edge, dark below
            cv2.line(out, q[:2], q[2:], (c * f).clip(0, 255).tolist(), 1)
    return out


def fronts(items, camera, img, place, panes={}, wide=14, most=560, side=2048):
    """Every painted front that a house wears, laid flat from the full-size art: the street picture is too coarse for walls seen
    at so flat an angle. img: the art; place: [x of its left edge, y of its upper one, pixels per metre]; camera: where it was
    taken from, unless a house has its own. Gives one sheet and for each house four parts of it [left, bottom, width, height],
    south, east, north and west, None where nothing painted is worn. panes: by house and side, the columns and rows of windows
    that are set in clean, see glazed()."""
    lift = lambda it: (it[9] if len(it) > 9 else 0) or 0
    boxes = [(corners(it), lift(it), lift(it) + it[7]) for it in items]
    x0, y1, k = place
    pics = []
    for n, it in enumerate(items):
        eye = it[11][:3] if len(it) > 11 and it[11] else camera
        C, lo, hi = boxes[n]
        if not eye or it[7] < 1.5:
            continue
        eye, ground = np.array(eye, float), (it[10] if len(it) > 10 else 0) or 0
        low = ground if len(it) > 11 and it[11] and len(it[11]) > 3 and ground < -8 else 0
        turned = [(eye[0] - a[0]) * (b[1] - a[1]) - (eye[1] - a[1]) * (b[0] - a[0]) > 0 for a, b in zip(C, np.roll(C, -1, 0))]
        worn = it[12] if len(it) > 12 and it[12] else [i if turned[i] else -1 for i in range(4)]
        for j in sorted({i for i in worn if i >= 0}):
            a, b = C[j], C[(j + 1) % 4]
            L, h = np.hypot(*(b - a)), hi - lo
            out = np.array([b[1] - a[1], a[0] - b[0]]) / L
            strip = abs((a - eye[:2]) @ out) * ((eye[2] - low) / (eye[2] - hi) - (eye[2] - low) / (eye[2] - lo)) * k
            if strip < 12:
                continue
            W, H = int(np.clip(L * min(wide, k * 1.1), 8, most)), int(np.clip(strip * 1.7, 16, min(h * wide, most)))
            u, v = np.meshgrid((np.arange(W) + .5) / W, (np.arange(H) + .5) / H)
            def seen(u, v):
                z = hi - v * h
                return a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, z
            X, Y, Z = seen(u, v)
            g = (eye[2] - low) / (eye[2] - Z)
            px, py = (eye[0] + (X - eye[0]) * g - x0) * k - .5, (y1 - eye[1] - (Y - eye[1]) * g) * k - .5
            t = cv2.remap(img, px.astype(np.float32), py.astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
            r = np.meshgrid((np.arange(40) + .5) / 40, (np.arange(40) + .5) / 40)
            P = np.stack(seen(*(q.ravel() for q in r)), -1)
            hid = np.zeros(len(P), bool)
            for m, box in enumerate(boxes):
                if m != n and low == 0:
                    hid |= hits(eye, P, box)
            hid = cv2.resize(hid.reshape(40, 40).astype(np.float32), (W, H), interpolation=cv2.INTER_LINEAR) > .3
            hid = cv2.dilate(hid.astype(np.uint8), np.ones((max(1, int(H * .8 / h)) * 2 + 1, max(1, int(W * .7 / L)) * 2 + 1), np.uint8)) > 0
            hid |= (px < 0) | (py < 0) | (px > img.shape[1] - 1) | (py > img.shape[0] - 1)
            if .01 < hid.mean() < .85:
                t = filled(t, hid)
            if (n, j) in panes:
                pics.append((n, j, glazed(t, *panes[n, j], h=h, L=L).clip(0, 255))); continue
            soft = cv2.GaussianBlur(t, (0, 0), sigmaX=max(.6, .45 * W / (L * k)), sigmaY=.8 * H / strip)
            pics.append((n, j, (t + .55 * (t - soft)).clip(0, 255)))
    parts = [[None] * 4 for _ in items]
    if not pics:
        return None, parts
    pics.sort(key=lambda p: -p[2].shape[0])
    x = y = row = 0
    at = []
    for n, j, t in pics:                 # rows of them, the tallest first, each with a rim of two pixels
        t = cv2.copyMakeBorder(t, 2, 2, 2, 2, cv2.BORDER_REPLICATE)
        h, w = t.shape[:2]
        if x + w > side:
            x, y, row = 0, y + row, 0
        at.append((n, j, t, x, y)); x, row = x + w, max(row, h)
    W, H = max(x + t.shape[1] for _, _, t, x, y in at), y + row
    sheet = np.zeros((H, W, 3), np.uint8)
    for n, j, t, x, y in at:
        h, w = t.shape[:2]
        sheet[y:y + h, x:x + w] = t
        parts[n][j] = [round(v, 5) for v in ((x + 2) / W, 1 - (y + h - 2) / H, (w - 4) / W, (h - 4) / H)]
    return sheet, parts
