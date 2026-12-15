"""Run the launcher and the port's save-path code with a console stub in a private home."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

HERE = Path(__file__).resolve().parent


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@unittest.skipUnless(sys.platform == "darwin", "Requires macOS sandbox-exec and Swift")
class SteamFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        root = Path(work.name).resolve()
        cls.launcher = root / "launcher"
        subprocess.run(["swiftc", HERE / "GameLauncher.swift", "-o", cls.launcher], check=True)
        shutil.copy(HERE.parent / "tools/PortProbe/PortPaths.cs", root)
        put(root / "Stub.csproj", """<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>
        <TargetFramework>net8.0</TargetFramework><OutputType>Exe</OutputType>
        </PropertyGroup></Project>""")
        put(root / "Program.cs", r'''
using System.IO;
using ULTRAKILL.MacPort;
var saves = PortPaths.Saves("Saves");
var prefs = PortPaths.Preferences("Preferences/Prefs.json");
var slot = Path.Combine(saves, "Slot1");
Directory.CreateDirectory(slot);
var input = Path.Combine(slot, "generalprogress.bepis");
File.WriteAllText("observed", (File.Exists(input) ? File.ReadAllText(input) : "-")
    + "|" + (File.Exists(prefs) ? File.ReadAllText(prefs) : "-"));
File.WriteAllText(Path.Combine(slot, "lvl1progress.bepis"), "progress");
File.WriteAllText(prefs, "shared");
File.WriteAllText("Preferences/LocalPrefs.json", "local");
foreach (string name in new[] { "ULTRAKILL.exe", "Preferences/LocalPrefs.json" }) {
    try { File.WriteAllText(Path.Combine(System.Environment.GetEnvironmentVariable("GAME"), name), "bad"); }
    catch (System.UnauthorizedAccessException) { continue; }
    throw new System.Exception("Unexpected write access to " + name);
}
''')
        subprocess.run(["dotnet", "build", "-o", root / "stub", "-v:q", "-p:NuGetAudit=false"],
                       cwd=root, check=True)
        cls.stub = "#!/bin/sh\nexec " + shlex.join([shutil.which("dotnet"), str(root / "stub/Stub.dll")]) + "\n"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.game = self.root / "External Drive/steamapps/common/ULTRAKILL"
        self.home = self.root / "home"
        self.home.mkdir()
        self.ident = str(uuid.uuid4())
        self.profile = self.home / "Library/Application Support/ULTRAKILL Mac" / self.ident
        put(self.game / "ULTRAKILL.exe", "original")
        put(self.game / "ULTRAKILL_Data/Managed/Assembly-CSharp.dll", "fixture")
        put(self.game / "Preferences/LocalPrefs.json", "windows")
        contents = self.game / "ULTRAKILL.app/Contents"
        put(contents / "Resources/ProfileSeed/Preferences/Prefs.json", "default")
        put(contents / "MacOS/UnityPlayer", self.stub)
        (contents / "MacOS/UnityPlayer").chmod(0o755)
        shutil.copy(self.launcher, contents / "MacOS/ULTRAKILL")
        self.config = contents / "Resources/converter-profile.json"
        self.configure(True)

    def configure(self, managed):
        put(self.config, json.dumps(dict(profile_id=self.ident, source=str(self.game), steam_install=managed)))

    def launch(self, error=None, **options):
        env = dict(PATH=os.environ["PATH"], HOME=str(self.home), CFFIXED_USER_HOME=str(self.home),
                   ULTRAKILL_MAC_TEST_MUTE="1", GAME=str(self.game), DOTNET_EnableDiagnostics="0",
                   ULTRAKILL_MAC_STEAM_ROOT=str(self.root / "wrong"), **options)
        proc = subprocess.run([self.game / "ULTRAKILL.app/Contents/MacOS/ULTRAKILL"],
                              capture_output=True, text=True, env=env, timeout=15)
        if error:
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(error, proc.stderr)
            return
        if proc.returncode:
            log = self.profile / "Logs/launcher.log"
            self.fail(proc.stderr + (log.read_text() if log.exists() else ""))
        self.assertEqual((self.game / "ULTRAKILL.exe").read_text(), "original")
        self.assertEqual((self.game / "Preferences/LocalPrefs.json").read_text(), "windows")

    def test_download_and_move(self):
        put(self.game / "Saves/Slot1/generalprogress.bepis", "downloaded")
        put(self.game / "Preferences/Prefs.json", "synced")
        self.launch()
        self.assertEqual((self.profile / "observed").read_text(), "downloaded|synced")
        self.assertEqual((self.game / "Saves/Slot1/lvl1progress.bepis").read_text(), "progress")
        self.assertEqual((self.game / "Preferences/Prefs.json").read_text(), "shared")
        self.assertEqual((self.profile / "Preferences/LocalPrefs.json").read_text(), "local")
        self.game = self.game.rename(self.root / "Moved Library")
        put(self.game / "Saves/Slot1/generalprogress.bepis", "new cloud data")
        (self.game / "Preferences/Prefs.json").unlink()
        self.launch()
        self.assertEqual((self.profile / "observed").read_text(), "new cloud data|-")
        self.assertEqual((self.game / "Preferences/Prefs.json").read_text(), "shared")

    def test_migrate_once(self):
        put(self.profile / ".initialized", "")
        put(self.profile / "Preferences/Prefs.json", "old settings")
        mac = self.profile / "Saves/Slot1/generalprogress.bepis"
        put(mac, "mac")
        put(self.game / "Saves/Slot2/generalprogress.bepis", "other")
        self.launch()
        self.assertEqual((self.profile / "observed").read_text(), "mac|old settings")
        self.assertEqual((self.game / "Saves/Slot2/generalprogress.bepis").read_text(), "other")
        self.assertEqual(mac.read_text(), "mac")
        self.assertEqual((self.profile / "Preferences/Prefs.json").read_text(), "old settings")
        (self.game / "Saves/Slot1/generalprogress.bepis").unlink()
        self.launch()
        self.assertEqual((self.profile / "observed").read_text(), "-|shared")

    def test_conflict_stops_before_any_import(self):
        put(self.profile / ".initialized", "")
        put(self.profile / "Preferences/Prefs.json", "mac")
        put(self.game / "Preferences/Prefs.json", "steam")
        put(self.profile / "Saves/Slot2/generalprogress.bepis", "pending")
        put(self.profile / "Saves/Slot1/generalprogress.bepis", "mac")
        put(self.game / "Saves/Slot1/lvl4progress.bepis", "steam")
        self.launch(error="slot1, Prefs.json")
        self.assertFalse((self.game / "Saves/Slot2").exists())
        self.assertFalse((self.profile / ".steam-migrated").exists())
        self.assertEqual((self.game / "Preferences/Prefs.json").read_text(), "steam")
        self.assertEqual((self.profile / "Saves/Slot1/generalprogress.bepis").read_text(), "mac")
        self.assertEqual((self.game / "Saves/Slot1/lvl4progress.bepis").read_text(), "steam")

    def test_standalone_and_verifier_stay_private(self):
        self.configure(False)
        self.launch()
        self.assertEqual((self.profile / "Saves/Slot1/lvl1progress.bepis").read_text(), "progress")
        self.configure(True)
        override = self.root / "isolated"
        self.launch(ULTRAKILL_MAC_DATA_PATH=str(override / "ULTRAKILL_Data"))
        self.assertEqual((override / "Preferences/Prefs.json").read_text(), "shared")
        self.assertFalse((self.game / "Saves").exists())
        self.assertFalse((self.game / "Preferences/Prefs.json").exists())

    def test_reject_links_and_invalid_game(self):
        (self.game / "Saves").symlink_to(self.home)
        self.launch(error="symbolic link")
        (self.game / "Saves").unlink()
        (self.game / "Preferences/Prefs.json").hardlink_to(self.game / "ULTRAKILL.exe")
        self.launch(error="regular Steam preferences")
        (self.game / "ULTRAKILL.exe").unlink()
        self.launch(error="beside the Windows game")
