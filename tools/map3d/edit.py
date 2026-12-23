"""Change props/<map id>.json without disturbing its layout: python3 tools/map3d/edit.py <map id> < edits

The edits are Python lines read from stdin; nothing is saved if one of them fails:
    rm('1', ['chair', 812, 640, 20, 20, 90])      take out an item, given exactly as it stands in the file
    add('1', ['table', 800, 640, 60, 30, 0])      add items
    put('1', 'norail', [100, 200, 140, 210])      add to another list (stairs, paths, erase, add.doors ...); made if missing
    cut('1', 'erase', [10, 10, 20, 20])           take one value out of such a list
    setkey('street', 'open', [...])               set or replace a key; None deletes it
Floors are '0', '1', ... and 'street'; d is the file as it was at the start."""
import json, os, sys

D = json.JSONDecoder()


class Props:
    def __init__(self, text):
        self.s = text

    def ws(self, i):
        while self.s[i] in ' \t\r\n':
            i += 1
        return i

    def members(self, i):
        """{key: (start of key, start of value, end of value)} of the object that starts at i"""
        out, i = {}, self.ws(i + 1)
        while self.s[i] != '}':
            k, j = D.raw_decode(self.s, i)
            v = self.ws(self.ws(j) + 1)
            e = D.raw_decode(self.s, v)[1]
            out[k] = (i, v, e)
            i = self.ws(e)
            if self.s[i] == ',':
                i = self.ws(i + 1)
        return out

    def floor(self, n):
        return self.members(self.members(self.ws(0))['floors'][1])[n]

    def where(self, n, key):
        o = self.floor(n)[1]
        for k in key.split('.')[:-1]:
            o = self.members(o)[k][1]
        return o, self.members(o).get(key.split('.')[-1])

    def cut(self, n, key, val):
        o, m = self.where(n, key)
        assert m, ('no such key', n, key)
        found, i = [], self.ws(m[1] + 1)
        while self.s[i] != ']':
            x, e = D.raw_decode(self.s, i)
            found.append((x, i, e))
            i = self.ws(e)
            if self.s[i] == ',':
                i = self.ws(i + 1)
        q = next((q for q, f in enumerate(found) if f[0] == val), None)
        assert q is not None, ('not found', n, key, val)
        a, b = found[q][1:]
        if q + 1 < len(found):
            b = found[q + 1][1]
        elif q:
            a = found[q - 1][2]
        self.s = self.s[:a] + self.s[b:]

    def setkey(self, n, key, val):
        o, m = self.where(n, key)
        name = key.split('.')[-1]
        if m and val is not None:
            self.s = self.s[:m[1]] + json.dumps(val) + self.s[m[2]:]
        elif val is not None:
            self.s = self.s[:o + 1] + f'{json.dumps(name)}: {json.dumps(val)}' + ('' if self.s[self.ws(o + 1)] == '}' else ', ') + self.s[self.ws(o + 1):]
        elif m:
            a, e = m[0], self.ws(m[2])
            if self.s[e] == ',':
                self.s = self.s[:a] + self.s[self.ws(e + 1):]
            else:
                b = len(self.s[:a].rstrip())
                self.s = self.s[:b - 1 if self.s[b - 1] == ',' else b] + self.s[m[2]:]

    def put(self, n, key, *vals):
        if '.' in key and key.split('.')[0] not in self.members(self.floor(n)[1]):
            self.setkey(n, key.split('.')[0], {})
        m = self.where(n, key)[1]
        if not m:
            return self.setkey(n, key, list(vals))
        q = len(self.s[:m[2] - 1].rstrip())
        self.s = self.s[:q] + ('' if self.s[q - 1] == '[' else ', ') + ', '.join(json.dumps(v) for v in vals) + self.s[q:]


def main(mid):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'props', mid + '.json')
    p = Props(open(path, encoding='utf-8').read())
    exec(sys.stdin.read(), dict(d=json.loads(p.s), put=p.put, cut=p.cut, setkey=p.setkey,
                                rm=lambda n, item, key='items': p.cut(n, key, item), add=lambda n, *items: p.put(n, 'items', *items)))
    json.loads(p.s)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(p.s)
    print('saved', mid)


if __name__ == '__main__':
    main(sys.argv[1])
