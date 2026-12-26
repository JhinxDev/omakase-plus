package dev.omakase.plus.android.phone

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.input.TextFieldLineLimits
import androidx.compose.foundation.text.input.rememberTextFieldState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.painter.Painter
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.omakase.plus.android.core.Design
import dev.omakase.plus.android.core.SessionActions
import dev.omakase.plus.android.core.SessionState

private val Ink = Color(Design.TEXT)
private val InkSoft = Color(Design.TEXT_SOFT)
private val InkQuiet = Color(Design.TEXT_QUIET)
private val Warn = Color(Design.WARN)

private val Colors = darkColorScheme(
    primary = Color(Design.VIOLET),
    onPrimary = Color(Design.ON_VIOLET),
    background = Color(Design.BACKGROUND),
    onBackground = Ink,
    surface = Color(Design.BACKGROUND),
    onSurface = Ink,
    onSurfaceVariant = InkSoft,
    surfaceContainerHigh = Color(Design.RAISED),
    outline = InkQuiet,
    outlineVariant = Color(Design.LINE),
    secondary = Color(Design.LILAC),
)

private val Title = TextStyle(fontSize = Design.TYPE_2XL.sp, lineHeight = 30.sp, fontWeight = FontWeight.SemiBold)
private val Body = TextStyle(fontSize = Design.TYPE_LG.sp, lineHeight = 24.sp)
private val Quiet = TextStyle(fontSize = Design.TYPE_MD.sp, lineHeight = 21.sp)
private val Code = TextStyle(
    fontSize = Design.TYPE_4XL.sp,
    lineHeight = 50.sp,
    fontWeight = FontWeight.Bold,
    letterSpacing = 2.sp,
    fontFeatureSettings = "tnum",
)

/** Buttons are at least this tall and grow with large text. */
private val TouchHeight = 48.dp

/** The phone screens of the first step. [message] is the sentence that belongs to [state], if any. */
@Composable
fun PhoneApp(
    state: SessionState,
    message: String?,
    actions: SessionActions,
    logo: Painter,
    onOpenApproval: (String) -> Unit,
) {
    MaterialTheme(colorScheme = Colors) {
        Surface(modifier = Modifier.fillMaxSize()) {
            // Edge to edge: the content keeps clear of the system bars, cutouts and keyboard.
            Column(
                modifier = Modifier.safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Column(
                    modifier = Modifier.widthIn(max = 480.dp).fillMaxWidth(),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(16.dp),
                ) {
                    Image(logo, contentDescription = null, modifier = Modifier.padding(top = 24.dp).size(56.dp))
                    when (state) {
                        SessionState.Restoring -> Working(stringResource(R.string.phone_opening))
                        SessionState.RestoreFailed -> RestoreFailedScreen(message, actions)
                        is SessionState.Address ->
                            if (state.connecting) {
                                ConnectingScreen(state.address, actions)
                            } else {
                                AddressScreen(state, message, actions)
                            }
                        is SessionState.Code -> CodeScreen(state, actions, onOpenApproval)
                        is SessionState.CodeEnded -> CodeEndedScreen(message, actions)
                        is SessionState.Saving -> Working(stringResource(R.string.phone_saving))
                        is SessionState.SignedIn -> SignedInScreen(state, message, actions)
                    }
                }
            }
        }
    }
}

@Composable
private fun Centred(text: String, style: TextStyle, color: Color, modifier: Modifier = Modifier) {
    Text(text, modifier = modifier, style = style, color = color, textAlign = TextAlign.Center)
}

@Composable
private fun Notice(text: String) {
    Centred(text, Body, Warn, Modifier.semantics { liveRegion = LiveRegionMode.Polite })
}

@Composable
private fun Working(text: String) {
    CircularProgressIndicator(color = MaterialTheme.colorScheme.secondary)
    Centred(text, Body, InkSoft)
}

@Composable
private fun PrimaryButton(label: String, onClick: () -> Unit) {
    Button(
        onClick = onClick,
        modifier = Modifier.fillMaxWidth().heightIn(min = TouchHeight),
        shape = RoundedCornerShape(Design.RADIUS_MD.dp),
    ) {
        Text(label, style = Body, fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center)
    }
}

@Composable
private fun SecondaryButton(label: String, onClick: () -> Unit) {
    OutlinedButton(
        onClick = onClick,
        modifier = Modifier.fillMaxWidth().heightIn(min = TouchHeight),
        shape = RoundedCornerShape(Design.RADIUS_MD.dp),
    ) {
        Text(label, style = Body, color = Ink, textAlign = TextAlign.Center)
    }
}

@Composable
private fun AddressScreen(state: SessionState.Address, message: String?, actions: SessionActions) {
    val text = rememberTextFieldState(state.address)
    val submit = { actions.connect(text.text.toString()) }

    Centred(stringResource(R.string.phone_address_title), Title, Ink)
    Centred(stringResource(R.string.phone_address_help), Quiet, InkQuiet)
    OutlinedTextField(
        state = text,
        modifier = Modifier.fillMaxWidth(),
        label = { Text(stringResource(R.string.phone_address_label)) },
        keyboardOptions = KeyboardOptions(
            capitalization = KeyboardCapitalization.None,
            autoCorrectEnabled = false,
            keyboardType = KeyboardType.Uri,
            imeAction = ImeAction.Go,
        ),
        onKeyboardAction = { submit() },
        lineLimits = TextFieldLineLimits.SingleLine,
    )
    if (message != null) Notice(message)
    PrimaryButton(stringResource(R.string.phone_show_code), submit)
}

@Composable
private fun ConnectingScreen(address: String, actions: SessionActions) {
    BackHandler { actions.cancelPairing() }
    Working(stringResource(R.string.phone_getting_code))
    Centred(address, Quiet, InkQuiet)
    SecondaryButton(stringResource(R.string.phone_cancel), actions::cancelPairing)
}

@Composable
private fun CodeScreen(state: SessionState.Code, actions: SessionActions, onOpenApproval: (String) -> Unit) {
    BackHandler { actions.cancelPairing() }
    // Letters one by one, so a screen reader does not try to say them as a word.
    val spoken = stringResource(R.string.phone_code_spoken, state.code.filter { it != '-' }.toList().joinToString(" "))

    Centred(stringResource(R.string.phone_code_title), Title, Ink)
    Centred(stringResource(R.string.phone_code_help), Body, InkSoft)
    Centred(state.code, Code, Ink, Modifier.semantics { contentDescription = spoken })
    Centred(state.address.removePrefix("https://"), Quiet, InkQuiet)
    PrimaryButton(stringResource(R.string.phone_open_page)) { onOpenApproval(state.approvalUrl) }
    Centred(stringResource(R.string.phone_code_settings), Quiet, InkQuiet)
    Centred(
        stringResource(if (state.offline) R.string.phone_code_offline else R.string.phone_code_waiting),
        Body,
        if (state.offline) Warn else InkSoft,
        Modifier.semantics { liveRegion = LiveRegionMode.Polite },
    )
    SecondaryButton(stringResource(R.string.phone_cancel), actions::cancelPairing)
}

@Composable
private fun CodeEndedScreen(message: String?, actions: SessionActions) {
    BackHandler { actions.changeAddress() }
    if (message != null) Notice(message)
    PrimaryButton(stringResource(R.string.phone_new_code), actions::newCode)
    SecondaryButton(stringResource(R.string.phone_change_server), actions::changeAddress)
}

@Composable
private fun RestoreFailedScreen(message: String?, actions: SessionActions) {
    if (message != null) Notice(message)
    PrimaryButton(stringResource(R.string.phone_try_again), actions::restore)
    SecondaryButton(stringResource(R.string.phone_forget), actions::forgetSignIn)
}

@Composable
private fun SignedInScreen(state: SessionState.SignedIn, message: String?, actions: SessionActions) {
    var confirming by rememberSaveable { mutableStateOf(false) }
    if (state.signingOut) {
        Working(stringResource(R.string.phone_signing_out))
        return
    }
    Centred(stringResource(R.string.phone_signed_in), Quiet, InkQuiet)
    state.profile?.let { Centred(it.name, Title, Ink) }
    Centred(state.address.removePrefix("https://"), Quiet, InkQuiet)
    if (state.checking) Centred(stringResource(R.string.phone_loading_profile), Quiet, InkQuiet)
    if (message != null) Notice(message)
    Centred(stringResource(R.string.phone_library_later), Body, InkSoft)
    if (state.problem != null) PrimaryButton(stringResource(R.string.phone_try_again), actions::refresh)
    SecondaryButton(stringResource(R.string.phone_sign_out)) { confirming = true }

    if (confirming) {
        AlertDialog(
            onDismissRequest = { confirming = false },
            title = { Text(stringResource(R.string.phone_sign_out_question)) },
            text = { Text(stringResource(R.string.phone_sign_out_help)) },
            confirmButton = {
                TextButton(
                    onClick = {
                        confirming = false
                        actions.signOut()
                    },
                    modifier = Modifier.heightIn(min = TouchHeight),
                ) {
                    Text(stringResource(R.string.phone_sign_out), color = MaterialTheme.colorScheme.secondary)
                }
            },
            dismissButton = {
                TextButton(onClick = { confirming = false }, modifier = Modifier.heightIn(min = TouchHeight)) {
                    Text(stringResource(R.string.phone_cancel), color = Ink)
                }
            },
        )
    }
}
