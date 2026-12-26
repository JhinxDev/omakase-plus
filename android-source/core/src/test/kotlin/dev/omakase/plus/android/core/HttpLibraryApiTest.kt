package dev.omakase.plus.android.core

import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlinx.coroutines.runBlocking
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import okhttp3.OkHttpClient
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate

private val TOKEN = "d".repeat(43)

/** Over real TLS against a local server, answering with the contract files. */
class HttpLibraryApiTest {
    private val certificate = HeldCertificate.Builder().addSubjectAlternativeName("localhost").build()
    private val server = MockWebServer()
    private lateinit var address: ServerAddress
    private lateinit var api: HttpLibraryApi

    @BeforeTest
    fun start() {
        server.useHttps(HandshakeCertificates.Builder().heldCertificate(certificate).build().sslSocketFactory())
        server.start()
        address = checkNotNull(ServerAddress.parse("https://localhost:${server.port}"))
        val trust = HandshakeCertificates.Builder().addTrustedCertificate(certificate.certificate).build()
        api = HttpLibraryApi(
            address,
            OkHttpClient.Builder().sslSocketFactory(trust.sslSocketFactory(), trust.trustManager).build(),
        )
    }

    @AfterTest
    fun stop() = server.close()

    private fun answer(code: Int, body: String = "{}", location: String? = null) {
        val response = MockResponse.Builder().code(code).body(body)
        if (location != null) response.addHeader("Location", location)
        server.enqueue(response.build())
    }

    private fun failureOf(block: suspend () -> Unit): Failure =
        assertFailsWith<ApiException> { runBlocking { block() } }.failure

    @Test
    fun `asks for a code with the device kind and no sign-in`() = runBlocking {
        answer(200, contract("device-begin.json"))
        assertEquals(TOKEN, api.beginPairing(DeviceKind.Tv).deviceToken)
        val request = server.takeRequest()
        assertEquals("POST", request.method)
        assertEquals("/plus/api/native-tv-test/v1/library/device", request.url.encodedPath)
        assertEquals("android-tv", request.url.queryParameter("kind"))
        assertNull(request.headers["Authorization"])
    }

    @Test
    fun `checks, reads the profile and signs out with the token`() = runBlocking {
        answer(202, contract("device-pending.json"))
        answer(200, contract("device-linked.json"))
        answer(200, contract("profile.json"))
        answer(200, """{"unlinked": true}""")

        assertEquals(DeviceCheck.Pending, api.checkDevice(TOKEN, 8_000))
        assertEquals(DeviceCheck.Approved, api.checkDevice(TOKEN, 8_000))
        assertEquals("1", api.profile(TOKEN).id)
        api.unlink(TOKEN)

        val expected = listOf("GET device", "GET device", "GET profile", "POST unlink")
        for (line in expected) {
            val request = server.takeRequest()
            assertEquals(line, "${request.method} ${request.url.pathSegments.last()}")
            assertEquals("Bearer $TOKEN", request.headers["Authorization"])
        }
    }

    @Test
    fun `sorts the answers to a check`() = runBlocking {
        val cases = listOf(
            401 to DeviceCheck.Refused,
            502 to DeviceCheck.Unreachable,
            503 to DeviceCheck.Unreachable,
            504 to DeviceCheck.Unreachable,
            404 to DeviceCheck.Failed(Failure.NotOffered),
            429 to DeviceCheck.Failed(Failure.Busy),
            500 to DeviceCheck.Failed(Failure.BadAnswer),
        )
        for ((code, expected) in cases) {
            answer(code, contract("error.json"))
            assertEquals(expected, api.checkDevice(TOKEN, 8_000), "HTTP $code")
        }
        answer(200, """{"expires_in": 0}""")
        assertEquals(DeviceCheck.Failed(Failure.BadAnswer), api.checkDevice(TOKEN, 8_000))
    }

    @Test
    fun `tells a server that is too old from one that does not offer sign-in`() {
        answer(422, """{"detail": "Unsupported device kind"}""")
        val old = assertFailsWith<ApiException> { runBlocking { api.beginPairing(DeviceKind.Phone) } }
        assertEquals(Failure.ServerTooOld, old.failure)
        assertEquals("Unsupported device kind", old.detail)

        answer(404)
        assertEquals(Failure.NotOffered, failureOf { api.beginPairing(DeviceKind.Phone) })
        answer(429)
        assertEquals(Failure.Busy, failureOf { api.beginPairing(DeviceKind.Phone) })
        answer(401, contract("error.json"))
        assertEquals(Failure.Unauthorized, failureOf { api.profile(TOKEN) })
    }

    @Test
    fun `never follows a redirect`() {
        answer(302, location = "https://localhost:${server.port}/elsewhere")
        assertEquals(Failure.BadAnswer, failureOf { api.profile(TOKEN) })
        assertEquals(1, server.requestCount)
    }

    @Test
    fun `refuses answers that are too large or do not fit`() {
        answer(200, """{"id": "1", "name": "${"n".repeat(5_000)}", "has_avatar": false}""")
        assertEquals(Failure.BadAnswer, failureOf { api.profile(TOKEN) })
        answer(200, "<html>Sign in</html>")
        assertEquals(Failure.BadAnswer, failureOf { api.profile(TOKEN) })
        answer(200, """{"id": "0", "name": "Sample", "has_avatar": false}""")
        assertEquals(Failure.BadAnswer, failureOf { api.profile(TOKEN) })
        answer(200, """{"device_token": "short", "user_code": "ABCD-2345", "expires_in": 300}""")
        assertEquals(Failure.BadAnswer, failureOf { api.beginPairing(DeviceKind.Tv) })
        answer(200, """{"unlinked": false}""")
        assertEquals(Failure.BadAnswer, failureOf { api.unlink(TOKEN) })
    }

    @Test
    fun `says when the certificate is not trusted`() {
        val untrusting = HttpLibraryApi(address, OkHttpClient())
        assertEquals(Failure.Certificate, failureOf { untrusting.beginPairing(DeviceKind.Tv) })
        assertEquals(0, server.requestCount)
    }

    @Test
    fun `says when the certificate is for another name`() {
        val trust = HandshakeCertificates.Builder().addTrustedCertificate(certificate.certificate).build()
        val client = OkHttpClient.Builder().sslSocketFactory(trust.sslSocketFactory(), trust.trustManager).build()
        val other = HttpLibraryApi(checkNotNull(ServerAddress.parse("https://127.0.0.1:${server.port}")), client)

        assertEquals(Failure.Certificate, failureOf { other.beginPairing(DeviceKind.Tv) })
        assertEquals(0, server.requestCount)
    }

    @Test
    fun `says when the server cannot be reached`() = runBlocking {
        server.close()
        assertEquals(Failure.Unreachable, failureOf { api.beginPairing(DeviceKind.Tv) })
        assertEquals(DeviceCheck.Unreachable, api.checkDevice(TOKEN, 8_000))
    }
}
