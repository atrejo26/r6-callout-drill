"""Neighbouring houses: what their hidden sides wear.

The street picture shows of a house only the sides that face its camera. The others borrow the picture of a side that is
seen well: the one opposite, else one beside it. A side that is hidden behind another house, or painted as too thin a
strip, is plain. sides(items, eye) gives for every house four numbers, south, east, north
and west in its own frame: the side whose picture it wears, or -1 for its plain colour.
Items as furniture() writes them: metres, y up, [type, x, y, w, d, degrees clockwise, colour, height, own colour?, lift]."""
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
        turned = lambda i: (eye[0] - C[i][0]) * (C[(i + 1) % 4][1] - C[i][1]) - (eye[1] - C[i][1]) * (C[(i + 1) % 4][0] - C[i][0]) <= 0
        own = len(it) > 8 and it[8]
        out.append([i if free[i] > .4 else -1 if own or not turned(i) else next((j % 4 for j in (i + 2, i + 1, i + 3) if free[j % 4] > .75), -1) for i in range(4)])
    return out
