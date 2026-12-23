"""Pack built models into a preview page.

One map, one self-contained file:
    python3 -I tools/map3d/make_demo.py <work-dir>/model/<map> <out.html>
Several maps, a page plus maps/<id>.json files loaded when picked (needs a web server):
    python3 -I tools/map3d/make_demo.py --site <out-dir> <id>=<model-dir> ...
"""
import base64, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
dumps = lambda d: json.dumps(d, separators=(',', ':'), ensure_ascii=False)


def load(model_dir):
    model = json.load(open(os.path.join(model_dir, 'model.json')))
    uri = lambda name: 'data:image/webp;base64,' + base64.b64encode(open(os.path.join(model_dir, name), 'rb').read()).decode()
    for f in model['floors']:
        f['texture'] = uri(f['texture'])
    if model.get('ground'):
        model['ground']['texture'] = uri(model['ground']['texture'])
    return model


def write(path, text):
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    print(path, f'{len(text.encode()) / 1e6:.2f} MB')


def main(args):
    page = open(os.path.join(HERE, 'viewer.html'), encoding='utf-8').read()
    fill = lambda mark, data: page.replace(mark, dumps(data).replace('</', '<\\/'))
    if args[0] != '--site':
        return write(args[1], fill('/*MODEL*/', load(args[0])))
    out, maps = args[1], []
    os.makedirs(os.path.join(out, 'maps'), exist_ok=True)
    for a in args[2:]:
        mid, folder = a.split('=', 1)
        model = load(folder)
        maps.append({'id': mid, 'name': model['name']})
        write(os.path.join(out, 'maps', mid + '.json'), dumps(model))
    write(os.path.join(out, 'index.html'), fill('/*MAPS*/', maps))


if __name__ == '__main__':
    main(sys.argv[1:])
