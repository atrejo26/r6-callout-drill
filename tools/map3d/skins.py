"""The look of the walls, taken from the floor pictures that are painted in perspective (lean.py).

There every wall that faces the point the camera hangs over shows its face, squeezed into a strip between its foot and its
top. straighten() cuts these strips out and stretches them to the wall's true size. A wall that faces away is not in the
picture: it gets the plain colours, from skirting to ceiling, of the walls that are seen in the same room. Rooms in which no
wall is seen keep the viewer's plaster. All strips of a floor go into one picture:
    skin = {texture, size: [w, h], rows, strips: [[x, y, w], ...], at: {walls: [polygon: [ring: [strip per edge, -1: none]]]}}
A strip runs along its edge from the ring's point to the next one, and down from the top of the wall (y) to its foot (y + rows).
"""
import cv2
import numpy as np

PER_M, ROWS, WIDE = 56, 96, 2048          # strip pixels per metre along the wall and from top to foot; picture width
OUTER = 20                                # an outer wall needs this many: the viewer's facade is no worse than a blur
FRONT = 2.8                               # metres: shorter pieces of outer wall stay plain
MIN, THIN, CLEAR = 11, 5, 32              # strips seen narrower than MIN picture pixels only lend the room their colours, under THIN nothing; from CLEAR on they are sharp


def edges(shapes, sides, outer=False):
    """(key, polygon, ring, edge, a, b, normal out of the solid) of every indoor (or: outdoor) edge."""
    for key in shapes:
        for i, p in enumerate(shapes[key]):
            for j, ring in enumerate(p):
                R = np.asarray(ring, float)
                N = np.roll(R, -1, 0)
                left = (np.sum(R[:, 0] * N[:, 1] - N[:, 0] * R[:, 1]) > 0) == (j == 0)      # the solid lies left of a -> b
                for q, (a, b) in enumerate(zip(R, N)):
                    l = np.hypot(*(b - a))
                    if l < .5 or ((sides[key][i][j][q] if key in sides else '0') == '1') != outer:
                        continue
                    u = (b - a) / l
                    yield key, i, j, q, a, b, np.array([u[1], -u[0]]) * (1 if left else -1)


def glow(art, K, shapes, sides, mk, m, step=1.2):
    """The light and colour that the painted floor throws on the walls, for walls without a picture of their own: along every
    indoor edge a colour (rrggbb, 80 = no change) at both ends and about every step metres between, blurred over half a metre;
    then < when another wall stands forward at its first end, > for its last: a corner, where less light gets to."""
    stands = cv2.erode(np.maximum.reduce([mk[k] for k in ('walls', 'soft', 'windows')]).astype(np.uint8), np.ones((3, 3), np.uint8))
    ok = (mk['slab'] & (1 - cv2.dilate(np.maximum.reduce([mk[k] for k in ('walls', 'soft', 'windows', 'doors')]), np.ones((5, 5), np.uint8)))).astype(np.float32)
    small = cv2.resize(art[..., :3], ok.shape[::-1], interpolation=cv2.INTER_AREA) if K > 1 else art[..., :3]
    light = (small / 255.).astype(np.float32) ** 2.2
    s = .45 / m
    near = cv2.GaussianBlur(ok, (0, 0), s) + 1e-4
    soft = cv2.GaussianBlur(light * ok[..., None], (0, 0), s) / near[..., None]
    lum = soft @ np.float32([.2126, .7152, .0722]) + 1e-4
    usual = np.median(lum[ok > 0]) if ok.any() else 1
    tone = (soft + .02) / (lum + .02)[..., None]
    tint = tone ** .5 * np.clip((lum / usual) ** .35, .66, 1.3)[..., None]
    h, w = lum.shape
    out = {key: [[[''] * len(r) for r in p] for p in shapes[key]] for key in shapes}
    for key, i, j, q, a, b, n in edges(shapes, sides):
        k = max(1, int(round(np.hypot(*(b - a)) * m / step)))
        p = a + (b - a) * np.linspace(0, 1, k + 1)[:, None] + n * .5 / m
        x, y = np.clip(np.round(p[:, 0]).astype(int), 0, w - 1), np.clip(np.round(p[:, 1]).astype(int), 0, h - 1)
        if near[y, x].max() < .25:                                           # no floor there: the outside of a Basement wall
            continue
        out[key][i][j][q] = ''.join('%02x%02x%02x' % tuple(int(v) for v in np.clip(c * 128, 0, 255)) for c in tint[y, x])
        d = (b - a) / max(np.hypot(*(b - a)), 1e-6)
        for e, way, sign in (a, -d, '<'), (b, d, '>'):
            c = np.round(e + way * .1 / m + n * .2 / m).astype(int)
            if 0 <= c[0] < w and 0 <= c[1] < h and stands[c[1], c[0]]:
                out[key][i][j][q] += sign
    return out


def straighten(art, K, lean, shapes, sides, mk, m):
    """art: the floor picture, K times the size of the masks mk; shapes: rings on the masks' pixels, where they stand;
    m: metres per pixel. Returns the picture of all strips and what goes into the model."""
    solid = np.maximum.reduce([mk[k] for k in ('walls', 'soft', 'windows', 'doors')])
    # the white wall lines of the art, with their soft edges and the dark rim of the cut wall, on the art's own pixels
    grow = lambda q, r: cv2.dilate(q.astype(np.uint8), np.ones((r, r), np.uint8))
    line = cv2.resize(grow(mk['drawn'], 5), art.shape[1::-1], interpolation=cv2.INTER_NEAREST) > 0
    white = cv2.dilate((line & (art[..., :3].min(-1) > 205)).astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7 * K + 1,) * 2))
    bg = art.shape[:2]
    lined = lambda G: white[np.clip(np.round(G[..., 1]).astype(int), 0, bg[0] - 1), np.clip(np.round(G[..., 0]).astype(int), 0, bg[1] - 1)] > 0
    rooms = cv2.connectedComponents((mk['slab'] & (1 - solid)).astype(np.uint8), connectivity=4)[1]
    h, w = solid.shape
    at = lambda img, q: img[np.clip(np.round(q[..., 1]).astype(int), 0, h - 1), np.clip(np.round(q[..., 0]).astype(int), 0, w - 1)]
    top, high = lean.top, lean.top / lean.c                                  # of the walls, of the camera
    z = top * (1 - (np.arange(ROWS) + .5) / ROWS)
    seen, plain, looks = [], [], {}
    for key, i, j, q, a, b, n, out in [(*e, False) for e in edges(shapes, sides)] + [(*e, True) for e in edges(shapes, sides, True)]:
        s = np.linspace(.1, .9, 7)[:, None]
        near = np.concatenate([at(rooms, a + (b - a) * s + n * d) for d in (3, 6, 10)])
        near = near[near > 0]
        room = -1 if out else np.bincount(near).argmax() if len(near) else 0
        mid, l = (a + b) / 2, np.hypot(*(b - a))
        strip = 0 if lean.stands(mid) else -((mid - lean.F) / (1 - lean.c) * lean.c) @ n
        where = (key, i, j, q)
        if strip < (OUTER if out else THIN) or l * m < .3:
            if not out:
                plain.append((where, room))
            continue
        cols = max(4, int(round(l * m * PER_M)))
        foot = a + (b - a) * ((np.arange(cols) + .5) / cols)[:, None]
        G = (lean.F + (foot[None] - lean.F) / (1 - lean.c * (z / top))[:, None, None]) * K + (K - 1) / 2
        im = cv2.remap(art, G[..., 0].astype(np.float32), G[..., 1].astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        bad = lined(G)
        # another wall in front hides everything below the line of sight over its top
        t = np.arange(1.5, max(strip * 1.6, 4), 1.0)
        away = lean.F - foot
        dist = np.hypot(*away.T)
        ray = foot[None] + away[None] / dist[None, :, None] * t[:, None, None] + n * 1.5
        hit = at(solid, ray) > 0
        first = np.where(hit.any(0), t[hit.argmax(0)] / dist, np.inf)
        low = np.where(np.isfinite(first), (top - np.minimum(first, .9) * high) / (1 - np.minimum(first, .9)), -1)
        bad |= z[:, None] < low[None]
        glare = im[..., :3].min(-1) > 238
        if (glare & ~bad).sum() > .3 * (~bad).sum():                         # a white block or line, no wall
            bad |= glare
        if im.shape[2] > 3:
            bad |= im[..., 3] < 200
        if out:
            if bad.mean() < .4:
                seen.append((where, room, im[..., :3], bad, strip))
            continue
        if bad.mean() > .65:
            plain.append((where, room))
            continue
        if strip < MIN:
            plain.append((where, room))
        else:
            seen.append((where, room, im[..., :3], bad, strip))
        looks.setdefault(room, []).append((im[..., :3], bad))
    # outdoors only whole walls, with the windows and doors in them: a short piece beside plain ones is a patch
    span = lambda w: [np.asarray(shapes[w[0]][w[1]][w[2]][(w[3] + k) % len(shapes[w[0]][w[1]][w[2]])], float) for k in (0, 1)]
    long = [span(f[0]) for f in seen if f[1] < 0 and np.hypot(*np.subtract(*span(f[0]))) * m >= FRONT]
    beside = lambda w: any(np.hypot(*(p - q)) * m < .3 for p in span(w) for c in long for q in c)
    seen = [f for f in seen if f[1] >= 0 or np.hypot(*np.subtract(*span(f[0]))) * m >= FRONT or f[0][0] != 'walls' and beside(f[0])]
    colours = {}
    for room, faces in looks.items():
        im, bad = np.concatenate([f[0] for f in faces], 1), np.concatenate([f[1] for f in faces], 1)
        if (~bad).sum(1).max() < PER_M * .8 or not room:
            continue
        enough = max(12, .4 * (~bad).sum(1).max())                           # rows seen on few walls are mostly their upper rims
        rows = np.array([np.median(r[~b], 0) if (~b).sum() > enough else [np.nan] * 3 for r, b in zip(im, bad)])
        ok = ~np.isnan(rows[:, 0])
        if ok.sum() < ROWS * .3:
            continue
        rows = np.stack([np.interp(np.arange(ROWS), np.flatnonzero(ok), rows[ok, c]) for c in range(3)], 1)
        colours[room] = cv2.GaussianBlur(rows.astype(np.float32)[:, None], (1, 5), 0)[:, 0]
    done, index = [], {}
    for where, room, im, bad, strip in seen:
        if bad.any():
            # under the wall's own white line: carry the picture on upwards; elsewhere fill in
            first = np.where((~bad).any(0), (~bad).argmax(0), ROWS)
            r = np.arange(ROWS)[:, None]
            up = (r < first) & (first < ROWS * .6)
            edge = im[np.minimum(first + 1, ROWS - 1), np.arange(im.shape[1])]
            soft = cv2.GaussianBlur(edge[None], (0, 0), 9, borderType=cv2.BORDER_REPLICATE)[0]
            t = np.clip((first - r) / 10, 0, 1)[..., None]                  # no streaks: evens out on the way up
            im = np.where(up[..., None], edge[None] * (1 - t) + soft[None] * t, im).astype(np.uint8)
            im, bad = np.ascontiguousarray(im), bad & ~up
            im = cv2.inpaint(im, bad.astype(np.uint8), 3, cv2.INPAINT_TELEA) if bad.any() else im
            if room in colours:
                far = np.clip(cv2.distanceTransform(cv2.copyMakeBorder(bad.astype(np.uint8), 1, 1, 1, 1, cv2.BORDER_REPLICATE), cv2.DIST_L2, 3)[1:-1, 1:-1] / 14, 0, 1)[..., None]
                im = (im * (1 - far) + colours[room][:, None] * far).astype(np.uint8)
        t = np.clip((strip - MIN) / ((CLEAR if room >= 0 else .7 * CLEAR) - MIN), 0, 1)                      # a narrow strip stretched to a wall is all streaks: keep its tones only
        if t < 1:
            t = t * t * (3 - 2 * t)
            own = cv2.GaussianBlur(np.median(im, 1).astype(np.float32)[:, None], (1, 9), 0)
            # as soft along the wall as it is coarse from top to foot: boards, posters and panels stay to be seen
            im = cv2.GaussianBlur(im, (0, 0), sigmaX=1 + PER_M * .5 * top / strip * (1 - t) ** .5, sigmaY=1, borderType=cv2.BORDER_REPLICATE).astype(np.float32)
            im = np.clip(own + (im - own) * (.6 + .4 * t), 0, 255).astype(np.uint8)
        index[where] = len(done)
        done.append(im)
    for room, c in colours.items():
        index[room] = len(done)
        done.append(np.repeat(c[:, None], 4, 1).round().astype(np.uint8))
    # rows of strips, each with a rim of its own colours
    order, x, y, places, rim = sorted(range(len(done)), key=lambda i: -done[i].shape[1]), 0, 0, {}, 3
    out = np.zeros((0, WIDE, 3), np.uint8)
    shelves = []                                                               # [free from x, y]
    for i in order:
        im = done[i] if done[i].shape[1] <= WIDE - 2 * rim else cv2.resize(done[i], (WIDE - 2 * rim, ROWS), interpolation=cv2.INTER_AREA)
        im = cv2.copyMakeBorder(im, rim, rim, rim, rim, cv2.BORDER_REPLICATE)
        row = next((r for r in shelves if r[0] + im.shape[1] <= WIDE), None)
        if row is None:
            row = [0, len(shelves) * (ROWS + 2 * rim)]
            shelves.append(row)
            out = np.vstack([out, np.zeros((ROWS + 2 * rim, WIDE, 3), np.uint8)])
        out[row[1]:row[1] + im.shape[0], row[0]:row[0] + im.shape[1]] = im
        places[i] = [row[0] + rim, row[1] + rim, im.shape[1] - 2 * rim]
        row[0] += im.shape[1]
    if not done:
        return None, None
    inside = [done[index[w]] for w, room, *_ in seen if room >= 0] + [done[index[c]] for c in colours]
    lum = np.concatenate([d.reshape(-1, 3) for d in inside or done]) @ np.array([.2126, .7152, .0722])
    g = np.clip(np.log(.26) / np.log(np.clip(np.median(lum) / 255, .02, .95) ** .78), .6, 1) * .78
    out = (255 * ((out / 255. + .02) / 1.02) ** g).round().astype(np.uint8)   # the paintings are dark, some almost black
    outdoors = [index[w] for w, room, *_ in seen if room < 0]
    if outdoors:                                                               # beside the viewer's own facades: lifted out of their painted shade
        cut = {i: np.s_[places[i][1] - rim:places[i][1] + ROWS + rim, places[i][0] - rim:places[i][0] + places[i][2] + rim] for i in outdoors}
        lit = np.median(np.concatenate([out[c].reshape(-1, 3) for c in cut.values()]) @ np.array([.2126, .7152, .0722]))
        for c in cut.values():
            out[c] = np.clip(out[c] * np.clip(92 / max(lit, 1), 1, 1.6), 0, 255)
    skin = dict(size=[WIDE, out.shape[0]], rows=ROWS, strips=[places[i] for i in range(len(done))],
                at={key: [[[-1] * len(r) for r in p] for p in shapes[key]] for key in shapes})
    for (key, i, j, q), *_ in seen:                                            # an outer face without a picture keeps the viewer's facade
        skin['at'][key][i][j][q] = index[key, i, j, q]
    for (key, i, j, q), room in plain:
        skin['at'][key][i][j][q] = index.get(room, -1) if room else -1
    return out, skin
