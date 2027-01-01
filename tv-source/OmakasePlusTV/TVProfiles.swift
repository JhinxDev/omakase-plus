import QualificationCore
import Security
import SwiftUI

@MainActor
struct TVProfiles: View {
    let roster: LiveProfileRoster
    let active: LiveSavedProfile.ID?
    let busy: Bool
    let error: String?
    let choose: (LiveSavedProfile) -> Void
    let add: () -> Void
    let done: () -> Void

    @Environment(\.resetFocus) private var resetFocus
    @Namespace private var pickerScope
    @FocusState private var focus: Item?
    private enum Item: Hashable {
        case profile(LiveSavedProfile.ID), add, done
    }

    private var preferredFocus: Item {
        (active ?? roster.entries.first?.id).map(Item.profile) ?? .add
    }

    private var columns: Int { max(1, min(roster.entries.count, 5)) }
    private var showsServer: Bool { Set(roster.entries.map(\.serverAddress)).count > 1 }

    var body: some View {
        VStack(spacing: 64) {
            VStack(spacing: 30) {
                TVBrandMark(size: 64)
                Text("Who’s watching?")
                    .font(.title2.bold())
                    .accessibilityAddTraits(.isHeader)
                    .accessibilityIdentifier("profiles.heading")
            }
            LazyVGrid(columns: Array(repeating: GridItem(.fixed(260), spacing: 48, alignment: .top), count: columns),
                      spacing: 44) {
                ForEach(Array(roster.entries.enumerated()), id: \.element.id) { index, entry in
                    let current = entry.id == active
                    let name = entry.profile.name == "Profile" ? "Profile \(index + 1)" : entry.profile.name
                    Button { choose(entry) } label: {
                        profileTile(entry, name: name, current: current)
                    }
                    .buttonStyle(TVLibraryTileStyle(focused: focus == .profile(entry.id)))
                    .focused($focus, equals: .profile(entry.id))
                    .zIndex(focus == .profile(entry.id) ? 1 : 0)
                    .accessibilityLabel(name)
                    .accessibilityValue(showsServer ? entry.serverAddress : "")
                    .accessibilityAddTraits(current ? .isSelected : [])
                }
            }
            .frame(width: CGFloat(columns * 260 + (columns - 1) * 48))
            .focusSection()
            VStack(spacing: 24) {
                if let error {
                    Label(error, systemImage: "exclamationmark.circle")
                        .font(.body.weight(.medium)).foregroundStyle(Color.tvWarning)
                }
                HStack(spacing: 20) {
                    Button(action: add) { Label("Add profile", systemImage: "plus") }
                        .buttonStyle(TVActionStyle(focused: focus == .add, compact: true))
                        .focused($focus, equals: .add)
                        .disabled(roster.entries.count >= LiveProfileRoster.capacity)
                    if active != nil {
                        Button("Done", action: done)
                            .buttonStyle(TVActionStyle(focused: focus == .done, compact: true))
                            .focused($focus, equals: .done)
                    }
                }
                .focusSection()
                ProgressView().tint(Color.tvAccent)
                    .accessibilityLabel("Opening profile")
                    .opacity(busy ? 1 : 0)
                    .accessibilityHidden(!busy)
            }
        }
        .frame(width: TVLayout.screen.width, height: TVLayout.screen.height)
        .background(Color.tvBackground)
        .foregroundStyle(Color.tvText)
        .ignoresSafeArea()
        .disabled(busy)
        .focusScope(pickerScope)
        .defaultFocus($focus, preferredFocus)
        .task(id: busy) {
            guard !busy else { return }
            await Task.yield()
            guard !Task.isCancelled else { return }
            resetFocus(in: pickerScope)
            focus = preferredFocus
        }
        .onExitCommand { if !busy, active != nil { done() } }
    }

    private func profileTile(_ entry: LiveSavedProfile, name: String, current: Bool) -> some View {
        let focused = focus == .profile(entry.id)
        return VStack(spacing: 8) {
            TVProfileAvatar(entry: entry)
                .overlay { Circle().strokeBorder(focused ? Color.tvFocus : .clear, lineWidth: 5) }
                .shadow(color: focused ? .black.opacity(0.6) : .clear, radius: 24, y: 14)
                .padding(.bottom, 14)
            Text(name)
                .font(.headline.weight(.semibold))
                .lineLimit(1)
                .minimumScaleFactor(0.8)
                .foregroundStyle(focused || current ? Color.tvText : .tvMuted)
            if showsServer {
                Text(entry.serverAddress).font(.caption2).lineLimit(1).foregroundStyle(Color.tvDim)
            }
            if current {
                Text("Watching now").font(.caption.weight(.medium)).foregroundStyle(Color.tvAccent)
                    .accessibilityHidden(true)
            }
        }
        .frame(width: 260)
    }
}

private struct TVProfileAvatar: View {
    let entry: LiveSavedProfile
    @State private var image: UIImage?

    var body: some View {
        ZStack {
            Color.tvRaised
            if entry.profile.hasAvatar, let image {
                Image(uiImage: image).resizable().scaledToFill()
            } else {
                Image(systemName: "person.fill")
                    .font(.system(size: 84, weight: .medium))
                    .foregroundStyle(Color.tvAccent)
            }
        }
        .frame(width: 200, height: 200)
        .clipShape(Circle())
        .accessibilityHidden(true)
        .task(id: entry.expiresAt) {
            guard entry.profile.hasAvatar, let client = try? LiveLibraryClient.restore(entry.credential) else { return }
            let cacheKey = "profile-avatar:\(entry.profile.accountID):\(entry.expiresAt)"
            image = await TVArtworkCache.shared.load(key: cacheKey, maxPixelSize: 256) {
                try await client.profileAvatar()
            }
        }
    }
}

enum TVLibraryKeychain {
    enum Storage {
        case roster(LiveProfileRoster)
        case legacy(LiveLibraryClient.Credential)
    }

    struct Unavailable: Error {}

    private static let lookup: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "dev.omakase.plus.tv.library",
        kSecAttrAccount as String: "active",
    ]

    static func read() throws -> Storage {
        var query = lookup
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound { return .roster(LiveProfileRoster()) }
        guard status == errSecSuccess, let data = result as? Data else { throw Unavailable() }
        let decoder = JSONDecoder()
        if let roster = try? decoder.decode(LiveProfileRoster.self, from: data) {
            return .roster(roster)
        }
        return .legacy(try decoder.decode(LiveLibraryClient.Credential.self, from: data))
    }

    static func save(_ roster: LiveProfileRoster) throws {
        let data = try JSONEncoder().encode(roster)
        let value = [kSecValueData as String: data]
        var status = SecItemUpdate(lookup as CFDictionary, value as CFDictionary)
        if status == errSecItemNotFound {
            var item = lookup
            item[kSecValueData as String] = data
            item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
            status = SecItemAdd(item as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw Unavailable() }
    }
}
