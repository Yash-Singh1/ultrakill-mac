"""Smoke-test a converted game with a private profile, optionally via Steam Play."""
from pathlib import Path
import argparse
import contextlib
import json
import os
import subprocess
import tempfile
import time

HERE = Path(__file__).resolve().parent
VERIFY = HERE / 'verification'


@contextlib.contextmanager
def launch_command(app, arch, tool, env):
    prefix = ['/usr/bin/arch', '-' + arch]
    if not tool:
        yield prefix + [str(app / 'Contents/MacOS/ULTRAKILL')]
        return
    with tempfile.TemporaryDirectory(prefix='Steam test ', dir=VERIFY) as library:
        steam = Path(library)
        game = steam / 'steamapps/common/ULTRAKILL'
        game.mkdir(parents=True)
        manager = prefix + [str(tool.resolve()), '--steam-root', str(steam)]
        subprocess.run(manager + ['install', str(app)], check=True, stdout=subprocess.DEVNULL)
        try:
            env.update(SteamAppId='1229490', SteamGameId='1229490', STEAM_COMPAT_APP_ID='1229490',
                       STEAM_COMPAT_INSTALL_PATH=str(game), ULTRAKILL_MAC_STEAM_CHECK='1')
            runner = steam / 'compatibilitytools.d/ultrakill_native/run'
            yield prefix + [str(runner), 'waitforexitandrun', str(game / 'ULTRAKILL.exe')]
        finally:
            subprocess.run(manager + ['uninstall'], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app', type=Path)
    parser.add_argument('--arch', choices=['arm64', 'x86_64'], default='arm64')
    parser.add_argument('--tag', default='depot')
    parser.add_argument('--render', action='store_true')
    parser.add_argument('--steam-tool', type=Path, help='Test the packaged ULTRAKILLSteamTool and read-only Steamworks callbacks. Requires a signed-in Steam client.')
    args = parser.parse_args()
    if not args.tag or Path(args.tag).name != args.tag:
        parser.error('Choose a tag without path separators.')
    app = args.app.resolve()
    name = args.tag + '-' + args.arch
    profile = VERIFY / 'profiles' / name
    profile.mkdir(parents=True, exist_ok=True)
    log = VERIFY / (name + ('-rendered' if args.render else '') + '.log')
    conversion = json.loads((app / 'Contents/Resources/conversion-report.json').read_text())
    env = os.environ.copy()
    env.update(ULTRAKILL_MAC_TEST_MUTE='1', ULTRAKILL_MAC_DATA_PATH=str(profile / 'ULTRAKILL_Data'),
               ULTRAKILL_MAC_START_SCENE='Main Menu')
    options = ['-batchmode', '-noaudio', '-logFile', str(log), '-screen-width', '640',
               '-screen-height', '480', '-screen-fullscreen', '0']
    if not args.render:
        options.append('-nographics')
    markers = ['[Presence] Scene loaded: Main Menu', '[MacRuntime] Native Burst enabled=True',
               '[MacTest] Audio muted']
    if conversion.get('portal_visibility_cache'):
        markers.append('[MacPortals] Portal visibility cache enabled.')
    if args.steam_tool:
        markers.append('[SteamCheck] PASS')
    with launch_command(app, args.arch, args.steam_tool, env) as command:
        log.unlink(missing_ok=True)
        proc = subprocess.Popen(command + options, env=env)
        deadline = time.monotonic() + 40
        try:
            while time.monotonic() < deadline and proc.poll() is None:
                text = log.read_text(errors='replace') if log.exists() else ''
                if all(marker in text for marker in markers):
                    time.sleep(3)
                    break
                time.sleep(.5)
            exited_early = proc.poll() is not None
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    text = log.read_text(errors='replace') if log.exists() else ''
    errors = ['DllNotFoundException', 'EntryPointNotFoundException', 'BadImageFormatException',
              'Could not load file or assembly', 'Desired shader compiler platform 14 is not available',
              'Unable to open archive file', 'Shader is not supported on this GPU']
    failures = [s for s in errors if s in text] + ['Missing ' + m for m in markers if m not in text]
    if exited_early:
        failures.append('Player exited before test completion')
    report = dict(app=str(app), arch=args.arch, steam_tool=bool(args.steam_tool),
                  steam_check='[SteamCheck] PASS' in text,
                  portal_optimization='[MacPortals] Portal visibility cache enabled.' in text,
                  muted='[MacTest] Audio muted' in text, native_burst='[MacRuntime] Native Burst enabled=True' in text,
                  menu_loaded='[Presence] Scene loaded: Main Menu' in text, exit=proc.returncode, failures=failures,
                  diagnostics=[str(x.relative_to(profile)) for x in profile.rglob('*.csv')], rendered=args.render)
    log.with_suffix('.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))
    if failures:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
