package dev.omakase.plus.android.core

/** What this device is, as the server knows it. */
enum class DeviceKind(val wire: String) {
    Tv("android-tv"),
    Phone("android-phone"),
}

/** Why a request did not work, reduced to what a person can act on. */
enum class Failure {
    /** No connection, no answer in time, or the server is restarting (502, 503, 504). */
    Unreachable,

    /** The server's certificate is not trusted on this device. */
    Certificate,

    /** 401: the code or the sign-in no longer works. */
    Unauthorized,

    /** 404: app sign-in is off, or this is not the address the server expects. */
    NotOffered,

    /** 422 when asking for a code: the server does not know Android devices yet. */
    ServerTooOld,

    /** 429. */
    Busy,

    /** Anything else, including redirects and answers that do not fit. */
    BadAnswer,
}

/** [detail] is the server's own sentence, for later screens. It never holds a token. */
class ApiException(val failure: Failure, val detail: String? = null) : Exception(failure.name)

/** One look at whether the code has been approved. */
sealed interface DeviceCheck {
    data object Pending : DeviceCheck

    data object Approved : DeviceCheck

    /** Nothing was learned; ask again. */
    data object Unreachable : DeviceCheck

    /** The server no longer accepts this code. */
    data object Refused : DeviceCheck

    data class Failed(val failure: Failure) : DeviceCheck
}

/** The requests of this first step. All but [checkDevice] throw [ApiException]. */
interface LibraryApi {
    suspend fun beginPairing(kind: DeviceKind): DeviceBegin

    suspend fun checkDevice(token: String, timeoutMillis: Long): DeviceCheck

    suspend fun profile(token: String): Profile

    /** Gives the link, or the unfinished code, back to the server. */
    suspend fun unlink(token: String)
}
