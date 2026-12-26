package dev.omakase.plus.android.core

import kotlinx.coroutines.CompletableDeferred

val FAKE_TOKEN = "t".repeat(43)

class FakeApi : LibraryApi {
    var begin: suspend () -> DeviceBegin = { DeviceBegin(FAKE_TOKEN, "ABCD-2345", 300) }

    /** Answers to the next checks, in order; after them every check says pending. */
    val checks = ArrayDeque<DeviceCheck>()
    val timeouts = mutableListOf<Long>()
    var profile: suspend () -> Profile = { Profile("1", "Sample viewer", false) }
    var unlinkFails = false
    var unlinkGate: CompletableDeferred<Unit>? = null
    val kinds = mutableListOf<DeviceKind>()
    val unlinked = mutableListOf<String>()

    override suspend fun beginPairing(kind: DeviceKind): DeviceBegin {
        kinds += kind
        return begin()
    }

    override suspend fun checkDevice(token: String, timeoutMillis: Long): DeviceCheck {
        timeouts += timeoutMillis
        return checks.removeFirstOrNull() ?: DeviceCheck.Pending
    }

    override suspend fun profile(token: String): Profile = profile.invoke()

    override suspend fun unlink(token: String) {
        unlinkGate?.await()
        unlinked += token
        if (unlinkFails) throw ApiException(Failure.Unreachable)
    }
}

class FakeStore(var saved: SavedSession = SavedSession()) : SessionStore {
    var failRead = false
    var failSave = false

    override suspend fun read(): SavedSession {
        check(!failRead) { "unreadable" }
        return saved
    }

    override suspend fun saveAddress(address: String) {
        saved = saved.copy(address = address)
    }

    override suspend fun saveLink(link: DeviceLink) {
        check(!failSave) { "unwritable" }
        saved = saved.copy(link = link)
    }

    override suspend fun clearLink() {
        saved = saved.copy(link = null)
    }
}
