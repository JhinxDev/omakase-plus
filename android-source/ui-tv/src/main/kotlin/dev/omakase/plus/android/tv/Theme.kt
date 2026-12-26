package dev.omakase.plus.android.tv

import androidx.compose.foundation.BorderStroke
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.tv.material3.Border
import androidx.tv.material3.Button
import androidx.tv.material3.ButtonDefaults
import androidx.tv.material3.Text
import dev.omakase.plus.android.core.Design

internal val Background = Color(Design.BACKGROUND)
internal val Surface2 = Color(Design.SURFACE)
internal val Raised = Color(Design.RAISED)
internal val Line = Color(Design.LINE)
internal val Ink = Color(Design.TEXT)
internal val InkSoft = Color(Design.TEXT_SOFT)
internal val InkQuiet = Color(Design.TEXT_QUIET)
internal val Violet = Color(Design.VIOLET)
internal val Lilac = Color(Design.LILAC)
internal val Warn = Color(Design.WARN)

internal val Title = TextStyle(color = Ink, fontSize = Design.TYPE_3XL.sp, fontWeight = FontWeight.SemiBold)
internal val Body = TextStyle(color = InkSoft, fontSize = Design.TYPE_XL.sp, lineHeight = 28.sp)
internal val Quiet = TextStyle(color = InkQuiet, fontSize = Design.TYPE_LG.sp)

/** The pairing code: readable from a sofa, digits of equal width. */
internal val Code = TextStyle(
    color = Ink,
    fontSize = Design.TYPE_5XL.sp,
    fontWeight = FontWeight.Bold,
    letterSpacing = 4.sp,
    fontFeatureSettings = "tnum",
)

/**
 * One button for every screen. Focus is unmistakable from across a room: the button turns light,
 * grows a little and gets a lilac ring. [primary] is the screen's one violet action.
 */
@Composable
internal fun ActionButton(label: String, onClick: () -> Unit, modifier: Modifier = Modifier, primary: Boolean = false) {
    Button(
        onClick = onClick,
        modifier = modifier,
        scale = ButtonDefaults.scale(focusedScale = 1.05f),
        colors = ButtonDefaults.colors(
            containerColor = if (primary) Violet else Raised,
            contentColor = if (primary) Color(Design.ON_VIOLET) else Ink,
            focusedContainerColor = Ink,
            focusedContentColor = Background,
        ),
        border = ButtonDefaults.border(
            focusedBorder = Border(BorderStroke(3.dp, Lilac), inset = (-4).dp),
        ),
    ) {
        Text(label, fontSize = Design.TYPE_LG.sp, fontWeight = FontWeight.SemiBold)
    }
}
