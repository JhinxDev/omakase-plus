package dev.omakase.plus.android.core

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertTrue
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** The example answers the server's own tests keep true. Read in place, never copied. */
fun contract(name: String): String {
    val folder = checkNotNull(System.getProperty("contracts.dir")) {
        "contracts.dir is not set; run the tests with Gradle"
    }
    return File(folder, name).readText()
}

/** The same answer with a field this app has never heard of, as a newer server may send it. */
private fun withNewField(name: String): String {
    val fields = wireJson.decodeFromString<JsonObject>(contract(name))
    return JsonObject(fields + ("added_later" to JsonObject(mapOf("a" to JsonPrimitive(1))))).toString()
}

class ContractTest {
    private inline fun <reified T> both(name: String, check: (T) -> Unit) {
        check(wireJson.decodeFromString<T>(contract(name)))
        check(wireJson.decodeFromString<T>(withNewField(name)))
    }

    @Test
    fun `a new code`() = both<DeviceBegin>("device-begin.json") { assertTrue(it.isValid) }

    @Test
    fun `a code that waits for approval`() = both<DevicePending>("device-pending.json") { assertTrue(it.pending) }

    @Test
    fun `an approved code`() = both<DeviceLinked>("device-linked.json") { assertTrue(it.isValid) }

    @Test
    fun `the profile`() = both<Profile>("profile.json") {
        val shown = assertNotNull(it.checked())
        assertEquals(it.id, shown.id)
        assertTrue(shown.name.isNotBlank())
    }

    @Test
    fun `a refusal`() = both<ErrorAnswer>("error.json") { assertTrue(assertNotNull(it.message).isNotBlank()) }
}
