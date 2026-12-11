// Job files shelf: a tiny always-on-top macOS panel holding the current job's resume / cover letter as REAL files,
// so they can be dragged straight into any website's upload field (browsers only accept file drags that come
// from the OS, never from a web page). Started and fed by `crew.py serve` (POST /api/shelf), which compiles it:
//   xcrun swiftc -O agents/shelf.swift -o agents/.shelf-bin
//   agents/.shelf-bin agents/.shelf.json        # {"title": "...", "files": [{"label": "Resume", "path": "/abs.pdf"}]}
// The panel re-reads the JSON whenever it changes. Close it with its red button; the tracker reopens it on demand.
import AppKit

let statePath = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : ""

struct ShelfFile: Decodable { let label: String; let path: String }
struct ShelfState: Decodable { let title: String; let files: [ShelfFile] }

/// One draggable file: icon + label. Drag = a real file URL on the pasteboard (same as dragging from Finder).
final class FileTile: NSView, NSDraggingSource {
    static let size = NSSize(width: 92, height: 74)
    let url: URL
    let icon: NSImage

    init(label: String, url: URL) {
        self.url = url
        icon = NSWorkspace.shared.icon(forFile: url.path)
        icon.size = NSSize(width: 40, height: 40)
        super.init(frame: NSRect(origin: .zero, size: Self.size))
        let iv = NSImageView(image: icon)
        iv.frame = NSRect(x: (Self.size.width - 40) / 2, y: 26, width: 40, height: 40)
        iv.unregisterDraggedTypes() // it's a drag source here, never a drop target
        addSubview(iv)
        let tf = NSTextField(labelWithString: label)
        tf.alignment = .center
        tf.font = .systemFont(ofSize: 11, weight: .medium)
        tf.frame = NSRect(x: 0, y: 6, width: Self.size.width, height: 16)
        addSubview(tf)
        toolTip = "\(url.lastPathComponent)\nDrag into an upload field · double-click to open"
        wantsLayer = true
        layer?.cornerRadius = 8
    }
    required init?(coder: NSCoder) { fatalError("not used") }

    override var intrinsicContentSize: NSSize { Self.size }
    // the tile, not its image/label subviews, gets every mouse event
    override func hitTest(_ point: NSPoint) -> NSView? { frame.contains(point) ? self : nil }
    // drag works on the first press even though the panel never becomes key
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    override func mouseEntered(with event: NSEvent) { layer?.backgroundColor = NSColor.selectedContentBackgroundColor.withAlphaComponent(0.15).cgColor }
    override func mouseExited(with event: NSEvent) { layer?.backgroundColor = nil }
    override func updateTrackingAreas() {
        trackingAreas.forEach(removeTrackingArea)
        addTrackingArea(NSTrackingArea(rect: bounds, options: [.mouseEnteredAndExited, .activeAlways], owner: self))
    }

    override func mouseDown(with event: NSEvent) {
        if event.clickCount == 2 { NSWorkspace.shared.open(url) }
    }
    override func mouseDragged(with event: NSEvent) {
        let item = NSDraggingItem(pasteboardWriter: url as NSURL)
        item.setDraggingFrame(NSRect(x: (Self.size.width - 40) / 2, y: 26, width: 40, height: 40), contents: icon)
        beginDraggingSession(with: [item], event: event, source: self)
    }
    func draggingSession(_ session: NSDraggingSession, sourceOperationMaskFor context: NSDraggingContext) -> NSDragOperation { .copy }
}

final class Shelf: NSObject, NSApplicationDelegate {
    var panel: NSPanel!
    let column = NSStackView()
    let tiles = NSStackView()
    let title = NSTextField(labelWithString: "")
    var lastModified: Date?

    func applicationDidFinishLaunching(_ note: Notification) {
        panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 220, height: 110),
                        styleMask: [.titled, .closable, .utilityWindow, .nonactivatingPanel],
                        backing: .buffered, defer: false)
        panel.title = "Job files"
        panel.level = .floating
        panel.isFloatingPanel = true
        panel.hidesOnDeactivate = false
        panel.becomesKeyOnlyIfNeeded = true
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]

        title.font = .systemFont(ofSize: 11)
        title.textColor = .secondaryLabelColor
        title.lineBreakMode = .byTruncatingTail
        title.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        title.widthAnchor.constraint(lessThanOrEqualToConstant: 200).isActive = true
        tiles.orientation = .horizontal
        tiles.spacing = 4
        column.orientation = .vertical
        column.alignment = .leading
        column.spacing = 4
        column.edgeInsets = NSEdgeInsets(top: 6, left: 10, bottom: 8, right: 10)
        column.addArrangedSubview(title)
        column.addArrangedSubview(tiles)
        panel.contentView = column

        // first run: top-right corner; afterwards wherever the user left it
        if !panel.setFrameUsingName("JobShelf"), let screen = NSScreen.main {
            panel.setFrameTopLeftPoint(NSPoint(x: screen.visibleFrame.maxX - 240, y: screen.visibleFrame.maxY - 10))
        }
        panel.setFrameAutosaveName("JobShelf")
        reload()
        panel.orderFrontRegardless()
        Timer.scheduledTimer(withTimeInterval: 0.4, repeats: true) { [weak self] _ in self?.reload() }
    }

    func reload() {
        let modified = (try? FileManager.default.attributesOfItem(atPath: statePath))?[.modificationDate] as? Date
        guard modified != lastModified else { return }
        lastModified = modified
        guard let data = FileManager.default.contents(atPath: statePath),
              let state = try? JSONDecoder().decode(ShelfState.self, from: data) else { return }
        title.stringValue = state.title
        title.toolTip = state.title
        tiles.arrangedSubviews.forEach { $0.removeFromSuperview() }
        let present = state.files.filter { FileManager.default.fileExists(atPath: $0.path) }
        for f in present { tiles.addArrangedSubview(FileTile(label: f.label, url: URL(fileURLWithPath: f.path))) }
        if present.isEmpty { tiles.addArrangedSubview(NSTextField(labelWithString: "No resume for this job yet")) }
        // keep the top-left corner put while the content size changes
        let top = NSPoint(x: panel.frame.minX, y: panel.frame.maxY)
        panel.setContentSize(column.fittingSize)
        panel.setFrameTopLeftPoint(top)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory) // no Dock icon, never steals focus from the browser
let shelf = Shelf()
app.delegate = shelf
app.run()
