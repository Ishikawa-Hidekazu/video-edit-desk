// Run the actual app components with a temporary library and a hidden window.
// No user project, external browser or keyboard input is involved.
import AppKit
import WebKit

@main
enum MacWindow {
    static func wait(_ step: String, _ condition: () -> Bool) throws {
        let deadline = Date().addingTimeInterval(20)
        while !condition() {
            guard Date() < deadline else { throw Failure(step: step) }
            RunLoop.main.run(until: Date().addingTimeInterval(0.05))
        }
        print("PASS", step)
    }

    struct Failure: Error { let step: String }

    static func find(_ title: String, in view: NSView) -> NSButton? {
        if let button = view as? NSButton, button.title == title { return button }
        for child in view.subviews {
            if let button = find(title, in: child) { return button }
        }
        return nil
    }

    static func evaluate(_ view: WKWebView, _ body: String) -> String? {
        var done = false
        var value: String?
        view.evaluateJavaScript("String((()=>{" + body + "})())") { answer, _ in
            value = answer as? String
            done = true
        }
        let deadline = Date().addingTimeInterval(2)
        while !done && Date() < deadline { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
        return value
    }

    static func main() throws {
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        let id = "VideoEditDeskTests." + UUID().uuidString
        let preferences = UserDefaults(suiteName: id)!
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(id)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        defer {
            preferences.removePersistentDomain(forName: id)
            try? FileManager.default.removeItem(at: root)
        }
        preferences.set("ja", forKey: "editorLanguage")
        let editor = Desktop(preferences: preferences)
        let content = editor.window.contentView!
        editor.startWorker(resources: URL(fileURLWithPath: CommandLine.arguments[1]), projects: root)
        try wait("project list") { find("デモを開く", in: content) != nil }
        let menu = NSPopUpButton()
        menu.addItems(withTitles: ["日本語", "English"])
        menu.selectItem(at: 1)
        editor.language(menu)
        content.layoutSubtreeIfNeeded()
        guard let demo = find("Open Demo", in: content), demo.frame.width > 0 else {
            throw Failure(step: "missing demo button")
        }
        demo.performClick(nil)
        try wait("embedded editor") { editor.web != nil }
        let view = editor.web!
        try wait("English demo") { evaluate(view, "return document.querySelector('#state')?.textContent") == "Revision 1" }
        try wait("source duration") { evaluate(view, "return document.querySelector('#player').duration") == "3" }
        _ = evaluate(view, """
            const caption = document.querySelector('textarea');
            caption.value = '字幕 Edit';
            caption.dispatchEvent(new Event('input'));
            const language = document.querySelector('#language');
            language.value = 'ja';
            language.dispatchEvent(new Event('change', {bubbles:true}));
        """)
        try wait("native controls and pending edits") {
            editor.toolbarButtons.first?.title == "プロジェクト一覧" &&
            preferences.string(forKey: "editorLanguage") == "ja" &&
            evaluate(view, "return document.querySelector('#state').textContent") == "版 1 ・ 未保存"
        }
        _ = evaluate(view, "document.querySelector('#save').click()")
        try wait("saved revision") { evaluate(view, "return document.querySelector('#state').textContent") == "版 2" }
        _ = evaluate(view, "document.querySelector('#preview').click()")
        try wait("three-second preview") { evaluate(view, "return document.querySelector('#movie').duration") == "3" }
        _ = evaluate(view, "const m=document.querySelector('#movie'); m.pause(); m.currentTime=1.5")
        try wait("second cut") { evaluate(view, "return document.querySelector('#movie').currentTime") == "1.5" }
        _ = evaluate(view, "document.querySelector('#close').click()")
        editor.back()
        try wait("return to projects") { find("デモを開く", in: content) != nil }
        editor.openDemo()
        try wait("reopen saved caption") {
            guard let next = editor.web, next !== view else { return false }
            return evaluate(next, "return document.querySelector('textarea')?.value") == "字幕 Edit"
        }
        editor.back()
        try wait("clean exit from edit") { editor.web == nil && find("デモを開く", in: content) != nil }
        precondition(!editor.window.isVisible)
    }
}
