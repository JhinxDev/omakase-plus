package dev.omakase.plus.android.core

import kotlin.coroutines.cancellation.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** The saved sign-in: which server, and the secret it accepts from this device. */
data class DeviceLink(val address: String, val token: String) {
    // Never print the token.
    override fun toString(): String = "DeviceLink(address=$address)"
}

data class SavedSession(val address: String? = null, val link: DeviceLink? = null)

/** Kept by the app. The token must be encrypted and stay out of backups. Every call may throw. */
interface SessionStore {
    suspend fun read(): SavedSession

    suspend fun saveAddress(address: String)

    suspend fun saveLink(link: DeviceLink)

    suspend fun clearLink()
}

/** Something to tell the person. The app turns it into words. */
sealed interface Notice {
    data object InvalidAddress : Notice

    data class NoCode(val failure: Failure) : Notice

    data object CodeExpired : Notice

    data class LinkingFailed(val failure: Failure) : Notice

    data object SaveFailed : Notice

    /** The server ended the sign-in: it ran out, or someone removed the device. */
    data object LinkEnded : Notice

    /** Signed out here, but the server did not answer. */
    data object SignOutUnconfirmed : Notice
}

/** What is on screen. No state holds the token. */
sealed interface SessionState {
    /** Reading the saved sign-in. */
    data object Restoring : SessionState

    data object RestoreFailed : SessionState

    /** Entering the server address. */
    data class Address(val address: String, val connecting: Boolean = false, val notice: Notice? = null) : SessionState

    /** A code is shown and the app asks the server every few seconds. */
    data class Code(val address: String, val code: String, val approvalUrl: String, val offline: Boolean = false) :
        SessionState

    /** The code cannot be used any more. The next step is a new one. */
    data class CodeEnded(val address: String, val notice: Notice) : SessionState

    /** Approved; the sign-in is being saved. There is no way back from here. */
    data class Saving(val address: String) : SessionState

    /** [profile] is null until the server has answered once. */
    data class SignedIn(
        val address: String,
        val profile: Profile? = null,
        val checking: Boolean = true,
        val problem: Failure? = null,
        val signingOut: Boolean = false,
    ) : SessionState
}

/** What the screens can ask for. An action that does not fit the current state does nothing. */
interface SessionActions {
    fun restore()

    fun connect(address: String)

    fun cancelPairing()

    fun newCode()

    fun changeAddress()

    fun refresh()

    fun signOut()

    /** Drops a saved sign-in that cannot be read. */
    fun forgetSignIn()
}

/**
 * The whole first step of the app. Call it from one thread; [scope] must run on that thread too.
 */
class SessionController(
    private val scope: CoroutineScope,
    private val store: SessionStore,
    private val apiFor: (ServerAddress) -> LibraryApi,
    private val kind: DeviceKind,
    private val clock: MonotonicClock,
) : SessionActions {
    private val mutableState = MutableStateFlow<SessionState>(SessionState.Restoring)
    val state: StateFlow<SessionState> = mutableState.asStateFlow()

    private var job: Job? = null
    private var signedIn: Pair<ServerAddress, DeviceLink>? = null

    private var current: SessionState
        get() = mutableState.value
        set(value) {
            mutableState.value = value
        }

    override fun restore() {
        current = SessionState.Restoring
        start { restoreSaved() }
    }

    override fun connect(address: String) {
        val now = current
        if (now !is SessionState.CodeEnded && !(now is SessionState.Address && !now.connecting)) return
        val server = ServerAddress.parse(address)
        if (server == null) {
            current = SessionState.Address(address, notice = Notice.InvalidAddress)
            return
        }
        current = SessionState.Address(server.origin, connecting = true)
        start { pair(server) }
    }

    override fun cancelPairing() {
        val now = current
        val address = when {
            now is SessionState.Code -> now.address
            now is SessionState.Address && now.connecting -> now.address
            else -> return
        }
        job?.cancel()
        current = SessionState.Address(address)
    }

    override fun newCode() {
        (current as? SessionState.CodeEnded)?.let { connect(it.address) }
    }

    override fun changeAddress() {
        (current as? SessionState.CodeEnded)?.let { current = SessionState.Address(it.address) }
    }

    override fun refresh() {
        val now = current as? SessionState.SignedIn ?: return
        if (now.checking || now.signingOut) return
        val (server, link) = signedIn ?: return
        current = now.copy(checking = true)
        start { loadProfile(server, link, now.profile) }
    }

    override fun signOut() {
        val now = current as? SessionState.SignedIn ?: return
        if (now.signingOut) return
        val (server, link) = signedIn ?: return
        current = now.copy(checking = false, problem = null, signingOut = true)
        start {
            // Finishes even when the app is closed meanwhile; else the next start would be signed in again.
            val confirmed = withContext(NonCancellable) {
                surrender(apiFor(server), link.token).also { forget() }
            }
            current = SessionState.Address(
                server.origin,
                notice = if (confirmed) null else Notice.SignOutUnconfirmed,
            )
        }
    }

    override fun forgetSignIn() {
        if (current != SessionState.RestoreFailed) return
        current = SessionState.Restoring
        start {
            forget()
            restoreSaved()
        }
    }

    private fun start(block: suspend () -> Unit) {
        job?.cancel()
        job = scope.launch { block() }
    }

    private suspend fun restoreSaved() {
        val saved = attempt { store.read() }
        if (saved == null) {
            current = SessionState.RestoreFailed
            return
        }
        val link = saved.link
        val server = link?.let { ServerAddress.parse(it.address) }
        if (link == null || server == null || !link.token.isDeviceToken()) {
            if (link != null) forget()
            current = SessionState.Address(saved.address ?: ServerAddress.PREFIX)
            return
        }
        signedIn = server to link
        loadProfile(server, link, known = null)
    }

    private suspend fun pair(server: ServerAddress) {
        val api = apiFor(server)
        attempt { store.saveAddress(server.origin) }
        // Set while the server holds a code that nobody is going to finish.
        var abandoned: String? = null
        try {
            val begin = try {
                api.beginPairing(kind)
            } catch (error: ApiException) {
                current = SessionState.Address(server.origin, notice = Notice.NoCode(error.failure))
                return
            }
            abandoned = begin.deviceToken
            val deadline = clock.millis() + begin.expiresIn * 1_000L
            val challenge = PairingChallenge(begin.userCode, begin.deviceToken, deadline)
            val show = { offline: Boolean ->
                current = SessionState.Code(server.origin, challenge.code, server.approvalUrl(challenge.code), offline)
            }
            show(false)
            when (val end = awaitApproval(api, challenge, clock, show)) {
                PairingState.Approved -> {
                    abandoned = null
                    keep(api, server, DeviceLink(server.origin, challenge.deviceToken))
                }
                // Given back below as well: the last answer may not have reached the app.
                PairingState.Expired ->
                    current = SessionState.CodeEnded(server.origin, Notice.CodeExpired)
                is PairingState.Failed ->
                    current = SessionState.CodeEnded(server.origin, Notice.LinkingFailed(end.failure))
                is PairingState.Waiting -> error("awaitApproval returned while still waiting")
            }
        } finally {
            abandoned?.let { token -> withContext(NonCancellable) { surrender(api, token) } }
        }
    }

    private suspend fun keep(api: LibraryApi, server: ServerAddress, link: DeviceLink) {
        current = SessionState.Saving(server.origin)
        val saved = withContext(NonCancellable) {
            val written = attempt { store.saveLink(link) } != null
            // A link nobody can use again must not stay on the server.
            if (!written) surrender(api, link.token)
            written
        }
        if (!saved) {
            current = SessionState.CodeEnded(server.origin, Notice.SaveFailed)
            return
        }
        signedIn = server to link
        loadProfile(server, link, known = null)
    }

    /**
     * Shows who is signed in. One 401 is not proof that the link is gone (a server restarting,
     * say), so the sign-in is only removed when the profile is refused twice and the device check
     * refuses it too. The same rule as the Apple apps. Any other failure keeps the sign-in.
     */
    private suspend fun loadProfile(server: ServerAddress, link: DeviceLink, known: Profile?) {
        current = SessionState.SignedIn(server.origin, known, checking = true)
        val api = apiFor(server)
        var problem = try {
            current = SessionState.SignedIn(server.origin, api.profile(link.token), checking = false)
            return
        } catch (error: ApiException) {
            error.failure
        }
        if (problem == Failure.Unauthorized) {
            problem = try {
                current = SessionState.SignedIn(server.origin, api.profile(link.token), checking = false)
                return
            } catch (error: ApiException) {
                error.failure
            }
        }
        if (problem == Failure.Unauthorized) {
            problem = when (val check = api.checkDevice(link.token, PairingRules.CHECK_TIMEOUT_MILLIS)) {
                DeviceCheck.Refused -> {
                    forget()
                    current = SessionState.Address(server.origin, notice = Notice.LinkEnded)
                    return
                }
                DeviceCheck.Unreachable -> Failure.Unreachable
                is DeviceCheck.Failed -> check.failure
                // The server still knows the device but will not show the profile.
                DeviceCheck.Approved, DeviceCheck.Pending -> Failure.BadAnswer
            }
        }
        current = SessionState.SignedIn(server.origin, known, checking = false, problem = problem)
    }

    private suspend fun forget() {
        signedIn = null
        attempt { store.clearLink() }
    }

    /** False when the server did not confirm it. */
    private suspend fun surrender(api: LibraryApi, token: String): Boolean =
        attempt { api.unlink(token) } != null

    /** Null when the block failed. Cancelling still cancels. */
    private suspend fun <T : Any> attempt(block: suspend () -> T): T? =
        try {
            block()
        } catch (error: CancellationException) {
            throw error
        } catch (_: Exception) {
            null
        }
}
