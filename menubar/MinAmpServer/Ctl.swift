import Foundation

/// Runs the server's control tool (`server/scripts/minamp`) and decodes its JSON.
/// The app has no logic of its own beyond display: every action goes through this tool.
enum Ctl {
    struct Failure: LocalizedError {
        let message: String
        var errorDescription: String? { message }
    }

    /// The server folder, read from the launchd agent that install.sh writes.
    static var serverDir: URL? {
        let plist = FileManager.default.homeDirectoryForCurrentUser
            .appending(path: "Library/LaunchAgents/local.minamp.server.plist")
        guard let data = try? Data(contentsOf: plist),
              let dict = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
              let args = dict["ProgramArguments"] as? [String], let first = args.first else { return nil }
        return URL(fileURLWithPath: first).deletingLastPathComponent().deletingLastPathComponent()
    }

    private final class ProcessBox: @unchecked Sendable {
        private let lock = NSLock()
        private var process: Process?
        private var cancelled = false

        func set(_ p: Process) -> Bool {
            lock.lock()
            defer { lock.unlock() }
            if cancelled { return false }
            process = p
            return true
        }

        func cancel() {
            lock.lock()
            cancelled = true
            let p = process
            lock.unlock()
            if let p, p.isRunning { p.terminate() }
        }
    }

    static func run<T: Decodable>(_ type: T.Type, _ args: String...) async throws -> T {
        try await run(type, args)
    }

    /// `input` goes to the tool's standard input, for values that mustn't show in its arguments.
    static func run<T: Decodable>(_ type: T.Type, _ args: [String], input: String? = nil) async throws -> T {
        guard let dir = serverDir else {
            throw Failure(message: "MinAmp Server isn't installed: run server/install.sh first.")
        }
        let tool = dir.appending(path: "scripts/minamp")
        let box = ProcessBox()
        let result: (Data, Data, Int32) = try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { cont in
                DispatchQueue.global(qos: .userInitiated).async {
                    let p = Process()
                    p.executableURL = tool
                    p.arguments = args
                    let out = Pipe()
                    let err = Pipe()
                    p.standardOutput = out
                    p.standardError = err
                    let stdin = input.map { _ in Pipe() }
                    if let stdin { p.standardInput = stdin }
                    guard box.set(p) else {
                        cont.resume(throwing: CancellationError())
                        return
                    }
                    do {
                        try p.run()
                    } catch {
                        cont.resume(throwing: Failure(message: "Couldn't run \(tool.path): \(error.localizedDescription)"))
                        return
                    }
                    if let stdin, let input {
                        // Short enough to fit the pipe's buffer, so this can't block.
                        try? stdin.fileHandleForWriting.write(contentsOf: Data((input + "\n").utf8))
                        try? stdin.fileHandleForWriting.close()
                    }
                    var errBytes = Data()
                    let group = DispatchGroup()
                    group.enter()
                    DispatchQueue.global(qos: .userInitiated).async {
                        errBytes = err.fileHandleForReading.readDataToEndOfFile()
                        group.leave()
                    }
                    let outBytes = out.fileHandleForReading.readDataToEndOfFile()
                    group.wait()
                    p.waitUntilExit()
                    cont.resume(returning: (outBytes, errBytes, p.terminationStatus))
                }
            }
        } onCancel: {
            box.cancel()
        }
        try Task.checkCancellation()
        if result.2 != 0 {
            let message = (try? JSONDecoder().decode(ErrorReply.self, from: result.0))?.error
            let stderr = String(data: result.1, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines)
            let detail = (stderr?.isEmpty == false) ? stderr : nil
            throw Failure(message: message ?? detail ?? "The control tool failed (exit \(result.2)).")
        }
        do {
            return try JSONDecoder().decode(T.self, from: result.0)
        } catch {
            throw Failure(message: "Unexpected reply from the control tool: \(error.localizedDescription)")
        }
    }
}

struct ErrorReply: Decodable { let error: String }

struct Agent: Decodable { let loaded: Bool; let running: Bool; let pid: Int? }

struct WatchReport: Decodable {
    let syncedAt: String?
    let receivedAt: String?
    let result: String?

    var date: Date? {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let s = receivedAt, let d = f.date(from: s) { return d }
        f.formatOptions = [.withInternetDateTime]
        return (syncedAt ?? receivedAt).flatMap { f.date(from: $0) }
    }
}

struct Status: Decodable {
    struct Folder: Decodable, Identifiable {
        let name: String
        let main: Bool
        let tracks: Int
        let offered: Bool
        let onWatch: Int
        var id: String { name }
    }
    let server: Agent
    let caddy: Agent
    let musicRoot: String
    let musicRootExists: Bool
    let playlists: [String]?
    let encode: String
    let encoder: String?
    let encodeError: String?
    let encoding: Int?
    let folders: [Folder]
    let watch: WatchReport?
}

struct Encoders: Decodable {
    struct Option: Decodable, Identifiable, Hashable {
        let value: String
        let label: String
        let available: Bool
        var id: String { value }
    }
    let encoders: [Option]
    let current: String
}

struct MusicPlaylists: Decodable { let playlists: [String] }

struct Tracks: Decodable {
    struct Song: Decodable, Identifiable {
        let title: String
        let artist: String
        let inMusic: Bool?
        let inFolder: Bool
        let onWatch: Bool
        let file: String?
        let songId: String?
        let canGet: Bool?
        var id: String { file ?? songId ?? "\(artist)\u{1}\(title)" }
    }
    let name: String
    let folder: String
    let folderExists: Bool
    let musicPlaylist: Bool
    let musicError: String?
    let songs: [Song]
    let otherOnWatch: Int
    let watch: WatchReport?
}

struct Drift: Decodable {
    struct Missing: Decodable, Identifiable {
        let artist: String
        let title: String
        let id: String
        let canGet: Bool
    }
    let playlist: String
    let songs: Int
    let missing: [Missing]
    let extra: [String]
    let removed: [String]
}

struct Copied: Decodable { let copied: String }
struct Added: Decodable { let copied: [String]; let skipped: [String] }
struct Ignored: Decodable {}
