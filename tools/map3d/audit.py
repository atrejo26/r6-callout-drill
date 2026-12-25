"""List likely mistakes in a built model: python3 tools/map3d/audit.py <work>/model/<map>

Items standing in a wall, blocking a doorway or taller than the room, items outside their
floor, doors opening onto nothing, and rooms with little in them. Places are in the floor's
own picture pixels, as in props/<map>.json. A list to look through, not a verdict: a wall
cabinet touches its wall, and some rooms are bare in the game too.
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lean as tilt  # noqa: E402
from shapely import affinity
from shapely.geometry import Point, Polygon, box
from shapely.ops import unary_union

FLAT = {'arched', 'beam', 'canopy', 'dome', 'gable', 'hip', 'pyramid', 'shed', 'dish', 'antenna'}


def area(polys):
    return unary_union([Polygon(p[0], p[1:]).buffer(0) for p in polys]) if polys else Polygon()


def main(folder):
    m = json.load(open(os.path.join(folder, 'model.json')))
    storey = m.get('storey', 3.4)
    for f in m['floors']:
        at = tilt.on_art(m, f)
        px = lambda x, y, h=0: '({:.0f},{:.0f})'.format(*at([x, y], h))
        roof = f['name'] == 'Roof'
        walls, slab = area(f['walls'] + f.get('facade', []) + f['soft']), area(f['slab'])
        shapes, out = [], []
        for it in f['props']['items']:
            t, x, y, w, d, r = it[:6]
            g = affinity.translate(affinity.rotate(box(-w / 2, -d / 2, w / 2, d / 2), -r, origin=(0, 0)), x, y)
            h = it[7] if len(it) > 7 and it[7] else 0
            lift = it[9] if len(it) > 9 else 0
            shapes.append((t, x, y, g, h, lift))
            if roof:
                continue
            if t not in FLAT and g.area and g.intersection(walls).area / g.area > 0.35:
                out.append(f'in a wall: {t} {px(x, y, tilt.top_of(t, h or None, lift))}')
            if lift + h > storey - 0.35 and t not in FLAT:
                out.append(f'taller than the room ({lift + h:.1f} m): {t} {px(x, y, lift + h)}')
            if not slab.buffer(0.3).contains(Point(x, y)):
                out.append(f'off the floor: {t} {px(x, y, tilt.top_of(t, h or None, lift))}')
        if not roof:
            low = [s for s in shapes if s[5] < 2 and s[0] not in FLAT]
            for p in f['doors']:
                g = Polygon(p[0])
                x, y = g.centroid.coords[0]
                rect = g.minimum_rotated_rectangle
                hit = [s for s in low if s[3].intersection(rect.buffer(0.35, cap_style=2, join_style=2)).area > 0.12]
                out += [f'doorway {px(x, y)} blocked by {s[0]} {px(s[1], s[2], tilt.top_of(s[0], s[4] or None, s[5]))}' for s in hit]
                if f['n'] > 1 and rect.buffer(0.5).intersection(slab).area < rect.buffer(0.5).area * 0.55:
                    out.append(f'door onto nothing {px(x, y)}')
            solid = walls.union(area(f['doors'] + f['windows']))
            for l in f['labels']:
                if l['room']:
                    near = Point(l['x'], l['y']).buffer(3.5).difference(solid)
                    room = max(getattr(near, 'geoms', [near]), key=lambda g: g.contains(Point(l['x'], l['y'])) * 1e3 + g.area)
                    n = sum(s[3].intersects(room) for s in shapes)
                    if n < 3:
                        out.append(f"bare: {l['name']} {px(l['x'], l['y'])}, {n} items within 3.5 m")
        print(f"{f['name']} ({f['n']}): {len(shapes)} items, {len(out)} to look at")
        for o in sorted(out):
            print('   ', o)


if __name__ == '__main__':
    main(sys.argv[1])
