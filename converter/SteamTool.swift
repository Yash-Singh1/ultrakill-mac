import Foundation
import Darwin

// Installed as "run", this executable speaks only Steam's compatibility-tool
// protocol. The converter keeps a separate copy for managing the installation.
let fm = FileManager.default
let appID = "1229490"
let toolName = "ultrakill_native"
let files = ["compatibilitytool.vdf", "toolmanifest.vdf", "run", "target.json", "last-error.log"]
let declaration = """
"compatibilitytools"
{
  "compat_tools"
  {
    "ultrakill_native"
    {
      "install_path" "."
      "display_name" "ULTRAKILL (native macOS)"
      "from_oslist" "windows"
      "to_oslist" "macos"
    }
  }
}
"""
let manifest = """
"manifest"
{
  "version" "2"
  "commandline" "/run %verb%"
}
"""

struct Problem: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

struct Target: Codable {
    let path: String
    let bundleID: String
    let owner: String
    var inSteamLibrary: Bool?
    static let marker = "local.ultrakill.converter.steam.v1"

    static func inspect(_ app: URL) throws -> Target {
        let contents = app.appendingPathComponent("Contents")
        let info = NSDictionary(contentsOf: contents.appendingPathComponent("Info.plist"))
        let macOS = contents.appendingPathComponent("MacOS")
        let resources = contents.appendingPathComponent("Resources")
        guard app.pathExtension == "app",
              let id = info?["CFBundleIdentifier"] as? String,
              let executable = info?["CFBundleExecutable"] as? String,
              fm.isExecutableFile(atPath: macOS.appendingPathComponent("UnityPlayer").path),
              fm.fileExists(atPath: resources.appendingPathComponent("Data/Managed/PortProbe.dll").path)
        else { throw Problem("Choose a ULTRAKILL.app built by this port. If you moved it, link it again in the converter.") }
        if id == "local.ultrakill.mac-experiment", executable == "UnityPlayer" {
            let link = app.deletingLastPathComponent().appendingPathComponent("user-data/ULTRAKILL_Data")
            guard link.resolvingSymlinksInPath().path == resources.appendingPathComponent("Data").resolvingSymlinksInPath().path,
                  fm.fileExists(atPath: resources.appendingPathComponent("port-source.json").path)
            else { throw Problem("Keep the development build beside its matching user-data folder.") }
        } else {
            struct Profile: Decodable { let profile_id: String }
            let config = resources.appendingPathComponent("converter-profile.json")
            guard executable == "ULTRAKILL", fm.isExecutableFile(atPath: macOS.appendingPathComponent(executable).path),
                  let data = try? Data(contentsOf: config),
                  let profile = try? JSONDecoder().decode(Profile.self, from: data),
                  UUID(uuidString: profile.profile_id) != nil,
                  id == "local.ultrakill.converted." + profile.profile_id
            else { throw Problem("Choose the game app from ULTRAKILL Converter. Its launcher and save profile must match.") }
        }
        return Target(path: app.path, bundleID: id, owner: marker)
    }

    static func read(_ directory: URL) throws -> Target {
        let config = directory.appendingPathComponent("target.json")
        guard let data = try? Data(contentsOf: config),
              let target = try? JSONDecoder().decode(Target.self, from: data),
              target.owner == marker, target.path.hasPrefix("/")
        else { throw Problem("Unrecognized Steam tool at \(directory.path). No changes made.") }
        return target
    }
}

func checkInstallation(_ directory: URL) throws -> Target? {
    let parent = directory.deletingLastPathComponent()
    guard fm.fileExists(atPath: parent.path) else { return nil }
    guard try fm.attributesOfItem(atPath: parent.path)[.type] as? FileAttributeType == .typeDirectory
    else { throw Problem("Expected a Steam compatibility tools directory at \(parent.path).") }
    guard try fm.contentsOfDirectory(atPath: parent.path).contains(toolName) else { return nil }
    let attributes = try fm.attributesOfItem(atPath: directory.path)
    guard attributes[.type] as? FileAttributeType == .typeDirectory
    else { throw Problem("Refusing to replace a link or file at \(directory.path).") }
    let entries = try fm.contentsOfDirectory(atPath: directory.path)
    guard Set(entries).isSubset(of: files + [".DS_Store"])
    else { throw Problem("Refusing to replace a link or unrelated files at \(directory.path).") }
    for name in entries {
        let attrs = try fm.attributesOfItem(atPath: directory.appendingPathComponent(name).path)
        guard attrs[.type] as? FileAttributeType == .typeRegular else {
            throw Problem("Unexpected item in Steam tool: \(name). No changes made.")
        }
    }
    return try Target.read(directory)
}

func install(_ app: URL, directory: URL, executable: URL, replacing: Bool, managed: Bool = false) throws {
    var target = try Target.inspect(app.resolvingSymlinksInPath())
    if managed {
        guard try fm.attributesOfItem(atPath:app.path)[.type] as? FileAttributeType == .typeDirectory,
              target.bundleID.hasPrefix("local.ultrakill.converted.") else {
            throw Problem("Steam setup needs a converted app in the game folder.")
        }
        target.inSteamLibrary = true
    }
    let parent = directory.deletingLastPathComponent()
    guard fm.fileExists(atPath: parent.deletingLastPathComponent().appendingPathComponent("steamapps").path)
    else { throw Problem("Open Steam on this Mac once before installing the compatibility tool.") }
    try fm.createDirectory(at: parent, withIntermediateDirectories: true)
    let staging = parent.appendingPathComponent(".ultrakill-\(UUID())")
    try fm.createDirectory(at: staging, withIntermediateDirectories: false)
    defer { try? fm.removeItem(at: staging) }
    try (declaration + "\n").write(to: staging.appendingPathComponent("compatibilitytool.vdf"), atomically: false, encoding: .utf8)
    try (manifest + "\n").write(to: staging.appendingPathComponent("toolmanifest.vdf"), atomically: false, encoding: .utf8)
    try fm.copyItem(at: executable, to: staging.appendingPathComponent("run"))
    try JSONEncoder().encode(target).write(to: staging.appendingPathComponent("target.json"))
    // A failed install must leave the old tool intact.
    guard renamex_np(staging.path, directory.path, UInt32(replacing ? RENAME_SWAP : RENAME_EXCL)) == 0
    else { throw Problem("Could not install the Steam tool: \(String(cString: strerror(errno)))") }
    print(target.path)
}

// Keep the old linked copy usable until the replacement is ready. Across
// volumes, copy to a private staging directory on the game's drive first.
func migrate(_ old: URL, to app: URL, existing: Target?, directory: URL, executable: URL) throws {
    guard let existing = existing, existing.path == old.resolvingSymlinksInPath().path,
          try fm.attributesOfItem(atPath:old.path)[.type] as? FileAttributeType == .typeDirectory,
          try Target.inspect(old).bundleID == existing.bundleID,
          existing.bundleID.hasPrefix("local.ultrakill.converted.") else {
        throw Problem("The previous Steam app or its profile changed. No files were moved.")
    }
    let parent = app.deletingLastPathComponent()
    let staging = parent.appendingPathComponent(".ultrakill-migrate-\(UUID())")
    let copy = staging.appendingPathComponent(app.lastPathComponent)
    let sameVolume = try old.resourceValues(forKeys:[.volumeURLKey]).volume == parent.resourceValues(forKeys:[.volumeURLKey]).volume
    if !sameVolume {
        try fm.createDirectory(at:staging,withIntermediateDirectories:false)
    }
    defer { if !sameVolume { try? fm.removeItem(at:staging) } }
    if !sameVolume {
        try fm.copyItem(at:old,to:copy)
        let verify=Process()
        verify.executableURL=URL(fileURLWithPath:"/usr/bin/codesign")
        verify.arguments=["--verify","--deep","--strict",copy.path]
        try verify.run()
        verify.waitUntilExit()
        guard verify.terminationStatus == 0, try Target.inspect(copy).bundleID == existing.bundleID else {
            throw Problem("The copied app failed verification. The previous app is unchanged.")
        }
    }
    guard renamex_np((sameVolume ? old : copy).path,app.path,UInt32(RENAME_EXCL)) == 0 else {
        throw Problem("Could not move the Mac app into the Steam library: \(String(cString:strerror(errno)))")
    }
    do {
        try install(app,directory:directory,executable:executable,replacing:true,managed:true)
    } catch {
        if sameVolume { _ = renamex_np(app.path,old.path,UInt32(RENAME_EXCL)) }
        else { _ = renamex_np(app.path,copy.path,UInt32(RENAME_EXCL)) }
        throw error
    }
    if !sameVolume { try fm.removeItem(at:old) }
}

func launch(_ args: [String], directory: URL) throws {
    guard let verb = args.first else { throw Problem("Steam did not supply a launch verb.") }
    switch verb {
    case "getnativepath", "getcompatpath": print(args.dropFirst().first ?? ""); return
    case "waitforexitandrun", "run": break
    default: return
    }
    guard args.count >= 2 else { throw Problem("Missing Steam executable.") }
    let filename = args[1].replacingOccurrences(of: "\\", with: "/").split(separator: "/").last
    guard filename?.lowercased() == "ultrakill.exe" else { return } // Skip redistributable installers.
    let environment = ProcessInfo.processInfo.environment
    let ids = ["SteamAppId", "STEAM_COMPAT_APP_ID", "SteamGameId"].compactMap { environment[$0] }
        .filter { !$0.isEmpty && $0 != "0" }
    guard !ids.isEmpty, ids.allSatisfy({ $0 == appID }) else {
        throw Problem("Select this tool only for ULTRAKILL in Steam, app \(appID).")
    }
    let target = try Target.read(directory)
    var app = URL(fileURLWithPath: target.path)
    if target.inSteamLibrary == true {
        // Steam may move a library or mount it under a new name.
        if let root = environment["STEAM_COMPAT_INSTALL_PATH"], root.hasPrefix("/") {
            app = URL(fileURLWithPath:root,isDirectory:true).appendingPathComponent("ULTRAKILL.app")
        } else if args[1].hasPrefix("/") {
            app = URL(fileURLWithPath:args[1]).deletingLastPathComponent().appendingPathComponent("ULTRAKILL.app")
        }
    }
    guard try Target.inspect(app).bundleID == target.bundleID else {
        throw Problem("The app at the linked path changed. Link the new copy in ULTRAKILL Converter.")
    }
    let macOS = app.appendingPathComponent("Contents/MacOS")
    guard chdir(macOS.path) == 0 else { throw Problem("Cannot open the linked app.") }
    let development = target.bundleID == "local.ultrakill.mac-experiment"
    let game = macOS.appendingPathComponent(development ? "UnityPlayer" : "ULTRAKILL").path
    let windowsFlags = ["-force-d3d9", "-force-d3d11", "-force-d3d12", "-force-vulkan", "-force-glcore", "-force-metal"]
    let options = args.dropFirst(2).filter { !windowsFlags.contains($0.lowercased()) }
    let argv = [game] + (development ? ["-force-metal"] : []) + options
    setenv("SteamAppId", appID, 1)
    setenv("SteamGameId", appID, 1)
    // Keep Steam's process and environment through the game's own profile launcher.
    let pointers = argv.map { strdup($0) } + [nil]
    _ = pointers.withUnsafeBufferPointer { execv(game, $0.baseAddress!) }
    throw Problem("Could not start ULTRAKILL: \(String(cString: strerror(errno)))")
}

// Steam writes each scalar as a quoted key and value on one line. Preserve
// repeated "path" entries across library blocks. Ignore block names and braces.
func steamFields(_ file: URL) -> [String: [String]] {
    guard let text = try? String(contentsOf: file, encoding: .utf8) else { return [:] }
    var fields: [String: [String]] = [:]
    for line in text.split(whereSeparator: \.isNewline) {
        var rest = line[...]
        func quoted() -> String? {
            rest = rest.drop(while: \.isWhitespace)
            guard rest.popFirst() == "\"" else { return nil }
            var value = ""
            while let c = rest.popFirst() {
                if c == "\"" { return value }
                if c == "\\", rest.first == "\\" || rest.first == "\"" {
                    value.append(rest.removeFirst())
                } else { value.append(c) }
            }
            return nil
        }
        if let key = quoted(), let value = quoted() {
            fields[key.lowercased(), default: []].append(value)
        }
    }
    return fields
}

func findGame(in steam: URL) -> URL? {
    let libraries = steamFields(steam.appendingPathComponent("steamapps/libraryfolders.vdf"))
    var seen = Set<String>()
    for path in [steam.path] + (libraries["path"] ?? []) where path.hasPrefix("/") && seen.insert(path).inserted {
        let apps = URL(fileURLWithPath: path, isDirectory: true).appendingPathComponent("steamapps")
        let state = steamFields(apps.appendingPathComponent("appmanifest_\(appID).acf"))
        guard state["appid"]?.first == appID,
              let flags = UInt(state["stateflags"]?.first ?? ""), flags & 4 != 0,
              let name = state["installdir"]?.first, !name.isEmpty, name != ".", name != "..",
              !name.contains("/"), !name.contains("\\") else { continue }
        let game = apps.appendingPathComponent("common").appendingPathComponent(name)
        if ["ULTRAKILL.exe", "ULTRAKILL_Data/Managed/Assembly-CSharp.dll"].allSatisfy({
            fm.isReadableFile(atPath: game.appendingPathComponent($0).path)
        }) { return game }
    }
    return nil
}

func manage(_ args: [String], executable: URL) throws {
    var args = args
    var support = fm.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support")
    var steam = support.appendingPathComponent("Steam")
    if args.count >= 2, args[0] == "--steam-root" {
        steam = URL(fileURLWithPath: args[1]).standardizedFileURL
        support = steam
        args.removeFirst(2)
    }
    if args == ["find-game"] {
        if let game = findGame(in: steam) { print(game.path) }
        return
    }
    let directory = steam.appendingPathComponent("compatibilitytools.d/\(toolName)")
    let existing = try checkInstallation(directory)
    switch args.first {
    case "managed-profile" where args.count == 2:
        guard let target=existing, target.inSteamLibrary == true,
              let game=findGame(in:steam),
              game.appendingPathComponent("ULTRAKILL.app").standardizedFileURL.path == URL(fileURLWithPath:args[1]).standardizedFileURL.path,
              try Target.inspect(game.appendingPathComponent("ULTRAKILL.app")).bundleID == target.bundleID,
              target.bundleID.hasPrefix("local.ultrakill.converted.")
        else {throw Problem("Check the Steam installation and linked Mac app before reconverting.")}
        print(target.bundleID.dropFirst("local.ultrakill.converted.".count))
    case "install" where args.count == 2:
        try install(URL(fileURLWithPath: args[1]), directory: directory, executable: executable, replacing: existing != nil)
    case "install-managed" where args.count == 2, "migrate" where args.count == 2:
        guard let game = findGame(in:steam),
              game.appendingPathComponent("ULTRAKILL.app").standardizedFileURL.path == URL(fileURLWithPath:args[1]).standardizedFileURL.path
        else {throw Problem("The Steam library changed. Reopen the converter and try again.")}
        let app=game.appendingPathComponent("ULTRAKILL.app")
        if args.first == "migrate" {
            try migrate(support.appendingPathComponent("ULTRAKILL Mac/Steam/ULTRAKILL.app"),to:app,existing:existing,directory:directory,executable:executable)
        } else {
            try install(app,directory:directory,executable:executable,replacing:existing != nil,managed:true)
        }
    case "status" where args.count == 1:
        if let target = existing {
            if target.inSteamLibrary == true, let game=findGame(in:steam) {
                let app=game.appendingPathComponent("ULTRAKILL.app")
                if (try? Target.inspect(app).bundleID) == target.bundleID {print(app.path)}
            } else {print(target.path)}
        }
    case "uninstall" where args.count == 1:
        if existing != nil { try fm.removeItem(at: directory) }
    default: throw Problem("Usage: ULTRAKILLSteamTool [--steam-root PATH] find-game | install APP | status | uninstall")
    }
}

let executable = URL(fileURLWithPath: CommandLine.arguments[0]).standardizedFileURL
let arguments = Array(CommandLine.arguments.dropFirst())
let runner = executable.lastPathComponent == "run"
do {
    if runner { try launch(arguments, directory: executable.deletingLastPathComponent()) }
    else { try manage(arguments, executable: executable) }
} catch {
    let message = "ULTRAKILL Steam: \(error.localizedDescription)\n"
    fputs(message, stderr)
    if runner {
        let log = executable.deletingLastPathComponent().appendingPathComponent("last-error.log")
        try? message.write(to: log, atomically: true, encoding: .utf8)
    }
    exit(1)
}
