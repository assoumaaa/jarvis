import AppKit
import AVFoundation

// The menu bar app: runs the Python worker (`./jarvis`), shows what it's doing, and passes on the talk button.
// The worker prints "STATE mode", "HEARD" (the microphone works) and "DISPLAY link"; a line on its stdin
// is a press of the talk button.
final class Jarvis: NSObject, NSApplicationDelegate {
    let defaults = UserDefaults.standard
    let bar = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    let menu = NSMenu()
    let callButton = CallButton()
    let root = URL(fileURLWithPath: Bundle.main.object(forInfoDictionaryKey: "JarvisRoot") as! String)
    var worker: Process?
    var button: FileHandle?
    var heard = Date()
    var paused: Bool { defaults.bool(forKey: "paused") }
    var displayURL: String?
    var restartTimer: Timer?
    var info: NSMenuItem!, device: NSMenuItem!, talkItem: NSMenuItem!, pauseItem: NSMenuItem!
    var displayItem: NSMenuItem!, linkItem: NSMenuItem!
    let labels = ["standby": "Ready · Say “Hey Jarvis”", "listening": "Listening", "thinking": "Thinking",
                  "speaking": "Speaking"]

    func log(_ text: String) { print(Date(), text); fflush(stdout) }

    @discardableResult func item(_ title: String, _ action: Selector? = nil) -> NSMenuItem {
        let i = NSMenuItem(title: title, action: action, keyEquivalent: "")
        i.target = self
        menu.addItem(i)
        return i
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        signal(SIGPIPE, SIG_IGN)  // a worker that just stopped mustn't take the app with it
        defaults.register(defaults: ["display": true])
        info = item("Starting Jarvis…")
        device = item("No call button")
        menu.addItem(.separator())
        talkItem = item("Talk now", #selector(talk))
        pauseItem = item("Pause microphone", #selector(pause))
        menu.addItem(.separator())
        displayItem = item("Status display on local network", #selector(display))
        linkItem = item("Copy display link", #selector(copyLink))
        item("Restart audio", #selector(restart))
        item("Quit Jarvis", #selector(quit))
        bar.menu = menu
        callButton.onPress = { [weak self] in self?.talk() }
        callButton.onStatus = { [weak self] text in self?.device.title = text; self?.log(text) }
        callButton.start()
        start()
        Timer.scheduledTimer(withTimeInterval: 10, repeats: true) { [weak self] _ in
            guard let self, self.worker != nil, Date().timeIntervalSince(self.heard) > 40 else { return }
            self.log("Microphone heartbeat lost")
            self.restart()
        }
    }

    func status(_ text: String) {
        let active = labels[text] != nil && text != "standby"
        info.title = labels[text] ?? text
        bar.button?.image = NSImage(systemSymbolName: paused ? "mic.slash" : active ? "waveform.circle.fill" :
            "waveform.circle", accessibilityDescription: "Jarvis")
        bar.button?.toolTip = "Jarvis · " + info.title
        talkItem.title = active ? "Cancel" : "Talk now"
        talkItem.isHidden = paused
        pauseItem.title = paused ? "Resume microphone" : "Pause microphone"
    }

    func start() {
        displayItem.state = defaults.bool(forKey: "display") ? .on : .off
        linkItem.isHidden = true
        if paused { status("Paused"); return }
        status("Starting Jarvis…")
        AVCaptureDevice.requestAccess(for: .audio) { granted in
            DispatchQueue.main.async {
                guard !self.paused, self.worker == nil else { return }
                if granted { self.launch() } else { self.status("Allow Jarvis in Privacy & Security → Microphone") }
            }
        }
    }

    func launch() {
        let proc = Process(), output = Pipe(), input = Pipe()
        proc.executableURL = root.appendingPathComponent("jarvis")
        proc.currentDirectoryURL = root
        var env = ProcessInfo.processInfo.environment
        env["JARVIS_DISPLAY"] = defaults.bool(forKey: "display") ? "1" : "0"
        env["PYTHONUNBUFFERED"] = "1"
        proc.environment = env
        proc.standardOutput = output
        proc.standardInput = input
        heard = Date()
        worker = proc
        button = input.fileHandleForWriting
        proc.terminationHandler = { p in DispatchQueue.main.async {
            if self.worker === p { self.status("Audio stopped · retrying"); self.restart() }
        }}
        do { try proc.run() } catch { worker = nil; status("Unable to start Jarvis"); return }
        DispatchQueue.global().async {
            var buffer = Data()
            while true {
                let data = output.fileHandleForReading.availableData
                if data.isEmpty { break }
                buffer.append(data)
                while let n = buffer.firstIndex(of: 10) {
                    let line = String(decoding: buffer[..<n], as: UTF8.self)
                    buffer.removeSubrange(...n)
                    DispatchQueue.main.async { if self.worker === proc { self.read(line) } }
                }
            }
        }
    }

    func read(_ line: String) {
        if line.hasPrefix("STATE ") { status(String(line.dropFirst(6))) }
        else if line == "HEARD" { heard = Date() }
        else if line.hasPrefix("DISPLAY ") {
            displayURL = line.hasPrefix("DISPLAY http") ? String(line.dropFirst(8)) : nil
            linkItem.isHidden = displayURL == nil
        } else { log(line) }
    }

    @objc func talk() {
        guard !paused else { return }
        try? button?.write(contentsOf: Data("toggle\n".utf8))
    }
    @objc func copyLink() {
        guard let displayURL else { return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(displayURL, forType: .string)
    }
    @objc func display() { defaults.set(!defaults.bool(forKey: "display"), forKey: "display"); restart() }
    @objc func pause() { defaults.set(!paused, forKey: "paused"); restart() }
    func stop() {
        restartTimer?.invalidate()
        let old = worker
        worker = nil
        button = nil
        if old?.isRunning == true { old?.terminate() }
        displayURL = nil
        linkItem.isHidden = true
    }
    @objc func restart() {
        stop()
        if paused { status("Paused"); return }
        status("Restarting audio…")
        restartTimer = Timer.scheduledTimer(withTimeInterval: 3, repeats: false) { _ in self.start() }
    }
    @objc func quit() { NSApp.terminate(nil) }
    func applicationWillTerminate(_ notification: Notification) { stop() }
}

let app = NSApplication.shared
let delegate = Jarvis()
app.setActivationPolicy(.accessory)
app.delegate = delegate
app.run()
