import Foundation
import AppKit
import ApplicationServices
import CoreGraphics
import ScreenCaptureKit
import Darwin

final class FlagBox: @unchecked Sendable {
    var on = false
}

func err(_ msg: String) {
    FileHandle.standardError.write(Data((msg + "\n").utf8))
}

func axCopy(_ el: AXUIElement, _ attr: String) -> CFTypeRef? {
    var v: CFTypeRef?
    guard AXUIElementCopyAttributeValue(el, attr as CFString, &v) == .success else { return nil }
    return v
}

func axString(_ el: AXUIElement, _ attr: String) -> String? {
    guard let v = axCopy(el, attr) else { return nil }
    let s: String?
    if let str = v as? String {
        s = str
    } else if let num = v as? NSNumber {
        s = num.stringValue
    } else {
        s = nil
    }
    guard let out = s, !out.isEmpty else { return nil }
    return out
}

func axClasses(_ el: AXUIElement) -> [String]? {
    guard let v = axCopy(el, "AXDOMClassList") else { return nil }
    var out: [String] = []
    if let arr = v as? [String] {
        out = arr
    } else if let arr = v as? [Any] {
        out = arr.compactMap { $0 as? String }
    } else if let s = v as? String {
        out = [s]
    }
    out = out.filter { !$0.isEmpty }
    return out.isEmpty ? nil : out
}

func axFrame(_ el: AXUIElement) -> [Double]? {
    if let v = axCopy(el, "AXFrame"), CFGetTypeID(v) == AXValueGetTypeID() {
        let av = v as! AXValue
        var r = CGRect.zero
        if AXValueGetValue(av, .cgRect, &r) {
            return [Double(r.origin.x), Double(r.origin.y), Double(r.size.width), Double(r.size.height)]
        }
    }
    var p = CGPoint.zero
    guard let pv = axCopy(el, "AXPosition"), CFGetTypeID(pv) == AXValueGetTypeID(),
          AXValueGetValue(pv as! AXValue, .cgPoint, &p) else { return nil }
    var s = CGSize.zero
    guard let sv = axCopy(el, "AXSize"), CFGetTypeID(sv) == AXValueGetTypeID(),
          AXValueGetValue(sv as! AXValue, .cgSize, &s) else { return nil }
    return [Double(p.x), Double(p.y), Double(s.width), Double(s.height)]
}

func axSnapshot(_ app: AXUIElement) -> [[String: Any]] {
    var nodes: [[String: Any]] = []
    guard let wv = axCopy(app, "AXWindows"), let windows = wv as? [AXUIElement] else { return nodes }
    var stack: [(AXUIElement, Int)] = windows.reversed().map { ($0, 0) }
    while let item = stack.popLast() {
        let el = item.0
        let depth = item.1
        if nodes.count >= 20000 { break }
        _ = AXUIElementSetMessagingTimeout(el, 1.0)
        var n: [String: Any] = ["depth": depth]
        if let s = axString(el, "AXRole") { n["role"] = s }
        if let s = axString(el, "AXSubrole") { n["subrole"] = s }
        if let s = axString(el, "AXTitle") { n["title"] = s }
        if let s = axString(el, "AXValue") { n["value"] = s }
        if let s = axString(el, "AXDescription") { n["description"] = s }
        if let s = axString(el, "AXHelp") { n["help"] = s }
        if let c = axClasses(el) { n["domClasses"] = c }
        if let f = axFrame(el) { n["frame"] = f }
        nodes.append(n)
        if depth < 60, let cv = axCopy(el, "AXChildren"), let children = cv as? [AXUIElement] {
            for child in children.reversed() { stack.append((child, depth + 1)) }
        }
    }
    return nodes
}

func saveScreenshot(pid: pid_t, scale: CGFloat, to url: URL) -> Bool {
    let sem = DispatchSemaphore(value: 0)
    let box = FlagBox()
    Task.detached {
        defer { sem.signal() }
        do {
            let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
            let candidates = content.windows.filter { w in
                guard let a = w.owningApplication else { return false }
                return a.processID == pid && w.isOnScreen && w.frame.width > 0 && w.frame.height > 0
            }
            guard let win = candidates.max(by: {
                ($0.frame.width * $0.frame.height) < ($1.frame.width * $1.frame.height)
            }) else { return }
            let filter = SCContentFilter(desktopIndependentWindow: win)
            let cfg = SCStreamConfiguration()
            cfg.width = max(1, Int(win.frame.width * scale))
            cfg.height = max(1, Int(win.frame.height * scale))
            cfg.showsCursor = false
            let img = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: cfg)
            let rep = NSBitmapImageRep(cgImage: img)
            guard let data = rep.representation(using: .png, properties: [:]) else { return }
            try data.write(to: url, options: .atomic)
            box.on = true
        } catch {
            // Fallo puntual de captura: se reintenta en el siguiente ciclo.
        }
    }
    if sem.wait(timeout: .now() + .seconds(10)) == .timedOut { return false }
    return box.on
}

let argv = CommandLine.arguments
guard argv.count >= 2 else {
    err("Uso: sonda <outdir> [segundos]")
    exit(1)
}
let outDir = URL(fileURLWithPath: argv[1], isDirectory: true)
var duration = 180.0
if argv.count >= 3 {
    guard let d = Double(argv[2]), d > 0, d.isFinite else {
        err("Duración inválida: \(argv[2])")
        exit(1)
    }
    duration = d
}

let axOpts = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
if !AXIsProcessTrustedWithOptions(axOpts) {
    print("Permiso de Accesibilidad no concedido. Actívalo en Ajustes del Sistema > Privacidad y seguridad > Accesibilidad para la app que ejecuta sonda (Terminal o el binario sonda) y vuelve a intentarlo.")
    exit(2)
}

var canCapture = CGPreflightScreenCaptureAccess()
if !canCapture { canCapture = CGRequestScreenCaptureAccess() }
if !canCapture {
    print("Aviso: permiso de Grabación de pantalla no concedido; se continúa solo con Accesibilidad.")
}

guard let teams = NSWorkspace.shared.runningApplications.first(where: { $0.bundleIdentifier == "com.microsoft.teams2" }) else {
    print("No se encontró Microsoft Teams (com.microsoft.teams2) en ejecución. Ábrelo y vuelve a intentarlo.")
    exit(3)
}
let teamsPID = teams.processIdentifier
let app = AXUIElementCreateApplication(teamsPID)
_ = AXUIElementSetAttributeValue(app, "AXManualAccessibility" as CFString, kCFBooleanTrue)
_ = AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface" as CFString, kCFBooleanTrue)
_ = AXUIElementSetMessagingTimeout(app, 1.0)
print("Teams detectado (pid \(teamsPID)); esperando 2 s a que exponga su árbol de accesibilidad…")
Thread.sleep(forTimeInterval: 2.0)

let fm = FileManager.default
do {
    try fm.createDirectory(at: outDir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
    try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: outDir.path)
} catch {
    err("No se pudo crear el directorio de salida: \(error.localizedDescription)")
    exit(1)
}
let jsonURL = outDir.appendingPathComponent("ax.jsonl")
guard fm.createFile(atPath: jsonURL.path, contents: nil, attributes: [.posixPermissions: 0o600]),
      let jsonHandle = try? FileHandle(forWritingTo: jsonURL) else {
    err("No se pudo crear \(jsonURL.path)")
    exit(1)
}
try? jsonHandle.truncate(atOffset: 0)

let iso = ISO8601DateFormatter()
iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
let stop = FlagBox()
signal(SIGINT, SIG_IGN)
let sigSource = DispatchSource.makeSignalSource(signal: SIGINT, queue: DispatchQueue(label: "sonda.signal"))
sigSource.setEventHandler { stop.on = true }
sigSource.resume()

let scale = NSScreen.main?.backingScaleFactor ?? 2.0
let start = Date()
var nextAX = 0.0
var nextShot = 0.0
var shotCount = 0
var lastNodes = 0
var lastBucket = -1

while !stop.on {
    var elapsed = Date().timeIntervalSince(start)
    if elapsed >= duration { break }

    if elapsed >= nextAX {
        let axDue = nextAX
        let nodes = axSnapshot(app)
        let now = Date()
        elapsed = now.timeIntervalSince(start)
        let line: [String: Any] = ["t": iso.string(from: now), "elapsed": elapsed, "nodes": nodes]
        if let data = try? JSONSerialization.data(withJSONObject: line, options: []),
           let text = String(data: data, encoding: .utf8) {
            try? jsonHandle.write(contentsOf: Data((text + "\n").utf8))
        }
        lastNodes = nodes.count
        nextAX = axDue + 1.0
        if nextAX <= elapsed { nextAX = elapsed + 1.0 }
    }

    elapsed = Date().timeIntervalSince(start)
    if canCapture && elapsed >= nextShot {
        let shotDue = nextShot
        let url = outDir.appendingPathComponent(String(format: "shot-%04ld.png", shotCount + 1))
        if saveScreenshot(pid: teamsPID, scale: scale, to: url) {
            shotCount += 1
        }
        let done = Date().timeIntervalSince(start)
        nextShot = shotDue + 2.0
        if nextShot <= done { nextShot = done + 2.0 }
    }

    elapsed = Date().timeIntervalSince(start)
    let bucket = Int(elapsed / 10.0)
    if bucket > lastBucket && elapsed >= 10.0 {
        lastBucket = bucket
        print("Progreso: \(String(format: "%.1f", elapsed)) s, nodos: \(lastNodes), capturas: \(shotCount)")
    }

    elapsed = Date().timeIntervalSince(start)
    if elapsed >= duration { break }
    let limit = canCapture ? min(nextAX, nextShot) : nextAX
    let wake = min(limit, duration)
    let delay = max(0.0, min(wake - elapsed, 0.2))
    if delay > 0 { Thread.sleep(forTimeInterval: delay) }
}

try? jsonHandle.close()
sigSource.cancel()
print("Directorio de salida: \(outDir.path)")
