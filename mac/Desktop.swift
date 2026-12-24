import AppKit
import WebKit

final class ProjectList: NSStackView {
    override var isFlipped: Bool { true }
}

final class Desktop: NSObject, NSApplicationDelegate, NSWindowDelegate, WKUIDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 780),
                                  styleMask: [.titled, .closable, .miniaturizable, .resizable],
                                  backing: .buffered, defer: false)
    private let status = NSTextField(labelWithString: "起動中…")
    private var worker: Worker?
    private(set) var web: WKWebView?
    private var address: URL?
    private var project: Project?
    private var rows: [Project] = []
    private var waiting = true
    private var leaving = false
    private var quitting = false
    private var fatal = false
    private var folder: String?
    private let preferences: UserDefaults
    private var english: Bool
    private(set) var toolbarButtons = [NSButton]()

    init(preferences: UserDefaults = .standard) {
        self.preferences = preferences
        let choice = preferences.string(forKey: "editorLanguage")
        english = choice.map { $0 == "en" } ?? (Locale.preferredLanguages.first?.hasPrefix("ja") != true)
        super.init()
    }

    private func setLanguage(_ value: String) {
        guard value == "ja" || value == "en" else { return }
        english = value == "en"
        preferences.set(value, forKey: "editorLanguage")
        configureMenu()
        for (button, title) in zip(toolbarButtons, toolbarTitles) { button.title = title }
    }

    private var toolbarTitles: [String] {
        [t("プロジェクト一覧", "Projects"), t("接続先", "Connection"), t("作業フォルダー", "Workspace")]
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "editorLanguage", message.frameInfo.isMainFrame,
              let view = web, message.webView === view, view.url == address,
              let choice = message.body as? String else { return }
        setLanguage(choice)
    }

    private func t(_ ja: String, _ en: String) -> String { english ? en : ja }

    @objc func language(_ sender: NSPopUpButton) {
        setLanguage(sender.indexOfSelectedItem == 1 ? "en" : "ja")
        home(nil)
    }
    private let library = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("Video Edit Desk/Projects", isDirectory: true)

    private func configureMenu() {
        let menu = NSMenu()
        for (title, items) in [
            ("Video Edit Desk", [(t("終了", "Quit Video Edit Desk"), "terminate:", "q")]),
            (t("編集", "Edit"), [(t("取り消す", "Undo"), "undo:", "z"), (t("カット", "Cut"), "cut:", "x"), (t("コピー", "Copy"), "copy:", "c"),
                    (t("ペースト", "Paste"), "paste:", "v"), (t("すべて選択", "Select All"), "selectAll:", "a")])
        ] {
            let submenu = NSMenu(title: title)
            menu.addItem(withTitle: title, action: nil, keyEquivalent: "").submenu = submenu
            for (label, selector, key) in items {
                submenu.addItem(withTitle: label, action: NSSelectorFromString(selector), keyEquivalent: key)
            }
        }
        NSApp.mainMenu = menu
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        configureMenu()
        window.title = "Video Edit Desk"
        window.minSize = NSSize(width: 920, height: 620)
        window.delegate = self
        window.center()
        showStatus(t("起動中…", "Starting…"))
        window.makeKeyAndOrderFront(nil)
        startWorker(resources: Bundle.main.resourceURL!, projects: library)
    }

    func startWorker(resources: URL, projects: URL) {
        do {
            worker = try Worker(resources: resources, library: projects)
            worker?.receive { [weak self] reply in self?.receive(reply) }
        } catch {
            failed(t("Python 3.10 以上を確認して再起動してください。", "Check Python 3.10+ and restart."))
        }
    }

    func button(_ text: String, _ action: Selector) -> NSButton {
        NSButton(title: text, target: self, action: action)
    }

    func layout(_ views: [NSView], margin: CGFloat) {
        let content = window.contentView!
        content.subviews.forEach { $0.removeFromSuperview() }
        let stack = NSStackView(views: views)
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = margin == 0 ? 6 : 18
        stack.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: margin),
            stack.trailingAnchor.constraint(equalTo: content.trailingAnchor, constant: -margin),
            stack.topAnchor.constraint(equalTo: content.topAnchor, constant: margin),
            stack.bottomAnchor.constraint(equalTo: content.bottomAnchor, constant: -margin)
        ])
    }

    func showStatus(_ text: String) {
        status.stringValue = text
        layout([NSView(), status, NSView()], margin: 24)
    }

    func failed(_ message: String) {
        waiting = false
        fatal = true
        worker?.stop()
        showStatus(message)
    }

    func receive(_ reply: Reply?) {
        if quitting {
            if reply == nil { NSApp.reply(toApplicationShouldTerminate: true) }
            return
        }
        guard !fatal else { return }
        guard let reply else {
            failed(t("編集サービスが停止しました。Python と保存先を確認して再起動してください。",
                     "Editor stopped. Check Python and storage, then restart."))
            return
        }
        if let progress = reply.progress {
            status.stringValue = t("取り込み中", "Importing") + "  " + progress
            return
        }
        waiting = false
        let error = english ? reply.english ?? reply.error : reply.error
        if let choice = reply.choice {
            confirmImport(choice)
        } else if let rows = reply.projects {
            self.rows = rows
            home(error)
        } else if let project = reply.project, let port = reply.port {
            edit(project, port)
        } else {
            failed(error ?? t("起動できませんでした。", "Could not start."))
        }
    }

    func home(_ error: String?) {
        window.title = "Video Edit Desk"
        folder = nil
        let title = NSTextField(labelWithString: t("プロジェクト", "Projects"))
        title.font = .systemFont(ofSize: 22, weight: .semibold)
        let languages = NSPopUpButton()
        languages.addItems(withTitles: ["日本語", "English"])
        languages.selectItem(at: english ? 1 : 0)
        languages.target = self
        languages.action = #selector(language(_:))
        let choose = button(t("フォルダーを選ぶ…", "Choose Folder…"), #selector(selectFolder))
        choose.bezelStyle = .rounded
        choose.keyEquivalent = "\r"
        let demo = button(t("デモを開く", "Open Demo"), #selector(openDemo))
        let header = NSStackView(views: [title, NSView(), languages, demo, choose])
        let scroll = NSScrollView()
        scroll.hasVerticalScroller = true
        scroll.drawsBackground = false
        let list = ProjectList()
        list.orientation = .vertical
        list.alignment = .leading
        list.spacing = 10
        list.translatesAutoresizingMaskIntoConstraints = false
        scroll.documentView = list
        let clip = scroll.contentView
        NSLayoutConstraint.activate([list.widthAnchor.constraint(equalTo: clip.widthAnchor),
                                     list.leadingAnchor.constraint(equalTo: clip.leadingAnchor),
                                     list.topAnchor.constraint(equalTo: clip.topAnchor)])
        for (i, row) in rows.enumerated() {
            let open = button(description(row), #selector(reopen(_:)))
            open.tag = i
            open.lineBreakMode = .byTruncatingMiddle
            open.alignment = .left
            list.addArrangedSubview(open)
            open.widthAnchor.constraint(equalTo: list.widthAnchor).isActive = true
        }
        status.stringValue = error ?? (rows.isEmpty ? t("まずは3秒のデモで、字幕編集と書き出しを試せます。", "Try editing captions and exporting a three-second demo.") : "")
        status.textColor = error == nil ? .secondaryLabelColor : .systemRed
        layout([header, status, scroll], margin: 36)
        header.widthAnchor.constraint(equalTo: scroll.widthAnchor).isActive = true
        scroll.widthAnchor.constraint(equalTo: window.contentView!.widthAnchor, constant: -72).isActive = true
    }

    func request(_ message: [String: String], _ text: String) {
        waiting = true
        status.textColor = .labelColor
        showStatus(text)
        do { try worker?.send(message) }
        catch { failed(t("編集サービスに接続できませんでした。", "Could not connect to the editor.")) }
    }

    @objc func openDemo() {
        request(["action": "demo"], t("デモを準備中…", "Opening demo…"))
    }

    @objc func selectFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = t("選択", "Select")
        panel.beginSheetModal(for: window) { [weak self] result in
            guard let self, result == .OK, let url = panel.url, url.isFileURL else { return }
            self.folder = url.path
            self.request(["action": "inspect", "source": url.path], self.t("素材を確認中…", "Checking clips…"))
        }
    }

    func description(_ row: Project) -> String {
        row.label + t("    素材 \(row.count) 本    版 \(row.rev)", "    \(row.count) clips    Revision \(row.rev)")
    }

    func confirmImport(_ info: Choice) {
        guard let folder else { home(nil); return }
        let alert = NSAlert()
        let existing = !info.matches.isEmpty
        let free = String(format: "%.2f GiB", Double(info.available) / 1073741824)
        let low = info.available < 1073741824
        alert.messageText = existing ? t("既存のプロジェクトを開きますか？", "Open an existing project?") : info.name
        alert.informativeText = t(
            "素材 \(info.count) 本・保存先の空き \(free)\n元動画はコピーしません。新規作成ごとにプレビューと出力用の空きが必要です。必要量は動画次第です。",
            "\(info.count) clips · \(free) available\nOriginals stay in place. Each new edit needs space for previews and exports. Usage varies by clip.")
        if low {
            alert.informativeText += t("\n空きが1 GiB未満のため新規作成できません。", "\nNew projects require at least 1 GiB free.")
        }
        let picker = NSPopUpButton(frame: NSRect(x: 0, y: 0, width: 420, height: 28))
        if existing {
            picker.addItems(withTitles: info.matches.map(description))
            alert.accessoryView = picker
            alert.addButton(withTitle: t("開く", "Open"))
        }
        if !low {
            alert.addButton(withTitle: existing ? t("別編集を作成", "Create Separate Edit") : t("取り込む", "Import"))
        }
        alert.addButton(withTitle: t("キャンセル", "Cancel")).keyEquivalent = "\u{1b}"
        let result = alert.runModal()
        if existing && result == .alertFirstButtonReturn {
            request(["action": "open", "id": info.matches[picker.indexOfSelectedItem].id], t("読み込み中…", "Opening…"))
        } else if !low && result == (existing ? .alertSecondButtonReturn : .alertFirstButtonReturn) {
            request(["action": existing ? "separate" : "new", "source": folder], t("取り込み中…", "Importing…"))
        } else { home(nil) }
    }

    @objc func reopen(_ sender: NSButton) {
        request(["action": "open", "id": rows[sender.tag].id], t("読み込み中…", "Opening…"))
    }

    func edit(_ row: Project, _ port: Int) {
        project = row
        window.title = row.label + " | Video Edit Desk"
        let local = URL(string: "http://127.0.0.1:\(port)/")!
        address = local
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController.add(self, name: "editorLanguage")
        // Only the language flows back to the native toolbar, never captions or project data.
        let script = """
        try { localStorage.setItem('video-edit-desk.language', '\(english ? "en" : "ja")'); } catch {}
        document.addEventListener('change', event => {
            if (event.target.id === 'language') {
                window.webkit.messageHandlers.editorLanguage.postMessage(event.target.value);
            }
        });
        """
        config.userContentController.addUserScript(WKUserScript(
            source: script, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        config.mediaTypesRequiringUserActionForPlayback = []
        let view = WKWebView(frame: .zero, configuration: config)
        view.navigationDelegate = self
        view.uiDelegate = self
        view.setContentHuggingPriority(.defaultLow, for: .vertical)
        web = view
        let actions = [#selector(back), #selector(connection), #selector(workFolder)]
        toolbarButtons = zip(toolbarTitles, actions).map { button($0.0, $0.1) }
        let bar = NSStackView(views: [toolbarButtons[0], NSView(), toolbarButtons[1], toolbarButtons[2]])
        layout([bar, view], margin: 0)
        let width = window.contentView!.widthAnchor
        bar.widthAnchor.constraint(equalTo: width, constant: -24).isActive = true
        view.widthAnchor.constraint(equalTo: width).isActive = true
        view.load(URLRequest(url: local))
    }

    @objc func connection() {
        guard let project, let address else { return }
        let alert = NSAlert()
        alert.messageText = project.label
        alert.informativeText = t("このMacで編集中のみ有効です。外部に共有しないでください。",
                                  "Only valid on this Mac during this session. Do not share externally.")
        let field = NSTextField(labelWithString: address.absoluteString)
        field.isSelectable = true
        field.sizeToFit()
        alert.accessoryView = field
        alert.runModal()
    }

    @objc func workFolder() {
        guard let project else { return }
        let relative = project.id == "demo" ? "Demo/workspace" : project.id
        NSWorkspace.shared.open(library.appendingPathComponent(relative))
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(action.request.url == address && action.navigationType != .reload ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: t("キャンセル", "Cancel"))
        alert.addButton(withTitle: t("続ける", "Continue"))
        completionHandler(alert.runModal() == .alertSecondButtonReturn)
    }

    @objc func back() { leave(quit: false) }

    func leave(quit: Bool) {
        guard let view = web, !leaving else { return }
        leaving = true
        view.evaluateJavaScript("({busy:typeof busy !== 'undefined' && busy, dirty:typeof dirty !== 'undefined' && dirty})") {
            [weak self] result, _ in
            guard let self else { return }
            defer { self.leaving = false }
            let state = result as? [String: Bool]
            var proceed = true
            if state?["busy"] == true {
                let alert = NSAlert()
                alert.messageText = self.t("処理終了後にもう一度お試しください。", "Wait until processing finishes.")
                alert.runModal()
                proceed = false
            } else if state?["dirty"] != false {
                let alert = NSAlert()
                alert.messageText = self.t("未保存の変更を破棄して閉じますか？", "Discard unsaved changes?")
                alert.addButton(withTitle: self.t("編集に戻る", "Return to Editing"))
                alert.addButton(withTitle: self.t("破棄する", "Discard"))
                proceed = alert.runModal() == .alertSecondButtonReturn
            }
            if !proceed {
                if quit { NSApp.reply(toApplicationShouldTerminate: false) }
                return
            }
            view.configuration.userContentController.removeScriptMessageHandler(forName: "editorLanguage")
            self.toolbarButtons.removeAll()
            view.stopLoading()
            self.web = nil
            self.project = nil
            self.address = nil
            if quit { self.stop() }
            else { self.request(["action": "close"], self.t("終了中…", "Closing…")) }
        }
    }

    func stop() {
        quitting = true
        worker?.stop()
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if fatal { return .terminateNow }
        if waiting || leaving { NSSound.beep(); return .terminateCancel }
        if web != nil { leave(quit: true) } else { stop() }
        return .terminateLater
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        NSApp.terminate(nil)
        return false
    }
}
