import AppKit
import ServiceManagement
import SwiftUI

enum Page: Hashable {
    case server
    case playlists
    case playlist(String)
}

struct MainView: View {
    let model: Model
    @State private var page: Page? = .server

    var body: some View {
        NavigationSplitView {
            List(selection: $page) {
                Label("Server", systemImage: "server.rack").tag(Page.server)
                Label("Playlists", systemImage: "music.note.list").tag(Page.playlists)
                Section("On the watch") {
                    ForEach(model.picked, id: \.self) { name in
                        Text(name).tag(Page.playlist(name))
                            .contextMenu {
                                Button("Open Folder") { model.openFolder(name) }
                            }
                    }
                }
            }
            .navigationSplitViewColumnWidth(min: 180, ideal: 200)
        } detail: {
            VStack(spacing: 0) {
                if let error = model.error {
                    Label(error, systemImage: "exclamationmark.triangle.fill")
                        .foregroundStyle(.white)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(8)
                        .background(.red)
                }
                switch page ?? .server {
                case .server: ServerView(model: model)
                case .playlists: PlaylistsView(model: model)
                case .playlist(let name): PlaylistView(model: model, name: name).id(name)
                }
            }
        }
        // The status is polled only while this window is open.
        .onAppear {
            model.interval = 15
            model.startPolling()
            Task { await model.loadChoices() }
        }
        .onDisappear { model.stopPolling() }
    }
}

struct ServerView: View {
    let model: Model

    var body: some View {
        Form {
            if let s = model.status {
                Section("Server") {
                    LabeledContent("Music server") { StateText(agent: s.server) }
                    LabeledContent("HTTPS proxy (Caddy)") { StateText(agent: s.caddy) }
                    HStack {
                        if s.server.running {
                            Button("Restart") { Task { await model.server("restart") } }
                            Button("Stop") { Task { await model.server("stop") } }
                        } else {
                            Button("Start") { Task { await model.server("start") } }
                        }
                    }
                    .disabled(model.busy)
                }
                Section("Music folder") {
                    LabeledContent("Folder") {
                        Text(s.musicRoot).textSelection(.enabled)
                            .foregroundStyle(s.musicRootExists ? .primary : Color.red)
                    }
                    Button("Choose Folder…") { chooseFolder(current: s.musicRoot) }
                        .disabled(model.busy)
                }
                Section {
                    Picker("Encoding", selection: Binding(
                        get: { s.encode },
                        set: { value in Task { await model.setEncode(value) } })) {
                        ForEach(model.encoders.filter { $0.available || $0.value == s.encode }) { e in
                            Text(e.label).tag(e.value)
                        }
                        if !model.encoders.contains(where: { $0.value == s.encode }) {
                            Text(s.encode).tag(s.encode)
                        }
                    }
                    .disabled(model.busy || model.encoders.isEmpty)
                    if let err = s.encodeError {
                        Text(err).foregroundStyle(.red)
                    }
                } header: {
                    Text("Encoding")
                } footer: {
                    Text("Changing this copies every song to the watch again.")
                        .foregroundStyle(.secondary)
                }
                Section("App") {
                    LaunchAtLogin()
                }
                Section("Watch") {
                    LabeledContent("Last sync report") { WatchReportText(report: s.watch) }
                }
            } else {
                ProgressView()
            }
        }
        .formStyle(.grouped)
    }

    private func chooseFolder(current: String) {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        panel.directoryURL = URL(fileURLWithPath: current)
        panel.prompt = "Use Folder"
        if panel.runModal() == .OK, let url = panel.url {
            Task { await model.setFolder(url.path) }
        }
    }
}

/// Starts MinAmp Server when you log in.
struct LaunchAtLogin: View {
    @State private var status = SMAppService.mainApp.status
    @State private var error: String?

    var body: some View {
        Toggle("Launch at login", isOn: Binding(
            get: { status == .enabled || status == .requiresApproval },
            set: { on in
                do {
                    if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
                    error = nil
                } catch {
                    self.error = error.localizedDescription
                }
                status = SMAppService.mainApp.status
            }))
        if status == .requiresApproval {
            Text("Allow MinAmp Server in System Settings > General > Login Items.")
                .foregroundStyle(.secondary)
        }
        if let error {
            Text(error).foregroundStyle(.red)
        }
    }
}

struct StateText: View {
    let agent: Agent
    var body: some View {
        if agent.running {
            Label("Running", systemImage: "circle.fill").foregroundStyle(.green)
        } else {
            Label(agent.loaded ? "Not running" : "Stopped", systemImage: "circle")
                .foregroundStyle(.secondary)
        }
    }
}

struct WatchReportText: View {
    let report: WatchReport?
    var body: some View {
        if let r = report, let date = r.date {
            Text("\(date.formatted(date: .abbreviated, time: .shortened))" + (r.result.map { ", \($0)" } ?? ""))
        } else {
            Text("None yet").foregroundStyle(.secondary)
        }
    }
}
