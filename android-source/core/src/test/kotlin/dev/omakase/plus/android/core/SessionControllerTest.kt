package dev.omakase.plus.android.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.currentTime
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest

private const val SERVER = "https://media.example.invalid"

@OptIn(ExperimentalCoroutinesApi::class)
class SessionControllerTest {
    private val api = FakeApi()
    private val store = FakeStore()

    private fun TestScope.controller(kind: DeviceKind = DeviceKind.Tv) =
        SessionController(backgroundScope, store, { api }, kind, { currentTime })

    private fun TestScope.restored(kind: DeviceKind = DeviceKind.Tv): SessionController {
        val controller = controller(kind)
        controller.restore()
        runCurrent()
        return controller
    }

    private fun linked() {
        store.saved = SavedSession(SERVER, DeviceLink(SERVER, FAKE_TOKEN))
    }

    @Test
    fun `starts at the address with nothing saved`() = runTest {
        val controller = restored()

        assertEquals(SessionState.Address("https://"), controller.state.value)
        assertTrue(api.kinds.isEmpty())
    }

    @Test
    fun `refuses an address that is not https without asking anyone`() = runTest {
        val controller = restored()

        controller.connect("http://media.example.invalid")
        runCurrent()

        assertEquals(
            SessionState.Address("http://media.example.invalid", notice = Notice.InvalidAddress),
            controller.state.value,
        )
        assertTrue(api.kinds.isEmpty())
    }

    @Test
    fun `shows a code, waits, saves the link and shows who is signed in`() = runTest {
        api.checks += listOf(DeviceCheck.Pending, DeviceCheck.Unreachable)
        val controller = restored(DeviceKind.Phone)

        controller.connect("$SERVER/")
        runCurrent()
        assertEquals(
            SessionState.Code(SERVER, "ABCD-2345", "$SERVER/plus/native-tv-library?code=ABCD-2345"),
            controller.state.value,
        )
        assertFalse(FAKE_TOKEN in controller.state.value.toString())

        advanceTimeBy(5_000)
        runCurrent()
        assertTrue(assertIs<SessionState.Code>(controller.state.value).offline)

        api.checks += DeviceCheck.Approved
        advanceTimeBy(5_000)
        runCurrent()

        assertEquals(
            SessionState.SignedIn(SERVER, Profile("1", "Sample viewer", false), checking = false),
            controller.state.value,
        )
        assertEquals(SavedSession(SERVER, DeviceLink(SERVER, FAKE_TOKEN)), store.saved)
        assertEquals(listOf(DeviceKind.Phone), api.kinds)
        assertTrue(api.unlinked.isEmpty())
    }

    @Test
    fun `offers a new code when the old one runs out`() = runTest {
        val controller = restored()
        controller.connect(SERVER)
        runCurrent()

        advanceTimeBy(300_001)

        assertEquals(SessionState.CodeEnded(SERVER, Notice.CodeExpired), controller.state.value)
        assertNull(store.saved.link)
        // An approval whose answer got lost must not stay on the account.
        assertEquals(listOf(FAKE_TOKEN), api.unlinked)

        controller.newCode()
        runCurrent()
        assertIs<SessionState.Code>(controller.state.value)
        assertEquals(2, api.kinds.size)
    }

    @Test
    fun `cancelling gives the code back and stops asking`() = runTest {
        val controller = restored()
        controller.connect(SERVER)
        runCurrent()

        controller.cancelPairing()
        runCurrent()
        val checks = api.timeouts.size
        advanceTimeBy(60_000)

        assertEquals(SessionState.Address(SERVER), controller.state.value)
        assertEquals(listOf(FAKE_TOKEN), api.unlinked)
        assertEquals(checks, api.timeouts.size)
    }

    @Test
    fun `a second press does not ask for a second code`() = runTest {
        val gate = CompletableDeferred<Unit>()
        api.begin = {
            gate.await()
            DeviceBegin(FAKE_TOKEN, "ABCD-2345", 300)
        }
        val controller = restored()

        controller.connect(SERVER)
        controller.connect(SERVER)
        runCurrent()

        assertEquals(SessionState.Address(SERVER, connecting = true), controller.state.value)
        assertEquals(1, api.kinds.size)
        controller.cancelPairing()
        assertEquals(SessionState.Address(SERVER), controller.state.value)
    }

    @Test
    fun `says why no code came`() = runTest {
        api.begin = { throw ApiException(Failure.ServerTooOld) }
        val controller = restored()

        controller.connect(SERVER)
        runCurrent()

        assertEquals(
            SessionState.Address(SERVER, notice = Notice.NoCode(Failure.ServerTooOld)),
            controller.state.value,
        )
    }

    @Test
    fun `gives a failed pairing back`() = runTest {
        api.checks += DeviceCheck.Failed(Failure.Certificate)
        val controller = restored()

        controller.connect(SERVER)
        runCurrent()

        assertEquals(
            SessionState.CodeEnded(SERVER, Notice.LinkingFailed(Failure.Certificate)),
            controller.state.value,
        )
        assertEquals(listOf(FAKE_TOKEN), api.unlinked)
    }

    @Test
    fun `does not keep a link it cannot save`() = runTest {
        store.failSave = true
        api.checks += DeviceCheck.Approved
        val controller = restored()

        controller.connect(SERVER)
        runCurrent()

        assertEquals(SessionState.CodeEnded(SERVER, Notice.SaveFailed), controller.state.value)
        assertEquals(listOf(FAKE_TOKEN), api.unlinked)
        assertNull(store.saved.link)
    }

    @Test
    fun `keeps the sign-in while the server cannot be reached`() = runTest {
        linked()
        api.profile = { throw ApiException(Failure.Unreachable) }
        val controller = restored()

        assertEquals(
            SessionState.SignedIn(SERVER, checking = false, problem = Failure.Unreachable),
            controller.state.value,
        )
        assertEquals(FAKE_TOKEN, store.saved.link?.token)

        api.profile = { Profile("1", "Sample viewer", false) }
        controller.refresh()
        runCurrent()
        assertEquals("Sample viewer", assertIs<SessionState.SignedIn>(controller.state.value).profile?.name)
    }

    @Test
    fun `drops a sign-in the server has ended`() = runTest {
        linked()
        api.profile = { throw ApiException(Failure.Unauthorized) }
        api.checks += DeviceCheck.Refused
        val controller = restored()

        assertEquals(SessionState.Address(SERVER, notice = Notice.LinkEnded), controller.state.value)
        assertNull(store.saved.link)
    }

    @Test
    fun `one refusal does not drop the sign-in`() = runTest {
        linked()
        var asked = 0
        api.profile = {
            if (asked++ == 0) throw ApiException(Failure.Unauthorized)
            Profile("1", "Sample viewer", false)
        }
        val controller = restored()

        assertEquals("Sample viewer", assertIs<SessionState.SignedIn>(controller.state.value).profile?.name)
        assertEquals(FAKE_TOKEN, store.saved.link?.token)
    }

    @Test
    fun `keeps the sign-in unless the device check refuses it too`() = runTest {
        linked()
        api.profile = { throw ApiException(Failure.Unauthorized) }
        val answers = listOf(
            DeviceCheck.Approved to Failure.BadAnswer,
            DeviceCheck.Unreachable to Failure.Unreachable,
            DeviceCheck.Failed(Failure.NotOffered) to Failure.NotOffered,
        )
        for ((check, problem) in answers) {
            api.checks += check
            val controller = restored()

            assertEquals(SessionState.SignedIn(SERVER, checking = false, problem = problem), controller.state.value)
            assertEquals(FAKE_TOKEN, store.saved.link?.token)
        }
        assertTrue(api.unlinked.isEmpty())
    }

    @Test
    fun `signs out on the server and on the device`() = runTest {
        linked()
        val controller = restored()

        controller.signOut()
        controller.signOut()
        runCurrent()

        assertEquals(SessionState.Address(SERVER), controller.state.value)
        assertEquals(listOf(FAKE_TOKEN), api.unlinked)
        assertNull(store.saved.link)
    }

    @Test
    fun `signing out finishes when the app is closed meanwhile`() = runTest {
        linked()
        val gate = CompletableDeferred<Unit>()
        api.unlinkGate = gate
        val screen = CoroutineScope(StandardTestDispatcher(testScheduler) + Job())
        val controller = SessionController(screen, store, { api }, DeviceKind.Tv, { currentTime })
        controller.restore()
        runCurrent()
        controller.signOut()
        runCurrent()

        screen.cancel()
        gate.complete(Unit)
        runCurrent()

        assertEquals(listOf(FAKE_TOKEN), api.unlinked)
        assertNull(store.saved.link)
    }

    @Test
    fun `signs out here even when the server does not answer`() = runTest {
        linked()
        api.unlinkFails = true
        val controller = restored()

        controller.signOut()
        runCurrent()

        assertEquals(SessionState.Address(SERVER, notice = Notice.SignOutUnconfirmed), controller.state.value)
        assertNull(store.saved.link)
    }

    @Test
    fun `an unreadable sign-in can be tried again or replaced`() = runTest {
        linked()
        store.failRead = true
        val controller = restored()
        assertEquals(SessionState.RestoreFailed, controller.state.value)

        store.failRead = false
        controller.restore()
        runCurrent()
        assertIs<SessionState.SignedIn>(controller.state.value)

        store.failRead = true
        controller.restore()
        runCurrent()
        store.failRead = false
        controller.forgetSignIn()
        runCurrent()
        assertEquals(SessionState.Address(SERVER), controller.state.value)
        assertNull(store.saved.link)
    }

    @Test
    fun `never sends a saved token to an address that is not https`() = runTest {
        store.saved = SavedSession(SERVER, DeviceLink("http://media.example.invalid", FAKE_TOKEN))
        var asked = false
        api.profile = {
            asked = true
            Profile("1", "Sample viewer", false)
        }

        val controller = restored()

        assertEquals(SessionState.Address(SERVER), controller.state.value)
        assertFalse(asked)
        assertNull(store.saved.link)
    }

    @Test
    fun `tokens stay out of printed values`() {
        assertFalse(FAKE_TOKEN in DeviceBegin(FAKE_TOKEN, "ABCD-2345", 300).toString())
        assertFalse(FAKE_TOKEN in DeviceLink(SERVER, FAKE_TOKEN).toString())
        assertFalse(FAKE_TOKEN in SavedSession(SERVER, DeviceLink(SERVER, FAKE_TOKEN)).toString())
    }
}
