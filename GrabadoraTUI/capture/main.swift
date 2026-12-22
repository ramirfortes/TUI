// capture --out <dir> | capture --recover <dir>
// Graba micrófono (mic.wav) y audio del sistema (system.wav), 16 kHz mono.
// Para con SIGINT/SIGTERM/SIGHUP. Deja capture.pid, status.txt y capture.log en <dir>.
// --recover convierte los .caf huérfanos de una grabación cortada y sale.
import AVFoundation
import CoreAudio
import Foundation

let args = CommandLine.arguments

// --- Modo de recuperación: convierte los .caf huérfanos y sale sin grabar ni pedir permisos.
if let r = args.firstIndex(of: "--recover") {
    guard r + 1 < args.count else {
        FileHandle.standardError.write("uso: capture --recover <dir>\n".data(using: .utf8)!)
        exit(2)
    }
    recover(URL(fileURLWithPath: args[r + 1], isDirectory: true))
}

guard let i = args.firstIndex(of: "--out"), i + 1 < args.count else {
    FileHandle.standardError.write("uso: capture --out <dir>\n".data(using: .utf8)!)
    exit(2)
}
let out = URL(fileURLWithPath: args[i + 1], isDirectory: true)
umask(0o077)
try FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)
for f in ["mic.wav", "system.wav", "mic.caf", "system.caf"]
where FileManager.default.fileExists(atPath: out.appendingPathComponent(f).path) {
    FileHandle.standardError.write("ya existe \(f) en esa carpeta\n".data(using: .utf8)!)
    exit(2)
}

func write(_ name: String, _ text: String) {
    try? text.write(to: out.appendingPathComponent(name), atomically: true, encoding: .utf8)
}
let logLock = NSLock()
var logText = ""
func log(_ s: String) {
    // Protegido: también se registra desde las colas de las pistas.
    logLock.lock()
    logText += "\(Date()) \(s)\n"
    write("capture.log", logText)
    logLock.unlock()
}
func fail(_ s: String) -> Never {
    log("ERROR: \(s)")
    write("status.txt", "error: \(s)\n")
    exit(1)
}

let stateLock = NSLock()
var errorStatus: String?  // si no es nil, el timer deja de reescribir status.txt

/// Registra un fallo de escritura: log, status.txt en "error: ..." y el timer no lo pisa.
func setError(_ s: String) {
    stateLock.lock()
    let changed = errorStatus != s
    errorStatus = s
    if changed { write("status.txt", "error: \(s)\n") }
    stateLock.unlock()
    if changed { log("ERROR: \(s)") }
}
func hasError() -> Bool {
    stateLock.lock()
    defer { stateLock.unlock() }
    return errorStatus != nil
}

/// Convierte un .caf a .wav LEI16 16 kHz mono con afconvert. Devuelve el error si falla.
func toWav(_ caf: URL, _ wav: URL) -> String? {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/usr/bin/afconvert")
    p.arguments = ["-f", "WAVE", "-d", "LEI16@16000", "-c", "1", caf.path, wav.path]
    do {
        try p.run()
        p.waitUntilExit()
        return p.terminationStatus == 0 ? nil : "afconvert salió con estado \(p.terminationStatus)"
    } catch { return "\(error)" }
}

/// Modo --recover: convierte a wav los mic.caf/system.caf huérfanos y sale.
func recover(_ dir: URL) -> Never {
    umask(0o077)
    let fm = FileManager.default
    let pidFile = dir.appendingPathComponent("capture.pid")
    if let txt = try? String(contentsOf: pidFile, encoding: .utf8),
       let pid = pid_t(txt.trimmingCharacters(in: .whitespacesAndNewlines)), pid > 0 {
        let vivo = kill(pid, 0) == 0 || errno == EPERM
        if vivo {
            FileHandle.standardError.write("hay una grabación en curso (pid \(pid)); no se recupera \(dir.path)\n".data(using: .utf8)!)
            exit(2)
        }
    }
    var ok = 0
    for name in ["mic", "system"] {
        let caf = dir.appendingPathComponent("\(name).caf")
        let wav = dir.appendingPathComponent("\(name).wav")
        guard fm.fileExists(atPath: caf.path) else { continue }
        if fm.fileExists(atPath: wav.path) {
            FileHandle.standardError.write("ya existe \(name).wav; se conserva \(name).caf\n".data(using: .utf8)!)
            continue
        }
        if let e = toWav(caf, wav) {
            FileHandle.standardError.write("\(name): \(e); se conserva el .caf\n".data(using: .utf8)!)
        } else {
            try? fm.removeItem(at: caf)
            ok += 1
            print("\(name).wav listo")
        }
    }
    print("recuperados \(ok) archivo(s) en \(dir.path)")
    exit(0)
}

let t0 = AVAudioTime.seconds(forHostTime: mach_absolute_time())

/// Escribe una pista mono alineada con t0, rellenando los huecos con silencio.
final class Track {
    let name: String
    let rate: Double
    let fmt: AVAudioFormat
    var file: AVAudioFile?
    var frames: Int64 = 0
    var peak: Float = 0
    let silence: [Float]  // 1 s de ceros, reutilizado para rellenar huecos
    let q: DispatchQueue

    init(name: String, rate: Double) throws {
        self.name = name
        self.rate = rate
        q = DispatchQueue(label: name)
        fmt = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: rate, channels: 1, interleaved: false)!
        silence = [Float](repeating: 0, count: max(Int(rate), 1))
        file = try AVAudioFile(forWriting: out.appendingPathComponent("\(name).caf"), settings: fmt.settings,
                               commonFormat: .pcmFormatFloat32, interleaved: false)
    }

    func add(_ samples: [Float], at seconds: Double) {
        q.async { [self] in
            let gap = Int64((seconds - t0) * rate) - frames
            if gap > Int64(rate / 10) {
                // Rellena el hueco en bloques de 1 s como máximo, sin reservar todo de golpe.
                var left = Int(gap)
                while left > 0 {
                    let n = min(left, silence.count)
                    emit(n == silence.count ? silence : Array(silence[0..<n]))
                    left -= n
                }
            }
            for s in samples { peak = max(peak, abs(s)) }
            emit(samples)
        }
    }

    private func emit(_ s: [Float]) {
        guard let file, !s.isEmpty,
              let b = AVAudioPCMBuffer(pcmFormat: fmt, frameCapacity: AVAudioFrameCount(s.count)) else { return }
        b.frameLength = AVAudioFrameCount(s.count)
        s.withUnsafeBufferPointer { b.floatChannelData![0].update(from: $0.baseAddress!, count: s.count) }
        do { try file.write(from: b); frames += Int64(s.count) }
        catch { setError("escritura en \(name).caf: \(error)") }
    }

    func takePeak() -> Float { q.sync { let p = peak; peak = 0; return p } }

    func finish() {
        q.sync { file = nil }
        let caf = out.appendingPathComponent("\(name).caf")
        if let e = toWav(caf, out.appendingPathComponent("\(name).wav")) {
            log("afconvert falló en \(name) (\(e)); se conserva el .caf")
        } else {
            try? FileManager.default.removeItem(at: caf)
        }
    }
}

write("capture.pid", "\(getpid())\n")
write("status.txt", "esperando permisos\n")

// --- Permiso de micrófono
let sem = DispatchSemaphore(value: 0)
var micOK = false
AVCaptureDevice.requestAccess(for: .audio) { micOK = $0; sem.signal() }
sem.wait()
if !micOK { fail("sin permiso de Micrófono (Ajustes > Privacidad y seguridad > Micrófono)") }

// --- Audio del sistema: process tap global + dispositivo agregado privado
let desc = CATapDescription(monoGlobalTapButExcludeProcesses: [])
desc.name = "reunion-tap"
desc.isPrivate = true
desc.muteBehavior = .unmuted
var tapID = AudioObjectID(kAudioObjectUnknown)
var err = AudioHardwareCreateProcessTap(desc, &tapID)
if err != noErr { fail("no se pudo crear el tap (\(err))") }

var addr = AudioObjectPropertyAddress(mSelector: kAudioTapPropertyFormat,
    mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
var asbd = AudioStreamBasicDescription()
var size = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
err = AudioObjectGetPropertyData(tapID, &addr, 0, nil, &size, &asbd)
if err != noErr { fail("no se pudo leer el formato del tap (\(err))") }
log("tap: \(asbd.mSampleRate) Hz, \(asbd.mChannelsPerFrame) canales")

let aggDesc: [String: Any] = [
    kAudioAggregateDeviceNameKey: "reunion-capture",
    kAudioAggregateDeviceUIDKey: UUID().uuidString,
    kAudioAggregateDeviceIsPrivateKey: true,
    kAudioAggregateDeviceTapAutoStartKey: true,
    kAudioAggregateDeviceTapListKey: [[kAudioSubTapUIDKey: desc.uuid.uuidString,
                                       kAudioSubTapDriftCompensationKey: true]],
]
var aggID = AudioObjectID(kAudioObjectUnknown)
err = AudioHardwareCreateAggregateDevice(aggDesc as CFDictionary, &aggID)
if err != noErr { fail("no se pudo crear el dispositivo agregado (\(err))") }

let system = try Track(name: "system", rate: asbd.mSampleRate)
var procID: AudioDeviceIOProcID?
err = AudioDeviceCreateIOProcIDWithBlock(&procID, aggID, nil) { _, input, inputTime, _, _ in
    let list = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: input))
    guard let buf = list.last, let data = buf.mData else { return }
    let ch = max(Int(buf.mNumberChannels), 1)
    let n = Int(buf.mDataByteSize) / 4 / ch
    let p = data.assumingMemoryBound(to: Float.self)
    var mono = [Float](repeating: 0, count: n)
    for f in 0..<n {
        var s: Float = 0
        for c in 0..<ch { s += p[f * ch + c] }
        mono[f] = s / Float(ch)
    }
    system.add(mono, at: AVAudioTime.seconds(forHostTime: inputTime.pointee.mHostTime))
}
if err != noErr { fail("no se pudo crear el IOProc (\(err))") }
err = AudioDeviceStart(aggID, procID)
if err != noErr { fail("no se pudo arrancar la captura del sistema (\(err))") }

// --- Micrófono
let engine = AVAudioEngine()
let inFmt = engine.inputNode.outputFormat(forBus: 0)
if inFmt.sampleRate == 0 { fail("no hay dispositivo de entrada") }
log("mic: \(inFmt.sampleRate) Hz, \(inFmt.channelCount) canales")
let mic = try Track(name: "mic", rate: inFmt.sampleRate)
engine.inputNode.installTap(onBus: 0, bufferSize: 4096, format: inFmt) { buf, when in
    guard let d = buf.floatChannelData else { return }
    let samples = Array(UnsafeBufferPointer(start: d[0], count: Int(buf.frameLength)))
    mic.add(samples, at: AVAudioTime.seconds(forHostTime: when.hostTime))
}
do { try engine.start() } catch { fail("no se pudo arrancar el micrófono: \(error)") }

let timer = DispatchSource.makeTimerSource(queue: .main)
timer.schedule(deadline: .now() + 1, repeating: 1)
var ticks = 0
timer.setEventHandler {
    ticks += 1
    // Cada 10 s avisa si quedan menos de 2 GB libres.
    if ticks % 10 == 0,
       let free = (try? out.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]))?.volumeAvailableCapacityForImportantUsage,
       free < 2_000_000_000 {
        log("AVISO: solo quedan \(free / 1_000_000) MB libres")
    }
    let secs = Int(AVAudioTime.seconds(forHostTime: mach_absolute_time()) - t0)
    let mp = mic.takePeak()
    let sp = system.takePeak()
    stateLock.lock()
    if errorStatus == nil {  // no pisar el estado de error
        write("status.txt", String(format: "grabando %ds mic=%.4f system=%.4f\n", secs, mp, sp))
    }
    stateLock.unlock()
}
timer.resume()

var sources: [DispatchSourceSignal] = []
for sig in [SIGINT, SIGTERM, SIGHUP] {
    signal(sig, SIG_IGN)
    let s = DispatchSource.makeSignalSource(signal: sig, queue: .main)
    s.setEventHandler {
        timer.cancel()
        if !hasError() { write("status.txt", "guardando\n") }
        engine.stop()
        AudioDeviceStop(aggID, procID)
        if let procID { AudioDeviceDestroyIOProcID(aggID, procID) }
        AudioHardwareDestroyAggregateDevice(aggID)
        AudioHardwareDestroyProcessTap(tapID)
        mic.finish()
        system.finish()
        log("fin")
        if !hasError() { write("status.txt", "terminado\n") }
        try? FileManager.default.removeItem(at: out.appendingPathComponent("capture.pid"))
        exit(0)
    }
    s.resume()
    sources.append(s)
}
log("grabando")
dispatchMain()
