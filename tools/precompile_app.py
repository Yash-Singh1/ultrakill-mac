"""Finish a local developer build after the MSL source audits have run."""
import gc
import json
from pathlib import Path
import sys

from convert_metal import ROOT, UnityPy
from metal_library import precompile


def defaults(source, resources, data):
    # The bootstrap player and the game each read their own copy.
    path = resources / 'unity default resources'
    env = UnityPy.load(str(source))
    for obj in env.objects:
        if obj.type.name == 'Shader':
            obj.save_typetree(precompile(obj.read_typetree()))
    binary = env.file.save()
    path.write_bytes(binary)
    (data / path.name).write_bytes(binary)


def main(app):
    if not app.is_relative_to(ROOT) or app.suffix != '.app':
        raise ValueError('Only a staged app in the development directory may be compiled')
    resources = app / 'Contents/Resources'
    defaults(resources / 'unity default resources', resources, resources / 'Data/Resources')
    rows = json.loads((resources / 'shader-inventory.json').read_text())
    for name in sorted({r['file'] for r in rows if 4 in r['platforms']}):
        if name == 'Resources/unity default resources':
            continue
        path = (resources / 'Data' / name).resolve()
        if not path.is_relative_to(resources / 'Data'):
            raise ValueError(name)
        env = UnityPy.load(str(path))
        changed = False
        for obj in env.objects:
            if obj.type.name != 'Shader':
                continue
            tree = obj.read_typetree()
            if tree.get('platforms') != [14]:
                continue
            binary = precompile(tree)
            if binary is not tree:
                obj.save_typetree(binary)
                changed = True
        if changed:
            temp = path.with_name(path.name + '.pending')
            temp.write_bytes(env.file.save(packer='lz4') if getattr(env.file, 'signature', None) == 'UnityFS'
                             else env.file.save())
            temp.replace(path)
        del env
        gc.collect()


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve())
