"""Outlines in built models that cross themselves: python3 tools/map3d/crossed.py <work>/model/<map> ...

Such an outline is filled wrongly on screen: a wall or floor shows a hole or a flap. Should print 0 crossings."""
import json, os, sys


def cross(a, b, c, d):
    side = lambda p, q, r: (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0


def is_polys(v):
    for _ in range(4):
        if not isinstance(v, list) or not v:
            return False
        v = v[0]
    return isinstance(v, (int, float))


def main(folders):
    n = 0
    for folder in folders:
        m = json.load(open(os.path.join(folder, 'model.json')))
        M, H = m['metres_per_px'], m['size'][1]
        for f in (g for h in m['floors'] for g in (h, *h.get('parts', []))):
            for key, polys in f.items():
                for i, p in enumerate(polys if key != 'sides' and is_polys(polys) else []):
                    edges = [(r[j], r[(j + 1) % len(r)]) for r in p for j in range(len(r))]
                    for x, e in enumerate(edges):
                        if any(cross(*e, *o) for o in edges[x + 1:]):
                            n += 1
                            print(m['map'], f['name'], key, i, 'near ({:.0f},{:.0f})'.format(e[0][0] / M, (H - e[0][1]) / M))
    print(n, 'crossings')


if __name__ == '__main__':
    main(sys.argv[1:])
