package dev.omakase.plus.android.tv

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.tv.material3.Text
import dev.omakase.plus.android.core.Design
import dev.omakase.plus.android.core.QrMatrix
import dev.omakase.plus.android.core.SessionActions
import dev.omakase.plus.android.core.SessionState

@Composable
internal fun CodeScreen(state: SessionState.Code, actions: SessionActions) {
    val focus = rememberInitialFocus()
    BackHandler { actions.cancelPairing() }
    // Letters one by one, so a screen reader does not try to say them as a word.
    val spoken = stringResource(R.string.tv_code_spoken, state.code.filter { it != '-' }.toList().joinToString(" "))

    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(40.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(
            modifier = Modifier.weight(1f).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text(stringResource(R.string.tv_code_title), style = Title)
            Text(stringResource(R.string.tv_code_help), style = Body)
            Text(state.code, style = Code, modifier = Modifier.semantics { contentDescription = spoken })
            Text(state.address.removePrefix("https://"), style = Quiet)
            Text(stringResource(R.string.tv_code_settings), style = Quiet)
            Text(
                stringResource(if (state.offline) R.string.tv_code_offline else R.string.tv_code_waiting),
                style = Body.copy(color = if (state.offline) Warn else InkSoft),
                modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
            )
            ActionButton(stringResource(R.string.tv_cancel), actions::cancelPairing, Modifier.focusRequester(focus))
        }
        QrCode(state.approvalUrl, stringResource(R.string.tv_code_qr))
    }
}

/** Black on white with four squares of margin, as phone cameras expect. */
@Composable
private fun QrCode(text: String, description: String) {
    val matrix = remember(text) { QrMatrix.of(text) }
    Canvas(
        modifier = Modifier
            .size(264.dp)
            .background(Color.White, RoundedCornerShape(Design.RADIUS_LG.dp))
            .semantics { contentDescription = description },
    ) {
        val cell = size.minDimension / (matrix.size + 8)
        for (y in 0 until matrix.size) {
            for (x in 0 until matrix.size) {
                if (matrix[x, y]) {
                    // A hair larger than a cell, so no seams show between neighbours.
                    drawRect(Color.Black, Offset((x + 4) * cell, (y + 4) * cell), Size(cell + 0.5f, cell + 0.5f))
                }
            }
        }
    }
}
