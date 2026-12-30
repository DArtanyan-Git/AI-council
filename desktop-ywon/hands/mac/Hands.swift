// The hands of the character on a Mac: the same questions and answers as ywon-hands.exe (../Hands.cs, ../Screen.cs).
// JSON lines: {id,op,args} -> {id,ok,result|error}, the first line is {"ready":true}. The server asks the user before anything
// that cannot be undone; here every window is checked once more right before it is touched.
//
// What differs from Windows: sizes are points and not pixels, a window id is a CGWindowID, "Ctrl" in a shortcut means Command.
// macOS itself asks the user for two permissions: Accessibility (windows, keys, mouse) and Screen Recording (pictures).
import AppKit
import ApplicationServices
import ImageIO
import Vision

struct Fail: Error { let text: String; init(_ text: String) { self.text = text } }
typealias Dict = [String: Any]

@_silgen_name("_AXUIElementGetWindow")
func AXWindowNumber(_ element: AXUIElement, _ id: UnsafeMutablePointer<CGWindowID>) -> AXError

// ---------- Permissions ----------
var askedAccess = false
func needAccess() throws {
    if AXIsProcessTrusted() { return }
    if !askedAccess {
        askedAccess = true
        _ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt": true] as CFDictionary)
    }
    throw Fail("macOS не разрешила управлять компьютером. Включите AI Council в «Системные настройки → Конфиденциальность и безопасность → Универсальный доступ» и повторите.")
}
func needScreen() throws {
    if CGPreflightScreenCaptureAccess() { return }
    _ = CGRequestScreenCaptureAccess()
    throw Fail("macOS не разрешила видеть экран. Включите AI Council в «Системные настройки → Конфиденциальность и безопасность → Запись экрана», затем перезапустите приложение.")
}

// ---------- Protected programs: the same lists as in packages/shared/src/protected.ts ----------
let noTouch = ["1password", "keepass", "keepassxc", "bitwarden", "lastpass", "dashlane", "enpass", "roboform", "nordpass", "keeper",
               "passwords", "keychainaccess", "securityagent", "loginwindow"]
let noInput: Set<String> = ["terminal", "iterm2", "warp", "ghostty", "hyper", "alacritty", "kitty", "wezterm-gui", "tabby", "scripteditor", "automator", "shortcuts"]
let names: [String: String] = [
    "com.google.Chrome": "chrome", "com.microsoft.edgemac": "msedge", "org.mozilla.firefox": "firefox", "com.apple.Safari": "safari",
    "ru.yandex.desktop.yandex-browser": "yandex", "com.operasoftware.Opera": "opera", "com.brave.Browser": "brave", "com.vivaldi.Vivaldi": "vivaldi",
    "company.thebrowser.Browser": "arc", "com.apple.finder": "explorer", "com.apple.systempreferences": "systemsettings",
    "com.apple.Terminal": "terminal", "com.googlecode.iterm2": "iterm2", "dev.warp.Warp-Stable": "warp", "com.mitchellh.ghostty": "ghostty",
    "co.zeit.hyper": "hyper", "org.alacritty": "alacritty", "net.kovidgoyal.kitty": "kitty", "com.github.wez.wezterm": "wezterm-gui",
    "org.tabby": "tabby", "com.apple.ScriptEditor2": "scripteditor", "com.apple.Automator": "automator", "com.apple.shortcuts": "shortcuts",
    "ru.keepcoder.Telegram": "telegram", "com.tdesktop.Telegram": "telegram", "org.telegram.desktop": "telegram",
    "com.apple.Passwords": "passwords", "com.apple.keychainaccess": "keychainaccess", "com.apple.SecurityAgent": "securityagent",
    "com.microsoft.VSCode": "code",
]
func processName(_ app: NSRunningApplication) -> String {
    let id = app.bundleIdentifier ?? ""
    if let known = names[id] { return known }
    if id.hasPrefix("com.1password.") || id.hasPrefix("com.agilebits.") { return "1password" }
    return app.localizedName ?? app.executableURL?.lastPathComponent ?? ""
}
func isProtected(_ process: String) -> Bool { let p = process.lowercased(); return noTouch.contains { p == $0 || p.hasPrefix($0 + " ") } }

// ---------- Accessibility ----------
func attribute(_ e: AXUIElement, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(e, name as CFString, &value) == .success ? value : nil
}
func text(_ e: AXUIElement, _ name: String) -> String { attribute(e, name) as? String ?? "" }
func flag(_ e: AXUIElement, _ name: String) -> Bool { attribute(e, name) as? Bool ?? false }
func element(_ e: AXUIElement, _ name: String) -> AXUIElement? {
    guard let v = attribute(e, name), CFGetTypeID(v) == AXUIElementGetTypeID() else { return nil }
    return (v as! AXUIElement)
}
func elements(_ e: AXUIElement, _ name: String) -> [AXUIElement] { attribute(e, name) as? [AXUIElement] ?? [] }
func frame(_ e: AXUIElement) -> CGRect? {
    guard let p = attribute(e, "AXPosition"), let s = attribute(e, "AXSize"),
          CFGetTypeID(p) == AXValueGetTypeID(), CFGetTypeID(s) == AXValueGetTypeID() else { return nil }
    var point = CGPoint.zero, size = CGSize.zero
    guard AXValueGetValue(p as! AXValue, .cgPoint, &point), AXValueGetValue(s as! AXValue, .cgSize, &size) else { return nil }
    return CGRect(origin: point, size: size)
}
func setFrame(_ e: AXUIElement, _ r: CGRect) {
    var point = r.origin, size = r.size
    func place() { if let v = AXValueCreate(.cgPoint, &point) { AXUIElementSetAttributeValue(e, "AXPosition" as CFString, v) } }
    place()
    if let v = AXValueCreate(.cgSize, &size) { AXUIElementSetAttributeValue(e, "AXSize" as CFString, v) }
    place() // a window that was too large for the place could not move there before it became smaller
}
func set(_ e: AXUIElement, _ name: String, _ on: Bool) { AXUIElementSetAttributeValue(e, name as CFString, on as CFBoolean) }
func number(_ e: AXUIElement) -> CGWindowID { var id: CGWindowID = 0; return AXWindowNumber(e, &id) == .success ? id : 0 }

// ---------- Displays: AppKit counts from the bottom of the first display, everything else from its top ----------
struct Display { let frame: CGRect, area: CGRect } // area: without the menu bar and the Dock
func displays() -> [Display] {
    // AppKit answers on the main thread. The requests are served on another one, so this never waits for itself
    let all: [[CGRect]] = DispatchQueue.main.sync { MainActor.assumeIsolated { NSScreen.screens.map { [$0.frame, $0.visibleFrame] } } }
    let height = all.first?[0].height ?? 0
    func flipped(_ r: CGRect) -> CGRect { CGRect(x: r.minX, y: height - r.maxY, width: r.width, height: r.height) }
    return all.map { Display(frame: flipped($0[0]), area: flipped($0[1])) }
}
func display(of r: CGRect) throws -> Display {
    func shared(_ d: Display) -> CGFloat { let x = d.frame.intersection(r); return x.isNull ? 0 : x.width * x.height }
    guard let best = displays().max(by: { shared($0) < shared($1) }) else { throw Fail("no display") }
    return best
}
func numbers(_ r: CGRect) -> [Int] { [Int(r.minX.rounded()), Int(r.minY.rounded()), Int(r.width.rounded()), Int(r.height.rounded())] }

// ---------- Windows ----------
struct Win {
    let id: CGWindowID, el: AXUIElement, app: NSRunningApplication
    var pid: pid_t { app.processIdentifier }
    var process: String { processName(app) }
    var title: String { let t = text(el, "AXTitle"); return t.isEmpty ? (app.localizedName ?? "") : t }
    var rect: CGRect { frame(el) ?? .zero }
    var minimized: Bool { flag(el, "AXMinimized") || app.isHidden }
    var active: Bool { NSWorkspace.shared.frontmostApplication?.processIdentifier == pid && focusedWindow(pid) == id }
    var maximized: Bool {
        if flag(el, "AXFullScreen") { return true }
        let r = rect
        guard let area = try? display(of: r).area else { return false }
        return abs(r.width - area.width) < 12 && abs(r.height - area.height) < 12
    }
    var info: Dict {
        ["hwnd": String(id), "title": title, "process": process, "pid": Int(pid), "class": process == "telegram" ? "Qt0QWindowIcon" : "",
         "minimized": minimized, "maximized": maximized, "active": active, "rect": numbers(rect)]
    }
}
func focusedWindow(_ pid: pid_t) -> CGWindowID {
    let app = AXUIElementCreateApplication(pid)
    return element(app, "AXFocusedWindow").map(number) ?? 0
}
func onScreen() -> [Dict] {
    CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [Dict] ?? []
}
func bounds(_ w: Dict) -> CGRect {
    guard let b = w[kCGWindowBounds as String] else { return .zero }
    return CGRect(dictionaryRepresentation: b as! CFDictionary) ?? .zero
}
func listWindows(_ exclude: Set<Int>) throws -> [Win] {
    try needAccess()
    var found: [Win] = []
    for app in NSWorkspace.shared.runningApplications
    where app.activationPolicy == .regular && !app.isTerminated && !exclude.contains(Int(app.processIdentifier)) {
        let root = AXUIElementCreateApplication(app.processIdentifier)
        for w in elements(root, "AXWindows") {
            let kind = text(w, "AXSubrole"), id = number(w)
            if id != 0, kind != "AXUnknown", kind != "AXSystemFloatingWindow" { found.append(Win(id: id, el: w, app: app)) }
        }
    }
    // From the front to the back, as on Windows
    var order: [CGWindowID: Int] = [:]
    for (i, w) in onScreen().enumerated() { if let id = w[kCGWindowNumber as String] as? Int { order[CGWindowID(id)] = i } }
    return found.enumerated().sorted { (order[$0.element.id] ?? 100_000 + $0.offset) < (order[$1.element.id] ?? 100_000 + $1.offset) }.map(\.element)
}
/// The window of the request. It must still belong to the program that was on the card.
func window(_ a: Dict) throws -> Win {
    guard let id = CGWindowID(string(a, "hwnd")) else { throw Fail("bad hwnd") }
    guard let w = try listWindows(pids(a)).first(where: { $0.id == id }) else { throw Fail("window not found") }
    if let pid = a["pid"] as? Int, pid != Int(w.pid) { throw Fail("window changed after confirmation") }
    return w
}
func check(_ w: Win, input: Bool) throws {
    if isProtected(w.process) { throw Fail("protected application: " + w.process) }
    if input && noInput.contains(w.process.lowercased()) { throw Fail("typing or clicking into a terminal is not allowed: " + w.process) }
}
@discardableResult func wait(_ ms: Int, _ ok: () -> Bool) -> Bool {
    for _ in 0..<max(1, ms / 25) { if ok() { return true }; usleep(25_000) }
    return ok()
}
@discardableResult func focus(_ w: Win) -> Bool {
    if w.active && !w.minimized { return true }
    if w.app.isHidden { w.app.unhide() }
    if flag(w.el, "AXMinimized") { set(w.el, "AXMinimized", false) }
    set(w.el, "AXMain", true)
    AXUIElementPerformAction(w.el, "AXRaise" as CFString)
    w.app.activate(options: [.activateIgnoringOtherApps])
    set(AXUIElementCreateApplication(w.pid), "AXFrontmost", true)
    return wait(1000) { w.active }
}
var before: [CGWindowID: CGRect] = [:] // where a window was before it was maximized here
func close(_ w: Win) throws -> Dict {
    let info = w.info
    guard let button = element(w.el, "AXCloseButton") else { throw Fail("this window has no close button") }
    AXUIElementPerformAction(button, "AXPress" as CFString)
    let root = AXUIElementCreateApplication(w.pid)
    let closed = wait(2000) { w.app.isTerminated || !elements(root, "AXWindows").contains { number($0) == w.id } }
    return ["closed": closed, "window": info, "note": closed ? "" : "The window is still open: the program may be asking to save changes."]
}
func arrange(_ a: Dict) throws -> [Dict] {
    let list = a["hwnds"] as? [Dict] ?? []
    guard (1...9).contains(list.count) else { throw Fail("1..9 windows") }
    let ws = try list.map { try window(["hwnd": $0["hwnd"] ?? "", "pid": $0["pid"] ?? 0, "exclude_pids": a["exclude_pids"] ?? []]) }
    let area = try display(of: ws[0].rect).area
    let cols = ws.count == 2 ? 2 : Int(Double(ws.count).squareRoot().rounded(.up)), rows = Int((Double(ws.count) / Double(cols)).rounded(.up))
    let w = area.width / CGFloat(cols), h = area.height / CGFloat(rows)
    for (i, win) in ws.enumerated() {
        if win.app.isHidden { win.app.unhide() }
        if flag(win.el, "AXMinimized") { set(win.el, "AXMinimized", false) }
        if flag(win.el, "AXFullScreen") { set(win.el, "AXFullScreen", false); usleep(700_000) }
        setFrame(win.el, CGRect(x: area.minX + CGFloat(i % cols) * w, y: area.minY + CGFloat(i / cols) * h, width: w, height: h))
    }
    return ws.map(\.info)
}
/// Is the program in front over the whole display? Needs no permission: it is asked every few seconds.
func foreground(_ exclude: Set<Int>) -> Dict {
    guard let app = NSWorkspace.shared.frontmostApplication, !exclude.contains(Int(app.processIdentifier)), app.bundleIdentifier != "com.apple.finder",
          let w = onScreen().first(where: { ($0[kCGWindowOwnerPID as String] as? Int) == Int(app.processIdentifier) && ($0[kCGWindowLayer as String] as? Int) == 0 }),
          let m = try? display(of: bounds(w)).frame else { return ["fullscreen": false] }
    let r = bounds(w)
    // Below the notch a full-screen window starts a little lower. An ordinary large window does too, but then the menu bar is there
    let menu = onScreen().contains { ($0[kCGWindowLayer as String] as? Int) == 24 && bounds($0).width >= m.width && bounds($0).minX == m.minX && bounds($0).minY == m.minY }
    let full = r.minX <= m.minX && r.maxX >= m.maxX && r.maxY >= m.maxY && r.minY <= m.minY + (menu ? 0 : 40)
    return ["fullscreen": full, "monitor": numbers(m)]
}

// ---------- Programs ----------
let aliases = ["notepad": "textedit", "блокнот": "textedit", "explorer": "finder", "file explorer": "finder", "проводник": "finder",
               "task manager": "activity monitor", "taskmgr": "activity monitor", "диспетчер задач": "activity monitor",
               "settings": "system settings", "control panel": "system settings", "параметры": "system settings", "настройки": "system settings",
               "snipping tool": "screenshot", "ножницы": "screenshot", "camera": "photo booth", "calc": "calculator", "edge": "microsoft edge",
               "chrome": "google chrome", "word": "microsoft word", "excel": "microsoft excel", "powerpoint": "microsoft powerpoint", "outlook": "microsoft outlook"]
// Shells and script tools run any command: the character does not start them
let shells: Set<String> = ["terminal", "iterm", "warp", "ghostty", "hyper", "alacritty", "kitty", "wezterm", "tabby", "script editor", "automator", "shortcuts"]
func installed() -> [(label: String, path: String)] {
    let fm = FileManager.default
    var out: [(label: String, path: String)] = [("finder", "/System/Library/CoreServices/Finder.app")]
    let roots = ["/Applications", "/System/Applications", NSHomeDirectory() + "/Applications", "/System/Cryptexes/App/System/Applications"]
    for root in roots {
        for item in (try? fm.contentsOfDirectory(atPath: root)) ?? [] {
            let path = root + "/" + item
            if item.hasSuffix(".app") { out.append((String(item.dropLast(4)), path)); continue }
            var folder: ObjCBool = false
            guard !item.hasPrefix("."), fm.fileExists(atPath: path, isDirectory: &folder), folder.boolValue else { continue }
            for inner in (try? fm.contentsOfDirectory(atPath: path)) ?? [] where inner.hasSuffix(".app") { out.append((String(inner.dropLast(4)), path + "/" + inner)) }
        }
    }
    return out.filter { !shells.contains($0.label.lowercased()) }
}
func findApps(_ name: String) throws -> [Dict] {
    var q = name.trimmingCharacters(in: .whitespaces).lowercased()
    guard (2...80).contains(q.count) else { throw Fail("name 2..80 chars") }
    q = aliases[q] ?? q
    func score(_ label: String) -> Int {
        let l = label.lowercased()
        if l == q { return 100 }
        if l.hasPrefix(q) { return 80 }
        if l.split(whereSeparator: { " -_.".contains($0) }).contains(where: { $0.hasPrefix(q) }) { return 60 }
        return l.contains(q) ? 40 : 0
    }
    var found: [(Int, Dict)] = [], seen = Set<String>()
    for app in installed() where seen.insert(app.path).inserted {
        // "Калькулятор" and "Calculator" are the same program
        var shown = FileManager.default.displayName(atPath: app.path)
        if shown.hasSuffix(".app") { shown = String(shown.dropLast(4)) }
        let s = max(score(app.label), score(shown))
        if s > 0 { found.append((s, ["name": shown, "path": app.path, "score": s, "target": app.path, "args": ""])) }
    }
    return found.sorted { $0.0 != $1.0 ? $0.0 > $1.0 : ($0.1["name"] as! String).count < ($1.1["name"] as! String).count }.prefix(8).map(\.1)
}
@discardableResult func run(_ tool: String, _ args: [String]) throws -> String {
    let p = Process(), out = Pipe()
    p.executableURL = URL(fileURLWithPath: tool); p.arguments = args
    p.standardOutput = out; p.standardError = FileHandle.nullDevice; p.standardInput = FileHandle.nullDevice
    try p.run()
    let data = out.fileHandleForReading.readDataToEndOfFile()
    p.waitUntilExit()
    if p.terminationStatus != 0 { throw Fail("\(tool): \(p.terminationStatus)") }
    return (String(data: data, encoding: .utf8) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
}
func launch(_ a: Dict) throws -> Dict {
    let path = string(a, "path")
    guard installed().contains(where: { $0.path == path }), string(a, "target") == path else { throw Fail("not a known application") }
    try run("/usr/bin/open", [path])
    return ["started": true, "pid": 0]
}
func music(_ query: String) throws -> Dict {
    guard query.count <= 120 else { throw Fail("query up to 120 chars") }
    let q = query.trimmingCharacters(in: .whitespaces).addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? ""
    let spotify = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.spotify.client") != nil
    let address = spotify ? (q.isEmpty ? "spotify:" : "spotify:search:" + q)
        : q.isEmpty ? "https://music.youtube.com/" : "https://www.youtube.com/results?search_query=" + q
    guard let url = URL(string: address), NSWorkspace.shared.open(url) else { throw Fail("could not open the music") }
    return ["where": spotify ? "spotify" : "youtube"]
}
let documents: Set<String> = ["pdf", "txt", "md", "rtf", "odt", "ods", "odp", "docx", "xlsx", "pptx", "csv", "epub", "djvu", "png", "jpg", "jpeg", "gif", "bmp",
    "webp", "tif", "tiff", "heic", "mp3", "wav", "flac", "ogg", "m4a", "aac", "mp4", "mkv", "avi", "mov", "webm", "wmv"]
func openPath(_ path: String) throws -> Dict {
    guard path.hasPrefix("/"), !path.hasPrefix("//") else { throw Fail("local paths only") }
    let url = URL(fileURLWithPath: path).standardizedFileURL
    let values = try url.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey, .isPackageKey])
    // A package looks like a folder and is a program
    if values.isDirectory == true && values.isPackage != true && url.pathExtension.lowercased() != "app" {
        guard NSWorkspace.shared.open(url) else { throw Fail("could not open the folder") }
        return ["opened": url.path, "kind": "folder"]
    }
    guard values.isDirectory != true, values.isSymbolicLink != true, documents.contains(url.pathExtension.lowercased()) else {
        throw Fail("only documents, pictures, music and video can be opened; use launch for applications")
    }
    guard NSWorkspace.shared.open(url) else { throw Fail("could not open the file") }
    return ["opened": url.path, "kind": "file"]
}

// ---------- Sound ----------
func media(_ action: String) throws -> Dict {
    try needAccess()
    guard let key = ["play_pause": 16, "stop": 16, "next": 17, "previous": 18][action] else { throw Fail("media action: play_pause|next|previous|stop") }
    for state in [0xa, 0xb] {
        NSEvent.otherEvent(with: .systemDefined, location: .zero, modifierFlags: NSEvent.ModifierFlags(rawValue: UInt(state << 8)), timestamp: 0,
                           windowNumber: 0, context: nil, subtype: 8, data1: (key << 16) | (state << 8), data2: -1)?.cgEvent?.post(tap: .cghidEventTap)
    }
    return ["sent": action]
}
func volume(_ change: String = "") throws -> Dict {
    let script = (change.isEmpty ? "" : "set volume \(change)\n") + "set v to get volume settings\nreturn (output volume of v as text) & \"|\" & (output muted of v as text)"
    let parts = try run("/usr/bin/osascript", ["-e", script]).split(separator: "|").map(String.init)
    guard parts.count == 2, let level = Int(parts[0]) else { throw Fail("громкость этого устройства меняется только на нём самом") }
    return ["level": level, "muted": parts[1] == "true"]
}

// ---------- Pictures and text of the screen ----------
func picture(_ w: Win?) throws -> CGImage {
    try needScreen()
    let file = NSTemporaryDirectory() + "ywon-" + UUID().uuidString + ".png"
    defer { try? FileManager.default.removeItem(atPath: file) }
    // The system tool and not CGWindowListCreateImage: that one is gone from the newer SDKs
    try run("/usr/sbin/screencapture", ["-x", "-t", "png"] + (w.map { ["-o", "-l", String($0.id)] } ?? ["-m"]) + [file])
    // Into the memory first: a picture opened from a file is read only when it is drawn, and by then the file is gone and all is black
    guard let data = FileManager.default.contents(atPath: file), let source = CGImageSourceCreateWithData(data as CFData, nil), let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
        throw Fail("could not take a picture of the window")
    }
    return image
}
func scaled(_ image: CGImage, _ k: Double) throws -> CGImage {
    let width = max(1, Int(Double(image.width) * k)), height = max(1, Int(Double(image.height) * k))
    guard let c = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                            bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { throw Fail("no memory for the picture") }
    c.interpolationQuality = .high
    c.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
    guard let made = c.makeImage() else { throw Fail("no memory for the picture") }
    return made
}
func capture(_ w: Win?, _ widest: Int) throws -> Dict {
    if let w = w {
        try check(w, input: false)
        if w.minimized { throw Fail("the window is minimized: restore it first") }
    } else if let bad = onScreen().compactMap({ $0[kCGWindowOwnerPID as String] as? Int }).compactMap({ NSRunningApplication(processIdentifier: pid_t($0)) })
        .map(processName).first(where: isProtected) { throw Fail("a protected application is open on screen: " + bad) }
    let image = try picture(w)
    let rect = w?.rect ?? CGDisplayBounds(CGMainDisplayID())
    let small = try scaled(image, min(1, Double(widest) / Double(image.width))), width = small.width, height = small.height
    guard let jpeg = NSBitmapImageRep(cgImage: small).representation(using: .jpeg, properties: [.compressionFactor: 0.8]) else {
        throw Fail("could not save the picture")
    }
    return ["image": jpeg.base64EncodedString(), "mime": "image/jpeg", "width": width, "height": height,
            "scale": (Double(width) / Double(max(1, rect.width)) * 10_000).rounded() / 10_000, "rect": numbers(rect)]
}
struct Line { let text: String; let rect: CGRect }
func recognize(_ w: Win) throws -> [Line] {
    try check(w, input: false)
    if w.minimized { throw Fail("the window is minimized: restore it first") }
    let r = w.rect
    var image = try picture(w)
    // On a display that is not Retina the letters are too small for the recognition, and it mixes the lines up
    if Double(image.width) < Double(r.width) * 1.5 { image = try scaled(image, 2) }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    if #available(macOS 13.0, *) { request.automaticallyDetectsLanguage = true; request.recognitionLanguages = ["ru-RU", "en-US", "uk-UA"] }
    else { request.recognitionLanguages = ["en-US"] }
    try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
    return (request.results ?? []).prefix(500).compactMap { found -> Line? in
        guard let best = found.topCandidates(1).first else { return nil }
        let b = found.boundingBox
        return Line(text: String(best.string.prefix(500)), rect: CGRect(x: r.minX + b.minX * r.width, y: r.minY + (1 - b.maxY) * r.height, width: b.width * r.width, height: b.height * r.height))
    }
}
let kinds = ["AXButton": "Button", "AXTextField": "Edit", "AXTextArea": "Edit", "AXSearchField": "Edit", "AXStaticText": "Text", "AXHeading": "Text", "AXLink": "Hyperlink",
             "AXCheckBox": "CheckBox", "AXRadioButton": "RadioButton", "AXPopUpButton": "ComboBox", "AXComboBox": "ComboBox", "AXMenuItem": "MenuItem", "AXMenuBarItem": "MenuItem",
             "AXMenuButton": "SplitButton", "AXRow": "ListItem", "AXCell": "DataItem", "AXSlider": "Slider", "AXImage": "Image", "AXGroup": "Group", "AXWebArea": "Document",
             "AXTabGroup": "Tab", "AXToolbar": "ToolBar", "AXWindow": "Window", "AXList": "List", "AXTable": "Table", "AXOutline": "Tree", "AXProgressIndicator": "ProgressBar"]
func kind(_ e: AXUIElement) -> String {
    if text(e, "AXSubrole") == "AXTabButton" { return "TabItem" }
    let role = text(e, "AXRole")
    return kinds[role] ?? (role.hasPrefix("AX") ? String(role.dropFirst(2)) : role)
}
func label(_ e: AXUIElement) -> String {
    for name in ["AXTitle", "AXDescription"] { let t = text(e, name); if !t.isEmpty { return t } }
    if text(e, "AXRole") == "AXStaticText" { return text(e, "AXValue") }
    if let title = element(e, "AXTitleUIElement") { let t = text(title, "AXValue"); if !t.isEmpty { return t } }
    return text(e, "AXHelp")
}
func read(_ w: Win) throws -> Dict {
    try check(w, input: false)
    // Programs made with Chromium build the tree only for somebody who asks
    let root = AXUIElementCreateApplication(w.pid)
    if !flag(root, "AXManualAccessibility"), AXUIElementSetAttributeValue(root, "AXManualAccessibility" as CFString, kCFBooleanTrue) == .success { usleep(400_000) }
    let area = w.rect, deadline = Date().addingTimeInterval(6)
    var items: [Dict] = [], stack: [(AXUIElement, Int)] = [(w.el, 0)], chars = 0, visited = 0
    while let (e, depth) = stack.popLast() {
        if items.count >= 400 || chars > 40_000 || visited > 6000 || Date() > deadline { stack.append((e, depth)); break }
        visited += 1
        let secret = text(e, "AXSubrole") == "AXSecureTextField", type = kind(e)
        var name = label(e), value = ""
        if type == "Edit" && !secret { value = text(e, "AXValue") } // a password is never read
        if name.count > 500 { name = String(name.prefix(500)) + "…" }
        if value.count > 2000 { value = String(value.prefix(2000)) + "…" }
        if depth > 0, secret || !name.isEmpty || !value.isEmpty, let r = frame(e), r.width > 0, r.height > 0, r.intersects(area) {
            var it: Dict = ["id": items.count, "type": type, "name": name, "rect": numbers(r)]
            if !value.isEmpty { it["value"] = value }
            if secret { it["password_field"] = true }
            if let on = attribute(e, "AXEnabled") as? Bool, !on { it["disabled"] = true }
            items.append(it); chars += name.count + value.count
        }
        if depth < 40 { for child in elements(e, "AXChildren").prefix(300).reversed() { stack.append((child, depth + 1)) } }
    }
    return ["mode": "a11y", "items": items, "truncated": !stack.isEmpty]
}
/// The window under a point. The character itself lies above everything and lets the mouse through, so other layers are skipped.
func windowAt(_ p: CGPoint) -> CGWindowID {
    let w = onScreen().first { ($0[kCGWindowLayer as String] as? Int) == 0 && bounds($0).contains(p) }
    return CGWindowID(w?[kCGWindowNumber as String] as? Int ?? 0)
}
func at(_ p: CGPoint) throws -> Dict {
    try needAccess()
    var found: AXUIElement?
    let ok = AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), Float(p.x), Float(p.y), &found) == .success
    var name = "", type = ""
    if ok, let e = found { name = label(e); type = kind(e) }
    if name.count > 120 { name = String(name.prefix(120)) + "…" }
    return ["hwnd": String(windowAt(p)), "name": name, "type": type]
}

// ---------- Keys and mouse ----------
func key(_ code: CGKeyCode, _ flags: CGEventFlags = []) {
    for down in [true, false] {
        guard let e = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: down) else { continue }
        e.flags = flags
        e.post(tap: .cghidEventTap)
        usleep(4000)
    }
}
func write(_ c: Character) {
    let units = Array(String(c).utf16)
    for down in [true, false] {
        guard let e = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: down) else { continue }
        e.flags = []
        e.keyboardSetUnicodeString(stringLength: units.count, unicodeString: units)
        e.post(tap: .cghidEventTap)
    }
    usleep(3000)
}
func focusedField(_ w: Win) -> AXUIElement? { element(AXUIElementCreateApplication(w.pid), "AXFocusedUIElement") }
/// Puts the text in at the cursor. macOS corrects what is typed (a capital after a full stop, long dashes, its own spelling) and does not
/// touch what is put in. Only the fields of macOS itself: pages and Electron keep their own text and may ignore this without an error.
func insert(_ w: Win, _ part: String) -> Bool {
    guard let field = focusedField(w), ["AXTextArea", "AXTextField", "AXComboBox"].contains(text(field, "AXRole")),
          text(field, "AXSubrole") != "AXSecureTextField" else { return false }
    var can: DarwinBoolean = false
    guard AXUIElementIsAttributeSettable(field, "AXSelectedText" as CFString, &can) == .success, can.boolValue else { return false }
    var up = element(field, "AXParent")
    for _ in 0..<40 {
        guard let e = up else { break }
        if text(e, "AXRole") == "AXWebArea" { return false }
        up = element(e, "AXParent")
    }
    let chosen = text(field, "AXSelectedText")
    guard let old = attribute(field, "AXValue") as? String, w.active,
          AXUIElementSetAttributeValue(field, "AXSelectedText" as CFString, part as CFString) == .success else { return false }
    // Said "done" and changed nothing: then the text is typed with keys
    return wait(300) { text(field, "AXValue") != old } || chosen == part
}
func typeText(_ w: Win, _ line: String) throws -> Dict {
    try check(w, input: true)
    guard line.utf16.count <= 2000 else { throw Fail("text too long") }
    guard focus(w) else { return ["typed": 0, "stopped": "the window did not come to the front"] }
    var rest = Array(line.replacingOccurrences(of: "\r\n", with: "\n"))[...], n = 0, direct = true
    while let c = rest.first {
        // The person has switched to another window: not a letter more
        if !w.active { return ["typed": n, "stopped": "the window lost focus"] }
        if c == "\n" || c == "\t" { // these stay keys: they send a message or go to the next field
            let field = direct ? focusedField(w) : nil, old = field.map { text($0, "AXValue") }
            key(c == "\n" ? 36 : 48)
            // A key waits in a queue and a text that is put in does not: it must not come first
            if let field = field { wait(300) { text(field, "AXValue") != old || focusedField(w) != field } }
        }
        if c == "\n" || c == "\t" || c == "\r" { rest.removeFirst(); n += 1; continue }
        let part = rest.prefix { $0 != "\n" && $0 != "\t" && $0 != "\r" }
        rest = rest.dropFirst(part.count)
        direct = direct && insert(w, String(part))
        if direct { n += part.count; continue }
        for c in part {
            if !w.active { return ["typed": n, "stopped": "the window lost focus"] }
            write(c)
            n += 1
        }
    }
    return ["typed": n]
}
let codes: [String: CGKeyCode] = ["a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26, "8": 28, "0": 29, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
    "enter": 36, "tab": 48, "space": 49, "backspace": 51, "esc": 53, "escape": 53, "delete": 117, "insert": 114, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "left": 123, "right": 124, "down": 125, "up": 126, "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103,
    "f12": 111, "f13": 105, "f14": 107, "f15": 113, "f16": 106, "f17": 64, "f18": 79, "f19": 80, "f20": 90]
/// Shortcuts come as people know them from Windows: Ctrl+C is Command+C here.
func hotkey(_ w: Win, _ keys: String) throws -> Dict {
    try check(w, input: true)
    var parts = keys.lowercased().split(separator: "+").map { $0.trimmingCharacters(in: .whitespaces) }
    guard (1...4).contains(parts.count) else { throw Fail("bad keys") }
    switch parts.joined(separator: "+") {
    case "alt+f4": parts = ["ctrl", "w"]
    case "ctrl+y": parts = ["ctrl", "shift", "z"]
    case "f5": parts = ["ctrl", "r"]
    default: break
    }
    guard let last = parts.last, let code = codes[last] else { throw Fail("unknown key: " + (parts.last ?? "")) }
    var flags: CGEventFlags = []
    for p in parts.dropLast() {
        switch p {
        case "ctrl": flags.insert(last == "tab" ? .maskControl : .maskCommand)
        case "alt": flags.insert(last == "tab" ? .maskCommand : .maskAlternate)
        case "shift": flags.insert(.maskShift)
        case "win": flags.insert(.maskControl)
        default: throw Fail("unknown key: " + p)
        }
    }
    guard focus(w) else { throw Fail("the window did not come to the front") }
    key(code, flags)
    usleep(40_000)
    return ["sent": keys]
}
func click(_ w: Win, _ x: Double, _ y: Double, right: Bool = false, double: Bool = false, name: String? = nil, type: String? = nil) throws -> Dict {
    try check(w, input: true)
    if w.minimized { throw Fail("the window is minimized: restore it first") }
    let r = w.rect, p = CGPoint(x: r.minX + x, y: r.minY + y)
    guard r.contains(p) else { throw Fail("the point is outside the window") }
    guard focus(w) else { throw Fail("the window did not come to the front") }
    if windowAt(p) != w.id { throw Fail("the point is covered by another window") }
    let under = try at(p)
    if let name = name, under["name"] as? String != name || (type != nil && under["type"] as? String != type) { throw Fail("the element under the point changed after confirmation") }
    let button: CGMouseButton = right ? .right : .left
    CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: p, mouseButton: button)?.post(tap: .cghidEventTap)
    usleep(20_000)
    for i in 1...(double ? 2 : 1) {
        for kind in right ? [CGEventType.rightMouseDown, .rightMouseUp] : [CGEventType.leftMouseDown, .leftMouseUp] {
            guard let e = CGEvent(mouseEventSource: nil, mouseType: kind, mouseCursorPosition: p, mouseButton: button) else { continue }
            e.setIntegerValueField(.mouseEventClickState, value: Int64(i))
            e.flags = [] // otherwise it takes the Command of the last shortcut with it, and a click means another thing
            e.post(tap: .cghidEventTap)
            usleep(20_000)
        }
    }
    return ["clicked": [Int(p.x), Int(p.y)], "element": under["name"] ?? "", "type": under["type"] ?? ""]
}
func scroll(_ w: Win, _ direction: String, _ amount: Int) throws -> Dict {
    try check(w, input: false)
    if w.minimized { throw Fail("the window is minimized: restore it first") }
    guard focus(w) else { throw Fail("the window did not come to the front") }
    let p = CGPoint(x: w.rect.midX, y: w.rect.midY)
    if windowAt(p) != w.id { throw Fail("the window is covered by another window") }
    CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: p, mouseButton: .left)?.post(tap: .cghidEventTap)
    let clicks = max(1, min(20, amount)), step: Int32 = direction == "down" || direction == "right" ? -3 : 3, side = direction == "left" || direction == "right"
    for _ in 0..<clicks {
        let e = CGEvent(scrollWheelEvent2Source: nil, units: .line, wheelCount: 2, wheel1: side ? 0 : step, wheel2: side ? step : 0, wheel3: 0)
        e?.flags = []
        e?.post(tap: .cghidEventTap)
        usleep(15_000)
    }
    return ["scrolled": direction, "clicks": clicks]
}

// ---------- Clipboard ----------
func clipboard() throws -> Dict {
    let board = NSPasteboard.general, types = (board.types ?? []).map(\.rawValue)
    if types.contains("org.nspasteboard.ConcealedType") { throw Fail("the clipboard holds data marked as secret (for example a copied password)") }
    let t = board.string(forType: .string) ?? ""
    return ["text": String(t.prefix(20_000)), "truncated": t.count > 20_000]
}
func copy(_ t: String) throws -> Dict {
    guard t.count <= 20_000 else { throw Fail("text too long") }
    NSPasteboard.general.clearContents()
    guard NSPasteboard.general.setString(t, forType: .string) else { throw Fail("the clipboard is busy") }
    return ["written": t.count]
}

// ---------- Telegram: both the desktop version and the one from the App Store ----------
// Neither shows its fields to other programs here, so the names are read from the picture of the window. Before every key the name
// of the open chat is read again. Not sure means nothing is sent.
let saved: Set<String> = ["избранное", "saved messages", "збережене", "збережені повідомлення"]
let placeholders = ["написать сообщение", "сообщение", "write a message", "message", "повідомлення", "написати повідомлення"]
func plain(_ s: String) -> String {
    s.lowercased().replacingOccurrences(of: "ё", with: "е").split(whereSeparator: \.isWhitespace).joined(separator: " ").trimmingCharacters(in: CharacterSet(charactersIn: " .…"))
}
func rightSide(_ w: Win) -> CGFloat { w.rect.minX + (w.rect.width > 600 ? w.rect.width * 0.28 : 0) }
func openedChat(_ w: Win, _ lines: [Line]) -> String {
    let top = lines.filter { $0.rect.minY < w.rect.minY + 75 && $0.rect.minX > rightSide(w) && $0.rect.height > 8 }
    return top.min { $0.rect.minY + $0.rect.minX / 50 < $1.rect.minY + $1.rect.minX / 50 }?.text ?? ""
}
func telegramCheck(_ w: Win) throws {
    try check(w, input: true)
    guard w.process == "telegram" else { throw Fail("not a Telegram window") }
    guard focus(w) else { throw Fail("telegram_focus: the window did not come to the front") }
}
func clickLine(_ w: Win, _ l: Line) throws { _ = try click(w, Double(l.rect.midX - w.rect.minX), Double(l.rect.midY - w.rect.minY)) }
func openChat(_ w: Win, _ chat: String) throws -> Dict {
    try telegramCheck(w)
    let want = plain(chat)
    if want.isEmpty || saved.contains(want) {
        for _ in 0..<2 {
            _ = try hotkey(w, "Ctrl+0")
            usleep(500_000)
            let name = openedChat(w, try recognize(w))
            if saved.contains(plain(name)) { return ["chat": name, "saved": true] }
            _ = try hotkey(w, "Esc")
        }
        throw Fail("telegram_chat: Saved Messages did not open")
    }
    guard (2...100).contains(want.count) else { throw Fail("chat name 2-100 characters") }
    _ = try hotkey(w, "Esc")
    guard let search = try recognize(w).first(where: { ["поиск", "search", "пошук"].contains(plain($0.text)) && $0.rect.minY < w.rect.minY + 130 }) else {
        throw Fail("telegram_chat: no search field")
    }
    try clickLine(w, search)
    _ = try hotkey(w, "Ctrl+A")
    let typed = try typeText(w, chat.trimmingCharacters(in: .whitespaces))
    if typed["stopped"] != nil { throw Fail("telegram_focus: stopped while typing") }
    usleep(1_200_000) // the list is completed by the answer of the server
    let rows = try recognize(w).filter { $0.rect.minY > search.rect.maxY + 10 && $0.rect.minX < rightSide(w) + w.rect.width * 0.1 && plain($0.text).hasPrefix(want) }
    let exact = rows.filter { plain($0.text) == want }, pick = exact.isEmpty ? rows : exact
    guard pick.count == 1 else {
        _ = try hotkey(w, "Esc")
        return ["chat": NSNull(), "candidates": Array(Set(pick.map(\.text))).prefix(5).map { $0 }, "count": pick.count]
    }
    try clickLine(w, pick[0])
    usleep(600_000)
    let name = openedChat(w, try recognize(w))
    guard plain(name).hasPrefix(want) else { throw Fail("telegram_chat: the chat did not open") }
    return ["chat": name, "saved": false]
}
func field(_ w: Win, _ lines: [Line]) -> Line? {
    lines.filter { $0.rect.minY > w.rect.maxY - 110 && $0.rect.minX > rightSide(w) }.first { l in placeholders.contains(plain(l.text)) }
}
func post(_ w: Win, _ body: String, _ right: (String) -> Bool) throws -> Dict {
    let message = body.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !message.isEmpty, message.count <= 2000 else { throw Fail("text must be 1-2000 characters") }
    let seen = try recognize(w)
    guard right(openedChat(w, seen)) else { throw Fail("telegram_chat: another chat is open") }
    guard let box = field(w, seen) else { throw Fail("telegram_draft: no empty message field, there may be an unsent draft") }
    try clickLine(w, box)
    for (i, line) in message.components(separatedBy: "\n").enumerated() {
        if i > 0 { _ = try hotkey(w, "Shift+Enter") }
        if !line.isEmpty, try typeText(w, line)["stopped"] != nil { throw Fail("telegram_focus: stopped while typing") }
    }
    let now = try recognize(w), name = openedChat(w, now)
    guard field(w, now) == nil else { throw Fail("telegram_sent: the text did not get into the field") }
    guard right(name), w.active else { throw Fail("telegram_focus: stopped before sending") }
    for keys in ["Enter", "Ctrl+Enter"] {
        _ = try hotkey(w, keys)
        usleep(500_000)
        if field(w, try recognize(w)) != nil { return ["sent": true, "chat": name] }
    }
    throw Fail("telegram_sent: the field is not empty after sending")
}

// ---------- Requests ----------
func string(_ a: Dict, _ k: String) -> String { a[k] as? String ?? "" }
func double(_ a: Dict, _ k: String) throws -> Double { guard let v = a[k] as? Double else { throw Fail(k + " required") }; return v }
func pids(_ a: Dict) -> Set<Int> { Set(a["exclude_pids"] as? [Int] ?? []) }
func perform(_ op: String, _ a: Dict) throws -> Any {
    switch op {
    case "ping": return "pong"
    case "windows.list": return try listWindows(pids(a)).map(\.info)
    case "windows.focus": let w = try window(a); let ok = focus(w); return ["focused": ok, "window": w.info] as Dict
    case "windows.minimize": let w = try window(a); set(w.el, "AXMinimized", true); usleep(300_000); return w.info
    case "windows.maximize":
        let w = try window(a)
        if w.minimized { focus(w) }
        if !w.maximized { let area = try display(of: w.rect).area; before[w.id] = w.rect; setFrame(w.el, area) }
        return w.info
    case "windows.restore":
        let w = try window(a)
        if w.minimized { focus(w) }
        else if flag(w.el, "AXFullScreen") { set(w.el, "AXFullScreen", false) }
        else if let old = before.removeValue(forKey: w.id) { setFrame(w.el, old) }
        return w.info
    case "windows.close": return try close(try window(a))
    case "windows.arrange": return try arrange(a)
    case "foreground": return foreground(pids(a))
    case "apps.find": return try findApps(string(a, "name"))
    case "apps.launch": return try launch(a)
    case "music.search": return try music(string(a, "query"))
    case "open.url":
        guard let url = URL(string: string(a, "url")), ["http", "https"].contains(url.scheme?.lowercased() ?? ""), url.absoluteString.count <= 2048 else { throw Fail("only http(s) links") }
        guard NSWorkspace.shared.open(url) else { throw Fail("could not open the link") }
        return ["opened": url.absoluteString]
    case "open.path": return try openPath(string(a, "path"))
    case "media": return try media(string(a, "action"))
    case "volume.get": return try volume()
    case "volume.set":
        let level = try double(a, "level")
        guard (0...100).contains(level) else { throw Fail("level 0..100") }
        return try volume("output volume \(Int(level.rounded()))")
    case "volume.mute": return try volume("output muted \(a["mute"] as? Bool ?? false)")
    case "screen.capture": return try capture(a["hwnd"] == nil ? nil : try window(a), max(320, min(1920, a["max_w"] as? Int ?? 1280)))
    case "screen.read":
        let w = try window(a)
        if string(a, "mode") != "ocr" { return try read(w) }
        return ["mode": "ocr", "lines": try recognize(w).map { ["text": $0.text, "rect": numbers($0.rect)] as Dict }] as Dict
    case "ui.at": return try at(CGPoint(x: try double(a, "x"), y: try double(a, "y")))
    case "input.type": return try typeText(try window(a), string(a, "text"))
    case "input.hotkey": return try hotkey(try window(a), string(a, "keys"))
    case "input.click":
        return try click(try window(a), try double(a, "x"), try double(a, "y"), right: string(a, "button") == "right", double: a["double"] as? Bool ?? false,
                         name: a["expect_name"] as? String, type: a["expect_type"] as? String)
    case "input.scroll": return try scroll(try window(a), string(a, "direction"), Int(try double(a, "amount")))
    case "clipboard.read": return try clipboard()
    case "clipboard.write": return try copy(string(a, "text"))
    case "telegram.open": return try openChat(try window(a), string(a, "chat"))
    case "telegram.save":
        let w = try window(a)
        _ = try openChat(w, "")
        return try post(w, string(a, "text")) { saved.contains(plain($0)) }
    case "telegram.send":
        let w = try window(a), chat = string(a, "chat")
        try telegramCheck(w)
        return try post(w, string(a, "text")) { !chat.isEmpty && plain($0) == plain(chat) }
    default: throw Fail("unknown op: " + op)
    }
}
func say(_ reply: Dict) {
    guard var data = try? JSONSerialization.data(withJSONObject: reply) else { return }
    data.append(10)
    FileHandle.standardOutput.write(data)
}
func serve() {
    AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), 1) // a program that hangs must not stop everything
    say(["ready": true, "pid": Int(ProcessInfo.processInfo.processIdentifier)])
    while let line = readLine() {
        guard let m = (try? JSONSerialization.jsonObject(with: Data(line.utf8))) as? Dict else { continue }
        autoreleasepool {
            do { say(["id": m["id"] ?? NSNull(), "ok": true, "result": try perform(string(m, "op"), m["args"] as? Dict ?? [:])]) }
            catch { say(["id": m["id"] ?? NSNull(), "ok": false, "error": (error as? Fail)?.text ?? error.localizedDescription]) }
        }
    }
    exit(0)
}
