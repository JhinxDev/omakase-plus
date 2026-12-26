package dev.omakase.plus.android.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class ServerAddressTest {
    @Test
    fun `accepts an https origin and tidies it`() {
        val cases = mapOf(
            "https://media.example.invalid" to "https://media.example.invalid",
            "  https://media.example.invalid/  " to "https://media.example.invalid",
            "HTTPS://Media.Example.Invalid" to "https://media.example.invalid",
            "https://media.example.invalid:443" to "https://media.example.invalid",
            "https://media.example.invalid:8443" to "https://media.example.invalid:8443",
            "https://my_server.example.invalid" to "https://my_server.example.invalid",
            "https://192.0.2.10:8443" to "https://192.0.2.10:8443",
            "https://[2001:db8::1]:8443" to "https://[2001:db8::1]:8443",
        )
        for ((typed, saved) in cases) assertEquals(saved, ServerAddress.parse(typed)?.origin, typed)
    }

    @Test
    fun `refuses everything else`() {
        val refused = listOf(
            "",
            "https://",
            "media.example.invalid",
            "http://media.example.invalid",
            "ftp://media.example.invalid",
            "https://media.example.invalid/plus",
            "https://media.example.invalid//",
            "https://media.example.invalid?a=b",
            "https://media.example.invalid#library",
            "https://someone@media.example.invalid",
            "https://@media.example.invalid",
            "https://media.example.invalid\\plus",
            "https://media example.invalid",
            "https://media.example.invalid:0",
            "https://media.example.invalid:70000",
            "https://:8443",
        )
        for (typed in refused) assertNull(ServerAddress.parse(typed), typed)
    }

    @Test
    fun `builds the library and approval addresses`() {
        val server = checkNotNull(ServerAddress.parse("https://media.example.invalid:8443"))
        assertEquals(
            "https://media.example.invalid:8443/plus/api/native-tv-test/v1/library/device",
            server.endpoint("device").toString(),
        )
        assertEquals(
            "https://media.example.invalid:8443/plus/native-tv-library?code=ABCD-2345",
            server.approvalUrl("ABCD-2345"),
        )
    }
}
