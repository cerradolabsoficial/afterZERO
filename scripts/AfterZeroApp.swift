import Cocoa
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate {
    private var window: NSWindow!
    private var webView: WKWebView!
    private let baseURL = URL(string: "http://127.0.0.1:8765")!
    private let healthURL = URL(string: "http://127.0.0.1:8765/api/health")!
    private let agentLabel = "com.cerradolabs.afterzero.server"

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        NSApp.appearance = NSAppearance(named: .darkAqua)

        setupMenuBar()
        setupWindowAndWebView()
        showLoadingScreen()
        ensureServerAndLoad()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            window.makeKeyAndOrderFront(nil)
        }
        NSApp.activate(ignoringOtherApps: true)
        return true
    }

    private func setupMenuBar() {
        let mainMenu = NSMenu()

        // App Menu
        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)
        let appMenu = NSMenu(title: "afterZERO")
        appMenuItem.submenu = appMenu

        appMenu.addItem(NSMenuItem(title: "Recarregar", action: #selector(reloadPage), keyEquivalent: "r"))
        appMenu.addItem(NSMenuItem(title: "Abrir no Navegador", action: #selector(openInBrowser), keyEquivalent: "b"))
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(NSMenuItem(title: "Encerrar afterZERO", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))

        // Edit Menu (enables Cmd+C/V/X/A/Z in WKWebView inputs)
        let editMenuItem = NSMenuItem()
        mainMenu.addItem(editMenuItem)
        let editMenu = NSMenu(title: "Editar")
        editMenuItem.submenu = editMenu

        editMenu.addItem(NSMenuItem(title: "Desfazer", action: Selector(("undo:")), keyEquivalent: "z"))
        let redoItem = NSMenuItem(title: "Refazer", action: Selector(("redo:")), keyEquivalent: "Z")
        redoItem.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(redoItem)
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(NSMenuItem(title: "Recortar", action: #selector(NSText.cut(_:)), keyEquivalent: "x"))
        editMenu.addItem(NSMenuItem(title: "Copiar", action: #selector(NSText.copy(_:)), keyEquivalent: "c"))
        editMenu.addItem(NSMenuItem(title: "Colar", action: #selector(NSText.paste(_:)), keyEquivalent: "v"))
        editMenu.addItem(NSMenuItem(title: "Selecionar Tudo", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a"))

        // Window Menu
        let winMenuItem = NSMenuItem()
        mainMenu.addItem(winMenuItem)
        let winMenu = NSMenu(title: "Janela")
        winMenuItem.submenu = winMenu

        winMenu.addItem(NSMenuItem(title: "Minimizar", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m"))
        winMenu.addItem(NSMenuItem(title: "Fechar", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w"))

        NSApp.mainMenu = mainMenu
    }

    private func setupWindowAndWebView() {
        let frame = NSRect(x: 0, y: 0, width: 1380, height: 880)
        let style: NSWindow.StyleMask = [.titled, .closable, .miniaturizable, .resizable]
        window = NSWindow(contentRect: frame, styleMask: style, backing: .buffered, defer: false)
        window.title = "afterZERO"
        window.backgroundColor = NSColor(srgbRed: 0.051, green: 0.055, blue: 0.067, alpha: 1.0)
        window.minSize = NSSize(width: 980, height: 640)
        window.collectionBehavior = [.fullScreenPrimary]
        window.center()

        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        webView = WKWebView(frame: window.contentView!.bounds, configuration: config)
        webView.autoresizingMask = [.width, .height]
        webView.uiDelegate = self
        webView.navigationDelegate = self
        webView.setValue(false, forKey: "drawsBackground")

        window.contentView?.addSubview(webView)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func showLoadingScreen() {
        let html = """
        <!DOCTYPE html>
        <html lang="pt-BR">
        <head><meta charset="utf-8"><style>
          body { margin:0; height:100vh; display:flex; flex-direction:column; align-items:center; justify-content:center;
                 background:#0d0e11; color:#f1f3f7; font-family:-apple-system,BlinkMacSystemFont,sans-serif; }
          .star { font-size:44px; color:#f5b82e; margin-bottom:12px; }
          .title { font-size:20px; font-weight:700; letter-spacing:-0.01em; }
          .sub { margin-top:6px; font-size:13px; color:#9aa3b2; }
        </style></head>
        <body>
          <div class="star">★</div>
          <div class="title">afterZERO</div>
          <div class="sub">Iniciando servidor local de triagem e edição em lote...</div>
        </body>
        </html>
        """
        webView.loadHTMLString(html, baseURL: nil)
    }

    private func showErrorScreen(_ message: String) {
        let escaped = message
            .replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
        let html = """
        <!DOCTYPE html>
        <html lang="pt-BR">
        <head><meta charset="utf-8"><style>
          body { margin:0; height:100vh; display:flex; flex-direction:column; align-items:center; justify-content:center;
                 background:#0d0e11; color:#f1f3f7; font-family:-apple-system,BlinkMacSystemFont,sans-serif; padding:24px; text-align:center; }
          .title { font-size:18px; font-weight:700; color:#ef4444; margin-bottom:10px; }
          .msg { font-size:13.5px; color:#cbd5e1; max-width:540px; line-height:1.5; }
        </style></head>
        <body>
          <div class="title">Não foi possível conectar ao servidor do afterZERO</div>
          <div class="msg">\(escaped)</div>
        </body>
        </html>
        """
        webView.loadHTMLString(html, baseURL: nil)
    }

    private func checkHealthSync() -> Bool {
        var req = URLRequest(url: healthURL)
        req.timeoutInterval = 0.6
        let sem = DispatchSemaphore(value: 0)
        var ok = false
        URLSession.shared.dataTask(with: req) { _, resp, _ in
            if let http = resp as? HTTPURLResponse, http.statusCode == 200 {
                ok = true
            }
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + 0.8)
        return ok
    }

    private func runShell(_ args: [String]) {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        proc.arguments = args
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        try? proc.run()
        proc.waitUntilExit()
    }

    private func ensureServerAndLoad() {
        let label = agentLabel
        let targetURL = baseURL
        let uid = getuid()
        let plistPath = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents/\(label).plist").path

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }

            if !self.checkHealthSync() {
                let domain = "gui/\(uid)"
                let service = "\(domain)/\(label)"
                self.runShell(["bootstrap", domain, plistPath])
                self.runShell(["kickstart", "-k", service])

                var ready = false
                for _ in 0..<60 {
                    if self.checkHealthSync() {
                        ready = true
                        break
                    }
                    Thread.sleep(forTimeInterval: 0.25)
                }

                if !ready {
                    DispatchQueue.main.async {
                        self.showErrorScreen("O servidor local não respondeu na porta 8765. Verifique ~/Library/Logs/afterZERO/server.log.")
                    }
                    return
                }
            }

            DispatchQueue.main.async {
                self.webView.load(URLRequest(url: targetURL))
            }
        }
    }

    @objc private func reloadPage() {
        webView.reload()
    }

    @objc private func openInBrowser() {
        NSWorkspace.shared.open(baseURL)
    }

    // MARK: - WKUIDelegate (Alert & Confirm)
    func webView(
        _ webView: WKWebView,
        runJavaScriptAlertPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping () -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "afterZERO"
        alert.informativeText = message
        alert.addButton(withTitle: "OK")
        alert.beginSheetModal(for: window) { _ in
            completionHandler()
        }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptConfirmPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (Bool) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "afterZERO"
        alert.informativeText = message
        alert.addButton(withTitle: "Confirmar")
        alert.addButton(withTitle: "Cancelar")
        alert.beginSheetModal(for: window) { response in
            completionHandler(response == .alertFirstButtonReturn)
        }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
