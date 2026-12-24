// Exercise the app's real launch environment and Codable messages without starting AppKit.
import Foundation

@main
enum MacPipe {
    static func main() throws {
        let worker = try Worker(resources: URL(fileURLWithPath: CommandLine.arguments[1]),
                                library: URL(fileURLWithPath: CommandLine.arguments[2]))
        worker.receive { reply in
            guard let reply else { exit(0) }
            do {
                var bytes = try JSONEncoder().encode(reply)
                bytes.append(10)
                try FileHandle.standardOutput.write(contentsOf: bytes)
                if reply.progress != nil { return }
                guard let line = readLine() else { worker.stop(); return }
                try worker.send(JSONDecoder().decode([String: String].self, from: Data(line.utf8)))
            } catch {
                worker.stop()
                exit(1)
            }
        }
        dispatchMain()
    }
}
