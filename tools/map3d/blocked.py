"""Rails, parapets and walls that stand across the ends of stairs in built models: python3 tools/map3d/blocked.py <work>/model/<map> ...

The automatic rails run along every open edge, also where a flight arrives; "norail" keeps them away. A line with
"rail" or "parapet" is a mistake; "walls" may be a corner beside the way out, so look at the picture."""
import json, math, os, sys

from shapely.geometry import Polygon
from shapely.ops import unary_union


def shape(polys):
    out = []
    for p in polys or []:
        g = Polygon(p[0]).buffer(0)
        for hole in p[1:]:
            g = g.difference(Polygon(hole).buffer(0))
        out.append(g)
    return unary_union(out)


def main(folders):
    n = 0
    for folder in folders:
        m = json.load(open(os.path.join(folder, 'model.json')))
        M, H, floors = m['metres_per_px'], m['size'][1], m['floors']
        for i, f in enumerate(floors):
            for s in (s for g in (f, *f.get('parts', [])) for s in g.get('props', {}).get('stairs', []) if s['kind'] == 'flight'):
                a = math.radians(s.get('rot', 0))
                up, side = (math.sin(a), math.cos(a)), (math.cos(a), -math.sin(a))
                for end, level in ((1, s['to']), (-1, s['from'])):
                    j = i + round(level)
                    if abs(level - round(level)) > .02 or not 0 <= j < len(floors):
                        continue
                    # from just inside the last step to .6 m beyond it, most of the flight's width
                    x, y = (s[k] + u * end * s['l'] / 2 for k, u in zip('xy', up))
                    way = Polygon([(x + up[0] * end * b + side[0] * c * s['w'] * .42, y + up[1] * end * b + side[1] * c * s['w'] * .42)
                                   for b, c in ((-.12, -1), (.6, -1), (.6, 1), (-.12, 1))])
                    for key in ('rail', 'parapet', 'walls', 'soft', 'windows'):
                        hit = shape(floors[j].get(key)).intersection(way)
                        if hit.area > .004:
                            n += key in ('rail', 'parapet')
                            x0, y0, x1, y1 = hit.bounds
                            print(f"{m['map']} {f['name']}: stairs at {s['x'] / M:.0f},{(H - s['y']) / M:.0f}, {'top' if end > 0 else 'foot'} on {floors[j]['name']}: "
                                  f"{key} x {x0 / M:.0f}-{x1 / M:.0f} y {(H - y1) / M:.0f}-{(H - y0) / M:.0f}")
    print(n, 'rails or parapets across stairs')


if __name__ == '__main__':
    main(sys.argv[1:])
