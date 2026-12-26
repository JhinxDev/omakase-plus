import QualificationCore
import SafariServices
import SwiftUI

struct PhoneTrackSheet: View {
    @Bindable var store: PhoneSessionStore
    let client: LiveLibraryClient
    let kind: String
    let mediaID: Int?
    let imdbID: String?
    let title: String
    let episodeTotal: Int?
    /// The library's record as it is now, which can be newer than what the screen holds.
    let lookUp: @Sendable () async throws -> LiveLibraryEntry?
    let allowDismiss: Bool
    let onSaved: (LiveTrackResult) -> Void

    @Environment(\.dismiss) private var dismiss
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var draft: LiveTrackDraft
    /// The values the sheet opened with, to tell what the person changed.
    @State private var opened: LiveTrackDraft
    @State private var checking = true
    @State private var saving = false
    @State private var errorMessage: String?
    @State private var savedCount = 0

    init(
        store: PhoneSessionStore,
        client: LiveLibraryClient,
        kind: String,
        mediaID: Int?,
        imdbID: String? = nil,
        title: String,
        initialStatus: String? = nil,
        initialProgress: Int? = nil,
        episodeTotal: Int? = nil,
        initialRating: Double? = nil,
        lookUp: @escaping @Sendable () async throws -> LiveLibraryEntry?,
        allowDismiss: Bool = true,
        onSaved: @escaping (LiveTrackResult) -> Void
    ) {
        self.store = store
        self.client = client
        self.kind = kind
        self.mediaID = mediaID
        self.imdbID = imdbID
        self.title = title
        self.episodeTotal = episodeTotal
        self.lookUp = lookUp
        self.allowDismiss = allowDismiss
        self.onSaved = onSaved

        let start = LiveTrackDraft(
            kind: kind,
            state: LiveWatchState(watchStatus: initialStatus, progress: initialProgress),
            rating: initialRating
        )
        _draft = State(initialValue: start)
        _opened = State(initialValue: start)
    }

    private var blocker: String? { draft.blocker(kind: kind, episodeTotal: episodeTotal) }

    private var statusChoice: Binding<LiveTrackStatus?> {
        Binding(get: { draft.status }, set: { draft.choose($0, episodeTotal: episodeTotal) })
    }

    private var episodeCount: Binding<Int> {
        Binding(get: { draft.progress ?? 0 }, set: { draft.progress = $0 })
    }

    private var episodeLabel: String {
        let count = draft.progress.map(String.init) ?? "not set"
        if let episodeTotal { return "Episodes watched: \(count) / \(episodeTotal)" }
        return "Episodes watched: \(count)"
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Picker("Watch status", selection: statusChoice) {
                        if draft.status == nil {
                            Text("Choose…").tag(LiveTrackStatus?.none)
                        }
                        ForEach(LiveTrackStatus.options(for: kind)) { option in
                            Text(option.label).tag(Optional(option))
                        }
                    }

                    // The server keeps an episode count for anime only.
                    if kind == "anime" {
                        VStack(alignment: .leading, spacing: 8) {
                            Stepper(value: episodeCount, in: 0...(episodeTotal ?? 9999)) {
                                Text(episodeLabel)
                                    .contentTransition(.numericText())
                                    .animation(reduceMotion ? nil : .spring(duration: 0.22, bounce: 0.0), value: draft.progress)
                            }
                            if let episodeTotal, draft.progress != episodeTotal {
                                Button("Mark all \(episodeTotal) watched") { draft.progress = episodeTotal }
                                    .font(.caption.weight(.semibold))
                                    .buttonStyle(.bordered)
                                    .tint(Color.appAccent)
                            }
                        }
                    }
                } header: {
                    Text(kind == "anime" ? "Omakase & AniList" : "Watch history")
                } footer: {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(
                            kind == "anime"
                                ? "Updates your Omakase history and syncs directly to AniList when connected."
                                : "Saves directly to your Omakase watchlist and watch history."
                        )
                        if !checking, let blocker {
                            Text(blocker)
                        }
                    }
                }

                Section("Rating") {
                    Toggle("Include rating", isOn: $draft.hasRating)
                        .tint(Color.appAccent)
                    if draft.hasRating {
                        HStack {
                            Text(String(format: "%.1f / 10", draft.rating))
                                .font(.headline.monospacedDigit())
                                .contentTransition(.numericText())
                                .animation(reduceMotion ? nil : .spring(duration: 0.22, bounce: 0.0), value: draft.rating)
                                .foregroundStyle(Color.appAccent)
                            Spacer()
                            Stepper("", value: $draft.rating, in: 1.0...10.0, step: 0.5)
                                .labelsHidden()
                        }
                    }
                }

                if allowDismiss {
                    Section {
                        Button(role: .destructive) {
                            Task { await submit(statusOverride: .notForMe) }
                        } label: {
                            Label("Not for me (hide from For You)", systemImage: "eye.slash")
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        .disabled(saving)
                    }
                }

                if let errorMessage {
                    Section {
                        Text(errorMessage)
                            .foregroundStyle(Color.appWarning)
                            .font(.subheadline)
                    }
                }
            }
            .scrollContentBackground(.hidden)
            .background(Color.appBackground.ignoresSafeArea())
            .foregroundStyle(Color.appText)
            .navigationTitle("Track & rate")
            .toolbarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                        .disabled(saving)
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(saving ? "Saving…" : "Save") {
                        Task { await submit(statusOverride: nil) }
                    }
                    .disabled(saving || checking || blocker != nil)
                    .fontWeight(.semibold)
                }
            }
        }
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
        // A swipe must not throw away what was entered; Cancel and Save still close the sheet.
        .interactiveDismissDisabled(saving || draft != opened)
        .sensoryFeedback(.success, trigger: savedCount)
        .task {
            if let current = try? await lookUp() {
                let before = opened
                let fresh = LiveTrackDraft(kind: kind, state: LiveWatchState(current), rating: current.rating)
                draft.refresh(from: fresh, opened: before)
                opened.refresh(from: fresh, opened: before)
            }
            checking = false
        }
    }

    private func submit(statusOverride: LiveTrackStatus?) async {
        guard let targetStatus = statusOverride ?? draft.status else { return }
        saving = true
        errorMessage = nil
        defer { saving = false }
        do {
            let result = try await client.trackTitle(
                kind: kind,
                mediaID: mediaID,
                imdbID: imdbID,
                title: title,
                status: targetStatus.rawValue,
                progress: (kind == "anime" && targetStatus != .notForMe) ? draft.progress : nil,
                episodeTotal: (kind == "anime" && targetStatus != .notForMe) ? episodeTotal : nil,
                score: targetStatus != .notForMe ? draft.score : nil
            )
            savedCount += 1
            onSaved(result)
            dismiss()
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
            dismiss()
        } catch {
            errorMessage = "Could not save tracking update."
        }
    }
}

struct PhoneSafariView: UIViewControllerRepresentable {
    let url: URL

    func makeUIViewController(context: Context) -> SFSafariViewController {
        let controller = SFSafariViewController(url: url)
        controller.preferredBarTintColor = UIColor(Color.appBackground)
        controller.preferredControlTintColor = UIColor(Color.appAccent)
        return controller
    }

    func updateUIViewController(_ uiViewController: SFSafariViewController, context: Context) {}
}
