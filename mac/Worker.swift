import Foundation

struct Project: Codable {
    let id, name: String
    let count, rev: Int
    var label: String { id == "demo" ? name : "\(name)  ·  \(id.prefix(8))" }
}

struct Choice: Codable {
    let name: String
    let count, available: Int
    let matches: [Project]
}

struct Reply: Codable {
    let choice: Choice?
    let projects: [Project]?
    let project: Project?
    let port: Int?
    let progress, error, english: String?
}

// A single child owns the lock and the loopback listener. Closing stdin ends both.
final class Worker {
    private let process = Process()
    private let input = Pipe()
    private let output = Pipe()

    init(resources: URL, library: URL) throws {
        let paths = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]
        guard let python = paths.dropLast(2).map({ $0 + "/python3" })
            .first(where: FileManager.default.isExecutableFile) else {
            throw CocoaError(.executableNotLoadable)
        }
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = ["-I", "-B", resources.appendingPathComponent("mac/host.py").path, library.path]
        process.currentDirectoryURL = resources
        process.environment = ["PATH": paths.joined(separator: ":"), "LANG": "en_US.UTF-8",
                               "HOME": NSHomeDirectory(), "TMPDIR": NSTemporaryDirectory()]
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        try process.run()
    }

    func receive(_ callback: @escaping (Reply?) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async { [output] in
            var buffer = Data()
            while true {
                let bytes = output.fileHandleForReading.availableData
                if bytes.isEmpty { break }
                buffer.append(bytes)
                while let end = buffer.firstIndex(of: 10) {
                    let reply = try? JSONDecoder().decode(Reply.self, from: buffer[..<end])
                    buffer.removeSubrange(...end)
                    DispatchQueue.main.async { callback(reply) }
                    if reply == nil { return }
                }
            }
            DispatchQueue.main.async { callback(nil) }
        }
    }

    func send(_ command: [String: String]) throws {
        var bytes = try JSONEncoder().encode(command)
        bytes.append(10)
        try input.fileHandleForWriting.write(contentsOf: bytes)
    }

    func stop() {
        try? input.fileHandleForWriting.close()
    }
}
