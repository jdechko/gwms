import Foundation

/// Runs the server's control tool (`server/scripts/minamp`) and decodes its JSON.
/// The app has no logic of its own beyond display: every action goes through this tool.
enum Ctl {
    struct Failure: LocalizedError {
        let message: String
        var errorDescription: String? { message }
    }

    /// The server folder, read from the launchd agent that install.sh writes.
    static let serverDir: URL? = {
        let plist = FileManager.default.homeDirectoryForCurrentUser
            .appending(path: "Library/LaunchAgents/local.minamp.server.plist")
        guard let data = try? Data(contentsOf: plist),
              let dict = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
              let args = dict["ProgramArguments"] as? [String], let first = args.first else { return nil }
        return URL(fileURLWithPath: first).deletingLastPathComponent().deletingLastPathComponent()
    }()

    static func run<T: Decodable>(_ type: T.Type, _ args: String...) async throws -> T {
        try await run(type, args)
    }

    static func run<T: Decodable>(_ type: T.Type, _ args: [String]) async throws -> T {
        guard let dir = serverDir else {
            throw Failure(message: "MinAmp Server isn't installed: run server/install.sh first.")
        }
        let tool = dir.appending(path: "scripts/minamp")
        let data: (Data, Int32) = try await withCheckedThrowingContinuation { cont in
            DispatchQueue.global(qos: .userInitiated).async {
                let p = Process()
                p.executableURL = tool
                p.arguments = args
                let out = Pipe()
                p.standardOutput = out
                p.standardError = FileHandle.nullDevice
                do {
                    try p.run()
                } catch {
                    cont.resume(throwing: Failure(message: "Couldn't run \(tool.path): \(error.localizedDescription)"))
                    return
                }
                let bytes = out.fileHandleForReading.readDataToEndOfFile()
                p.waitUntilExit()
                cont.resume(returning: (bytes, p.terminationStatus))
            }
        }
        if data.1 != 0 {
            let message = (try? JSONDecoder().decode(ErrorReply.self, from: data.0))?.error
            throw Failure(message: message ?? "The control tool failed (exit \(data.1)).")
        }
        do {
            return try JSONDecoder().decode(T.self, from: data.0)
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
