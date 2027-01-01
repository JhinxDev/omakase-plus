import QualificationCore
import SwiftUI

/// Reorder, hide and restore Home shelves. The layout is stored per profile on the
/// server, so the same order shows on the web and on Apple TV.
struct PhoneHomeEditor: View {
    struct EditableRow: Identifiable, Equatable {
        let id: String
        let label: String
        var hidden: Bool
    }

    @Bindable var store: PhoneSessionStore
    let client: LiveLibraryClient
    let onSaved: () async -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var rows: [EditableRow]
    @State private var spotlightDomain: String
    @State private var saving = false
    @State private var errorText: String?

    init(
        store: PhoneSessionStore,
        client: LiveLibraryClient,
        rows: [PhoneHomeProjection.Layout.Row],
        spotlightDomain: String? = nil,
        onSaved: @escaping () async -> Void
    ) {
        self.store = store
        self.client = client
        self.onSaved = onSaved
        _rows = State(initialValue: rows.map { EditableRow(id: $0.id, label: $0.label, hidden: $0.hidden) })
        _spotlightDomain = State(initialValue: spotlightDomain == "movies" ? "movie" : (spotlightDomain ?? "auto"))
    }

    private var visibleCount: Int { rows.filter { !$0.hidden }.count }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Picker("Spotlight focus", selection: $spotlightDomain) {
                        Text("Auto").tag("auto")
                        Text("Anime").tag("anime")
                        Text("Movies").tag("movie")
                        Text("TV Shows").tag("tv")
                    }
                    .pickerStyle(.segmented)
                } header: {
                    PhoneListHeading("Default spotlight")
                }
                .listRowBackground(Color.clear)
                .listRowSeparator(.hidden)

                Section {
                    ForEach($rows) { $row in
                        HStack(spacing: 4) {
                            Text(row.label)
                                .foregroundStyle(row.hidden ? Color.appDim : Color.appText)
                                .strikethrough(row.hidden, color: Color.appDim)
                            Spacer(minLength: 0)
                            Button {
                                row.hidden.toggle()
                            } label: {
                                Image(systemName: row.hidden ? "eye.slash" : "eye")
                                    .foregroundStyle(row.hidden ? Color.appDim : Color.appAccent)
                                    .frame(width: 44, height: 44)
                                    .contentShape(Rectangle())
                            }
                            .buttonStyle(.borderless)
                            .accessibilityLabel(row.hidden ? "Show \(row.label)" : "Hide \(row.label)")
                            .accessibilityIdentifier("phone.home.editor.toggle.\(row.id)")
                        }
                        .listRowInsets(EdgeInsets(top: 0, leading: 16, bottom: 0, trailing: 16))
                        .listRowBackground(Color.clear)
                        .listRowSeparatorTint(Color.appKeyline)
                    }
                    .onMove { rows.move(fromOffsets: $0, toOffset: $1) }

                    // A row rather than a list footer, which gets its own grey band.
                    Text(footerText)
                        .font(.footnote)
                        .foregroundStyle(errorText == nil ? Color.appDim : Color.appWarning)
                        .listRowBackground(Color.clear)
                        .listRowSeparator(.hidden)
                } header: {
                    PhoneListHeading("Shelves")
                }
                .listSectionSeparator(.hidden)

                Section {
                    Button(role: .destructive) {
                        Task { await reset() }
                    } label: {
                        Text("Reset to default layout")
                            .foregroundStyle(Color.appBad)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .disabled(saving)
                }
                .listRowBackground(Color.clear)
                .listRowSeparatorTint(Color.appKeyline)
                .listSectionSeparator(.hidden)
            }
            .listStyle(.grouped)
            .environment(\.editMode, .constant(.active))
            .scrollContentBackground(.hidden)
            .background(Color.appBackground.ignoresSafeArea())
            .foregroundStyle(Color.appText)
            .scrollIndicators(.hidden)
            .navigationTitle("Edit Home")
            .toolbarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                        .tint(Color.appText)
                        .disabled(saving)
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button {
                        Task { await save() }
                    } label: {
                        if saving { ProgressView() } else { Text("Done").bold() }
                    }
                    .disabled(saving || visibleCount == 0)
                    .phoneConfirmTint()
                    .accessibilityIdentifier("phone.home.editor.done")
                }
            }
        }
        .interactiveDismissDisabled(saving)
        .presentationBackground(Color.appBackground)
    }

    private var footerText: String {
        if let errorText { return errorText }
        if visibleCount == 0 { return "Keep at least one shelf visible." }
        return "Drag to reorder. Tap the eye to hide or show a shelf. Changes sync to the web and Apple TV."
    }

    private func save() async {
        saving = true
        errorText = nil
        defer { saving = false }
        do {
            try await client.saveHomeLayout(
                rows: rows.map { ($0.id, $0.hidden) },
                spotlightDomain: spotlightDomain
            )
            await onSaved()
            dismiss()
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
            dismiss()
        } catch {
            errorText = "Couldn't save your Home layout. Check your connection and try again."
        }
    }

    private func reset() async {
        saving = true
        errorText = nil
        defer { saving = false }
        do {
            try await client.editHome(action: "reset")
            await onSaved()
            dismiss()
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
            dismiss()
        } catch {
            errorText = "Couldn't reset Home. Check your connection and try again."
        }
    }
}
