"""Pack built models into a preview page.

One map, one self-contained file:
    python3 -I tools/map3d/make_demo.py <work-dir>/model/<map> <out.html>
Several maps, a page plus maps/<id>.json files loaded when picked (needs a web server):
    python3 -I tools/map3d/make_demo.py --site <out-dir> <id>=<model-dir> ...
The same for the web app's 3D tab, with its own copy of three.js (an unpacked npm package)
and a policy that lets it load nothing from other sites; the ids are callouts.json's:
    python3 -I tools/map3d/make_demo.py --app <three-dir> <out-dir> <id>=<model-dir> ...
"""
import base64, hashlib, json, os, re, shutil, sys

HERE = os.path.dirname(os.path.abspath(__file__))
dumps = lambda d: json.dumps(d, separators=(',', ':'), ensure_ascii=False)


def load(model_dir):
    model = json.load(open(os.path.join(model_dir, 'model.json')))
    uri = lambda name: 'data:image/webp;base64,' + base64.b64encode(open(os.path.join(model_dir, name), 'rb').read()).decode()
    for f in (g for h in model['floors'] for g in (h, *h.get('parts', []))):
        f['texture'] = uri(f['texture'])
        for part in ('skin', 'clean'):
            if part in f:
                f[part]['texture'] = uri(f[part]['texture'])
    if model.get('ground'):
        for g in (model['ground'], model['ground'].get('far')):
            if g:
                g['texture'] = uri(g['texture'])
    for sheet in ('crowns', 'fronts'):
        if model.get('street', {}).get(sheet):
            model['street'][sheet] = uri(model['street'][sheet])
    return model


def write(path, text):
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    print(path, f'{len(text.encode()) / 1e6:.2f} MB')


def own_three(page, three, out):
    """Serve three.js from <out>/three instead of a public host, and allow no other source."""
    cdn = re.search(r'https://cdn[^"]*/three@[\d.]+/', page)[0]
    files = ['LICENSE', 'build/three.module.min.js'] + ['examples/jsm/' + f for f in re.findall(r"from 'three/addons/([^']+)'", page)]
    for f in files:
        to = os.path.join(out, 'three', f)
        os.makedirs(os.path.dirname(to), exist_ok=True)
        shutil.copyfile(os.path.join(three, f), to)
    page = page.replace(cdn + 'build/three.module.js', './three/build/three.module.min.js').replace(cdn, './three/')
    assert 'https://cdn' not in page
    scripts = re.findall(r'<script(?: type="(?:module|importmap)")?>(.*?)</script>', page, re.S)
    sha = ' '.join("'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'" for s in scripts)
    csp = (f"default-src 'none'; script-src 'self' {sha}; style-src 'unsafe-inline'; img-src data: blob:; "
           "connect-src 'self' data: blob:; base-uri 'none'; form-action 'none'")
    return page.replace('<meta charset="utf-8">', f'<meta charset="utf-8">\n<meta http-equiv="Content-Security-Policy" content="{csp}">', 1)


def main(args):
    page = open(os.path.join(HERE, 'viewer.html'), encoding='utf-8').read()
    fill = lambda mark, data: page.replace(mark, dumps(data).replace('</', '<\\/'))
    three = args.pop(1) if args[0] == '--app' else None
    if args[0] not in ('--site', '--app'):
        return write(args[1], fill('/*MODEL*/', load(args[0])))
    out, maps = args[1], []
    os.makedirs(os.path.join(out, 'maps'), exist_ok=True)
    for a in args[2:]:
        mid, folder = a.split('=', 1)
        model = load(folder)
        maps.append({'id': mid, 'name': model['name']})
        write(os.path.join(out, 'maps', mid + '.json'), dumps(model))
    page = fill('/*MAPS*/', maps)
    write(os.path.join(out, 'index.html'), own_three(page, three, out) if three else page)


if __name__ == '__main__':
    main(sys.argv[1:])
