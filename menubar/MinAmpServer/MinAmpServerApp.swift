import AppKit
import SwiftUI

/// Opening the app again (from Finder or Spotlight) while it runs opens its window.
final class AppDelegate: NSObject, NSApplicationDelegate {
    var openMain: (() -> Void)?

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        openMain?()
        return false
    }
}

@main
struct MinAmpServerApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @State private var model = Model()

    var body: some Scene {
        MenuBarExtra {
            MenuContent(model: model)
        } label: {
            MenuLabel(model: model, delegate: delegate)
        }

        Window("MinAmp Server", id: "main") {
            MainView(model: model)
                .frame(minWidth: 760, minHeight: 480)
        }
        .defaultSize(width: 900, height: 600)
    }
}

struct MenuContent: View {
    let model: Model
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        Button("Open MinAmp Server") {
            openWindow(id: "main")
            NSApp.activate()
        }
        Divider()
        Text(model.status == nil ? "Server: …" : model.running ? "Server: running" : "Server: stopped")
        if model.running {
            Button("Restart Server") { Task { await model.server("restart") } }
            Button("Stop Server") { Task { await model.server("stop") } }
        } else {
            Button("Start Server") { Task { await model.server("start") } }
        }
        Divider()
        Button("Quit") { NSApp.terminate(nil) }
            .keyboardShortcut("q")
            .onAppear { Task { await model.refresh() } }
    }
    // No polling in the background: the menu reads the status each time it opens.
}

struct MenuLabel: View {
    let model: Model
    let delegate: AppDelegate
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        Image(systemName: "music.note")
            .task {
                delegate.openMain = {
                    openWindow(id: "main")
                    NSApp.activate()
                }
                await model.refresh()
            }
    }
}
