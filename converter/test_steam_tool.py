"""Exercise the real Steam Play entry point with a private library and a stub player."""
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
APP_ID = '1229490'


@unittest.skipUnless(sys.platform == 'darwin', 'Requires the macOS Swift toolchain')
class SteamToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.build.cleanup)
        cls.helper = Path(cls.build.name) / 'ULTRAKILLSteamTool'
        subprocess.run(['swiftc', HERE / 'SteamTool.swift', '-o', cls.helper], check=True)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.steam = self.base / 'Steam Library'
        self.windows = self.steam / 'steamapps/common/ULTRAKILL/ULTRAKILL.exe'
        self.windows.parent.mkdir(parents=True)
        self.windows.write_bytes(b'untouched')
        self.tool = self.steam / 'compatibilitytools.d/ultrakill_native'
        self.runner = self.tool / 'run'
        self.app = self.base / "My Mac's games 🎮/ULTRAKILL.app"
        self.make_app(self.app)

    def make_app(self, app, development=False):
        contents = app / 'Contents'
        resources = contents / 'Resources'
        managed = resources / 'Data/Managed'
        managed.mkdir(parents=True, exist_ok=True)
        (managed / 'PortProbe.dll').touch()
        binaries = contents / 'MacOS'
        binaries.mkdir(exist_ok=True)
        player = binaries / 'UnityPlayer'
        player.touch(mode=0o755)
        if development:
            ident = 'local.ultrakill.mac-experiment'
            (resources / 'port-source.json').write_text('{}')
        else:
            profile = str(uuid.uuid4())
            ident = 'local.ultrakill.converted.' + profile
            (resources / 'converter-profile.json').write_text(json.dumps({'profile_id': profile}))
            player = binaries / 'ULTRAKILL'
        (contents / 'Info.plist').write_bytes(plistlib.dumps(dict(
            CFBundleIdentifier=ident, CFBundleExecutable=player.name)))
        player.write_text("""#!/bin/sh
printf '%s\\n' "$$" "$SteamAppId" "$SteamGameId" "$PWD" "$@"
exit 42
""")
        player.chmod(0o755)

    def manage(self, *args, ok=True):
        p = subprocess.run([self.helper, '--steam-root', self.steam, *args],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode == 0, ok, p.stderr)
        return p.stdout.strip()

    def invoke(self, *args, expected=0, **ids):
        env = {k: v for k, v in os.environ.items()
               if k not in ('SteamAppId', 'SteamGameId', 'STEAM_COMPAT_APP_ID')}
        with subprocess.Popen([self.runner, *args], cwd=self.windows.parent, env={**env, **ids},
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
            out, err = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, expected, err)
            if expected == 42:
                self.assertEqual(out.splitlines()[0], str(proc.pid))
            return out.splitlines()

    def manifest(self, root, name='ULTRAKILL', flags=4, appid=APP_ID):
        apps = root / 'steamapps'
        apps.mkdir(parents=True, exist_ok=True)
        (apps / f'appmanifest_{APP_ID}.acf').write_text(
            '"AppState"\n{\n'
            f'\t"appid"\t"{appid}"\n\t"StateFlags"\t"{flags}"\n'
            f'\t"installdir"\t"{name}"\n}}\n')

    def test_fps_launch_default_and_opt_in(self):
        contents = self.app / 'Contents'
        resources = contents / 'Resources'
        (resources / 'ProfileSeed').mkdir()
        config = resources / 'converter-profile.json'
        original = json.loads(config.read_text())
        launcher = contents / 'MacOS/ULTRAKILL'
        subprocess.run(['swiftc', HERE / 'GameLauncher.swift', '-o', launcher], check=True)
        (contents / 'MacOS/UnityPlayer').write_text(
            '#!/bin/sh\nprintf "%s" "$ULTRAKILL_MAC_SHOW_FPS" > fps-state\n')
        profile = self.base / 'profile'
        self.manage('install', self.app)
        with patch.dict(os.environ):
            os.environ.pop('ULTRAKILL_MAC_SHOW_FPS', None)
            for steam in (False, True):
                for option in ({}, {'show_fps': True}, {'show_fps': False}):
                    config.write_text(json.dumps({**original, **option}))
                    default = '1' if option.get('show_fps') else '0'
                    for value in (None, '0', '1', '', 'true', '01'):
                        with self.subTest(steam=steam, option=option, value=value):
                            env = dict(ULTRAKILL_MAC_TEST_MUTE='1',
                                       ULTRAKILL_MAC_DATA_PATH=str(profile / 'ULTRAKILL_Data'))
                            if value is not None:
                                env['ULTRAKILL_MAC_SHOW_FPS'] = value
                            if steam:
                                self.invoke('waitforexitandrun', str(self.windows), SteamAppId=APP_ID, **env)
                            else:
                                subprocess.run([launcher], env={**os.environ, **env}, check=True, timeout=10)
                            expected = value if value in ('0', '1') else default
                            self.assertEqual((profile / 'fps-state').read_text(), expected)

    def test_display_restore_with_stub_player(self):
        contents = self.app / 'Contents'
        seed = contents / 'Resources/ProfileSeed/Preferences'
        seed.mkdir(parents=True)
        (seed / 'LocalPrefs.json').write_text('{"fullscreen":true}')
        launcher = contents / 'MacOS/ULTRAKILL'
        subprocess.run(['swiftc', HERE / 'GameLauncher.swift', '-o', launcher], check=True)
        (contents / 'MacOS/UnityPlayer').write_text(
            '#!/bin/sh\nprintf "%s\\n" "$@" > player-args\n')
        profile = self.base / 'profile'
        prefs = profile / 'Preferences/LocalPrefs.json'
        env = dict(os.environ, ULTRAKILL_MAC_TEST_MUTE='1',
                   ULTRAKILL_MAC_DATA_PATH=str(profile / 'ULTRAKILL_Data'))
        # make_app generates a unique bundle ID for each temporary fixture.
        domain = plistlib.loads((contents / 'Info.plist').read_bytes())['CFBundleIdentifier']
        self.addCleanup(subprocess.run, ['defaults', 'delete', domain], stderr=subprocess.DEVNULL)
        mode = 'Screenmanager Fullscreen mode'
        width, height = 'Screenmanager Resolution Width', 'Screenmanager Resolution Height'
        maximized = ['-' + mode, '2']
        windowed = ['-screen-fullscreen', '0']
        saved = ['-screen-width', '1920', '-screen-height', '1200']
        arm = os.uname().machine == 'arm64'

        def check(expected, *options):
            before = prefs.read_bytes() if prefs.exists() else None
            subprocess.run([launcher, *options], check=True, timeout=10, env=env)
            args = (profile / 'player-args').read_text().splitlines()
            self.assertEqual(args, ['-force-metal', '-logFile', str(profile / 'Logs/Player.log'),
                                    *expected, *options])
            if before is not None:
                self.assertEqual(prefs.read_bytes(), before)

        def cache(key, value):
            subprocess.run(['defaults', 'write', domain, key, '-int', str(value)], check=True)

        check(maximized if arm else ['-screen-fullscreen', '1'])
        check([], '-screen-fullscreen', '0')
        cache(mode, 1)
        prefs.write_text('{"fullscreen":false}')
        check(windowed)
        prefs.write_text('{"resolutionWidth":1920,"resolutionHeight":1200,"fullscreen":true}')
        check(saved + (maximized if arm else ['-screen-fullscreen', '1']))
        check(saved, '-screen-fullscreen', '0')
        check(saved, '-screen-fullscreen', '1')
        check(saved, '-window-mode', 'borderless')
        check(saved, '-' + mode, '3')
        check([], '-screen-height', '900', '-screen-fullscreen', '0')
        check([], '-screen-width', '1440', '-screen-height', '900', '-' + mode, '1')

        # Older profiles may have no local fullscreen key or no local file.
        prefs.unlink()
        check(maximized if arm else [])
        self.assertFalse(prefs.exists())
        cache(mode, 2)
        check([])
        cache(mode, 3)
        check([])
        cache(mode, 1)
        cache(width, 0)
        cache(height, 0)
        check(['-screen-width', '1024', '-screen-height', '768'] + maximized)
        cache(width + ' Default', 1280)
        cache(height + ' Default', 800)
        check(['-screen-width', '1280', '-screen-height', '800'] + maximized)
        prefs.write_text('{"resolutionWidth":1920,"resolutionHeight":1200}')
        check(saved + maximized)
        check(maximized, '-screen-width', '1440')
        prefs.write_text('{"resolutionWidth":1920,"resolutionHeight":0,"fullscreen":false}')
        check(['-screen-width', '1280', '-screen-height', '800'] + windowed)
        for key, value in [(mode, 1), (width, 0), (height, 0)]:
            self.assertEqual(subprocess.check_output(['defaults', 'read', domain, key],
                                                     text=True).strip(), str(value))

    def test_find_installed_copy_without_installing_tool(self):
        game = self.windows.parent
        assembly = game / 'ULTRAKILL_Data/Managed/Assembly-CSharp.dll'
        assembly.parent.mkdir(parents=True)
        assembly.touch()
        self.assertEqual(self.manage('find-game'), '')
        for params in (dict(flags=2), dict(appid='999'), dict(name='../common/ULTRAKILL')):
            self.manifest(self.steam, **params)
            self.assertEqual(self.manage('find-game'), '')
        self.manifest(self.steam, flags=6)
        self.assertTrue(Path(self.manage('find-game')).samefile(game))
        assembly.unlink()
        self.assertEqual(self.manage('find-game'), '')
        self.assertFalse(self.tool.parent.exists())

    def test_find_external_library_after_stale_default(self):
        self.manifest(self.steam)
        external = self.base / "Player's games 🎮"
        game = external / 'steamapps/common/Custom Folder'
        managed = game / 'ULTRAKILL_Data/Managed'
        managed.mkdir(parents=True)
        (managed / 'Assembly-CSharp.dll').touch()
        (game / 'ULTRAKILL.exe').touch()
        self.manifest(external, game.name)
        vdf = self.steam / 'steamapps/libraryfolders.vdf'
        vdf.write_text('"libraryfolders"\r\n{\r\n'
                       f'"0"\r\n{{\r\n"path" "{self.steam}"\r\n}}\r\n'
                       f'"1"\r\n{{\r\n"path" "{external}"\r\n}}\r\n}}\r\n')
        self.assertTrue(Path(self.manage('find-game')).samefile(game))
        self.assertFalse(self.tool.parent.exists())
        self.assertFalse((external / 'compatibilitytools.d').exists())

    def test_converter_registers_finished_app_only_on_success_and_opt_in(self):
        # Exercise the AppKit completion handler with a stub conversion worker.
        # All Steam calls and the profile launcher use the real packaged protocol.
        import shutil
        self.manifest(self.steam)
        managed = self.windows.parent / 'ULTRAKILL_Data/Managed'
        managed.mkdir(parents=True)
        (managed / 'Assembly-CSharp.dll').touch()
        contents = self.base / 'Converter.app/Contents'
        binaries = contents / 'MacOS'
        binaries.mkdir(parents=True)
        (contents / 'Info.plist').write_bytes(plistlib.dumps(dict(
            CFBundleExecutable='Converter', CFBundleIdentifier='local.ultrakill.converter.test')))
        shutil.copy2(self.helper, binaries / self.helper.name)
        subprocess.run(['swiftc', HERE / 'Converter.swift', '-o', binaries / 'Converter'], check=True)
        worker = contents / 'Resources' / ('worker-' + os.uname().machine) / 'convert-worker'
        worker.parent.mkdir(parents=True)
        worker.write_text("""#!/bin/sh
printf '%s\\n' "$@" > "$TEST_ARGUMENTS"
if [ "$TEST_EXIT" = 0 ] && [ ! -e "$6" ]; then
    mkdir -p "$(dirname "$6")"
    cp -R "$TEST_TEMPLATE" "$6" || exit 1
fi
echo '{"event":"complete","app":"'"$6"'"}'
exit "$TEST_EXIT"
""")
        worker.chmod(0o755)

        arguments = self.base / 'arguments'
        def convert(*flags, exit_code=0, preview=False):
            shot = self.base / 'window.png'
            report = shot.with_suffix('.png.json')
            report.unlink(missing_ok=True)
            subprocess.run([binaries / 'Converter', '--ui-snapshot', shot, '--steam-root', self.steam,
                            *([] if preview else ['--autostart']), '--quit-on-complete', *flags],
                           env={**os.environ, 'TEST_EXIT': str(exit_code), 'TEST_TEMPLATE': str(self.app),
                                'TEST_ARGUMENTS': str(arguments)}, check=True, timeout=30)
            result = json.loads(report.read_text())
            return result

        managed = self.windows.parent / 'ULTRAKILL.app'
        client = self.steam / 'Steam.app/Contents'
        plugin = client / 'MacOS/notproton.dylib'
        plugin.parent.mkdir(parents=True)
        plugin.touch()
        info = client / 'Info.plist'
        steam_info = {'CFBundleIdentifier': 'com.valvesoftware.steam'}
        info.write_bytes(plistlib.dumps(steam_info))

        def check_requirements(report, notproton, game):
            rows = report['requirements']
            self.assertEqual(len(rows), 2)
            self.assertIn('NotProton', rows[0]['text'])
            self.assertIn('ULTRAKILL', rows[1]['text'])
            self.assertEqual(abs(rows[0]['label_y'] - rows[1]['label_y']), 26)
            self.assertEqual([row['help'] for row in rows], [not notproton, not game])
            self.assertEqual(report['action'], 'Set Up Steam' if notproton and game else 'Check Again')
            self.assertEqual(report['detail'], '')
            self.assertEqual(report['status'], '')

        # A leftover library alone doesn't mean Steam is configured to use it.
        check_requirements(convert('--install-steam-tool'), False, True)
        self.assertFalse(managed.exists())
        steam_info['LSEnvironment'] = {'DYLD_INSERT_LIBRARIES': str(plugin)}
        info.write_bytes(plistlib.dumps(steam_info))
        plugin.unlink()
        check_requirements(convert(preview=True), False, True)
        plugin.touch()
        initial = convert(preview=True)
        self.assertFalse(initial['settings_visible'])
        self.assertTrue(initial['development_visible'])
        self.assertFalse(initial['development_enabled'])
        self.assertTrue(initial['fps_visible'])
        self.assertFalse(initial['fps_enabled'])
        self.assertFalse(initial['reconvert_visible'])
        check_requirements(initial, True, True)
        self.assertTrue(initial['steam_enabled'])
        self.assertFalse(initial['folders_visible'])
        self.assertFalse(initial['saves_visible'])
        self.assertEqual(initial['action'], 'Set Up Steam')
        self.assertTrue(Path(initial['source']).samefile(self.windows.parent))
        self.assertEqual(Path(initial['output']).resolve(), managed.parent)
        self.assertFalse(managed.exists())
        self.assertFalse(self.tool.parent.exists())
        managed_dll = self.windows.parent / 'ULTRAKILL_Data/Managed/Assembly-CSharp.dll'
        managed_dll.unlink()
        missing = convert('--install-steam-tool')
        check_requirements(missing, True, False)
        plugin.unlink()
        check_requirements(convert(preview=True), False, False)
        plugin.touch()
        self.assertEqual(missing['action'], 'Check Again')
        self.assertFalse(missing['folders_visible'])
        self.assertFalse(managed.exists())
        managed_dll.touch()
        standalone = convert('--output-folder', self.app.parent)
        self.assertEqual(standalone['requirements'], [])
        self.assertTrue(standalone['folders_visible'])
        self.assertTrue(standalone['settings_visible'])
        self.assertNotIn('--import-settings',arguments.read_text().splitlines())
        convert('--output-folder',self.app.parent,'--import-settings')
        self.assertIn('--import-settings',arguments.read_text().splitlines())
        self.assertNotIn('--import-saves',arguments.read_text().splitlines())
        convert('--output-folder',self.app.parent,'--import-settings','--import-saves')
        self.assertIn('--import-settings',arguments.read_text().splitlines())
        self.assertIn('--import-saves',arguments.read_text().splitlines())
        self.assertFalse(standalone['steam_enabled'])
        self.assertFalse(standalone['reconvert_visible'])
        self.assertTrue(standalone['development_visible'])
        self.assertFalse(standalone['development_enabled'])
        self.assertTrue(standalone['fps_visible'])
        self.assertFalse(standalone['fps_enabled'])
        self.assertNotIn('--show-fps', arguments.read_text().splitlines())
        with_fps = convert('--output-folder', self.app.parent, '--show-fps')
        self.assertTrue(with_fps['fps_enabled'])
        self.assertIn('--show-fps', arguments.read_text().splitlines())
        self.assertNotIn('--development', arguments.read_text().splitlines())
        convert('--output-folder', self.app.parent, '--development')
        self.assertNotIn('--show-fps', arguments.read_text().splitlines())
        self.assertIn('--development', arguments.read_text().splitlines())
        self.assertFalse(self.tool.parent.exists())
        convert('--install-steam-tool', exit_code=1)
        self.assertFalse(self.tool.parent.exists())
        result = convert('--install-steam-tool', '--output-folder', self.app.parent, '--show-fps')
        self.assertIn('--show-fps', arguments.read_text().splitlines())
        self.assertIn('ULTRAKILL (native macOS)', result['detail'])
        self.assertFalse(result['folders_visible'])
        self.assertTrue(Path(self.manage('status')).samefile(managed))
        self.assertEqual(convert(preview=True)['action'], 'Done')
        self.assertTrue(convert(preview=True)['reconvert_visible'])
        arguments.unlink()
        convert('--install-steam-tool')
        self.assertFalse(arguments.exists())
        rebuilt = convert('--reconvert-steam', '--import-saves', '--import-settings')
        self.assertIn('updated', rebuilt['status'])
        params = arguments.read_text().splitlines()
        self.assertEqual(params[-3:], ['--steam-install', '--reconvert-profile',
                                       self.manage('managed-profile', managed)])
        self.assertNotIn('--import-saves', params)
        self.assertNotIn('--import-settings', params)
        self.assertNotIn('--development', params)
        self.assertNotIn('--show-fps', params)
        self.assertTrue(rebuilt['fps_visible'])
        self.assertFalse(rebuilt['fps_enabled'])
        self.assertTrue(convert('--reconvert-steam', '--show-fps')['fps_enabled'])
        self.assertIn('--show-fps', arguments.read_text().splitlines())
        self.assertTrue(rebuilt['development_visible'])
        development = convert('--reconvert-steam', '--development')
        self.assertTrue(development['development_enabled'])
        self.assertIn('--development', arguments.read_text().splitlines())
        self.assertFalse(convert(preview=True)['development_enabled'])
        self.assertTrue(rebuilt['reconvert_visible'])
        original = managed.stat().st_ino
        self.manage('uninstall')
        self.tool.mkdir()
        (self.tool / 'unrelated').touch()
        result = convert('--install-steam-tool')
        self.assertIn('Steam setup failed', result['status'])
        self.assertEqual(result['action'], 'Retry Setup')
        (self.tool / 'unrelated').unlink()
        self.tool.rmdir()
        self.assertEqual(convert('--install-steam-tool', exit_code=1)['action'], 'Done')
        self.assertEqual(managed.stat().st_ino, original)
        self.assertTrue(Path(self.manage('status')).samefile(managed))

        # Upgrade only the old managed copy, leaving manual links alone.
        legacy = self.steam / 'ULTRAKILL Mac/Steam/ULTRAKILL.app'
        legacy.parent.mkdir(parents=True)
        managed.rename(legacy)
        self.manage('install', legacy)
        self.assertEqual(convert(preview=True)['action'], 'Move to Steam Library')
        self.assertEqual(convert('--install-steam-tool')['action'], 'Done')
        self.assertFalse(legacy.exists())
        self.assertEqual(managed.stat().st_ino, original)
        self.assertTrue(Path(self.manage('status')).samefile(managed))
        self.manage('install', self.app)
        self.assertEqual(convert(preview=True)['action'], 'Done')
        self.assertFalse(convert(preview=True)['reconvert_visible'])
        arguments.unlink()
        convert('--reconvert-steam')
        self.assertFalse(arguments.exists())
        self.assertTrue(Path(self.manage('status')).samefile(self.app))

    def test_managed_launch_follows_steam_library_move(self):
        self.manifest(self.steam)
        game = self.windows.parent
        data = game / 'ULTRAKILL_Data/Managed'
        data.mkdir(parents=True)
        (data / 'Assembly-CSharp.dll').touch()
        app = game / 'ULTRAKILL.app'
        self.make_app(app)
        self.manage('install-managed', self.app, ok=False)
        self.manage('install-managed', app)
        external = self.base / 'External Library'
        moved = external / 'steamapps/common/ULTRAKILL'
        moved.parent.mkdir(parents=True)
        game.rename(moved)
        self.windows = moved / 'ULTRAKILL.exe'
        self.manifest(external)
        (self.steam / 'steamapps/libraryfolders.vdf').write_text(f'"path" "{external}"\n')
        new_app = moved / 'ULTRAKILL.app'
        self.assertTrue(Path(self.manage('status')).samefile(new_app))
        for options in [{}, {'STEAM_COMPAT_INSTALL_PATH': str(moved)}]:
            result = self.invoke('waitforexitandrun', self.windows, expected=42, SteamAppId=APP_ID, **options)
            self.assertEqual(result[3], str(new_app / 'Contents/MacOS'))
        self.make_app(new_app)
        self.invoke('run', self.windows, expected=1, SteamAppId=APP_ID)

    def test_migration_does_not_overwrite_or_move_manual_links(self):
        self.manifest(self.steam)
        data = self.windows.parent / 'ULTRAKILL_Data/Managed'
        data.mkdir(parents=True)
        (data / 'Assembly-CSharp.dll').touch()
        dest = self.windows.parent / 'ULTRAKILL.app'
        self.manage('install', self.app)
        self.manage('migrate', dest, ok=False)
        self.assertTrue(self.app.exists())
        legacy = self.steam / 'ULTRAKILL Mac/Steam/ULTRAKILL.app'
        self.make_app(legacy)
        self.manage('install', legacy)
        dest.mkdir()
        self.manage('migrate', dest, ok=False)
        self.assertTrue(Path(self.manage('status')).samefile(legacy))
        self.assertEqual(list(dest.iterdir()), [])
        self.assertEqual(self.windows.read_bytes(), b'untouched')

    def test_install_relink_and_remove_only_our_tool(self):
        self.assertEqual(self.manage('status'), '')
        self.assertFalse(self.tool.parent.exists())
        other = self.tool.parent / 'another_tool'
        other.mkdir(parents=True)
        self.manage('install', self.app)
        self.assertIn('"from_oslist" "windows"', (self.tool / 'compatibilitytool.vdf').read_text())
        self.assertIn('"to_oslist" "macos"', (self.tool / 'compatibilitytool.vdf').read_text())
        self.assertIn('"/run %verb%"', (self.tool / 'toolmanifest.vdf').read_text())
        (self.tool / '.DS_Store').touch()
        self.manage('install', self.base / 'Wrong.app', ok=False)
        self.assertTrue(Path(self.manage('status')).samefile(self.app))
        moved = self.base / 'Moved.app'
        self.app.rename(moved)
        self.invoke('run', self.windows, expected=1, SteamAppId=APP_ID)
        self.manage('install', moved)
        self.assertTrue(Path(self.manage('status')).samefile(moved))
        self.manage('uninstall')
        self.manage('uninstall')
        self.assertEqual(list(self.tool.parent.iterdir()), [other])
        self.assertTrue(moved.is_dir())
        self.assertEqual(self.windows.read_bytes(), b'untouched')

    def test_arguments_environment_exit_status_and_pid(self):
        self.manage('install', self.app)
        options = ['-screen-width', '1920', 'space & "quotes"', '$(false)', '']
        result = self.invoke('waitforexitandrun', self.windows, '-force-vulkan',
                             *options, '-force-d3d11', expected=42, SteamAppId=APP_ID)
        self.assertEqual(result[1:], [APP_ID, APP_ID, str(self.app / 'Contents/MacOS'), *options])
        result = self.invoke('run', r'C:\Games\ultrakill.EXE', expected=42,
                             STEAM_COMPAT_APP_ID=APP_ID)
        self.assertEqual(result[1:3], [APP_ID, APP_ID])

    def test_skip_helpers_and_reject_mismatched_game_or_profile(self):
        self.manage('install', self.app)
        for verb in ('getcompatpath', 'getnativepath'):
            self.assertEqual(self.invoke(verb, '/path with spaces'), ['/path with spaces'])
        self.invoke('waitforexit')
        self.invoke('run', 'redist.exe', self.windows)
        self.invoke('uninstall')
        self.assertTrue(self.runner.exists())
        for ids in [{}, {'SteamAppId': '123'}, {'SteamAppId': APP_ID, 'STEAM_COMPAT_APP_ID': '1'}]:
            self.invoke('waitforexitandrun', self.windows, expected=1, **ids)
        self.make_app(self.app)
        self.invoke('run', self.windows, 'private_argument', expected=1, SteamAppId=APP_ID)
        self.assertNotIn('private_argument', (self.tool / 'last-error.log').read_text())

    def test_unrelated_files_and_symlinks_survive(self):
        self.tool.parent.mkdir()
        self.tool.symlink_to(self.windows.parent)
        self.manage('install', self.app, ok=False)
        self.manage('uninstall', ok=False)
        self.assertTrue(self.tool.is_symlink())
        self.tool.unlink()
        self.tool.mkdir()
        self.manage('install', self.app, ok=False)
        self.tool.rmdir()
        self.manage('install', self.app)
        extra = self.tool / 'user-file'
        extra.write_text('keep')
        self.manage('uninstall', ok=False)
        self.manage('install', self.app, ok=False)
        self.assertEqual(extra.read_text(), 'keep')
        self.assertEqual(self.windows.read_bytes(), b'untouched')

    def test_development_build_keeps_its_profile(self):
        dev = self.base / 'Development.app'
        self.make_app(dev, development=True)
        self.manage('install', dev, ok=False)
        link = self.base / 'user-data/ULTRAKILL_Data'
        link.parent.mkdir()
        link.symlink_to(dev / 'Contents/Resources/Data')
        self.manage('install', dev)
        args = self.invoke('waitforexitandrun', self.windows, '-force-metal',
                           expected=42, SteamGameId=APP_ID)
        self.assertEqual(args[3:], [str(dev / 'Contents/MacOS'), '-force-metal'])


if __name__ == '__main__':
    unittest.main()
