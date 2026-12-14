import AppKit
import Foundation

private final class RequirementRow {
    let icon=NSImageView()
    let text=NSTextField(labelWithString:"")
    let help=NSButton(title:"",target:nil,action:nil)
    let view:NSStackView
    init(_ name:String) {
        view=NSStackView(views:[icon,text,help])
        view.orientation = .horizontal
        view.alignment = .centerY
        view.spacing=7
        // Reserve the help button's height even when it is hidden.
        view.heightAnchor.constraint(equalToConstant:24).isActive=true
        text.font = .systemFont(ofSize:NSFont.systemFontSize,weight:.regular)
        icon.widthAnchor.constraint(equalToConstant:17).isActive=true
        icon.heightAnchor.constraint(equalToConstant:17).isActive=true
        icon.symbolConfiguration=NSImage.SymbolConfiguration(pointSize:13,weight:.bold)
        help.bezelStyle = .helpButton
        help.controlSize = .small
        help.toolTip="How to install \(name)"
        help.setAccessibilityLabel("How to install \(name)")
    }

    func update(_ found:Bool, success:String, missing:String) {
        icon.image=NSImage(systemSymbolName:found ? "checkmark" : "xmark",
                           accessibilityDescription:found ? "Installed" : "Missing")
        icon.contentTintColor=found ? .systemGreen : .systemRed
        text.stringValue=found ? success : missing
        help.isHidden=found
    }
}

final class Converter: NSObject, NSApplicationDelegate, NSWindowDelegate {
    var window: NSWindow!
    let sourceField=NSTextField(string:""), outputField=NSTextField(string:"")
    let sourceButton=NSButton(title:"Choose…",target:nil,action:nil)
    let outputButton=NSButton(title:"Choose…",target:nil,action:nil)
    let saves=NSButton(checkboxWithTitle:"Copy Windows saves into the new Mac profile",target:nil,action:nil)
    let settings=NSButton(checkboxWithTitle:"Import settings and input bindings",target:nil,action:nil)
    let showFPS=NSButton(checkboxWithTitle:"Show FPS counter on launch",target:nil,action:nil)
    let development=NSButton(checkboxWithTitle:"Enable Unity development mode",target:nil,action:nil)
    let mode=NSSegmentedControl(labels:["Steam","Standalone app"],trackingMode:.selectOne,target:nil,action:nil)
    let folders=NSStackView()
    private let requirements=NSStackView()
    private let notProtonRow=RequirementRow("NotProton")
    private let gameRow=RequirementRow("ULTRAKILL")
    private var hasNotProton=false
    private var readyForSteam:Bool {hasNotProton && !steamSource.isEmpty}
    let summary=NSTextField(wrappingLabelWithString:"")
    let steamButton=NSButton(title:"Manage Steam tool…",target:nil,action:nil)
    let reconvertButton=NSButton(title:"Reconvert",target:nil,action:nil)
    private var managedProfile:String?
    private var reconverting=false
    let steamInstructions="Restart Steam. Open ULTRAKILL > Properties > Compatibility, enable the forced compatibility tool, and select ULTRAKILL (native macOS). Then click Play."
    var steamRootArgs:[String]=[]
    var supportRoot=FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support")
    var managedApp:URL? {steamSource.isEmpty ? nil : URL(fileURLWithPath:steamSource,isDirectory:true).appendingPathComponent("ULTRAKILL.app")}
    var needsMigration:Bool {
        let old=supportRoot.appendingPathComponent("ULTRAKILL Mac/Steam/ULTRAKILL.app")
        return !linkedApp.isEmpty && old.resolvingSymlinksInPath().path == linkedApp && FileManager.default.fileExists(atPath:old.path)
    }
    var usingSteam:Bool {mode.selectedSegment == 0}
    var steamSource=""
    var scanning=false, hasSteamSaves=false, setupComplete=false
    var linkedApp=""
    let manageItem=NSMenuItem(title:"Manage Steam Tool…",action:#selector(steamSetup),keyEquivalent:"")
    var sourcePath:String {usingSteam ? steamSource : sourceField.stringValue.trimmingCharacters(in:.whitespacesAndNewlines)}
    var outputPath:String {usingSteam ? steamSource : outputField.stringValue.trimmingCharacters(in:.whitespacesAndNewlines)}
    let convertButton=NSButton(title:"Convert",target:nil,action:nil)
    let cancelButton=NSButton(title:"Cancel",target:nil,action:nil)
    let revealButton=NSButton(title:"Show app in Finder",target:nil,action:nil)
    let logButton=NSButton(title:"Show log",target:nil,action:nil)
    let progress=NSProgressIndicator()
    let status=NSTextField(wrappingLabelWithString:"")
    let detail=NSTextField(wrappingLabelWithString:"")
    let stack=NSStackView()
    var process:Process?, logFile:FileHandle?, logURL:URL?, resultURL:URL?
    var receivedError=false, cancelling=false, terminatePending=false
    let workerQueue=DispatchQueue(label:"converter.worker")

    func label(_ text:String,_ size:CGFloat=13) -> NSTextField { let f=NSTextField(wrappingLabelWithString:text);f.font=NSFont.systemFont(ofSize:size);return f }
    func applicationDidFinishLaunching(_ notification:Notification) {
        let menu=NSMenu();let item=NSMenuItem();menu.addItem(item)
        let appMenu=NSMenu()
        manageItem.target=self
        appMenu.autoenablesItems=false
        appMenu.addItem(manageItem);appMenu.addItem(.separator())
        appMenu.addItem(withTitle:"Quit ULTRAKILL Converter",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q");item.submenu=appMenu
        let editItem=NSMenuItem();menu.addItem(editItem);let editMenu=NSMenu(title:"Edit");editItem.submenu=editMenu
        for (title,action,key) in [("Copy",#selector(NSText.copy(_:)),"c"),("Paste",#selector(NSText.paste(_:)),"v"),("Select all",#selector(NSText.selectAll(_:)),"a")] { editMenu.addItem(withTitle:title,action:action,keyEquivalent:key) }
        NSApp.mainMenu=menu
        let args=CommandLine.arguments
        func value(_ flag:String)->String? {guard let i=args.firstIndex(of:flag),i+1<args.count else{return nil};return args[i+1]}
        if let root=value("--steam-root"){
            steamRootArgs=["--steam-root",root]
            supportRoot=URL(fileURLWithPath:root,isDirectory:true)
        }
        window=NSWindow(contentRect:NSRect(x:0,y:0,width:576,height:360),styleMask:[.titled,.closable,.miniaturizable],backing:.buffered,defer:false)
        window.title="ULTRAKILL Converter";window.delegate=self;window.isReleasedWhenClosed=false
        stack.orientation = .vertical;stack.alignment = .leading;stack.spacing=14
        stack.translatesAutoresizingMaskIntoConstraints=false
        let content=window.contentView!
        content.addSubview(stack)
        NSLayoutConstraint.activate([stack.leadingAnchor.constraint(equalTo:content.leadingAnchor,constant:24),
                                     stack.topAnchor.constraint(equalTo:content.topAnchor,constant:20),
                                     stack.widthAnchor.constraint(equalToConstant:528)])
        func fullRow(_ row:NSView) {
            stack.addArrangedSubview(row)
            row.widthAnchor.constraint(equalTo:stack.widthAnchor).isActive=true
            if let field=row as? NSTextField {field.preferredMaxLayoutWidth=528}
        }
        let icon=NSImageView(image:NSApp.applicationIconImage)
        icon.imageScaling = .scaleProportionallyUpOrDown
        icon.widthAnchor.constraint(equalToConstant:52).isActive=true
        icon.heightAnchor.constraint(equalToConstant:52).isActive=true
        let title=label("Play ULTRAKILL on Mac",21)
        title.font=NSFont.systemFont(ofSize:21,weight:.semibold)
        let header=NSStackView(views:[icon,title]);header.spacing=12
        stack.addArrangedSubview(header)
        mode.target=self;mode.action=#selector(changeMode)
        mode.segmentDistribution = .fillEqually
        mode.controlSize = .large
        fullRow(mode)
        summary.font = .systemFont(ofSize:13)
        fullRow(summary)
        requirements.orientation = .vertical
        requirements.alignment = .leading
        requirements.spacing=2
        for row in [notProtonRow,gameRow] {
            row.help.target=self
            row.help.action=#selector(requirementHelp(_:))
            requirements.addArrangedSubview(row.view)
        }
        fullRow(requirements)
        sourceField.placeholderString="Windows game or depot folder"
        outputField.placeholderString="Output folder"
        sourceField.stringValue=value("--source") ?? ""
        outputField.stringValue=value("--output-folder") ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Desktop/Converted ULTRAKILL").path
        folders.orientation = .vertical;folders.alignment = .leading;folders.spacing=7
        fullRow(folders)
        for (caption,field,button) in [("Game files",sourceField,sourceButton),("Output folder",outputField,outputButton)] {
            field.lineBreakMode = .byTruncatingMiddle
            field.setContentCompressionResistancePriority(.defaultLow,for:.horizontal)
            button.setAccessibilityLabel("Choose "+caption.lowercased())
            let row=NSStackView(views:[field,button]);row.spacing=8
            folders.addArrangedSubview(label(caption));folders.addArrangedSubview(row)
            row.widthAnchor.constraint(equalTo:folders.widthAnchor).isActive=true
            field.setContentHuggingPriority(.defaultLow,for:.horizontal);button.setContentHuggingPriority(.required,for:.horizontal)
        }
        sourceButton.target=self;sourceButton.action=#selector(chooseSource)
        outputButton.target=self;outputButton.action=#selector(chooseOutput)
        steamButton.target=self;steamButton.action=#selector(steamSetup)
        reconvertButton.target=self;reconvertButton.action=#selector(reconvert)
        reconvertButton.toolTip="Rebuild the Mac app from the current Steam files and keep your saves and settings."
        if args.contains("--import-saves"){saves.state = .on}
        stack.addArrangedSubview(saves)
        settings.state=args.contains("--import-settings") ? .on : .off
        settings.toolTip="Copy key and controller bindings, sensitivity, audio, graphics, and playlists from the game's Preferences folder."
        stack.addArrangedSubview(settings)
        showFPS.state=args.contains("--show-fps") ? .on : .off
        showFPS.toolTip="Press F7 in the game to show or hide the counter for that session."
        stack.addArrangedSubview(showFPS)
        development.state=args.contains("--development") ? .on : .off
        development.toolTip="Include Unity's in-game error console and Development Build watermark. Reconvert to change this on an installed app."
        stack.addArrangedSubview(development)
        progress.style = .bar;progress.minValue=0;progress.maxValue=100;progress.isIndeterminate=false
        fullRow(progress)
        status.font=NSFont.systemFont(ofSize:14,weight:.medium);fullRow(status)
        detail.font=NSFont.systemFont(ofSize:13);detail.textColor = .secondaryLabelColor;fullRow(detail)
        stack.setCustomSpacing(5,after:status)
        let divider=NSBox();divider.boxType = .separator;fullRow(divider)
        let buttons=NSStackView(views:[steamButton,logButton,NSView(),revealButton,cancelButton,reconvertButton,convertButton])
        buttons.spacing=8;buttons.orientation = .horizontal;fullRow(buttons)
        for (b,action) in [(convertButton,#selector(start)),(cancelButton,#selector(cancel)),(revealButton,#selector(reveal)),(logButton,#selector(showLog))] {b.target=self;b.action=action}
        convertButton.bezelStyle = .rounded;convertButton.keyEquivalent="\r"
        let explicitSteam=args.contains("--install-steam-tool") || args.contains("--reconvert-steam")
        let automatic = !args.contains("--source") && !args.contains("--output-folder") && !args.contains("--autostart") && !args.contains("--standalone")
        mode.selectedSegment = explicitSteam || automatic ? 0 : 1
        scanLibraries {
            if args.contains("--autostart"){
                if args.contains("--reconvert-steam"){self.reconvert()} else {self.start()}
            }
            else if args.contains("--ui-snapshot") {self.writeSnapshot();NSApp.terminate(nil)}
        }
        window.center()
        if !args.contains("--ui-snapshot") {window.makeKeyAndOrderFront(nil);NSApp.activate(ignoringOtherApps:true)}
    }
    func layoutWindow(){
        status.isHidden=status.stringValue.isEmpty
        detail.isHidden=detail.stringValue.isEmpty
        progress.isHidden=process == nil
        cancelButton.isHidden=process == nil
        if process == nil {cancelButton.isEnabled=false}
        logButton.isHidden=logURL == nil || process != nil
        revealButton.isHidden=usingSteam || resultURL == nil
        revealButton.isEnabled = !revealButton.isHidden
        steamButton.isHidden = !usingSteam || process != nil || linkedApp.isEmpty
        reconvertButton.isHidden = !usingSteam || managedProfile == nil || process != nil || migrating
        development.isHidden = usingSteam && (scanning || !readyForSteam || needsMigration || (managedProfile == nil && (setupComplete || managedApp.map{FileManager.default.fileExists(atPath:$0.path)} == true)))
        showFPS.isHidden = development.isHidden
        convertButton.isHidden=process != nil
        window.contentView!.layoutSubtreeIfNeeded()
        let height=ceil(stack.fittingSize.height)+40
        var frame=window.frameRect(forContentRect:NSRect(x:0,y:0,width:576,height:height))
        frame.origin=NSPoint(x:window.frame.minX,y:window.frame.maxY-frame.height)
        if frame != window.frame {window.setFrame(frame,display:true)}
    }
    private func steamClients() -> [URL] {
        if !steamRootArgs.isEmpty {return [supportRoot.appendingPathComponent("Steam.app")]}
        let installed=NSWorkspace.shared.urlForApplication(withBundleIdentifier:"com.valvesoftware.steam")
        return [installed,URL(fileURLWithPath:"/Applications/Steam.app"),
                FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Applications/Steam.app")].compactMap{$0}
    }
    private static func hasNotProtonInstalled(_ client:URL) -> Bool {
        // Check the Steam client itself. NotProton.app and old runner folders can
        // remain after uninstalling NotProton from Steam.
        let contents=client.appendingPathComponent("Contents")
        guard let info=NSDictionary(contentsOf:contents.appendingPathComponent("Info.plist")),
              info["CFBundleIdentifier"] as? String == "com.valvesoftware.steam",
              let environment=info["LSEnvironment"] as? [String:Any],
              let libraries=environment["DYLD_INSERT_LIBRARIES"] as? String else {return false}
        let library=contents.appendingPathComponent("MacOS/notproton.dylib")
        guard (try? library.resourceValues(forKeys:[.isRegularFileKey]).isRegularFile) == true,
              FileManager.default.isReadableFile(atPath:library.path) else {return false}
        return libraries.split(separator:":").contains { path in
            path.hasPrefix("/") && URL(fileURLWithPath:String(path)).resolvingSymlinksInPath() == library.resolvingSymlinksInPath()
        }
    }
    @objc private func requirementHelp(_ sender:NSButton){
        let notProton=sender === notProtonRow.help
        let alert=NSAlert()
        alert.messageText=notProton ? "Install NotProton in Steam" : "Install ULTRAKILL in Steam"
        alert.informativeText=notProton
            ? "Quit Steam. Open NotProton and choose Install NotProton. Follow the prompts to set it up in Steam, then reopen Steam and click Check Again here."
            : "Set up NotProton first. Open your Steam library, select ULTRAKILL and click Install. When the download finishes, return here and click Check Again."
        alert.addButton(withTitle:"OK")
        alert.addButton(withTitle:notProton ? "Get NotProton…" : "Open in Steam")
        alert.beginSheetModal(for:window) { response in
            guard response == .alertSecondButtonReturn else {return}
            let address=notProton ? "https://github.com/NotProtonNot/NotProton/releases/latest" : "steam://nav/games/details/1229490"
            NSWorkspace.shared.open(URL(string:address)!)
        }
    }
    func scanLibraries(completion:@escaping ()->Void = {}){
        scanning=true
        changeMode()
        let clients=steamClients()
        workerQueue.async {
            let installed=clients.contains(where:Converter.hasNotProtonInstalled)
            let path=(try? self.runSteam(["find-game"])) ?? ""
            let saves=path.isEmpty ? [] : ((try? FileManager.default.contentsOfDirectory(atPath:path+"/Saves")) ?? [])
            DispatchQueue.main.async {
                self.hasSteamSaves=saves.contains{!$0.hasPrefix(".")}
                self.hasNotProton=installed
                self.scanning=false
                self.steamSource=path
                if self.sourceField.stringValue.isEmpty {self.sourceField.stringValue=path}
                if self.process == nil {self.changeMode()}
                completion()
            }
        }
    }
    @objc func changeMode(){
        guard process == nil else {return}
        folders.isHidden=usingSteam
        settings.isHidden=usingSteam
        requirements.isHidden = !usingSteam || scanning
        logURL=nil;resultURL=nil
        status.stringValue="";detail.stringValue=""
        saves.isHidden=false
        convertButton.isEnabled = !scanning
        setupComplete=false
        managedProfile=nil
        if usingSteam {
            linkedApp=scanning ? "" : ((try? runSteam(["status"])) ?? "")
            let existing=managedApp.map{FileManager.default.fileExists(atPath:$0.path)} ?? false
            saves.isHidden=scanning || !readyForSteam || !hasSteamSaves || existing || needsMigration
            summary.stringValue="Play the Mac version from your Steam library with NotProton."
            notProtonRow.update(hasNotProton,success:"NotProton is installed in your Steam client.",missing:"NotProton is missing from your Steam client.")
            gameRow.update(!steamSource.isEmpty,success:"Found ULTRAKILL in your Steam library.",missing:"Couldn’t find ULTRAKILL in your Steam library.")
            convertButton.title="Set Up Steam"
            if scanning {
                status.stringValue="Checking Steam…"
            } else if !readyForSteam {
                convertButton.title="Check Again"
            } else if needsMigration {
                convertButton.title="Move to Steam Library"
            } else if !linkedApp.isEmpty && FileManager.default.fileExists(atPath:linkedApp) {
                setupComplete=true
                saves.isHidden=true
                if let app=managedApp {
                    managedProfile=try? runSteam(["managed-profile",app.path])
                }
                status.stringValue=managedProfile == nil ? "Steam is set up." : "ULTRAKILL.app is installed in your Steam library."
                detail.stringValue=steamInstructions
                convertButton.title="Done"
            }
        } else {
            summary.stringValue="Create a Mac app you can open in Finder. Choose a Windows installation or a downloaded Steam depot."
            convertButton.title="Convert"
        }
        layoutWindow()
    }
    @objc func chooseSource(){pick(sourceField)}
    @objc func chooseOutput(){pick(outputField)}
    func pick(_ field:NSTextField){let p=NSOpenPanel();p.canChooseDirectories=true;p.canChooseFiles=false;p.allowsMultipleSelection=false;p.canCreateDirectories=true;p.directoryURL=URL(fileURLWithPath:field.stringValue.isEmpty ? NSHomeDirectory():field.stringValue);p.beginSheetModal(for:window){r in if r == .OK,let u=p.url{field.stringValue=u.path}}}
    func setRunning(_ running:Bool){
        for b in [sourceButton,outputButton,convertButton,saves,settings,showFPS,development,steamButton]{b.isEnabled = !running}
        manageItem.isEnabled = !running
        mode.isEnabled = !running
        sourceField.isEditable = !running;outputField.isEditable = !running
        cancelButton.isEnabled=running
        layoutWindow()
    }
    func runSteam(_ arguments:[String]) throws -> String {
        let helper=Process()
        helper.executableURL=Bundle.main.executableURL!.deletingLastPathComponent().appendingPathComponent("ULTRAKILLSteamTool")
        helper.arguments=steamRootArgs+arguments
        let output=Pipe();helper.standardOutput=output;helper.standardError=output
        try helper.run()
        let data=output.fileHandleForReading.readDataToEndOfFile()
        helper.waitUntilExit()
        let message=String(decoding:data,as:UTF8.self).trimmingCharacters(in:.newlines)
        guard helper.terminationStatus == 0 else {
            throw NSError(domain:"SteamTool",code:Int(helper.terminationStatus),userInfo:[NSLocalizedDescriptionKey:message])
        }
        return message
    }
    func steamCommand(_ arguments:[String]) -> String? {
        do {return try runSteam(arguments)}
        catch {steamNotice("Steam setup failed",error.localizedDescription);return nil}
    }
    func steamNotice(_ title:String,_ text:String) {
        let alert=NSAlert();alert.messageText=title;alert.informativeText=text
        alert.beginSheetModal(for:window)
    }
    @objc func steamSetup() {
        guard let existing=steamCommand(["status"]) else {return}
        let alert=NSAlert()
        alert.messageText="Launch ULTRAKILL through Steam"
        let current=existing.isEmpty ? "No app linked." : "Steam opens " + existing
        alert.informativeText="""
        \(current)

        Choose an existing Mac app to use its save profile in Steam.
        """
        alert.addButton(withTitle:existing.isEmpty ? "Choose app…" : "Change or relink app…")
        alert.addButton(withTitle:"Cancel")
        if !existing.isEmpty {alert.addButton(withTitle:"Remove tool…")}
        alert.beginSheetModal(for:window) { response in
            if response == .alertFirstButtonReturn {self.linkSteamApp()}
            if response == .alertThirdButtonReturn {self.removeSteamTool()}
        }
    }
    func linkSteamApp() {
        let panel=NSOpenPanel()
        panel.title="Choose the Mac copy of ULTRAKILL"
        panel.prompt="Link to Steam"
        panel.allowedContentTypes=[.applicationBundle]
        panel.directoryURL=resultURL?.deletingLastPathComponent() ?? URL(fileURLWithPath:outputField.stringValue,isDirectory:true)
        panel.beginSheetModal(for:window) { response in
            guard response == .OK, let app=panel.url, self.steamCommand(["install",app.path]) != nil else {return}
            self.changeMode();self.steamNotice("Steam tool installed",self.steamInstructions)
        }
    }
    func removeSteamTool() {
        let alert=NSAlert()
        alert.messageText="Remove the ULTRAKILL Steam tool?"
        alert.informativeText="First clear the forced tool in ULTRAKILL's Steam properties. Your game and saves will stay in place. Restart Steam after removal."
        alert.addButton(withTitle:"Remove tool")
        alert.addButton(withTitle:"Cancel")
        alert.beginSheetModal(for:window) { response in
            if response == .alertFirstButtonReturn, self.steamCommand(["uninstall"]) != nil {
                self.changeMode();self.steamNotice("Steam tool removed","Quit and reopen Steam to refresh its compatibility tools.")
            }
        }
    }
    @objc func reconvert(){
        guard process==nil, !scanning, !migrating else{return}
        guard usingSteam, readyForSteam, let app=managedApp, let profile=managedProfile,
              (try? runSteam(["managed-profile",app.path])) == profile else {
            status.stringValue="Reopen the converter to check your Steam installation."
            finishUI()
            return
        }
        guard !NSWorkspace.shared.runningApplications.contains(where:{$0.bundleURL?.path == app.path}) else {
            status.stringValue="Quit ULTRAKILL before reconverting."
            detail.stringValue=""
            finishUI()
            return
        }
        beginConversion(rebuild:profile)
    }
    @objc func start(){beginConversion(rebuild:nil)}
    private func beginConversion(rebuild:String?){
        guard process==nil, !scanning else{return}
        let source=sourcePath, folder=outputPath
        if usingSteam && rebuild == nil {
            if !readyForSteam {
                if CommandLine.arguments.contains("--autostart"){finishUI()}
                else {scanLibraries()}
                return
            }
            if setupComplete {
                if CommandLine.arguments.contains("--autostart"){finishUI()} else {window.close()}
                return
            }
            guard let managedApp=managedApp else {return}
            if needsMigration {
                migrateApp(to:managedApp)
                return
            }
            if FileManager.default.fileExists(atPath:managedApp.path) {
                resultURL=managedApp
                installTool(for:managedApp)
                finishUI()
                return
            }
        }
        guard !source.isEmpty && !folder.isEmpty else{status.stringValue="Choose both folders first.";finishUI();return}
        let res=Bundle.main.resourceURL!
        #if arch(arm64)
        let worker=res.appendingPathComponent("worker-arm64/convert-worker")
        #else
        let worker=res.appendingPathComponent("worker-x86_64/convert-worker")
        #endif
        guard FileManager.default.isExecutableFile(atPath:worker.path) else{status.stringValue="The converter worker is missing. Rebuild the converter app.";finishUI();return}
        let output=URL(fileURLWithPath:folder,isDirectory:true).appendingPathComponent("ULTRAKILL.app")
        let p=Process();p.executableURL=worker;p.arguments=["--payload",res.appendingPathComponent("payload").path,"--source",source,"--output",output.path]+(usingSteam ? ["--steam-install"]:[])+(!saves.isHidden && saves.state == .on ? ["--import-saves"]:[])
        if let profile=rebuild {p.arguments?.append(contentsOf:["--reconvert-profile",profile])}
        if !usingSteam && settings.state == .on {p.arguments?.append("--import-settings")}
        if showFPS.state == .on {p.arguments?.append("--show-fps")}
        if development.state == .on {p.arguments?.append("--development")}
        reconverting=rebuild != nil
        let pipe=Pipe();p.standardOutput=pipe;p.standardError=pipe
        var env=ProcessInfo.processInfo.environment
        // PyInstaller workers use their own bundled interpreter and libraries.
        for key in ["PYTHONPATH","PYTHONHOME","DYLD_LIBRARY_PATH"] {env.removeValue(forKey:key)}
        env["PYTHONUNBUFFERED"]="1";p.environment=env
        do {
            let logs=FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/ULTRAKILL Converter")
            try FileManager.default.createDirectory(at:logs,withIntermediateDirectories:true)
            let log=logs.appendingPathComponent("conversion-\(UUID().uuidString).log");FileManager.default.createFile(atPath:log.path,contents:nil)
            logFile=try FileHandle(forWritingTo:log);logURL=log;logButton.isEnabled=true
            detail.stringValue="";progress.doubleValue=0;resultURL=nil;revealButton.isEnabled=false;receivedError=false;cancelling=false
            try p.run();process=p;status.stringValue="Checking game files…";setRunning(true)
            workerQueue.async {
                var pending=Data()
                while true {
                    let data=pipe.fileHandleForReading.availableData
                    if data.isEmpty{break}
                    pending.append(data)
                    while let newline=pending.firstIndex(of:10) {
                        let line=Data(pending[..<newline]);pending.removeSubrange(...newline)
                        DispatchQueue.main.async {self.consume(line)}
                    }
                }
                if !pending.isEmpty {let tail=pending;DispatchQueue.main.async{self.consume(tail)}}
                p.waitUntilExit()
                DispatchQueue.main.async {self.finished(p.terminationStatus)}
            }
        } catch {try? logFile?.close();logFile=nil;status.stringValue=error.localizedDescription;finishUI()}
    }
    func consume(_ data:Data){
        try? logFile?.write(contentsOf:data+Data([10]))
        if let obj=(try? JSONSerialization.jsonObject(with:data)) as? [String:Any],let event=obj["event"] as? String {
            if let text=obj["message"] as? String {status.stringValue=text}
            if let percent=obj["progress"] as? Double {progress.doubleValue=percent}
            detail.stringValue=event=="progress" ? "" : (obj["detail"] as? String ?? "")
            if event=="error"{receivedError=true}
            if event=="complete",let app=obj["app"] as? String {
                resultURL=URL(fileURLWithPath:app)
                if !usingSteam {detail.stringValue="Double-click the finished app to play. Saves and settings stay in its separate Mac profile."}
            }
            layoutWindow()
        }
    }
    private var migrating=false
    func migrateApp(to app:URL) {
        if NSWorkspace.shared.runningApplications.contains(where:{$0.bundleURL?.path == linkedApp}) {
            status.stringValue="Quit ULTRAKILL before moving the Mac app."
            finishUI()
            return
        }
        migrating=true
        status.stringValue="Moving the Mac app to your Steam library…"
        setRunning(true)
        workerQueue.async {
            let result=Result {try self.runSteam(["migrate",app.path])}
            DispatchQueue.main.async {
                self.migrating=false
                do {
                    self.linkedApp=try result.get()
                    self.changeMode()
                    self.resultURL=app
                } catch {
                    self.status.stringValue="Could not move the Mac app."
                    self.detail.stringValue=error.localizedDescription
                }
                self.finishUI()
            }
        }
    }
    func installTool(for app:URL){
        saves.isHidden=true
        do {
            linkedApp = try runSteam(["install-managed",app.path])
            setupComplete=true
            managedProfile=try? runSteam(["managed-profile",app.path])
            status.stringValue=reconverting ? "ULTRAKILL.app updated in your Steam library." : "Steam compatibility tool installed."
            detail.stringValue=reconverting ? "Your Mac saves and settings are unchanged. You can launch the game from Steam." : steamInstructions
            convertButton.title="Done"
        } catch {
            setupComplete=false
            managedProfile=nil
            status.stringValue="Steam setup failed."
            detail.stringValue=error.localizedDescription
            convertButton.title="Retry Setup"
        }
        let message=status.stringValue+"\n"+detail.stringValue
        try? logFile?.write(contentsOf:Data((message+"\n").utf8))
    }
    func finished(_ code:Int32){
        if code == 0 && resultURL != nil {cancelling=false}
        if code == 0, !receivedError, !cancelling, usingSteam, let app=resultURL {
            installTool(for:app)
        }
        process=nil;try? logFile?.close();logFile=nil
        if code != 0 || receivedError || cancelling {resultURL=nil}
        if code != 0 && !receivedError{status.stringValue=cancelling ? "Conversion cancelled. Partial output removed.":"Conversion failed. Open the log for details."}
        if reconverting && (code != 0 || receivedError) {
            detail.stringValue="The existing app and saves are unchanged. If Steam updated the game, use a converter that supports the new build."
        }
        reconverting=false
        finishUI()
    }
    func finishUI(){
        setRunning(false)
        writeSnapshot()
        if terminatePending{NSApp.reply(toApplicationShouldTerminate:true)}
        else if CommandLine.arguments.contains("--quit-on-complete"){NSApp.terminate(nil)}
    }
    func writeSnapshot(){
        let args=CommandLine.arguments
        guard let i=args.firstIndex(of:"--ui-snapshot"),i+1<args.count else{return}
        let path=URL(fileURLWithPath:args[i+1]);let view=window.contentView!
        view.layoutSubtreeIfNeeded()
        if let rep=view.bitmapImageRepForCachingDisplay(in:view.bounds) {
            view.cacheDisplay(in:view.bounds,to:rep)
            if let bytes=rep.representation(using:.png,properties:[:]){try? bytes.write(to:path)}
        }
        var report:[String:Any]=["status":status.stringValue,"detail":detail.stringValue,"steam_enabled":usingSteam,"folders_visible":!folders.isHidden,"saves_visible":!saves.isHidden,"action":convertButton.title,"progress":progress.doubleValue,"result":resultURL?.path ?? "","convert_enabled":convertButton.isEnabled,"cancel_enabled":cancelButton.isEnabled,"reveal_enabled":revealButton.isEnabled,"source":sourcePath,"output":outputPath]
        report["reconvert_visible"] = !reconvertButton.isHidden
        report["settings_visible"] = !settings.isHidden
        report["fps_enabled"] = showFPS.state == .on
        report["fps_visible"] = !showFPS.isHidden
        report["development_enabled"] = development.state == .on
        report["development_visible"] = !development.isHidden
        report["requirements"]=requirements.isHidden ? [] : [notProtonRow,gameRow].map {
            ["text":$0.text.stringValue,"help":!$0.help.isHidden,
             "label_y":$0.text.convert($0.text.bounds,to:view).midY] as [String:Any]
        }
        if let bytes=try? JSONSerialization.data(withJSONObject:report,options:.prettyPrinted){try? bytes.write(to:path.appendingPathExtension("json"))}
    }
    @objc func cancel(){cancelling=true;cancelButton.isEnabled=false;status.stringValue="Cancelling and removing partial output…";process?.terminate()}
    @objc func reveal(){if let url=resultURL{NSWorkspace.shared.activateFileViewerSelecting([url])}}
    @objc func showLog(){if let url=logURL{NSWorkspace.shared.activateFileViewerSelecting([url])}}
    func applicationShouldTerminate(_ sender:NSApplication)->NSApplication.TerminateReply {if migrating{terminatePending=true;return .terminateLater};if process != nil{terminatePending=true;cancel();return .terminateLater};return .terminateNow}
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool{true}
}
let app=NSApplication.shared
let delegate=Converter();app.delegate=delegate;app.setActivationPolicy(.regular);app.run()
