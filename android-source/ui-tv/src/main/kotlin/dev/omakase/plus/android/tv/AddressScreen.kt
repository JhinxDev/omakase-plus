package dev.omakase.plus.android.tv

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.input.TextFieldLineLimits
import androidx.compose.foundation.text.input.rememberTextFieldState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.painter.Painter
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.foundation.text.BasicTextField
import androidx.tv.material3.Text
import dev.omakase.plus.android.core.Design
import dev.omakase.plus.android.core.Notice
import dev.omakase.plus.android.core.ServerAddress
import dev.omakase.plus.android.core.SessionActions
import dev.omakase.plus.android.core.SessionState

@Composable
internal fun AddressScreen(state: SessionState.Address, message: String?, actions: SessionActions, logo: Painter) {
    val text = rememberTextFieldState(state.address)
    val label = stringResource(R.string.tv_address_label)
    val submit = { actions.connect(text.text.toString()) }
    // A new server starts in the field; a known one only needs OK on the button.
    val inField = state.address == ServerAddress.PREFIX || state.notice == Notice.InvalidAddress
    val focus = rememberInitialFocus()
    val interaction = remember { MutableInteractionSource() }
    val focused by interaction.collectIsFocusedAsState()
    val shape = RoundedCornerShape(Design.RADIUS_MD.dp)

    Page {
        Image(logo, contentDescription = null, modifier = Modifier.size(56.dp))
        Text(stringResource(R.string.tv_address_title), style = Title)
        Text(stringResource(R.string.tv_address_help), style = Quiet)
        BasicTextField(
            state = text,
            modifier = Modifier
                .fillMaxWidth()
                .then(if (inField) Modifier.focusRequester(focus) else Modifier)
                .semantics { contentDescription = label },
            textStyle = TextStyle(color = Ink, fontSize = Design.TYPE_XL.sp),
            keyboardOptions = KeyboardOptions(
                capitalization = KeyboardCapitalization.None,
                autoCorrectEnabled = false,
                keyboardType = KeyboardType.Uri,
                imeAction = ImeAction.Go,
            ),
            onKeyboardAction = { submit() },
            lineLimits = TextFieldLineLimits.SingleLine,
            interactionSource = interaction,
            cursorBrush = SolidColor(Lilac),
            decorator = { field ->
                Box(
                    Modifier
                        .background(Surface2, shape)
                        .border(if (focused) 3.dp else 1.dp, if (focused) Lilac else Line, shape)
                        .padding(horizontal = 16.dp, vertical = 14.dp),
                ) {
                    field()
                }
            },
        )
        // The notice for a bad address repeats the help line, so it only needs the warning colour.
        if (message != null) Text(message, style = Body.copy(color = Warn))
        ActionButton(
            stringResource(R.string.tv_show_code),
            submit,
            if (inField) Modifier else Modifier.focusRequester(focus),
            primary = true,
        )
    }
}
