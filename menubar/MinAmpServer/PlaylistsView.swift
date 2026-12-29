import SwiftUI

/// Choose which playlists the server offers to the watch.
struct PlaylistsView: View {
    let model: Model
    @State private var checking = false
    @State private var results: [String: Result<Drift, Error>] = [:]
    @State private var naming = false
    @State private var newName = ""
    @State private var newEncode: String?

    var body: some View {
        Form {
            Section {
                if model.choices.isEmpty {
                    Text("No playlist folders yet. Each folder in the music folder is a playlist.")
                        .foregroundStyle(.secondary)
                }
                ForEach(model.choices, id: \.self) { name in
                    Toggle(isOn: Binding(
                        get: { model.picked.contains { $0.caseInsensitiveCompare(name) == .orderedSame } },
                        set: { on in Task { await model.setPicked(name, on) } })) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(name)
                            Text(detail(name)).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    .disabled(model.busy)
                    .contextMenu {
                        Button("Open Folder") { model.openFolder(name) }
                    }
                }
                Button("New Playlist…") {
                    newName = ""
                    naming = true
                }
                .disabled(model.busy)
            } header: {
                Text("Offered to the watch")
            } footer: {
                if let err = model.musicError {
                    Text("Couldn't read Apple Music: \(err)").foregroundStyle(.red)
                }
            }
            if let status = model.status {
                Section {
                    Picker("Encoding", selection: Binding(
                        get: { status.encode },
                        set: { value in if value != status.encode { newEncode = value } })) {
                        ForEach(model.encoders.filter { $0.available || $0.value == status.encode }) { e in
                            Text(e.label).tag(e.value)
                        }
                        if !model.encoders.contains(where: { $0.value == status.encode }) {
                            Text(status.encode).tag(status.encode)
                        }
                    }
                    .disabled(model.busy || model.encoders.isEmpty)
                    if let err = status.encodeError {
                        Text(err).foregroundStyle(.red)
                    }
                } header: {
                    Text("Encoding")
                } footer: {
                    if let n = status.encoding, n > 0 {
                        Text("\(n) \(n == 1 ? "song" : "songs") still encoding")
                            .foregroundStyle(.secondary)
                    }
                }
            }
            Section {
                Button(checking ? "Checking…" : "Check All for Drift") { Task { await checkAll() } }
                    .disabled(checking || pickedMusic.isEmpty)
                ForEach(pickedMusic, id: \.self) { name in
                    if let r = results[name] {
                        LabeledContent(name) {
                            switch r {
                            case .success(let d):
                                Text("\(d.missing.count) missing, \(d.extra.count) not in Apple Music")
                            case .failure(let e):
                                Text(e.localizedDescription).foregroundStyle(.red)
                            }
                        }
                    }
                }
            } header: {
                Text("Drift check")
            } footer: {
                Text("Nothing is moved to the Trash here. Open a playlist to review and remove files.")
                    .foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped)
        .alert("Change encoding?", isPresented: Binding(
            get: { newEncode != nil },
            set: { if !$0 { newEncode = nil } }),
            presenting: newEncode) { value in
            Button("Change") { Task { await model.setEncode(value) } }
            Button("Cancel", role: .cancel) {}
        } message: { _ in
            Text("Every song is copied to the watch again.")
        }
        .alert("New Playlist", isPresented: $naming) {
            TextField("Name", text: $newName)
            Button("Create") {
                let name = newName.trimmingCharacters(in: .whitespaces)
                if !name.isEmpty { Task { await model.newPlaylist(name) } }
            }
            Button("Cancel", role: .cancel) {}
        }
    }

    private var pickedMusic: [String] { model.picked.filter { model.isMusicPlaylist($0) } }

    private func detail(_ name: String) -> String {
        var parts = [model.isMusicPlaylist(name) ? "Apple Music" : "Folder only"]
        if let f = model.folder(name) {
            parts.append("\(f.tracks) in folder")
            if f.onWatch > 0 { parts.append("\(f.onWatch) on watch") }
        }
        return parts.joined(separator: " · ")
    }

    private func checkAll() async {
        checking = true
        defer { checking = false }
        for name in pickedMusic {
            do {
                results[name] = .success(try await Ctl.run(Drift.self, "drift", "--", name))
            } catch {
                results[name] = .failure(error)
            }
        }
        await model.refresh()
    }
}
