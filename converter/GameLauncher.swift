import Foundation
import AppKit
import Darwin

func fail(_ message: String) -> Never {
    fputs("ULTRAKILL: \(message)\n", stderr)
    if ProcessInfo.processInfo.environment["ULTRAKILL_MAC_TEST_MUTE"] != "1" {
        let alert = NSAlert(); alert.messageText = "ULTRAKILL could not start"; alert.informativeText = message; alert.runModal()
    }
    exit(1)
}

func displayArguments(_ local: [String:Any], userArgs: [String]) -> [String] {
    let unity = UserDefaults.standard
    let widthKey = "Screenmanager Resolution Width"
    let heightKey = "Screenmanager Resolution Height"
    let modeKey = "Screenmanager Fullscreen mode"
    // Missing defaults are normal on first launch. Unity can persist zeroes
    // after a fullscreen resize, even when the game's local settings are valid.
    let brokenSize = [widthKey, heightKey].contains {
        unity.object(forKey: $0) != nil && unity.integer(forKey: $0) <= 0
    }
    var args = [String]()
    let flags = Set(userArgs.map { $0.lowercased() })
    if flags.isDisjoint(with: ["-screen-width", "-screen-height",
                               "-" + widthKey.lowercased(), "-" + heightKey.lowercased()]) {
        if let width = local["resolutionWidth"] as? Int, let height = local["resolutionHeight"] as? Int,
           width > 0, height > 0 {
            args += ["-screen-width", String(width), "-screen-height", String(height)]
        } else if brokenSize {
            let width = unity.integer(forKey: widthKey + " Default")
            let height = unity.integer(forKey: heightKey + " Default")
            args += ["-screen-width", width > 0 ? String(width) : "1024",
                     "-screen-height", height > 0 ? String(height) : "768"]
        }
    }
    if flags.isDisjoint(with: ["-screen-fullscreen", "-window-mode", "-" + modeKey.lowercased()]) {
        // FullScreenWindow lost the render size on ARM64. Prefer macOS
        // MaximizedWindow there and when recovering a broken Intel profile.
        #if arch(arm64)
        let useMaximized = true
        #else
        let useMaximized = brokenSize
        #endif
        let fullscreen = local["fullscreen"] as? Bool
        let restoreBorderless = fullscreen == nil && unity.integer(forKey: modeKey) == 1
        if useMaximized && (fullscreen == true || restoreBorderless) {
            args += ["-" + modeKey, "2"]
        } else if let fullscreen = fullscreen {
            args += ["-screen-fullscreen", fullscreen ? "1" : "0"]
        }
    }
    return args
}

// Auto-Cloud scans the installation after the game exits. Never copy a whole
// profile back on exit: Steam can replace or delete files between launches.
func steamDirectory(_ url: URL) throws {
    if !fm.fileExists(atPath: url.path) {
        try fm.createDirectory(at: url, withIntermediateDirectories: false)
    }
    guard try fm.attributesOfItem(atPath: url.path)[.type] as? FileAttributeType == .typeDirectory else {
        fail("Expected a folder, without a symbolic link, at \(url.path).")
    }
}

func saveFiles(_ root: URL) throws -> [String:URL] {
    var files = [String:URL]()
    func visit(_ dir: URL, _ prefix: String) throws {
        for item in try fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil) {
            let relative = prefix + item.lastPathComponent
            let attributes = try fm.attributesOfItem(atPath: item.path)
            switch attributes[.type] as? FileAttributeType {
            case .typeDirectory: try visit(item, relative + "/")
            case .typeRegular:
                guard attributes[.referenceCount] as? Int == 1 else {
                    fail("A save has more than one hard link at \(item.path).")
                }
                if ["bepis", "pitr"].contains(item.pathExtension.lowercased()) {
                    files[relative] = item
                }
            default: fail("Unexpected link or special file in Saves at \(item.path).")
            }
        }
    }
    try visit(root, "")
    return files
}

func useSteamFiles(_ conflicts: [String], profile: URL, game: URL) -> Bool {
    let message = """
    Both copies contain different data for \(conflicts.joined(separator: ", ")).
    Steam will use the files in \(game.path). Your previous Mac files will stay at \(profile.path).
    To keep both slots playable, cancel and copy the Mac slot to an unused slot in the Steam Saves folder before continuing.
    """
    if ProcessInfo.processInfo.environment["ULTRAKILL_MAC_TEST_MUTE"] == "1" { fail(message) }
    let alert = NSAlert()
    alert.messageText = "Use the Steam copy where saves or settings differ?"
    alert.informativeText = message
    alert.addButton(withTitle: "Use Steam Copy")
    alert.addButton(withTitle: "Cancel")
    return alert.runModal() == .alertFirstButtonReturn
}

func prepareSteamFiles(game: URL, profile: URL, existing: Bool) throws {
    let saves = game.appendingPathComponent("Saves")
    let prefs = game.appendingPathComponent("Preferences")
    let shared = prefs.appendingPathComponent("Prefs.json")
    try steamDirectory(saves)
    try steamDirectory(prefs)
    let current = try saveFiles(saves)
    var info = stat()
    let hasPrefs = lstat(shared.path, &info) == 0
    if !hasPrefs && errno != ENOENT { fail("Cannot inspect \(shared.path).") }
    if hasPrefs {
        let attrs = try fm.attributesOfItem(atPath: shared.path)
        guard attrs[.type] as? FileAttributeType == .typeRegular, attrs[.referenceCount] as? Int == 1 else {
            fail("Expected a regular Steam preferences file at \(shared.path).")
        }
    }
    let marker = profile.appendingPathComponent(".steam-migrated")
    if fm.fileExists(atPath: marker.path) { return }

    let oldSaves = profile.appendingPathComponent("Saves")
    let oldPrefs = profile.appendingPathComponent("Preferences/Prefs.json")
    try steamDirectory(oldSaves)
    try steamDirectory(oldPrefs.deletingLastPathComponent())
    let local = try saveFiles(oldSaves)
    // Never merge individual level records from different runs in one slot.
    func group(_ key: String) -> String {
        let first = String(key.prefix { $0 != "/" })
        // The game moves legacy root saves and Custom into Slot1 on startup.
        if first.lowercased() == "custom" || (!key.contains("/") && key.lowercased().hasSuffix(".bepis")) {
            return "slot1"
        }
        return first.lowercased().hasPrefix("slot") ? first.lowercased() : key
    }
    let remoteGroups = Dictionary(grouping: current.keys, by: group)
    let localGroups = Dictionary(grouping: local.keys, by: group)
    var conflicts = [String]()
    var pending = [(URL, URL)]()
    for key in localGroups.keys.sorted() {
        let names = localGroups[key]!
        if let other = remoteGroups[key] {
            if Set(names) != Set(other) || names.contains(where: {
                !fm.contentsEqual(atPath: local[$0]!.path, andPath: current[$0]!.path)
            }) { conflicts.append(key) }
        } else {
            for name in names {
                pending.append((local[name]!, saves.appendingPathComponent(name)))
            }
        }
    }
    if fm.fileExists(atPath: oldPrefs.path) {
        guard try fm.attributesOfItem(atPath: oldPrefs.path)[.type] as? FileAttributeType == .typeRegular else {
            fail("Expected a regular preferences file at \(oldPrefs.path).")
        }
        if !hasPrefs { pending.append((oldPrefs, shared)) }
        else if existing && !fm.contentsEqual(atPath: oldPrefs.path, andPath: shared.path) {
            conflicts.append("Prefs.json")
        }
    }
    if !conflicts.isEmpty && !useSteamFiles(conflicts, profile: profile, game: game) { exit(1) }
    for (src, dst) in pending {
        try fm.createDirectory(at: dst.deletingLastPathComponent(), withIntermediateDirectories: true)
        // Publish only complete files and never replace a concurrent download.
        let temp = game.appendingPathComponent(".ultrakill-import-" + UUID().uuidString)
        defer { try? fm.removeItem(at: temp) }
        try fm.copyItem(at: src, to: temp)
        guard renamex_np(temp.path, dst.path, UInt32(RENAME_EXCL)) == 0 else {
            fail("Could not import \(dst.path). Your Mac copy is still at \(src.path).")
        }
    }
    try Data().write(to: marker, options: .atomic)
}

func sandboxPath(_ path: String) -> String {
    path.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"")
}

let fm = FileManager.default
let executable = URL(fileURLWithPath: CommandLine.arguments[0]).standardizedFileURL
let contents = executable.deletingLastPathComponent().deletingLastPathComponent()
let resources = contents.appendingPathComponent("Resources")
let data = resources.appendingPathComponent("Data")
do {
    let config = try JSONSerialization.jsonObject(with: Data(contentsOf: resources.appendingPathComponent("converter-profile.json"))) as! [String:Any]
    guard let id = config["profile_id"] as? String, UUID(uuidString:id) != nil else { fail("The profile identifier is invalid.") }
    let override = ProcessInfo.processInfo.environment["ULTRAKILL_MAC_DATA_PATH"]
    let profile = override.map { URL(fileURLWithPath:$0).deletingLastPathComponent() } ?? fm.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/ULTRAKILL Mac/\(id)")
    try fm.createDirectory(at:profile,withIntermediateDirectories:true)
    let lock = open(profile.appendingPathComponent(".initialization.lock").path,O_CREAT|O_RDWR,0o600)
    guard lock >= 0 else { fail("Cannot open the profile lock.") }
    flock(lock,LOCK_EX)
    let initialized = fm.fileExists(atPath:profile.appendingPathComponent(".initialized").path)
    if !initialized {
        let seed = resources.appendingPathComponent("ProfileSeed")
        for name in try fm.contentsOfDirectory(atPath:seed.path) {
            let dst=profile.appendingPathComponent(name)
            if !fm.fileExists(atPath:dst.path) { try fm.copyItem(at:seed.appendingPathComponent(name),to:dst) }
        }
        try Data().write(to:profile.appendingPathComponent(".initialized"),options:.atomic)
    }
    let link = profile.appendingPathComponent("ULTRAKILL_Data")
    // Each bundle has its own profile. Refresh the link when the app is moved.
    if let old = try? fm.destinationOfSymbolicLink(atPath:link.path) {
        if old != data.path { try fm.removeItem(at:link);try fm.createSymbolicLink(atPath:link.path,withDestinationPath:data.path) }
    } else if !fm.fileExists(atPath:link.path) {
        try fm.createSymbolicLink(atPath:link.path,withDestinationPath:data.path)
    } else { fail("ULTRAKILL_Data in the profile must be a symbolic link.") }
    // Test profiles and manually linked standalone apps stay isolated, even
    // when launched through Steam. Resolve moved libraries from this bundle.
    unsetenv("ULTRAKILL_MAC_STEAM_ROOT")
    let managed = config["steam_install"] as? Bool == true && override == nil
    // Sandbox filters match kernel paths. Foundation can shorten /private/var to /var.
    guard let physical = realpath(contents.path, nil) else { fail("Cannot resolve the Mac app folder.") }
    let game = URL(fileURLWithPath: String(cString: physical)).deletingLastPathComponent().deletingLastPathComponent()
    free(physical)
    if managed {
        guard fm.isReadableFile(atPath: game.appendingPathComponent("ULTRAKILL.exe").path),
              fm.isReadableFile(atPath: game.appendingPathComponent("ULTRAKILL_Data/Managed/Assembly-CSharp.dll").path)
        else { fail("Keep ULTRAKILL.app beside the Windows game in the Steam library.") }
        try prepareSteamFiles(game: game, profile: profile, existing: initialized)
        setenv("ULTRAKILL_MAC_STEAM_ROOT", game.path, 1)
    }
    flock(lock,LOCK_UN);close(lock)
    let logs = profile.appendingPathComponent("Logs"), diagnostics = profile.appendingPathComponent("Diagnostics")
    try fm.createDirectory(at:logs,withIntermediateDirectories:true)
    try fm.createDirectory(at:diagnostics,withIntermediateDirectories:true)
    setenv("ULTRAKILL_MAC_DATA_PATH",link.path,1)
    setenv("ULTRAKILL_MAC_DIAGNOSTICS_PATH",diagnostics.path,1)
    let fps = ProcessInfo.processInfo.environment["ULTRAKILL_MAC_SHOW_FPS"]
    if fps != "0" && fps != "1" {
        setenv("ULTRAKILL_MAC_SHOW_FPS", (config["show_fps"] as? Bool) == true ? "1" : "0", 1)
    }
    let source = managed ? game.path : (config["source"] as? String ?? "")
    var sandbox = "(version 1)\n(allow default)\n"
    if !source.isEmpty {
        sandbox += "(deny file-write* (subpath \"\(sandboxPath(source))\"))\n"
    }
    if managed {
        sandbox += "(allow file-write* (subpath \"\(sandboxPath(source))/Saves\"))\n"
        sandbox += "(allow file-write* (literal \"\(sandboxPath(source))/Preferences/Prefs.json\"))\n"
    }
    let policy = profile.appendingPathComponent("source-protection.sb")
    try sandbox.write(to:policy,atomically:true,encoding:.utf8)
    var arguments = ["/usr/bin/sandbox-exec","-f",policy.path]
    // Steam stages its renderer for native launch scripts. Pass it to the
    // final player after sandbox-exec, which clears loader settings on entry.
    // Respect per-game opt-out and never load arbitrary launch-option paths.
    let steam = ProcessInfo.processInfo.environment
    let renderer = fm.homeDirectoryForCurrentUser.appendingPathComponent(
        "Library/Application Support/Steam/Steam.AppBundle/Steam/Contents/MacOS/gameoverlayrenderer.dylib")
    let staged = steam["STEAM_DYLD_INSERT_LIBRARIES"]?.split(separator:":") ?? []
    let overlay = steam["SteamAppId"] == "1229490" && fm.isReadableFile(atPath:renderer.path)
        && staged.contains { path in
            path.hasPrefix("/") && URL(fileURLWithPath:String(path)).resolvingSymlinksInPath() == renderer.resolvingSymlinksInPath()
        }
    if overlay {
        arguments += ["/usr/bin/env","DYLD_INSERT_LIBRARIES="+renderer.path]
    }
    arguments += [contents.appendingPathComponent("MacOS/UnityPlayer").path,"-force-metal"]
    let userArgs=Array(CommandLine.arguments.dropFirst())
    if !userArgs.contains("-logFile") { arguments += ["-logFile",logs.appendingPathComponent("Player.log").path] }
    let localURL = profile.appendingPathComponent("Preferences/LocalPrefs.json")
    let prefs = (try? Data(contentsOf: localURL)).flatMap {
        try? JSONSerialization.jsonObject(with: $0) as? [String:Any]
    } ?? [:]
    arguments += displayArguments(prefs, userArgs: userArgs)
    arguments += userArgs
    guard chdir(profile.path) == 0 else { fail("Cannot open the Mac profile folder.") }
    let log=open(logs.appendingPathComponent("launcher.log").path,O_CREAT|O_WRONLY|O_TRUNC,0o600)
    if log>=0 {dup2(log,STDOUT_FILENO);dup2(log,STDERR_FILENO);close(log)}
    if steam["SteamAppId"] == "1229490" {
        fputs(overlay ? "Steam overlay renderer requested.\n" : "Steam overlay renderer not staged by the client.\n",stderr)
    }
    let pointers=arguments.map { strdup($0) } + [nil]
    _ = pointers.withUnsafeBufferPointer { execv(arguments[0],$0.baseAddress!) }
    fail("Could not execute the Unity player: \(String(cString:strerror(errno)))")
} catch { fail(error.localizedDescription) }
