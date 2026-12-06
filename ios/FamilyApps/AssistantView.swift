import FamilyKit
import PhotosUI
import SwiftUI

/// Typing and voice share one transcript and one agent session (chatId), like the web page.
struct AssistantView: View {
    @Bindable var chat: ChatModel
    @Environment(\.scenePhase) private var scenePhase
    @State private var text = ""
    @State private var pickerItems: [PhotosPickerItem] = []
    @State private var showCamera = false
    @FocusState private var focused: Bool

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                transcript
                Divider()
                VoiceBar(voice: chat.voice) { Task { await chat.startVoice() } }
                composer
            }
            .navigationTitle("Assistant")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button("New chat") { chat.newChat() }
                        .disabled(chat.lines.isEmpty || chat.isSending)
                }
            }
            .task { await chat.keepWarm { UIApplication.shared.applicationState == .active } }
            .onChange(of: scenePhase) { _, phase in
                switch phase {
                case .active: chat.touch(); chat.warmIfNeeded(active: true)
                case .background: if chat.voice.phase != .idle { chat.voice.stop(note: "Voice chat ended.") }
                default: break
                }
            }
            .onChange(of: pickerItems) { _, items in
                guard !items.isEmpty else { return }
                pickerItems = []
                Task {
                    var datas: [Data] = []
                    for item in items {
                        if let data = try? await item.loadTransferable(type: Data.self) { datas.append(data) }
                    }
                    await chat.addPhotos(datas)
                }
            }
            .fullScreenCover(isPresented: $showCamera) {
                CameraPicker(isPresented: $showCamera) { data in Task { await chat.addPhotos([data]) } }
                    .ignoresSafeArea()
            }
        }
    }

    private var transcript: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 12) {
                    if chat.lines.isEmpty {
                        Text("Ask about the kitchen or the shopping list, send photos of what you bought or what's in the fridge, or start a voice chat.")
                            .foregroundStyle(.secondary)
                            .padding(.top, 24)
                    }
                    ForEach(chat.lines) { line in
                        Group {
                            if let draft = line.proposal {
                                ProposalCard(draft: draft) { dismiss in Task { await chat.submit(draft, dismiss: dismiss) } }
                            } else {
                                MessageBubble(line: line)
                            }
                        }
                        .id(line.id)
                    }
                }
                .padding()
            }
            .scrollDismissesKeyboard(.interactively)
            .onChange(of: chat.lines.last?.text) { _, _ in
                if let last = chat.lines.last { withAnimation { proxy.scrollTo(last.id, anchor: .bottom) } }
            }
            .onChange(of: chat.lines.count) { _, _ in
                if let last = chat.lines.last { withAnimation { proxy.scrollTo(last.id, anchor: .bottom) } }
            }
        }
    }

    private var composer: some View {
        VStack(alignment: .leading, spacing: 6) {
            if !chat.pendingPhotos.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack {
                        ForEach(chat.pendingPhotos) { photo in
                            ZStack(alignment: .topTrailing) {
                                Thumbnail(jpeg: photo.jpeg, size: 56)
                                Button { chat.removePhoto(photo.id) } label: {
                                    Image(systemName: "xmark.circle.fill").symbolRenderingMode(.palette)
                                        .foregroundStyle(.white, .black.opacity(0.6))
                                }
                                .offset(x: 6, y: -6)
                                .accessibilityLabel("Remove photo")
                            }
                        }
                    }
                    .padding(.top, 6)
                }
            }
            if !chat.photoNote.isEmpty {
                Text(chat.photoNote).font(.caption).foregroundStyle(.secondary)
            }
            HStack(alignment: .bottom, spacing: 8) {
                Button { showCamera = true } label: {
                    Image(systemName: "camera").font(.title3)
                }
                .disabled(!UIImagePickerController.isSourceTypeAvailable(.camera) || !chat.canAddPhotos || chat.isSending)
                .accessibilityLabel("Take a photo")

                PhotosPicker(selection: $pickerItems,
                             maxSelectionCount: max(1, PhotoEncoder.maxPhotos - chat.pendingPhotos.count),
                             matching: .images) {
                    Image(systemName: "photo.on.rectangle").font(.title3)
                }
                .disabled(!chat.canAddPhotos || chat.isSending)
                .accessibilityLabel("Choose photos (\(chat.pendingPhotos.count) of \(PhotoEncoder.maxPhotos))")

                TextField("Message", text: $text, axis: .vertical)
                    .lineLimit(1...5)
                    .textFieldStyle(.roundedBorder)
                    .focused($focused)
                    .onSubmit(send)

                Button(action: send) {
                    Image(systemName: "arrow.up.circle.fill").font(.title2)
                }
                .disabled(chat.isSending || (text.trimmingCharacters(in: .whitespaces).isEmpty && chat.pendingPhotos.isEmpty))
                .accessibilityLabel("Send")
            }
        }
        .padding(.horizontal)
        .padding(.vertical, 8)
    }

    private func send() {
        let message = text
        text = ""
        Task { await chat.send(message) }
    }
}

struct MessageBubble: View {
    let line: ChatLine

    var body: some View {
        let mine = line.role == .user
        HStack {
            if mine { Spacer(minLength: 40) }
            VStack(alignment: mine ? .trailing : .leading, spacing: 6) {
                if !line.photos.isEmpty {
                    HStack {
                        ForEach(Array(line.photos.enumerated()), id: \.offset) { _, jpeg in Thumbnail(jpeg: jpeg, size: 72) }
                    }
                }
                if !line.text.isEmpty {
                    Text(line.text)
                        .textSelection(.enabled)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 8)
                        .background(mine ? Color.accentColor.opacity(0.18) : Color.secondary.opacity(0.12),
                                    in: RoundedRectangle(cornerRadius: 14))
                        .opacity(line.pending ? 0.6 : 1)
                }
                if line.voice {
                    Label("voice", systemImage: "waveform").font(.caption2).foregroundStyle(.secondary)
                }
            }
            if !mine { Spacer(minLength: 40) }
        }
    }
}

struct Thumbnail: View {
    let jpeg: Data
    let size: CGFloat

    var body: some View {
        if let image = UIImage(data: jpeg) {
            Image(uiImage: image)
                .resizable()
                .scaledToFill()
                .frame(width: size, height: size)
                .clipShape(RoundedRectangle(cornerRadius: 8))
                .accessibilityLabel("Photo")
        }
    }
}

struct VoiceBar: View {
    @Bindable var voice: VoiceSession
    let start: () -> Void

    var body: some View {
        VStack(spacing: 6) {
            switch voice.phase {
            case .idle:
                Button(action: start) {
                    Label("Start voice chat", systemImage: "mic.fill").frame(maxWidth: .infinity)
                }
                .buttonStyle(.bordered)
            case .connecting, .live:
                HStack {
                    Image(systemName: voice.speaking ? "speaker.wave.2.fill" : "waveform")
                        .symbolEffect(.variableColor.iterative, isActive: voice.phase == .live && !voice.muted)
                    Text(voice.stateText).font(.callout)
                    Spacer()
                    Button(voice.muted ? "Unmute" : "Mute") { voice.muted.toggle() }
                        .buttonStyle(.bordered)
                        .disabled(voice.phase != .live)
                    Button("End", role: .destructive) { voice.stop(note: "Voice chat ended.") }
                        .buttonStyle(.borderedProminent)
                }
                Toggle("Let me talk over the assistant", isOn: $voice.bargeIn)
                    .font(.caption)
            }
            if !voice.note.isEmpty {
                Text(voice.note).font(.caption).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .padding(.horizontal)
        .padding(.top, 8)
    }
}
