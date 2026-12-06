import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

/// Downscale and re-encode a photo before it leaves the phone, like the web page's canvas step.
/// The pixels are decoded (orientation applied) and written to a fresh JPEG with no metadata,
/// so EXIF, camera details and GPS location are gone. The agent strips EXIF again server-side.
public enum PhotoEncoder {
    public static let maxEdge = 1600
    public static let maxPhotos = 5

    public enum Failure: Error, LocalizedError {
        case unreadable, tooLarge
        public var errorDescription: String? {
            switch self {
            case .unreadable: "Couldn't read that image"
            case .tooLarge: "That photo is too large"
            }
        }
    }

    /// JPEG or HEIC/PNG in, small metadata-free JPEG out.
    public static func jpeg(from data: Data, maxEdge: Int = maxEdge, maxBytes: Int = 4 * 1024 * 1024) throws -> Data {
        guard let source = CGImageSourceCreateWithData(data as CFData, nil),
              let image = downscaled(source, maxEdge: maxEdge)
        else { throw Failure.unreadable }
        for quality in [0.85, 0.7, 0.5] {
            if let out = encode(image, quality: quality), out.count <= maxBytes { return out }
        }
        throw Failure.tooLarge
    }

    static func downscaled(_ source: CGImageSource, maxEdge: Int) -> CGImage? {
        let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
        let width = props?[kCGImagePropertyPixelWidth] as? Int ?? maxEdge
        let height = props?[kCGImagePropertyPixelHeight] as? Int ?? maxEdge
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true, // apply EXIF orientation to the pixels
            kCGImageSourceThumbnailMaxPixelSize: min(maxEdge, max(width, height)), // never upscale
            kCGImageSourceShouldCacheImmediately: true,
        ]
        return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
    }

    static func encode(_ image: CGImage, quality: Double) -> Data? {
        let out = NSMutableData()
        guard let dest = CGImageDestinationCreateWithData(out, UTType.jpeg.identifier as CFString, 1, nil) else {
            return nil
        }
        CGImageDestinationAddImage(dest, image, [kCGImageDestinationLossyCompressionQuality: quality] as CFDictionary)
        return CGImageDestinationFinalize(dest) ? out as Data : nil
    }
}
