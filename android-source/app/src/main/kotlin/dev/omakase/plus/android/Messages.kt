package dev.omakase.plus.android

import androidx.annotation.StringRes
import androidx.compose.runtime.Composable
import androidx.compose.ui.res.stringResource
import dev.omakase.plus.android.core.Failure
import dev.omakase.plus.android.core.Notice
import dev.omakase.plus.android.core.SessionState

/** The sentence for the current state, when it has something to say. */
@Composable
fun messageFor(state: SessionState): String? = messageId(state)?.let { stringResource(it) }

@StringRes
internal fun messageId(state: SessionState): Int? = when (state) {
    is SessionState.Address -> state.notice?.let(::noticeId)
    is SessionState.CodeEnded -> noticeId(state.notice)
    is SessionState.SignedIn -> state.problem?.let(::problemId)
    SessionState.RestoreFailed -> R.string.problem_restore
    SessionState.Restoring, is SessionState.Code, is SessionState.Saving -> null
}

@StringRes
private fun noticeId(notice: Notice): Int = when (notice) {
    Notice.InvalidAddress -> R.string.notice_invalid_address
    Notice.CodeExpired -> R.string.notice_code_expired
    Notice.SaveFailed -> R.string.notice_save_failed
    Notice.LinkEnded -> R.string.notice_link_ended
    Notice.SignOutUnconfirmed -> R.string.notice_sign_out_unconfirmed
    is Notice.NoCode -> specificId(notice.failure) ?: R.string.notice_no_code
    is Notice.LinkingFailed -> specificId(notice.failure) ?: R.string.notice_linking_failed
}

/** Failures that have their own next step. */
@StringRes
private fun specificId(failure: Failure): Int? = when (failure) {
    Failure.Certificate -> R.string.notice_certificate
    Failure.NotOffered -> R.string.notice_not_offered
    Failure.ServerTooOld -> R.string.notice_server_too_old
    Failure.Busy -> R.string.notice_busy
    Failure.Unreachable, Failure.Unauthorized, Failure.BadAnswer -> null
}

/** Shown while signed in: the sign-in stays. */
@StringRes
private fun problemId(failure: Failure): Int = when (failure) {
    Failure.Unreachable -> R.string.problem_offline
    Failure.Certificate -> R.string.problem_certificate
    Failure.Unauthorized, Failure.NotOffered, Failure.ServerTooOld, Failure.Busy, Failure.BadAnswer ->
        R.string.problem_server
}
