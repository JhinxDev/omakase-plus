package dev.omakase.plus.android.core

import kotlinx.coroutines.delay

object PairingRules {
    const val POLL_MILLIS = 5_000L
    const val CHECK_TIMEOUT_MILLIS = 8_000L
}

/** Time for countdowns: milliseconds from any fixed start, never jumping back. Tests move it by hand. */
fun interface MonotonicClock {
    fun millis(): Long
}

/** A code on screen. [deadline] is on the [MonotonicClock] that made it. */
class PairingChallenge(val code: String, val deviceToken: String, val deadline: Long)

sealed interface PairingState {
    /** [offline]: the last check did not reach the server. The same code stays valid. */
    data class Waiting(val offline: Boolean = false) : PairingState

    data object Approved : PairingState

    data object Expired : PairingState

    data class Failed(val failure: Failure) : PairingState
}

object PairingMachine {
    /** The state after one check. */
    fun next(state: PairingState, check: DeviceCheck, now: Long, deadline: Long): PairingState {
        if (state !is PairingState.Waiting) return state
        fun waiting(offline: Boolean) =
            if (now >= deadline) PairingState.Expired else PairingState.Waiting(offline)
        return when (check) {
            // An approval that arrives just after the deadline still counts: the server decided.
            DeviceCheck.Approved -> PairingState.Approved
            DeviceCheck.Refused -> PairingState.Expired
            is DeviceCheck.Failed -> PairingState.Failed(check.failure)
            DeviceCheck.Pending -> waiting(offline = false)
            DeviceCheck.Unreachable -> waiting(offline = true)
        }
    }
}

/**
 * Asks every few seconds until the code is approved, refused or out of time. When the time is up it
 * asks once more: the approval may have come in the last seconds, or while the phone had the app asleep.
 */
suspend fun awaitApproval(
    api: LibraryApi,
    challenge: PairingChallenge,
    clock: MonotonicClock,
    onWaiting: (offline: Boolean) -> Unit = {},
): PairingState {
    var state: PairingState = PairingState.Waiting()
    while (state is PairingState.Waiting) {
        val remaining = challenge.deadline - clock.millis()
        val limit = PairingRules.CHECK_TIMEOUT_MILLIS
        val check = api.checkDevice(challenge.deviceToken, if (remaining > 0) minOf(remaining, limit) else limit)
        state = PairingMachine.next(state, check, clock.millis(), challenge.deadline)
        if (state is PairingState.Waiting) {
            onWaiting(state.offline)
            delay((challenge.deadline - clock.millis()).coerceIn(0, PairingRules.POLL_MILLIS))
        }
    }
    return state
}
