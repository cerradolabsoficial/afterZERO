import Cocoa
import WebKit
import UserNotifications

// afterZERO — app nativo macOS. Dono do servidor Python (processo filho) e da janela WKWebView.
final class AppDelegate: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate,
                         WKScriptMessageHandlerWithReply, NSWindowDelegate {
    private var window: NSWindow!
    private var webView: WKWebView!
    private var server: Process?
    private var port: Int = 0
    private let token: String = (0..<32).map { _ in String(format: "%02x", UInt8.random(in: 0...255)) }.joined()
    private var quitting = false
    private let defaults = UserDefaults.standard
    private var pendingFolder: String?
    private let dockBar = NSProgressIndicator()

    private var res: URL { Bundle.main.resourceURL! }
    private var logURL: URL {
        FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/afterZERO/server.log")
    }

    // MARK: - Ciclo de vida
    func applicationDidFinishLaunching(_ n: Notification) {
        NSApp.setActivationPolicy(.regular)
        applyAppearance(defaults.string(forKey: "az-theme") ?? "preto")
        migrateLegacyAgent()
        setupMenu()
        setupWindow()
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in }
        startServer()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ s: NSApplication) -> Bool { true }

    func applicationShouldHandleReopen(_ s: NSApplication, hasVisibleWindows f: Bool) -> Bool {
        if !f { window.makeKeyAndOrderFront(nil) }
        return true
    }

    func applicationWillTerminate(_ n: Notification) { stopServer() }

    func application(_ app: NSApplication, open urls: [URL]) {
        if let u = urls.first(where: { $0.hasDirectoryPath }) ?? urls.first { openFolder(u.path) }
    }

    // MARK: - Migração do LaunchAgent antigo
    private func migrateLegacyAgent() {
        let label = "com.cerradolabs.afterzero.server"
        let plist = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents/\(label).plist")
        guard FileManager.default.fileExists(atPath: plist.path) else { return }
        run("/bin/launchctl", ["bootout", "gui/\(getuid())/\(label)"])
        try? FileManager.default.removeItem(at: plist)
    }

    @discardableResult
    private func run(_ exe: String, _ args: [String]) -> Int32 {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: exe)
        p.arguments = args
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        try? p.run()
        p.waitUntilExit()
        return p.terminationStatus
    }

    // MARK: - Servidor Python (processo filho)
    private func freePort() -> Int {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        defer { close(fd) }
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = 0
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        _ = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) }
        }
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        _ = withUnsafeMutablePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(fd, $0, &len) }
        }
        return Int(UInt16(bigEndian: addr.sin_port))
    }

    private func startServer() {
        showLoading()
        let python = res.appendingPathComponent("python/bin/python3")
        let appDir = res.appendingPathComponent("app")
        guard FileManager.default.isExecutableFile(atPath: python.path) else {
            showError("Python embutido não encontrado dentro do app. Refaça o build com scripts/build_native.sh.")
            return
        }
        port = freePort()
        try? FileManager.default.createDirectory(at: logURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        FileManager.default.createFile(atPath: logURL.path, contents: nil)
        let log = try? FileHandle(forWritingTo: logURL)

        let p = Process()
        p.executableURL = python
        p.arguments = [appDir.appendingPathComponent("app.py").path, "--host", "127.0.0.1", "--port", String(port), "--no-browser"]
        p.currentDirectoryURL = appDir
        var env = ProcessInfo.processInfo.environment
        env["AFTERZERO_TOKEN"] = token
        env["AFTERZERO_EXIFTOOL"] = res.appendingPathComponent("exiftool/exiftool").path
        env["AFTERZERO_DATA_DIR"] = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/afterZERO").path
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        p.environment = env
        p.standardOutput = log
        p.standardError = log
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async {
                guard let self = self, !self.quitting else { return }
                self.showError("O servidor local encerrou (código \(proc.terminationStatus)). Veja ~/Library/Logs/afterZERO/server.log.", retry: true)
            }
        }
        do { try p.run() } catch {
            showError("Não foi possível iniciar o servidor: \(error.localizedDescription)", retry: true)
            return
        }
        server = p

        let url = URL(string: "http://127.0.0.1:\(port)/api/health")!
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            for _ in 0..<80 {
                guard let self = self, self.server?.isRunning == true else { return }
                if self.healthy(url) {
                    DispatchQueue.main.async { self.loadUI() }
                    return
                }
                Thread.sleep(forTimeInterval: 0.25)
            }
            DispatchQueue.main.async {
                self?.showError("O servidor não respondeu em 20 s. Veja ~/Library/Logs/afterZERO/server.log.", retry: true)
            }
        }
    }

    private func healthy(_ url: URL) -> Bool {
        var req = URLRequest(url: url)
        req.timeoutInterval = 0.8
        req.setValue(token, forHTTPHeaderField: "X-AfterZero-Token")
        let sem = DispatchSemaphore(value: 0)
        var ok = false
        URLSession.shared.dataTask(with: req) { _, r, _ in
            ok = (r as? HTTPURLResponse)?.statusCode == 200
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + 1.0)
        return ok
    }

    private func stopServer() {
        quitting = true
        guard let p = server, p.isRunning else { return }
        p.terminate()
        let deadline = Date().addingTimeInterval(3)
        while p.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
        if p.isRunning { kill(p.processIdentifier, SIGKILL) }
    }

    private func loadUI() {
        let cookie = HTTPCookie(properties: [
            .domain: "127.0.0.1", .path: "/", .name: "az_token", .value: token, .secure: "FALSE",
        ])!
        webView.configuration.websiteDataStore.httpCookieStore.setCookie(cookie) {
            self.webView.load(URLRequest(url: URL(string: "http://127.0.0.1:\(self.port)/")!))
        }
    }

    // MARK: - Janela
    private func setupWindow() {
        let style: NSWindow.StyleMask = [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView]
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1440, height: 900), styleMask: style, backing: .buffered, defer: false)
        window.title = "afterZERO"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.minSize = NSSize(width: 1100, height: 700)
        window.collectionBehavior = [.fullScreenPrimary]
        window.backgroundColor = NSColor(srgbRed: 0.02, green: 0.02, blue: 0.02, alpha: 1)
        window.delegate = self
        if !window.setFrameUsingName("afterZEROMain") { window.center() }
        window.setFrameAutosaveName("afterZEROMain")

        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .default()
        cfg.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: "afterzero")
        webView = DropWebView(frame: window.contentView!.bounds, configuration: cfg)
        (webView as? DropWebView)?.onDrop = { [weak self] path in self?.openFolder(path) }
        webView.autoresizingMask = [.width, .height]
        webView.uiDelegate = self
        webView.navigationDelegate = self
        webView.setValue(false, forKey: "drawsBackground")
        #if DEBUG
        if #available(macOS 13.3, *) { webView.isInspectable = true }
        #endif
        window.contentView?.addSubview(webView)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func applyAppearance(_ theme: String) {
        NSApp.appearance = NSAppearance(named: theme == "branco" ? .aqua : .darkAqua)
        window?.backgroundColor = theme == "branco"
            ? NSColor(srgbRed: 0.93, green: 0.93, blue: 0.93, alpha: 1)
            : NSColor(srgbRed: 0.02, green: 0.02, blue: 0.02, alpha: 1)
    }

    // MARK: - Telas de carregamento e erro
    private let pageCSS = """
    body{margin:0;height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;
    background:#050505;color:#f2f2f2;font-family:-apple-system,BlinkMacSystemFont,sans-serif;text-align:center;padding:24px}
    .logo{font-family:'New York',Georgia,serif;font-size:44px;letter-spacing:-.02em}.logo b{font-weight:700}
    .sub{margin-top:10px;font-size:13px;color:#9a9a9a;max-width:520px;line-height:1.5}
    button{margin-top:18px;padding:11px 24px;border-radius:999px;border:0;background:#f2f2f2;color:#050505;font-size:13px;font-weight:600;cursor:pointer}
    """

    private func showLoading() {
        webView.loadHTMLString("<style>\(pageCSS)</style><div class='logo'><i>after</i><b>ZERO</b></div><div class='sub'>Preparando análise…</div>", baseURL: nil)
    }

    private func showError(_ msg: String, retry: Bool = false) {
        let m = msg.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;")
        let btn = retry ? "<button onclick=\"window.webkit.messageHandlers.afterzero.postMessage({cmd:'retry'})\">Tentar de novo</button>" : ""
        webView.loadHTMLString("<style>\(pageCSS)</style><div class='logo'><i>after</i><b>ZERO</b></div><div class='sub'>\(m)</div>\(btn)", baseURL: nil)
    }

    // MARK: - Ponte JS <-> Swift
    func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        guard let body = message.body as? [String: Any], let cmd = body["cmd"] as? String else { replyHandler(nil, nil); return }
        switch cmd {
        case "pickFolder":
            let panel = NSOpenPanel()
            panel.canChooseDirectories = true
            panel.canChooseFiles = false
            panel.allowsMultipleSelection = false
            panel.prompt = "Escolher"
            panel.message = "Selecione a pasta com os RAWs"
            panel.beginSheetModal(for: window) { r in
                if r == .OK, let u = panel.url { self.addRecent(u.path); replyHandler(u.path, nil) } else { replyHandler(nil, nil) }
            }
            return
        case "revealInFinder":
            if let p = body["path"] as? String { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: p)]) }
        case "notify":
            if !NSApp.isActive {
                let n = UNMutableNotificationContent()
                n.title = body["title"] as? String ?? "afterZERO"
                n.body = body["body"] as? String ?? ""
                n.sound = .default
                UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: UUID().uuidString, content: n, trigger: nil))
            }
        case "progress":
            setDockProgress(body["value"] as? Double)
        case "badge":
            let t = body["text"] as? String ?? ""
            NSApp.dockTile.badgeLabel = t.isEmpty ? nil : t
        case "prefs.get":
            replyHandler(defaults.string(forKey: body["key"] as? String ?? ""), nil); return
        case "prefs.set":
            if let k = body["key"] as? String, let v = body["value"] as? String {
                defaults.set(v, forKey: k)
                if k == "az-theme" { applyAppearance(v) }
            }
        case "recent.add":
            if let p = body["path"] as? String { addRecent(p) }
        case "retry":
            startServer()
        default: break
        }
        replyHandler(nil, nil)
    }

    private func setDockProgress(_ v: Double?) {
        guard let v = v else { NSApp.dockTile.contentView = nil; NSApp.dockTile.display(); return }
        let tile = NSApp.dockTile
        let size = tile.size
        let host = NSView(frame: NSRect(origin: .zero, size: size))
        let icon = NSImageView(frame: host.bounds)
        icon.image = NSApp.applicationIconImage
        host.addSubview(icon)
        dockBar.style = .bar
        dockBar.isIndeterminate = false
        dockBar.minValue = 0; dockBar.maxValue = 1
        dockBar.doubleValue = v
        dockBar.frame = NSRect(x: 8, y: 6, width: size.width - 16, height: 12)
        host.addSubview(dockBar)
        tile.contentView = host
        tile.display()
    }

    // MARK: - Pastas recentes e abertura
    private func recents() -> [String] { defaults.stringArray(forKey: "recentFolders") ?? [] }

    private func addRecent(_ p: String) {
        var r = recents().filter { $0 != p }
        r.insert(p, at: 0)
        defaults.set(Array(r.prefix(8)), forKey: "recentFolders")
        rebuildRecentMenu()
    }

    func openFolder(_ path: String) {
        guard !path.isEmpty else { return }
        window.makeKeyAndOrderFront(nil)
        let js = "window.azOpenFolder && window.azOpenFolder(\(jsString(path)))"
        if webView.url?.host == "127.0.0.1" { webView.evaluateJavaScript(js) } else { pendingFolder = path }
    }

    private func jsString(_ s: String) -> String {
        let d = try? JSONSerialization.data(withJSONObject: [s])
        let t = String(data: d ?? Data(), encoding: .utf8) ?? "[\"\"]"
        return String(t.dropFirst().dropLast())
    }

    func webView(_ w: WKWebView, didFinish nav: WKNavigation!) {
        if let p = pendingFolder, w.url?.host == "127.0.0.1" { pendingFolder = nil; openFolder(p) }
    }

    func webView(_ w: WKWebView, decidePolicyFor a: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let u = a.request.url, let h = u.host, h != "127.0.0.1", u.scheme?.hasPrefix("http") == true {
            NSWorkspace.shared.open(u); decisionHandler(.cancel); return
        }
        decisionHandler(.allow)
    }

    // MARK: - Menus
    private var recentMenu = NSMenu(title: "Abrir recente")

    private func item(_ t: String, _ sel: Selector, _ key: String = "", _ mods: NSEvent.ModifierFlags = [.command]) -> NSMenuItem {
        let i = NSMenuItem(title: t, action: sel, keyEquivalent: key)
        i.keyEquivalentModifierMask = mods
        i.target = self
        return i
    }

    private func sub(_ title: String, _ items: [NSMenuItem], into main: NSMenu) {
        let mi = NSMenuItem(); main.addItem(mi)
        let m = NSMenu(title: title); mi.submenu = m
        items.forEach { m.addItem($0) }
    }

    private func setupMenu() {
        let main = NSMenu()
        sub("afterZERO", [
            item("Sobre o afterZERO", #selector(NSApplication.orderFrontStandardAboutPanel(_:))),
            .separator(),
            item("Ajustes…", #selector(showSettings), ","),
            .separator(),
            item("Ocultar afterZERO", #selector(NSApplication.hide(_:)), "h"),
            item("Encerrar afterZERO", #selector(NSApplication.terminate(_:)), "q"),
        ], into: main)
        let recentItem = NSMenuItem(title: "Abrir recente", action: nil, keyEquivalent: ""); recentItem.submenu = recentMenu
        sub("Arquivo", [
            item("Abrir pasta…", #selector(menuOpen), "o"),
            recentItem,
            item("Mostrar no Finder", #selector(menuReveal), "r", [.command, .shift]),
            item("Desfazer movimentação", #selector(menuUndo), "z", [.command, .option]),
        ], into: main)
        sub("Editar", [
            item("Desfazer", Selector(("undo:")), "z"),
            item("Refazer", Selector(("redo:")), "Z", [.command, .shift]),
            .separator(),
            item("Recortar", #selector(NSText.cut(_:)), "x"),
            item("Copiar", #selector(NSText.copy(_:)), "c"),
            item("Colar", #selector(NSText.paste(_:)), "v"),
            item("Selecionar tudo", #selector(NSText.selectAll(_:)), "a"),
        ], into: main)
        sub("Ver", [
            item("Triagem", #selector(viewTriagem), "1"),
            item("Edição em lote", #selector(viewLote), "2"),
            .separator(),
            item("Alternar tema Branco/Preto", #selector(toggleTheme), "t", [.command, .shift]),
            item("Miniaturas maiores", #selector(thumbUp), "+"),
            item("Miniaturas menores", #selector(thumbDown), "-"),
            .separator(),
            item("Tela cheia", #selector(NSWindow.toggleFullScreen(_:)), "f", [.command, .control]),
        ], into: main)
        sub("Janela", [
            item("Minimizar", #selector(NSWindow.performMiniaturize(_:)), "m"),
            item("Zoom", #selector(NSWindow.performZoom(_:))),
            item("Fechar", #selector(NSWindow.performClose(_:)), "w"),
        ], into: main)
        sub("Ajuda", [
            item("Guia rápido", #selector(showGuide)),
            item("Mostrar log", #selector(showLog)),
        ], into: main)
        NSApp.mainMenu = main
        rebuildRecentMenu()
    }

    private func rebuildRecentMenu() {
        recentMenu.removeAllItems()
        for p in recents() {
            let i = NSMenuItem(title: (p as NSString).abbreviatingWithTildeInPath, action: #selector(openRecent(_:)), keyEquivalent: "")
            i.target = self; i.representedObject = p
            recentMenu.addItem(i)
        }
        if recents().isEmpty { recentMenu.addItem(NSMenuItem(title: "Nenhuma", action: nil, keyEquivalent: "")) }
    }

    private func js(_ code: String) { webView.evaluateJavaScript(code) }
    @objc private func openRecent(_ s: NSMenuItem) { if let p = s.representedObject as? String { openFolder(p) } }
    @objc private func menuOpen() { js("document.getElementById('btnPickFolder')?.click()") }
    @objc private func menuReveal() { js("document.getElementById('btnEditOpenFinder')?.click()") }
    @objc private func menuUndo() { js("document.getElementById('btnUndoMove')?.click()") }
    @objc private func viewTriagem() { js("document.querySelector('.mode-tab[data-mode=\"culling\"],.mode-tab:nth-child(1)')?.click()") }
    @objc private func viewLote() { js("document.querySelector('.mode-tab[data-mode=\"edit\"],.mode-tab:nth-child(2)')?.click()") }
    @objc private func toggleTheme() { js("window.azSkin && window.azSkin.toggleTheme()") }
    @objc private func thumbUp() { js("(s=>{if(s){s.stepUp();s.dispatchEvent(new Event('input',{bubbles:true}))}})(document.getElementById('thumbSizeSlider'))") }
    @objc private func thumbDown() { js("(s=>{if(s){s.stepDown();s.dispatchEvent(new Event('input',{bubbles:true}))}})(document.getElementById('thumbSizeSlider'))") }
    @objc private func showGuide() { js("document.getElementById('btnQuickGuide')?.click()") }
    @objc private func showSettings() { js("(d=>{if(d)d.open=true})(document.querySelector('details.advanced-settings'))") }
    @objc private func showLog() { NSWorkspace.shared.activateFileViewerSelecting([logURL]) }

    // MARK: - Alert / Confirm
    func webView(_ w: WKWebView, runJavaScriptAlertPanelWithMessage m: String, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert(); a.messageText = "afterZERO"; a.informativeText = m; a.addButton(withTitle: "OK")
        a.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ w: WKWebView, runJavaScriptConfirmPanelWithMessage m: String, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert(); a.messageText = "afterZERO"; a.informativeText = m
        a.addButton(withTitle: "Confirmar"); a.addButton(withTitle: "Cancelar")
        a.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }
}

// WKWebView que aceita pastas soltas e esconde o menu de contexto em release.
final class DropWebView: WKWebView {
    var onDrop: ((String) -> Void)?

    override init(frame: CGRect, configuration: WKWebViewConfiguration) {
        super.init(frame: frame, configuration: configuration)
        registerForDraggedTypes([.fileURL])
    }
    required init?(coder: NSCoder) { fatalError() }

    override func draggingEntered(_ s: NSDraggingInfo) -> NSDragOperation { folder(s) != nil ? .copy : [] }
    override func draggingUpdated(_ s: NSDraggingInfo) -> NSDragOperation { folder(s) != nil ? .copy : [] }
    override func performDragOperation(_ s: NSDraggingInfo) -> Bool {
        guard let p = folder(s) else { return false }
        onDrop?(p); return true
    }
    private func folder(_ s: NSDraggingInfo) -> String? {
        guard let urls = s.draggingPasteboard.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL] else { return nil }
        return urls.first(where: { $0.hasDirectoryPath })?.path
    }
    #if !DEBUG
    override func willOpenMenu(_ menu: NSMenu, with event: NSEvent) { menu.removeAllItems() }
    #endif
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
