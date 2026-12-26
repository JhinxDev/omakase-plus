package dev.omakase.plus.android

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import androidx.compose.runtime.getValue
import androidx.compose.ui.res.painterResource
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import dev.omakase.plus.android.core.DeviceKind
import dev.omakase.plus.android.tv.TvApp

/** The entry on Android TV and Google TV. */
class TvActivity : ComponentActivity() {
    private val viewModel: SessionViewModel by viewModels {
        SessionViewModel.factory(application, DeviceKind.Tv)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            val state by viewModel.session.state.collectAsStateWithLifecycle()
            TvApp(state, messageFor(state), viewModel.session, painterResource(R.drawable.ic_mark))
        }
    }

    override fun onStart() {
        super.onStart()
        // Coming back to the app: find out whether the sign-in still works.
        viewModel.session.refresh()
    }
}
