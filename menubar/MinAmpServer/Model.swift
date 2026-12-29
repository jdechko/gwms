import AppKit
import Foundation
import Observation

/// What the window and menu show. Everything is read from, and changed through, the control tool.
@MainActor @Observable
final class Model {
    var status: Status?
    var encoders: [Encoders.Option] = []
    var musicPlaylists: [String] = []
    var musicError: String?
    var error: String?
    private var busyCount = 0
    var busy: Bool { busyCount > 0 }

    private var polling: Task<Void, Never>?
    /// Seconds between status checks: often while the window is open, rarely otherwise.
    var interval: Double = 30

    var running: Bool { status?.server.running == true }

    /// Playlists the server offers: the list in server.toml, or every folder when there is none.
    var picked: [String] {
        guard let s = status else { return [] }
        return s.playlists ?? s.folders.map(\.name)
    }

    /// The playlist folders in the music folder.
    var choices: [String] { status?.folders.map(\.name) ?? [] }

    func isMusicPlaylist(_ name: String) -> Bool {
        musicPlaylists.contains { $0.caseInsensitiveCompare(name) == .orderedSame }
    }

    func folder(_ name: String) -> Status.Folder? {
        status?.folders.first { $0.name.caseInsensitiveCompare(name) == .orderedSame }
    }

    /// Opens a playlist's folder in Finder. The main playlist is the music folder itself.
    func openFolder(_ name: String) {
        guard let s = status else { return }
        let root = URL(fileURLWithPath: s.musicRoot)
        let main = folder(name)?.main == true
        NSWorkspace.shared.open(main ? root : root.appendingPathComponent(name, isDirectory: true))
    }

    func refresh() async {
        do {
            status = try await Ctl.run(Status.self, "status")
            error = nil
        } catch is CancellationError {
            return
        } catch {
            self.error = error.localizedDescription
        }
    }

    func loadChoices() async {
        do {
            encoders = try await Ctl.run(Encoders.self, "encoders").encoders
        } catch is CancellationError {
            return
        } catch {
            self.error = error.localizedDescription
        }
        do {
            musicPlaylists = try await Ctl.run(MusicPlaylists.self, "music-playlists").playlists
            musicError = nil
        } catch is CancellationError {
            return
        } catch {
            musicError = error.localizedDescription
        }
    }

    func startPolling() {
        guard polling == nil else { return }
        polling = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refresh()
                try? await Task.sleep(for: .seconds(self?.interval ?? 30))
            }
        }
    }

    func stopPolling() {
        polling?.cancel()
        polling = nil
    }

    /// Runs a changing command, then reloads the status.
    func perform(_ args: String...) async {
        await perform(args)
    }

    private func perform(_ args: [String]) async {
        busyCount += 1
        defer { busyCount -= 1 }
        do {
            _ = try await Ctl.run(Ignored.self, args)
            error = nil
        } catch is CancellationError {
            return
        } catch {
            self.error = error.localizedDescription
        }
        await refresh()
    }

    func server(_ action: String) async { await perform("server", action) }
    func newPlaylist(_ name: String) async { await perform("new-playlist", "--", name) }
    func setFolder(_ path: String) async { await perform("set-folder", "--", path) }
    /// Returns why the password couldn't be saved, or nil.
    func setWebPassword(_ password: String) async -> String? {
        do {
            _ = try await Ctl.run(Ignored.self, ["set-web-password"], input: password)
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    func setEncode(_ value: String) async { await perform("set-encode", "--", value) }

    func setPicked(_ name: String, _ on: Bool) async {
        var names = picked.filter { $0.caseInsensitiveCompare(name) != .orderedSame }
        if on { names.append(name) }
        await perform(["set-playlists", "--"] + names)
    }
}
