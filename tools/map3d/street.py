"""The street picture on 1F's pixels, with the street items drawn on it, to place them by:
python3 tools/map3d/street.py <work> <map id> <out.png> [x0 y0 x1 y1]
"""
import json, os, sys
import cv2, numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_model as B
from lxml import etree


def main(work, mid, out, *view):
    root = etree.parse(os.path.join(work, 'svg', mid + '.svg'), etree.XMLParser(huge_tree=True)).getroot()
    pics = B.r6calls.floor_pics(root)
    b = B.frame(root, sorted(n for n in pics if pics[n][0] is not None))
    lay = os.path.join(work, 'layers', mid)                       # as build_model.py left it
    img = cv2.imread(os.path.join(lay, 'street.png'))
    rx, ry, rw, rh = json.load(open(os.path.join(lay, 'marks.json')))['bg']['pic']
    s = img.shape[1] / rw / B.PX                                  # picture pixels per layer pixel
    ox, oy = (b[0] - rx) * B.PX, (b[1] - ry) * B.PX               # layer pixel (0,0) in the picture, in layer pixels
    x0, y0, x1, y1 = map(float, view) if view else (-ox, -oy, img.shape[1] / s - ox, img.shape[0] / s - oy)
    z = min(1600 / (x1 - x0), 1600 / (y1 - y0))
    at = lambda x, y: ((x - x0) * z, (y - y0) * z)
    A = np.float32([[z / s, 0, (-ox - x0) * z], [0, z / s, (-oy - y0) * z]])
    pic = cv2.warpAffine(img, A, (int((x1 - x0) * z), int((y1 - y0) * z)), flags=cv2.INTER_CUBIC)
    model = json.load(open(os.path.join(work, 'model', B.r6calls.MAPS[mid][0], 'model.json')))
    M, H = model['metres_per_px'], model['size'][1]
    slab = next(f for f in model['floors'] if f['n'] == 1)['slab']
    for p in slab:
        cv2.polylines(pic, [np.int32([at(x / M, (H - y) / M) for x, y in p[0]])], True, (255, 255, 255), 2)
    step = next(q for q in (50, 100, 200, 500, 1000) if q * z > 90)
    for v in range(int(x0 // step) * step, int(x1) + 1, step):
        x = int(at(v, 0)[0]); cv2.line(pic, (x, 0), (x, pic.shape[0]), (90, 90, 90), 1); cv2.putText(pic, str(v), (x + 2, 12), 0, .42, (0, 255, 255), 1)
    for v in range(int(y0 // step) * step, int(y1) + 1, step):
        y = int(at(0, v)[1]); cv2.line(pic, (0, y), (pic.shape[1], y), (90, 90, 90), 1); cv2.putText(pic, str(v), (2, y - 3), 0, .42, (0, 255, 255), 1)
    props = json.load(open(os.path.join(B.HERE, 'props', mid + '.json')))
    for t, x, y, w, d, *r in props['floors'].get('street', {}).get('items', []):
        q = cv2.boxPoints((at(x, y), (w * z, d * z), float(r[0] if r else 0) or 0.))
        cv2.polylines(pic, [np.int32(q)], True, (0, 220, 0), 2)
        cv2.line(pic, tuple(np.int32(np.mean(q, 0))), tuple(np.int32((q[1] + q[2]) / 2)), (0, 220, 0), 2)      # to its front or back edge (up at 0 degrees)
        cv2.putText(pic, t, tuple(np.int32(np.mean(q, 0))), 0, .45, (0, 255, 0), 1)
    cv2.imwrite(out, pic)
    print(out, pic.shape[:2], f'{M:.4f} m per pixel')


if __name__ == '__main__':
    main(*sys.argv[1:])
