import Foundation

/// Microphone samples at the hardware rate -> 16 kHz mono PCM16 in 40 ms frames (640 samples,
/// 1280 bytes), exactly as site/public/js/app/pcm-capture-worklet.js does it: linear
/// interpolation, with the fractional position and the last sample carried between buffers.
public struct PCMResampler: Sendable {
    public static let targetRate = 16_000.0
    public static let frameSamples = 640

    private let step: Double
    private var pos = 0.0
    private var carry: [Float] = []
    private var frame: [Int16] = []

    public init(sourceRate: Double) {
        step = sourceRate / Self.targetRate
        frame.reserveCapacity(Self.frameSamples)
    }

    /// Feed one buffer of mono float samples; returns any complete frames (little-endian PCM16).
    public mutating func push(_ samples: UnsafeBufferPointer<Float>) -> [Data] {
        var input = carry
        input.append(contentsOf: samples)
        var frames: [Data] = []
        while pos + 1 < Double(input.count) {
            let i = Int(pos)
            let frac = Float(pos - Double(i))
            let s = max(-1, min(1, input[i] + (input[i + 1] - input[i]) * frac))
            frame.append(Int16(s < 0 ? s * 32768 : s * 32767))
            if frame.count == Self.frameSamples {
                frames.append(PCM16.data(frame))
                frame.removeAll(keepingCapacity: true)
            }
            pos += step
        }
        // Keep read position relative to the carried samples (a tiny buffer can leave pos past the end).
        let consumed = min(Int(pos), input.count)
        carry = Array(input[consumed...])
        pos -= Double(consumed)
        return frames
    }

    public mutating func push(_ samples: [Float]) -> [Data] {
        samples.withUnsafeBufferPointer { push($0) }
    }
}

public enum PCM16 {
    public static func data(_ samples: [Int16]) -> Data {
        var out = Data(capacity: samples.count * 2)
        for s in samples {
            let v = UInt16(bitPattern: s.littleEndian)
            out.append(UInt8(v & 0xFF))
            out.append(UInt8(v >> 8))
        }
        return out
    }

    /// Little-endian PCM16 -> floats in [-1, 1), for playback.
    public static func floats(_ data: Data) -> [Float] {
        let bytes = [UInt8](data)
        var out = [Float](repeating: 0, count: bytes.count / 2)
        for i in out.indices {
            let v = Int16(bitPattern: UInt16(bytes[2 * i]) | UInt16(bytes[2 * i + 1]) << 8)
            out[i] = Float(v) / 32768
        }
        return out
    }
}
