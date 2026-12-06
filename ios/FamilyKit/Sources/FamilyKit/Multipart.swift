import Foundation

public enum Multipart {
    public struct Form: Sendable {
        public var body: Data
        public var contentType: String
    }

    /// multipart/form-data for an S3 pre-signed POST: the policy fields first, the file last
    /// (S3 ignores anything after the file).
    public static func s3Post(fields: [String: String], file: Data, filename: String, contentType: String,
                              boundary: String = "FamilyApps-\(UUID().uuidString)") -> Form {
        var body = Data()
        func line(_ s: String) { body.append(Data((s + "\r\n").utf8)) }
        for key in fields.keys.sorted() {
            line("--\(boundary)")
            line("Content-Disposition: form-data; name=\"\(key)\"")
            line("")
            line(fields[key]!)
        }
        line("--\(boundary)")
        line("Content-Disposition: form-data; name=\"file\"; filename=\"\(filename)\"")
        line("Content-Type: \(contentType)")
        line("")
        body.append(file)
        line("")
        line("--\(boundary)--")
        return Form(body: body, contentType: "multipart/form-data; boundary=\(boundary)")
    }
}
