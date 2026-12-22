"""Pack a built model into one self-contained preview page.

Usage: python3 -I tools/map3d/make_demo.py <work-dir>/model/<map> <out.html>
"""
import base64, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main(model_dir, out):
    model = json.load(open(os.path.join(model_dir, 'model.json')))
    uri = lambda name: 'data:image/webp;base64,' + base64.b64encode(open(os.path.join(model_dir, name), 'rb').read()).decode()
    for f in model['floors']:
        f['texture'] = uri(f['texture'])
    if model.get('ground'):
        model['ground']['texture'] = uri(model['ground']['texture'])
    page = open(os.path.join(HERE, 'viewer.html'), encoding='utf-8').read()
    page = page.replace('/*MODEL*/', json.dumps(model, separators=(',', ':')).replace('</', '<\\/'))
    open(out, 'w', encoding='utf-8').write(page)
    print(out, f'{len(page) / 1e6:.1f} MB')


if __name__ == '__main__':
    main(*sys.argv[1:])
