import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// One playlist: each song and where it is, plus the drift check.
struct PlaylistView: View {
    let model: Model
    let name: String
    @State private var tracks: Tracks?
    @State private var drift: Drift?
    @State private var loadError: String?
    @State private var working = false
    @State private var getting: Set<String> = []
    @State private var reloading = false
    @State private var loadedAt: Date?
    @State private var dropTargeted = false
    @State private var confirmTrash = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            header
            if let drift { driftResult(drift) }
            if let tracks {
                Table(tracks.songs) {
                    TableColumn("Song", value: \.title)
                    TableColumn("Artist", value: \.artist)
                    TableColumn("Apple Music") { s in Mark(on: s.inMusic) }.width(90)
                    TableColumn("Folder") { s in Mark(on: s.inFolder) }.width(60)
                    TableColumn("Watch") { s in Mark(on: s.onWatch) }.width(60)
                }
            } else if let loadError {
                Text(loadError).foregroundStyle(.red)
                Spacer()
            } else {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .padding()
        .overlay {
            if dropTargeted {
                RoundedRectangle(cornerRadius: 10).stroke(Color.accentColor, lineWidth: 3).padding(4)
            }
        }
        .dropDestination(for: URL.self) { urls, _ in
            Task { await add(urls) }
            return true
        } isTargeted: { dropTargeted = $0 }
        .task { await load() }
    }

    private var header: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 4) {
                Text(name).font(.title2.bold())
                if let t = tracks {
                    Text(summary(t)).foregroundStyle(.secondary)
                    HStack(spacing: 4) {
                        Text("Watch report:").foregroundStyle(.secondary)
                        WatchReportText(report: t.watch)
                    }
                    .font(.callout)
                }
            }
            Spacer()
            if let loadedAt {
                Text("Updated \(loadedAt.formatted(date: .omitted, time: .standard))")
                    .font(.callout).foregroundStyle(.secondary)
            }
            Button(reloading ? "Reloading…" : "Reload") {
                Task {
                    reloading = true
                    defer { reloading = false }
                    await load()
                    await model.refresh()
                }
            }
            .disabled(working || reloading)
            Button("Add Songs…") { chooseSongs() }.disabled(working)
            if tracks?.musicPlaylist == true {
                Button(working ? "Checking…" : "Check Drift") { Task { await checkDrift() } }
                    .disabled(working)
            }
        }
    }

    private func summary(_ t: Tracks) -> String {
        let inFolder = t.songs.filter(\.inFolder).count
        let onWatch = t.songs.filter(\.onWatch).count
        var s = t.musicPlaylist ? "\(t.songs.filter { $0.inMusic == true }.count) in Apple Music · " : "Folder only · "
        s += "\(inFolder) in folder · \(onWatch) on watch"
        if t.otherOnWatch > 0 { s += " · \(t.otherOnWatch) old copies on watch until it syncs" }
        return s
    }

    @ViewBuilder
    private func driftResult(_ d: Drift) -> some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 6) {
                if !d.removed.isEmpty {
                    Text("Moved to the Trash: " + d.removed.map { URL(fileURLWithPath: $0).lastPathComponent }
                        .joined(separator: ", "))
                } else if !d.extra.isEmpty {
                    HStack(alignment: .top) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Not in the Apple Music playlist: \(d.extra.count)").bold()
                            Text(d.extra.map { URL(fileURLWithPath: $0).lastPathComponent }.joined(separator: ", "))
                                .foregroundStyle(.secondary)
                        }
                        Spacer()
                        Button("Move to Trash…") { confirmTrash = true }.disabled(working)
                    }
                    .confirmationDialog("Move \(d.extra.count) file(s) from \(name) to the Trash?",
                                        isPresented: $confirmTrash) {
                        Button("Move to Trash", role: .destructive) { Task { await checkDrift(remove: true) } }
                    }
                }
                if d.missing.isEmpty {
                    Text("Nothing missing.")
                } else {
                    HStack {
                        Text("Missing from the folder: \(d.missing.count)").bold()
                        Spacer()
                        Button("Copy List") { copy(d.missing) }
                    }
                    ScrollView {
                        VStack(alignment: .leading, spacing: 4) {
                            ForEach(d.missing) { m in
                                HStack {
                                    Text("\(m.artist) – \(m.title)")
                                    Spacer()
                                    if m.canGet {
                                        Button(getting.contains(m.id) ? "Getting…" : "Get from Music") {
                                            Task { await get(m) }
                                        }
                                        .disabled(getting.contains(m.id))
                                        .controlSize(.small)
                                    }
                                }
                            }
                        }
                    }
                    .frame(maxHeight: 160)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func load() async {
        do {
            tracks = try await Ctl.run(Tracks.self, "tracks", "--", name)
            loadError = nil
            loadedAt = Date()
        } catch is CancellationError {
            return
        } catch {
            loadError = error.localizedDescription
        }
    }

    private func checkDrift(remove: Bool = false) async {
        working = true
        defer { working = false }
        do {
            drift = try await (remove ? Ctl.run(Drift.self, "drift", "--remove", "--", name)
                                      : Ctl.run(Drift.self, "drift", "--", name))
            model.error = nil
        } catch {
            model.error = error.localizedDescription
        }
        await load()
        await model.refresh()
    }

    private func get(_ m: Drift.Missing) async {
        getting.insert(m.id)
        defer { getting.remove(m.id) }
        do {
            _ = try await Ctl.run(Copied.self, "get-song", "--", name, m.id)
            model.error = nil
            if let d = drift {
                drift = Drift(playlist: d.playlist, songs: d.songs, missing: d.missing.filter { $0.id != m.id },
                              extra: d.extra, removed: d.removed)
            }
        } catch {
            model.error = "\(m.title): \(error.localizedDescription)"
        }
        await load()
    }

    private func chooseSongs() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        panel.allowedContentTypes = [.mp3, .mpeg4Audio]
        panel.prompt = "Add"
        if panel.runModal() == .OK {
            let urls = panel.urls
            Task { await add(urls) }
        }
    }

    private func add(_ urls: [URL]) async {
        guard !urls.isEmpty else { return }
        working = true
        defer { working = false }
        do {
            let out = try await Ctl.run(Added.self, ["add-files", "--", name] + urls.map(\.path))
            model.error = out.skipped.isEmpty ? nil
                : "Skipped (only MP3 and M4A files are added): "
                    + out.skipped.map { URL(fileURLWithPath: $0).lastPathComponent }.joined(separator: ", ")
        } catch {
            model.error = error.localizedDescription
        }
        await load()
        await model.refresh()
    }

    private func copy(_ missing: [Drift.Missing]) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(missing.map { "\($0.artist) - \($0.title)" }.joined(separator: "\n"),
                                       forType: .string)
    }
}

struct Mark: View {
    let on: Bool?
    var body: some View {
        switch on {
        case .some(true): Image(systemName: "checkmark").foregroundStyle(.green)
        case .some(false): Image(systemName: "minus").foregroundStyle(.secondary)
        case .none: Text("")
        }
    }
}
