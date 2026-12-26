package dev.omakase.plus.android.tv

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.graphics.painter.Painter
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Surface
import androidx.tv.material3.SurfaceDefaults
import androidx.tv.material3.Text
import androidx.tv.material3.darkColorScheme
import dev.omakase.plus.android.core.SessionActions
import dev.omakase.plus.android.core.SessionState

private val Colors = darkColorScheme(
    primary = Violet,
    onPrimary = Ink,
    background = Background,
    onBackground = Ink,
    surface = Surface2,
    onSurface = Ink,
    surfaceVariant = Raised,
    onSurfaceVariant = InkSoft,
    border = Line,
)

/** The TV screens of the first step. [message] is the sentence that belongs to [state], if any. */
@Composable
fun TvApp(state: SessionState, message: String?, actions: SessionActions, logo: Painter) {
    MaterialTheme(colorScheme = Colors) {
        Surface(
            modifier = Modifier.fillMaxSize(),
            shape = RectangleShape,
            colors = SurfaceDefaults.colors(containerColor = Background, contentColor = Ink),
        ) {
            // The safe area: TVs may cut off the edges.
            Box(
                modifier = Modifier.fillMaxSize().padding(horizontal = 48.dp, vertical = 27.dp),
                contentAlignment = Alignment.Center,
            ) {
                when (state) {
                    SessionState.Restoring -> Text(stringResource(R.string.tv_opening), style = Body)
                    SessionState.RestoreFailed -> RestoreFailedScreen(message, actions)
                    is SessionState.Address ->
                        if (state.connecting) {
                            ConnectingScreen(state.address, actions)
                        } else {
                            AddressScreen(state, message, actions, logo)
                        }
                    is SessionState.Code -> CodeScreen(state, actions)
                    is SessionState.CodeEnded -> CodeEndedScreen(message, actions)
                    is SessionState.Saving -> Text(stringResource(R.string.tv_saving), style = Body)
                    is SessionState.SignedIn -> SignedInScreen(state, message, actions, logo)
                }
            }
        }
    }
}

/** A centred column that scrolls when large text needs more room. */
@Composable
internal fun Page(content: @Composable () -> Unit) {
    Column(
        modifier = Modifier.widthIn(max = 640.dp).verticalScroll(rememberScrollState()).padding(8.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        content()
    }
}

/** Focuses the element that gets the returned requester, again whenever [key] changes. */
@Composable
internal fun rememberInitialFocus(key: Any? = Unit): FocusRequester {
    val focus = remember { FocusRequester() }
    LaunchedEffect(key) { focus.requestFocus() }
    return focus
}

@Composable
private fun ConnectingScreen(address: String, actions: SessionActions) {
    val focus = rememberInitialFocus()
    BackHandler { actions.cancelPairing() }
    Page {
        Text(stringResource(R.string.tv_getting_code), style = Title)
        Text(address, style = Quiet)
        ActionButton(stringResource(R.string.tv_cancel), actions::cancelPairing, Modifier.focusRequester(focus))
    }
}

@Composable
private fun CodeEndedScreen(message: String?, actions: SessionActions) {
    val focus = rememberInitialFocus()
    BackHandler { actions.changeAddress() }
    Page {
        if (message != null) Text(message, style = Body.copy(color = Warn))
        Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
            ActionButton(
                stringResource(R.string.tv_new_code),
                actions::newCode,
                Modifier.focusRequester(focus),
                primary = true,
            )
            ActionButton(stringResource(R.string.tv_change_server), actions::changeAddress)
        }
    }
}

@Composable
private fun RestoreFailedScreen(message: String?, actions: SessionActions) {
    val focus = rememberInitialFocus()
    Page {
        if (message != null) Text(message, style = Body.copy(color = Warn))
        Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
            ActionButton(
                stringResource(R.string.tv_try_again),
                actions::restore,
                Modifier.focusRequester(focus),
                primary = true,
            )
            ActionButton(stringResource(R.string.tv_forget), actions::forgetSignIn)
        }
    }
}

@Composable
private fun SignedInScreen(state: SessionState.SignedIn, message: String?, actions: SessionActions, logo: Painter) {
    var confirming by rememberSaveable { mutableStateOf(false) }
    Page {
        if (state.signingOut) {
            Text(stringResource(R.string.tv_signing_out), style = Body)
            return@Page
        }
        Image(logo, contentDescription = null, modifier = Modifier.size(56.dp))
        Text(stringResource(R.string.tv_signed_in), style = Quiet)
        state.profile?.let { Text(it.name, style = Title) }
        Text(state.address.removePrefix("https://"), style = Quiet)
        if (state.checking) Text(stringResource(R.string.tv_loading_profile), style = Quiet)
        if (message != null) Text(message, style = Body.copy(color = Warn))
        Text(stringResource(R.string.tv_library_later), style = Body)

        // Cancel gets the focus, so a second press of OK does not sign out by accident.
        val focus = rememberInitialFocus(confirming)
        if (confirming) {
            BackHandler { confirming = false }
            Text(stringResource(R.string.tv_sign_out_question), style = Body.copy(color = Ink))
            Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                ActionButton(stringResource(R.string.tv_cancel), { confirming = false }, Modifier.focusRequester(focus))
                ActionButton(
                    stringResource(R.string.tv_sign_out),
                    {
                        confirming = false
                        actions.signOut()
                    },
                    primary = true,
                )
            }
        } else {
            Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                if (state.problem != null) {
                    ActionButton(stringResource(R.string.tv_try_again), actions::refresh, primary = true)
                }
                ActionButton(stringResource(R.string.tv_sign_out), { confirming = true }, Modifier.focusRequester(focus))
            }
        }
    }
}
