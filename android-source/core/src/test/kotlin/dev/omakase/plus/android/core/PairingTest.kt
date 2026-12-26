package dev.omakase.plus.android.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.currentTime
import kotlinx.coroutines.test.runTest

@OptIn(ExperimentalCoroutinesApi::class)
class PairingTest {
    private fun TestScope.clock() = MonotonicClock { currentTime }

    private fun challenge(millis: Long) = PairingChallenge("ABCD-2345", FAKE_TOKEN, millis)

    @Test
    fun `the machine moves only while waiting`() {
        val waiting = PairingState.Waiting()
        fun next(check: DeviceCheck, now: Long) = PairingMachine.next(waiting, check, now, deadline = 100)

        assertEquals(PairingState.Waiting(offline = false), next(DeviceCheck.Pending, 10))
        assertEquals(PairingState.Waiting(offline = true), next(DeviceCheck.Unreachable, 10))
        assertEquals(PairingState.Expired, next(DeviceCheck.Pending, 100))
        assertEquals(PairingState.Expired, next(DeviceCheck.Unreachable, 100))
        assertEquals(PairingState.Expired, next(DeviceCheck.Refused, 10))
        assertEquals(PairingState.Approved, next(DeviceCheck.Approved, 101))
        assertEquals(PairingState.Failed(Failure.Certificate), next(DeviceCheck.Failed(Failure.Certificate), 10))
        assertEquals(
            PairingState.Expired,
            PairingMachine.next(PairingState.Expired, DeviceCheck.Approved, 10, 100),
        )
    }

    @Test
    fun `asks every five seconds and keeps the code through a lost connection`() = runTest {
        val api = FakeApi()
        api.checks += listOf(DeviceCheck.Pending, DeviceCheck.Unreachable, DeviceCheck.Approved)
        val offline = mutableListOf<Boolean>()

        val end = awaitApproval(api, challenge(300_000), clock()) { offline += it }

        assertEquals(PairingState.Approved, end)
        assertEquals(listOf(false, true), offline)
        assertEquals(10_000, currentTime)
    }

    @Test
    fun `stops when the code runs out`() = runTest {
        val api = FakeApi()

        val end = awaitApproval(api, challenge(300_000), clock())

        assertEquals(PairingState.Expired, end)
        assertEquals(300_000, currentTime)
        assertEquals(61, api.timeouts.size)
    }

    @Test
    fun `asks once more after the code ran out`() = runTest {
        val api = FakeApi()
        api.checks += listOf(DeviceCheck.Pending, DeviceCheck.Unreachable, DeviceCheck.Approved)

        assertEquals(PairingState.Approved, awaitApproval(api, challenge(7_000), clock()))
        assertEquals(7_000, currentTime)
    }

    @Test
    fun `an app that slept past the end still sees the approval`() = runTest {
        val api = FakeApi()
        api.checks += DeviceCheck.Approved

        assertEquals(PairingState.Approved, awaitApproval(api, challenge(-60_000), clock()))
        assertEquals(listOf(PairingRules.CHECK_TIMEOUT_MILLIS), api.timeouts)
    }

    @Test
    fun `no check outlasts the code, except the last one`() = runTest {
        val api = FakeApi()

        awaitApproval(api, challenge(12_000), clock())

        assertEquals(listOf<Long>(8_000, 7_000, 2_000, 8_000), api.timeouts)
        assertEquals(12_000, currentTime)
    }

    @Test
    fun `stops at once when the server refuses the code`() = runTest {
        val api = FakeApi()
        api.checks += DeviceCheck.Refused

        assertEquals(PairingState.Expired, awaitApproval(api, challenge(300_000), clock()))
        assertEquals(0, currentTime)
    }
}
