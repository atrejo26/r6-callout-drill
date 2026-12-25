"""The floor under things that stand on legs. The art shows only the top of a table, and the floor's picture has it too, so
that seen from the side it lay on the floor a second time. For each such thing this makes a small patch of floor, filled in from
the floor beside it and a little in the shade; the patches of a floor share one picture."""
import cv2
import numpy as np

import lean as tilt

LEGS = {'sofa', 'armchair', 'bed', 'half', 'potted', 'bin', 'urn', 'table', 'desk', 'round', 'bench', 'chair', 'tub', 'stool', 'pooltable', 'piano'}      # or on low feet, with the floor seen below
RIM = 4                # layer pixels a patch reaches past the thing
WIDE = 1024


def patches(a, K, mk, extra, M, lean=None):
    """a: the finished picture (RGBA) of a floor, K times the size of the masks mk; extra: what stands there, where it stands.
    -> the shared picture and per patch [x, y, w, d, deg, u0, v0, u1, v1], place and size in layer pixels; None if there is nothing."""
    size, boxes = mk['slab'].shape, []
    need, solid, shade = (np.zeros(size, np.uint8) for _ in range(3))
    for it in extra.get('items', []):
        kind, box, lift = it[0], [*map(float, it[1:5]), float((it[5] if len(it) > 5 else 0) or 0)], (it[8] if len(it) > 8 else 0) or 0
        if kind == 'beam' and not lean and (it[6] or 0) >= 1.9 and min(box[2:4]) < 34:      # hangs over an archway, painted on the floor below it
            box[2:4] = [v + 6 for v in box[2:4]]
            m = tilt.shape(size, [*box[:2], box[2] + 2 * RIM, box[3] + 2 * RIM, box[4]], False)
            if (mk['slab'] | mk['walls'])[m > 0].mean() > .97:  # and not over a stairwell
                boxes.append(box)
                need |= m
            continue
        if tilt.off(it) or lift > 1.3:
            continue
        wide = tilt.shape(size, [*box[:2], box[2] + 2 * RIM, box[3] + 2 * RIM, box[4]], kind in tilt.ROUND)
        if (kind in LEGS and lift < .3 or lift >= .3 and not (len(it) > 7 and it[7])) and min(box[2:4]) * M > .22:
            boxes.append(box)
            need |= wide
            shade |= tilt.shape(size, box, kind in tilt.ROUND)
        else:
            solid |= wide
    for q in extra.get('paths', []):
        pts = np.round(np.array([p[:2] for p in q[2]], float)).astype(np.int32)
        if q[0] in ('platform', 'earth'):
            m = cv2.fillPoly(np.zeros(size, np.uint8), [pts], 1)
            if len(q) > 5 and .3 <= (q[5] or 0) <= 1.3 and not q[4]:
                x0, y0, x1, y1 = *pts.min(0), *pts.max(0)
                boxes.append([(x0 + x1) / 2, (y0 + y1) / 2, float(x1 - x0), float(y1 - y0), 0.])
                need |= cv2.dilate(m, np.ones((2 * RIM + 1,) * 2, np.uint8))
                shade |= m
            else:
                solid |= m
        elif q[0] in ('counter', 'lowwall'):
            cv2.polylines(solid, [pts], False, 1, int(q[1]) + 4)
    if not boxes:
        return None
    if K > 1:
        a = cv2.resize(a, size[::-1], interpolation=cv2.INTER_AREA)
    wall = np.maximum.reduce([mk[k] for k in ('walls', 'soft', 'windows', 'doors', 'facade') if k in mk])
    known = mk['slab'] & (a[..., 3] > 230) & (1 - need) & (1 - solid) & (1 - cv2.dilate(wall, np.ones((9, 9), np.uint8)))
    rgb = tilt.refill(a[..., :3].copy(), need & (1 - wall), known.astype(np.uint8), wall & (1 - need))
    dark = 1 - .42 * cv2.GaussianBlur(shade.astype(np.float32), (0, 0), .09 / M)
    rgb = (rgb * dark[..., None]).clip(0, 255).astype(np.uint8)
    cut = []
    for x, y, w, d, deg in boxes:                               # each one upright, soft at its edges
        W, D = int(np.ceil(w)) + 2 * RIM, int(np.ceil(d)) + 2 * RIM
        U, V = tilt.axes(deg)
        at = np.array([x, y]) - U * (W - 1) / 2 - V * (D - 1) / 2
        c = cv2.warpAffine(rgb, np.float32([[U[0], V[0], at[0]], [U[1], V[1], at[1]]]), (W, D), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
        i, j = np.meshgrid(np.arange(W), np.arange(D))
        edge = np.minimum.reduce([i, j, W - 1 - i, D - 1 - j]).astype(np.float32)
        cut.append(np.dstack([c, (np.clip(edge / (RIM - 1), 0, 1) * 255).astype(np.uint8)]))
    order, x, y, row, spot = sorted(range(len(cut)), key=lambda i: -cut[i].shape[0]), 0, 0, 0, {}
    wide = max(WIDE, max(c.shape[1] for c in cut))
    for i in order:
        h, w = cut[i].shape[:2]
        if x + w > wide:
            x, y, row = 0, y + row + 1, 0
        spot[i], x, row = (x, y), x + w + 1, max(row, h)
    sheet = np.zeros((y + row, wide, 4), np.uint8)
    out = []
    for i, c in enumerate(cut):
        (x, y), (h, w) = spot[i], c.shape[:2]
        sheet[y:y + h, x:x + w] = c
        b = boxes[i]
        out.append([b[0], b[1], w, h, b[4], *(round(v, 5) for v in (x / wide, y / sheet.shape[0], (x + w) / wide, (y + h) / sheet.shape[0]))])
    return sheet, out
