// Jarvis's ears and mouth on the Mac. Built by setup.sh; the Python worker runs it.
// Usage: jarvis-audio <microphone sample rate> <bytes per frame> <speech sample rate>. All audio is 16-bit mono.
//   stdout: the default microphone, in frames of that many bytes.
//   stdin:  speech for the default speaker, as messages of a 4-byte little-endian length and that many
//           bytes. A zero length stops what's playing (the user talked over him).
// The speakerphone cancels the speaker's echo in hardware. The microphone permission is the Jarvis app's:
// the worker that starts this is its child.
import AVFoundation

func fail(_ text: String) -> Never {
    FileHandle.standardError.write((text + "\n").data(using: .utf8)!)
    exit(1)
}

let settings = CommandLine.arguments.dropFirst().compactMap { Int($0) }
guard settings.count == 3 else { fail("Usage: jarvis-audio <microphone rate> <frame bytes> <speech rate>") }
let microphone = AVAudioEngine(), speaker = AVAudioEngine(), player = AVAudioPlayerNode()
let input = microphone.inputNode, source = input.inputFormat(forBus: 0)
let heard = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: Double(settings[0]), channels: 1, interleaved: true)!
let spoken = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: Double(settings[2]), channels: 1, interleaved: false)!
guard source.sampleRate > 0, let converter = AVAudioConverter(from: source, to: heard) else { fail("No microphone") }
converter.downmix = true
let frame = settings[1]
var pending = Data()

input.installTap(onBus: 0, bufferSize: 4800, format: source) { buffer, _ in
    let capacity = AVAudioFrameCount(Double(buffer.frameLength) * heard.sampleRate / source.sampleRate) + 64
    guard let converted = AVAudioPCMBuffer(pcmFormat: heard, frameCapacity: capacity) else { return }
    var given = false, error: NSError?
    converter.convert(to: converted, error: &error) { _, status in
        if given { status.pointee = .noDataNow; return nil }
        given = true
        status.pointee = .haveData
        return buffer
    }
    if error != nil { exit(1) }
    pending.append(UnsafeBufferPointer(start: converted.int16ChannelData![0], count: Int(converted.frameLength)))
    while pending.count >= frame {
        FileHandle.standardOutput.write(pending.prefix(frame))  // the worker gone: SIGPIPE ends us too
        pending.removeFirst(frame)
    }
}

speaker.attach(player)
speaker.connect(player, to: speaker.mainMixerNode, format: spoken)

func read(_ count: Int) -> Data {
    var data = Data()
    while data.count < count {
        let chunk = FileHandle.standardInput.readData(ofLength: count - data.count)
        if chunk.isEmpty { exit(0) }  // the worker stopped
        data.append(chunk)
    }
    return data
}

func play(_ data: Data) {
    let count = data.count / 2
    guard count > 0, let buffer = AVAudioPCMBuffer(pcmFormat: spoken, frameCapacity: AVAudioFrameCount(count)) else { return }
    buffer.frameLength = AVAudioFrameCount(count)
    data.withUnsafeBytes { bytes in
        for i in 0..<count {
            buffer.floatChannelData![0][i] = Float(Int16(littleEndian: bytes.loadUnaligned(fromByteOffset: 2 * i, as: Int16.self))) / 32768
        }
    }
    player.scheduleBuffer(buffer)
}

// A different microphone or speaker (a speakerphone unplugged or replugged): stop, so Jarvis restarts with the new one.
for engine in [microphone, speaker] {
    NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: nil) { _ in exit(2) }
}
do {
    try microphone.start()
    try speaker.start()
} catch { fail("Audio failed: \(error)") }
player.play()
Thread.detachNewThread {
    while true {
        let length = read(4).withUnsafeBytes { UInt32(littleEndian: $0.loadUnaligned(as: UInt32.self)) }
        if length == 0 {
            player.stop()
            player.play()
        } else {
            play(read(Int(length)))
        }
    }
}
dispatchMain()
