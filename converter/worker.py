#!/usr/bin/env python3
"""Offline, hash-checked converter for the supported Windows ULTRAKILL builds."""
from pathlib import Path
import argparse, ctypes, datetime, gc, hashlib, json, os, plistlib, shutil, signal, struct, subprocess, sys, tempfile, uuid, zlib
import bsdiff4
import UnityPy

PAYLOAD = Path(__file__).resolve().parent / 'payload'
DISCARDED_INPUT_DIRECTORIES = {'Plugins'}
DEFAULT_PREFS = {
    'Prefs.json': {'discordIntegration': False, 'levelLeaderboards': True},
    'LocalPrefs.json': {'fullscreen': True, 'vSync': True, 'frameRateLimit': 1,
                        'disabledComputeShaders': True},
}

def profile_preferences(source, import_settings):
    """Read only the game's preference files. Binds and LocalPrefs are separate from saves."""
    result = {name: settings.copy() for name, settings in DEFAULT_PREFS.items()}
    if not import_settings:
        return result
    prefs = source/'Preferences'
    playlists = prefs/'Playlists'
    if prefs.is_symlink() or playlists.is_symlink():
        raise ValueError('Cannot import settings from a linked Preferences or Playlists folder.')
    paths = [prefs/name for name in ('Prefs.json','LocalPrefs.json','Binds.json','Playlist.json')]
    if playlists.is_dir():
        paths += sorted(p for p in playlists.glob('slot*.json') if p.stem[4:].isdigit())
    for path in paths:
        name = path.relative_to(prefs).as_posix()
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f'Expected a regular file at Preferences/{name}.')
        if not path.exists():
            continue
        try:
            raw = path.read_text(encoding='utf-8-sig')
            if not raw.strip():  # The game creates empty playlist slots.
                continue
            content = json.loads(raw)
            if not isinstance(content,dict) and not (name == 'Playlist.json' and isinstance(content,list)):
                raise ValueError('Expected an object')
            if name == 'Binds.json':
                actions = content.get('modifiedActions',{})
                if not isinstance(actions,dict) or any(not isinstance(bindings,list) or
                        any(not isinstance(binding,dict) for binding in bindings) for bindings in actions.values()):
                    raise ValueError('Invalid input bindings')
            json.dumps(content,allow_nan=False)
        except (ValueError,RecursionError) as error:
            raise ValueError(f'Invalid Preferences/{name}. Fix the file or uncheck the settings import.') from error
        if name == 'Prefs.json':
            content = {**result[name], **content, 'discordIntegration': False}
        elif name == 'LocalPrefs.json':
            content = {**result[name], **content, 'disabledComputeShaders':True}
        result[name] = content
    return result

def discarded_input_file(name):
    return Path(name).parts[0] in DISCARDED_INPUT_DIRECTORIES

def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(8*1024*1024), b''): h.update(chunk)
    return h.hexdigest()

def emit(progress, message, **extra):
    print(json.dumps(dict(event='progress', progress=progress, message=message, **extra)), flush=True)

def source_root(path):
    root = Path(path).expanduser().resolve(strict=True)
    if root.name == 'ULTRAKILL_Data': root = root.parent
    choices = [root, root/'ULTRAKILL', root/'steamapps/common/ULTRAKILL', root/'common/ULTRAKILL']
    matches = [p for p in choices if (p/'ULTRAKILL_Data/Managed/Assembly-CSharp.dll').is_file()]
    if not matches: raise ValueError('Choose the game folder containing ULTRAKILL_Data, the Steam library, or the downloaded depot version folder.')
    root = matches[0]
    if root.suffix == '.app': raise ValueError('Choose the original Windows files, not a converted Mac app.')
    return root

def validate(source, payload=PAYLOAD):
    source = Path(source).resolve()
    manifest = json.loads((payload/'manifest.json').read_text())
    root = source/'ULTRAKILL_Data'
    if root.is_symlink(): raise ValueError('Game data may not contain symlinks: ULTRAKILL_Data')
    identity_file = root/'Managed/Assembly-CSharp.dll'
    if identity_file.is_symlink() or identity_file.parent.is_symlink():
        raise ValueError('Game data may not contain symlinks: Managed/Assembly-CSharp.dll')
    identity = digest(identity_file)
    profile = next((p for p in manifest['profiles'] if p['assembly_sha256'] == identity), None)
    if not profile: raise ValueError('This game build is not supported by the packaged patches. Supported builds: '+', '.join(p['name'] for p in manifest['profiles'])+'. New builds need a new verified patch pack.')
    expected = {name for name in profile['files'] if not discarded_input_file(name)}
    # Only manifest files are used. Extras, including Windows plugins and
    # Finder metadata, are neither validated nor copied into the output.
    missing = []
    for name in sorted(expected):
        file = root/name
        if file.is_symlink() or any(p.is_symlink() for p in file.parents if p != root.parent):
            raise ValueError('Game data may not contain symlinks: '+name)
        if not file.is_file(): missing.append(name)
    if missing:
        raise ValueError('Game files differ from the supported build. Missing: '+', '.join(missing[:5]))
    for i, name in enumerate(sorted(expected)):
        checksum = profile['files'][name]
        file = root/name
        if file.is_symlink() or any(p.is_symlink() for p in file.parents if p != root.parent):
            raise ValueError('Game data may not contain symlinks: '+name)
        if digest(file) != checksum: raise ValueError('Game file does not match this supported build: '+name+'. Verify the Windows installation in Steam first.')
        if i % 20 == 0: emit(2+10*i/len(expected), 'Checking input files', detail=name)
    return profile

def clone(source, destination):
    source, destination = Path(source), Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(['/bin/cp', '-cR', str(source), str(destination)], capture_output=True, text=True)
    if result.returncode:
        if destination.exists(): shutil.rmtree(destination) if destination.is_dir() else destination.unlink()
        if source.is_dir(): shutil.copytree(source, destination, symlinks=True)
        else: shutil.copy2(source, destination)

def copy_game_data(source, destination, profile):
    allowed = set()
    for name in profile['files']:
        if discarded_input_file(name): continue
        file = Path(name)
        allowed.add(file)
        allowed.update(file.parents)
    def ignore(directory, names):
        relative = Path(directory).relative_to(source)
        return [name for name in names if relative/name not in allowed]
    # Keep APFS clones for required files without copying unrelated files or
    # following links in ignored directories.
    shutil.copytree(source, destination, ignore=ignore, copy_function=clone)

def patched_bytes(old, spec, payload):
    if hashlib.sha256(old).hexdigest() != spec['before']: raise ValueError('Patch input checksum changed.')
    patch = payload/spec['patch']
    if digest(patch) != spec['patch_sha256']: raise ValueError('The converter patch pack is damaged.')
    result = zlib.decompress(patch.read_bytes()) if spec.get('codec') == 'zlib' else bsdiff4.patch(old, patch.read_bytes())
    if hashlib.sha256(result).hexdigest() != spec['after']: raise ValueError('Patch output checksum failed.')
    return result

def publish(source, destination, *, swap=False):
    # RENAME_EXCL for new installations. RENAME_SWAP leaves the old bundle
    # in the staging area until the verified replacement is in place.
    libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
    fn = libc.renamex_np
    fn.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    if fn(os.fsencode(source), os.fsencode(destination), 2 if swap else 4):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(destination))

def installed_profile(app, expected):
    if app.is_symlink() or not app.is_dir():
        raise ValueError('The installed Mac app is missing or has moved.')
    contents = app/'Contents'
    resources = contents/'Resources'
    seed = resources/'ProfileSeed'
    info = contents/'Info.plist'
    config = resources/'converter-profile.json'
    if any(p.is_symlink() for p in (contents, resources, info, config, seed)) or not seed.is_dir():
        raise ValueError('The installed Mac app has an unexpected layout.')
    profile = json.loads(config.read_text())
    if (str(uuid.UUID(expected)) != expected.lower() or profile.get('profile_id') != expected
            or plistlib.loads(info.read_bytes()).get('CFBundleIdentifier') != 'local.ultrakill.converted.'+expected):
        raise ValueError('The installed Mac app no longer matches the linked save profile.')
    if any(p.is_symlink() for p in seed.rglob('*')):
        raise ValueError('The original profile contains a symbolic link.')
    # Check again at publication in case the game opened during conversion.
    processes = subprocess.check_output(['/bin/ps', '-axo', 'comm='], text=True, errors='replace')
    binaries = (contents/'MacOS').resolve()
    if any(Path(line.strip()).parent.resolve() == binaries for line in processes.splitlines()
           if line.strip().endswith(('/UnityPlayer','/ULTRAKILL'))):
        raise ValueError('Quit ULTRAKILL before reconverting.')
    stat = app.stat()
    return (stat.st_dev, stat.st_ino, stat.st_mtime_ns), profile

def install_chess_engine(data, profile, payload):
    spec = profile.get('chess_engine')
    if not spec: return
    name = spec['file']
    if Path(name).name != name or not name.endswith('.exe'):
        raise ValueError('Invalid chess engine payload path.')
    engine = payload/profile['helpers']/name
    if digest(engine) != spec['sha256'] or architectures(engine) != {'arm64', 'x86_64'}:
        raise ValueError('The native chess engine payload is damaged.')
    archive = payload/spec['source_archive']
    if digest(archive) != spec['source_sha256']:
        raise ValueError('The chess engine source archive is damaged.')
    directory = data/'StreamingAssets/ChessEngine'
    # Preserve Stockfish's shipped source and license. The unchanged game
    # discovers *.exe, including this native universal Mach-O executable.
    for old in directory.glob('*.exe'): old.unlink()
    shutil.copy2(engine, directory/name)
    (directory/name).chmod(0o755)
    shutil.copy2(archive, directory/'stockfish-macos-source.tar.gz')

def architectures(path):
    with path.open('rb') as f: header=f.read(4096)
    formats={b'\xca\xfe\xba\xbe':('>',20),b'\xbe\xba\xfe\xca':('<',20),b'\xca\xfe\xba\xbf':('>',32),b'\xbf\xba\xfe\xca':('<',32)}
    if header[:4] not in formats: raise ValueError('Expected a universal Mach-O binary: '+str(path))
    endian,stride=formats[header[:4]];count=struct.unpack_from(endian+'I',header,4)[0]
    cpus={0x0100000c:'arm64',0x01000007:'x86_64'}
    return {cpus.get(struct.unpack_from(endian+'I',header,8+i*stride)[0],'unknown') for i in range(count)}

def convert(source, output, import_saves=False, payload=PAYLOAD, *, steam_install=False, reconvert_profile=None, development=False, import_settings=False, show_fps=False):
    source = source_root(source)
    requested = Path(output).expanduser().absolute()
    if requested.is_symlink(): raise ValueError('The output already exists as a symbolic link. Choose a new app path.')
    output = requested.parent.resolve()/requested.name
    if output.suffix.lower() != '.app': raise ValueError('The output filename must end in .app.')
    if steam_install:
        if import_settings:
            raise ValueError('Settings import is available only for standalone conversions.')
        # Only the managed bundle may be published alongside Steam's Windows files.
        if output != source/'ULTRAKILL.app' or not (source/'ULTRAKILL.exe').is_file():
            raise ValueError('Steam setup requires ULTRAKILL.app beside ULTRAKILL.exe.')
    elif output.is_relative_to(source) or source.is_relative_to(output):
        raise ValueError('Choose an output outside the original game directory.')
    if reconvert_profile is not None:
        if not steam_install or import_saves:
            raise ValueError('Reconversion requires a managed Steam app and its existing Mac profile.')
        previous, old_config = installed_profile(output, reconvert_profile)
    elif output.exists() or output.is_symlink():
        raise ValueError('The output already exists. Choose a new output folder or app name.')
    # Managed apps use the current Steam files directly, including later downloads.
    if steam_install:
        import_saves = False
    preferences = profile_preferences(source, import_settings)
    emit(1, 'Recognizing the Windows build')
    profile = validate(source, payload)
    emit(13, 'Input verified', build=profile['name'])
    # Require enough space for non-cloning filesystems and asset rewrites.
    ancestor = output.parent
    while not ancestor.exists(): ancestor = ancestor.parent
    clone_supported = False
    with tempfile.TemporaryDirectory(prefix='.ultrakill-space-check-',dir=ancestor) as probe:
        libc=ctypes.CDLL('/usr/lib/libSystem.B.dylib',use_errno=True)
        clonefile=libc.clonefile
        clonefile.argtypes=[ctypes.c_char_p,ctypes.c_char_p,ctypes.c_int]
        clone_supported=clonefile(os.fsencode(source/'ULTRAKILL_Data/Managed/UnityEngine.CoreModule.dll'),os.fsencode(Path(probe)/'probe'),0)==0
    written_files = profile['shader_files'] if clone_supported else profile['files']
    seed_names=['Cybergrind','Palettes']+(['Saves'] if import_saves else [])
    if reconvert_profile:
        original_seed = output/'Contents/Resources/ProfileSeed'
        seed_bytes = sum(p.stat().st_size for p in original_seed.rglob('*') if p.is_file())
    else:
        seed_bytes=sum(p.stat().st_size for name in seed_names if (source/name).is_dir() for p in (source/name).rglob('*') if p.is_file())
    required = sum((source/'ULTRAKILL_Data'/name).stat().st_size for name in written_files if not discarded_input_file(name)) + 300*1024*1024 + seed_bytes
    if shutil.disk_usage(ancestor).free < required:
        raise ValueError(f'Conversion needs at least {required/(1024**3):.1f} GB free at the output location, including room for rewritten assets.')
    if not steam_install: output.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='.ultrakill-convert-', dir=output.parent))
    try:
        app = work/output.name
        emit(15, 'Copying the universal Mac runtime')
        clone(payload/('template.app' if development else 'release.app'), app)
        contents = app/'Contents'; data = contents/'Resources/Data'
        emit(20, 'Copying game assets')
        copy_game_data(source/'ULTRAKILL_Data', data, profile)
        (contents/'StreamingAssets').symlink_to('Resources/Data/StreamingAssets')
        # Do not change source permissions or attributes, including read-only sources.
        for file in data.rglob('*'):
            if file.is_file() and not file.is_symlink(): file.chmod(file.stat().st_mode | 0o200)
        emit(30, 'Installing native runtime libraries and game fixes')
        for file in (data/'Managed').glob('*.dll'):
            replacement = payload/'bcl'/file.name
            if not replacement.exists(): replacement = payload/'bcl/Facades'/file.name
            if replacement.exists():
                shutil.copy2(replacement, file)
                config = replacement.with_name(replacement.name+'.config')
                if config.exists(): shutil.copy2(config, file.with_name(file.name+'.config'))
        for name, spec in profile['binary_patches'].items():
            (data/name).write_bytes(patched_bytes((source/'ULTRAKILL_Data'/name).read_bytes(), spec, payload))
        for name in ['PortProbe.dll', 'MacBloodRenderer.dll']:
            shutil.copy2(payload/profile['helpers']/name, data/'Managed'/name)
        for name in DISCARDED_INPUT_DIRECTORIES:
            if (data/name).exists(): shutil.rmtree(data/name)
        (contents/'Plugins').mkdir(exist_ok=True)
        shutil.copy2(payload/profile['helpers']/'lib_burst_generated.bundle', contents/'Plugins/lib_burst_generated.bundle')
        install_chess_engine(data, profile, payload)
        shutil.copy2(payload/'unity default resources', data/'Resources/unity default resources')
        boot = data/'boot.config'
        lines = boot.read_text().splitlines() if boot.exists() else []
        lines = [s for s in lines if s.split('=',1)[0] not in ('gfx-enable-gfx-jobs','gfx-enable-native-gfx-jobs')]
        boot.write_text('gfx-enable-gfx-jobs=0\ngfx-enable-native-gfx-jobs=0\n'+'\n'.join(lines)+'\n')
        catalog_file = data/'StreamingAssets/aa/catalog.json'
        catalog = json.loads(catalog_file.read_text())
        catalog['m_InternalIds'] = [p.replace('\\','/') for p in catalog['m_InternalIds']]
        catalog_file.write_text(json.dumps(catalog, separators=(',',':')))
        emit(36, 'Applying verified Metal shaders')
        shaders = profile['shader_files']
        converted_count = 0
        for i, (filename, specs) in enumerate(shaders.items()):
            env = UnityPy.load(str(data/filename))
            objects = {(o.assets_file.name,str(o.path_id)):o for o in env.objects}
            for spec in specs:
                obj = objects[(spec['asset'],spec['id'])]
                if obj.type.name != 'Shader': raise ValueError('Shader object layout changed.')
                obj.set_raw_data(patched_bytes(obj.get_raw_data(),spec,payload))
                converted_count += 1
            # Retain compression for UnityFS bundles rather than expanding them.
            saved=env.file.save(packer='lz4') if getattr(env.file,'signature',None)=='UnityFS' else env.file.save()
            (data/filename).write_bytes(saved)
            del env, objects, saved; gc.collect()
            verified = UnityPy.load(str(data/filename))
            checks = {(s['asset'],s['id']):s['after'] for s in specs}
            for obj in verified.objects:
                key=(obj.assets_file.name,str(obj.path_id))
                if key in checks and hashlib.sha256(obj.get_raw_data()).hexdigest()!=checks.pop(key):
                    raise ValueError('The saved shader bundle failed verification: '+filename)
            if checks: raise ValueError('A shader is missing from the saved bundle: '+filename)
            del verified; gc.collect()
            emit(36+48*(i+1)/len(shaders),'Applying verified Metal shaders', detail=filename)
        emit(86, 'Keeping the existing Mac save profile' if reconvert_profile else 'Preparing an isolated Mac save profile')
        profile_id = reconvert_profile or str(uuid.uuid4())
        if reconvert_profile:
            import_saves = old_config.get('imported_windows_saves', False)
        config = {'profile_id':profile_id, 'source':str(source), 'build':profile['name'], 'imported_windows_saves':import_saves, 'show_fps':show_fps, 'steam_install':steam_install}
        (contents/'Resources/converter-profile.json').write_text(json.dumps(config,indent=2)+'\n')
        seed = contents/'Resources/ProfileSeed'
        if reconvert_profile:
            # The launcher may not have initialized this profile yet.
            clone(original_seed, seed)
        else:
            seed.mkdir()
            for name in seed_names:
                original = source/name
                if original.is_dir():
                    if original.is_symlink() or any(p.is_symlink() for p in original.rglob('*')):
                        raise ValueError('Save/custom content contains a symlink: '+name)
                    shutil.copytree(original,seed/name)
            for name in ['Saves','Preferences','Mods']: (seed/name).mkdir(exist_ok=True)
            for name, settings in preferences.items():
                dest = seed/'Preferences'/name
                dest.parent.mkdir(parents=True,exist_ok=True)
                dest.write_text(json.dumps(settings,indent=2)+'\n',encoding='utf-8')
        info_path = contents/'Info.plist'; info = plistlib.loads(info_path.read_bytes())
        info['CFBundleExecutable'] = 'ULTRAKILL'
        info['CFBundleIdentifier'] = 'local.ultrakill.converted.'+profile_id
        info['CFBundleName'] = 'ULTRAKILL'; info['CFBundleDisplayName'] = 'ULTRAKILL'
        info_path.write_bytes(plistlib.dumps(info))
        shutil.copy2(payload/'GameLauncher',contents/'MacOS/ULTRAKILL')
        (contents/'MacOS/ULTRAKILL').chmod(0o755)
        report = dict(config, unity_version='2022.3.29f1', development_build=development, architectures=['arm64','x86_64'], minimum_macos='11.0', shaders_converted=converted_count, input_verified=True, patch_pack_version=1, portal_visibility_cache=profile.get('portal_visibility_cache',False), native_chess_engine=bool(profile.get('chess_engine')))
        (contents/'Resources/conversion-report.json').write_text(json.dumps(report,indent=2)+'\n')
        emit(93, 'Signing the app bundle')
        subprocess.run(['/usr/bin/codesign','--force','--deep','--sign','-',str(app)], check=True, stdout=sys.stderr)
        subprocess.run(['/usr/bin/codesign','--verify','--deep','--strict',str(app)],check=True,stdout=sys.stderr)
        for rel in profile['universal_binaries'] + ['Contents/MacOS/ULTRAKILL']:
            if architectures(app/rel) != {'arm64','x86_64'}:
                raise ValueError('A native library is not universal: '+rel)
        emit(98, 'Saving the finished app')
        if reconvert_profile:
            if installed_profile(output, reconvert_profile) != (previous, old_config):
                raise ValueError('The Mac app changed during conversion. Try again.')
            # Finish the atomic exchange and cleanup if Cancel races with publication.
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        publish(app,output,swap=bool(reconvert_profile))
        print(json.dumps(dict(event='complete',progress=100,message='Conversion complete',app=str(output),report=report)),flush=True)
        return output
    finally:
        shutil.rmtree(work,ignore_errors=True)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path)
    p.add_argument('--import-saves',action='store_true');p.add_argument('--inspect',action='store_true')
    p.add_argument('--steam-install', action='store_true')
    p.add_argument('--import-settings',action='store_true',help='Import input bindings, preferences and playlists into a new standalone profile.')
    p.add_argument('--development',action='store_true',help='Use the Unity development player and its in-game error console.')
    p.add_argument('--show-fps',action='store_true',help='Show the FPS counter when the game starts.')
    p.add_argument('--reconvert-profile')
    p.add_argument('--payload',type=Path,default=PAYLOAD)
    a=p.parse_args()
    def cancelled(*_): raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM,cancelled)
    try:
        if a.inspect:
            profile=validate(source_root(a.source),a.payload)
            print(json.dumps(dict(event='inspection',build=profile['name'],supported=True)),flush=True)
        else:
            if a.output is None: p.error('--output is required for conversion')
            convert(a.source,a.output,a.import_saves,a.payload,steam_install=a.steam_install,reconvert_profile=a.reconvert_profile,development=a.development,import_settings=a.import_settings,show_fps=a.show_fps)
    except KeyboardInterrupt:
        print(json.dumps(dict(event='cancelled',message='Conversion cancelled. Partial output removed.')),flush=True);return 130
    except Exception as e:
        print(json.dumps(dict(event='error',message=str(e))),flush=True);return 1
    return 0

if __name__=='__main__': raise SystemExit(main())
