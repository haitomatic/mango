import AppKit
import WebKit

struct Settings: Decodable {
    let url: URL
    let width: Int
    let height: Int
    let inspect: Bool
    let profile: Bool
}

func fail(_ reason: String) -> Never {
    FileHandle.standardError.write(Data((reason + "\n").utf8))
    exit(1)
}

final class Window: NSObject, WKNavigationDelegate, NSWindowDelegate {
    let settings: Settings
    let scene: String
    let window: NSWindow
    var measured = false

    init(_ settings: Settings, scene: String) {
        self.settings = settings
        self.scene = scene
        let rect = NSRect(x: 0, y: 0, width: settings.width, height: settings.height)
        window = NSWindow(contentRect: rect, styleMask: [.titled, .closable, .resizable],
                          backing: .buffered, defer: false)
        super.init()
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        let view = WKWebView(frame: rect, configuration: config)
        view.navigationDelegate = self
        window.contentView = view
        window.delegate = self
        window.title = "Mango Studio"
        window.center()
        // A browser closing just before this host launches can return focus to another app.
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
        window.orderFrontRegardless()
        // Occluded web views can load the scene while suspending animation frames.
        DispatchQueue.main.asyncAfter(deadline: .now() + 3) { [self] in
            if !measured && !window.occlusionState.contains(.visible) { fail("study-hidden") }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 35) { [self] in
            guard !measured else { return }
            view.evaluateJavaScript("window.studyStage || 'loading'") { value, _ in
                let stage = value as? String ?? "loading"
                fail("study-" + stage)
            }
        }
        view.load(URLRequest(url: settings.url))
    }

    func windowWillClose(_ notification: Notification) { NSApp.terminate(nil) }

    func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if action.request.url == settings.url {
            decisionHandler(.allow)
        } else {
            decisionHandler(.cancel)
            if !measured { fail("study-navigation") }
        }
    }

    func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
        view.callAsyncJavaScript("return await (" + scene + ")(profile)", arguments: ["profile": settings.profile],
                                in: nil, in: .page) { [self] response in
            guard case let .success(value) = response, var result = value as? [String: Any]
                else { fail("WebKit could not complete the Studio study.") }
            result["version"] = Bundle(for: WKWebView.self).infoDictionary?["CFBundleVersion"]
            guard let data = try? JSONSerialization.data(withJSONObject: result)
                else { fail("Could not encode WebKit results.") }
            measured = true
            FileHandle.standardOutput.write(data)
            if !settings.inspect { NSApp.terminate(nil) }
        }
    }

    func webView(_ view: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) { fail("Could not open Studio.") }

    func webViewWebContentProcessDidTerminate(_ view: WKWebView) { fail("study-content") }
}

let settings = try JSONDecoder().decode(Settings.self, from: FileHandle.standardInput.readDataToEndOfFile())
let scene = try String(contentsOfFile: CommandLine.arguments[1], encoding: .utf8)
let app = NSApplication.shared
app.setActivationPolicy(.regular)
var host: Window?
DispatchQueue.main.async {
    host = Window(settings, scene: scene)
}
app.run()
