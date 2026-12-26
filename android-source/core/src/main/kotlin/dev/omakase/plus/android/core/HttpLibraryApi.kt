package dev.omakase.plus.android.core

import java.io.IOException
import java.security.cert.CertificateException
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLPeerUnverifiedException
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlinx.coroutines.suspendCancellableCoroutine
import okhttp3.Call
import okhttp3.Callback
import okhttp3.CookieJar
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response

private const val MAX_BYTES = 4_096L
private const val BEGIN_TIMEOUT_MILLIS = 15_000L
private const val REQUEST_TIMEOUT_MILLIS = 8_000L

/**
 * The library interface over HTTPS. No redirects, no cookies, no cache and small answers only,
 * as in the Apple apps. Nothing here logs.
 */
class HttpLibraryApi(private val address: ServerAddress, client: OkHttpClient) : LibraryApi {
    private val client = client.newBuilder()
        .followRedirects(false)
        .followSslRedirects(false)
        .cookieJar(CookieJar.NO_COOKIES)
        .cache(null)
        .build()

    override suspend fun beginPairing(kind: DeviceKind): DeviceBegin {
        val url = address.endpoint("device").newBuilder().addQueryParameter("kind", kind.wire).build()
        val answer = send(Request.Builder().url(url).post(ByteArray(0).toRequestBody()).build(), BEGIN_TIMEOUT_MILLIS)
        if (answer.code == 422) throw ApiException(Failure.ServerTooOld, answer.detail())
        return answer.read<DeviceBegin>().takeIf { it.isValid } ?: throw ApiException(Failure.BadAnswer)
    }

    override suspend fun checkDevice(token: String, timeoutMillis: Long): DeviceCheck =
        try {
            val answer = send(request("device", token).build(), timeoutMillis)
            when (answer.code) {
                202 -> DeviceCheck.Pending
                502, 503, 504 -> DeviceCheck.Unreachable
                401 -> DeviceCheck.Refused
                else -> if (answer.read<DeviceLinked>().isValid) {
                    DeviceCheck.Approved
                } else {
                    DeviceCheck.Failed(Failure.BadAnswer)
                }
            }
        } catch (error: ApiException) {
            if (error.failure == Failure.Unreachable) DeviceCheck.Unreachable else DeviceCheck.Failed(error.failure)
        }

    override suspend fun profile(token: String): Profile =
        send(request("profile", token).build(), REQUEST_TIMEOUT_MILLIS).read<Profile>().checked()
            ?: throw ApiException(Failure.BadAnswer)

    override suspend fun unlink(token: String) {
        val request = request("unlink", token).post(ByteArray(0).toRequestBody()).build()
        if (!send(request, REQUEST_TIMEOUT_MILLIS).read<Unlinked>().unlinked) throw ApiException(Failure.BadAnswer)
    }

    private fun request(path: String, token: String): Request.Builder =
        Request.Builder().url(address.endpoint(path)).header("Authorization", "Bearer $token")

    private suspend fun send(request: Request, timeoutMillis: Long): Answer {
        val call = client.newCall(request)
        // Zero would mean no limit at all.
        call.timeout().timeout(timeoutMillis.coerceAtLeast(1), TimeUnit.MILLISECONDS)
        return try {
            call.answer()
        } catch (error: IOException) {
            throw ApiException(if (error.isCertificateProblem()) Failure.Certificate else Failure.Unreachable)
        }
    }
}

/** [body] is null when the answer was larger than any of these may be. */
private class Answer(val code: Int, val body: String?) {
    fun detail(): String? = body?.let {
        try {
            wireJson.decodeFromString<ErrorAnswer>(it).message
        } catch (_: IllegalArgumentException) {
            null
        }
    }

    inline fun <reified T> read(): T {
        if (code != 200) throw ApiException(failureFor(code), detail())
        val text = body ?: throw ApiException(Failure.BadAnswer)
        return try {
            wireJson.decodeFromString<T>(text)
        } catch (_: IllegalArgumentException) {
            // SerializationException is one too.
            throw ApiException(Failure.BadAnswer)
        }
    }
}

private fun failureFor(code: Int): Failure = when (code) {
    401 -> Failure.Unauthorized
    404 -> Failure.NotOffered
    429 -> Failure.Busy
    502, 503, 504 -> Failure.Unreachable
    else -> Failure.BadAnswer
}

/**
 * A host with several addresses can fail differently on each, and OkHttp then attaches the
 * certificate failure to a "connection refused" from another one. So the whole tree is searched.
 */
private fun Throwable.isCertificateProblem(depth: Int = 0): Boolean =
    this is SSLPeerUnverifiedException ||
        this is CertificateException ||
        depth < 6 &&
        (cause?.isCertificateProblem(depth + 1) == true || suppressed.any { it.isCertificateProblem(depth + 1) })

/** Waits for the call without blocking the caller's thread; cancelling the caller cancels the call. */
private suspend fun Call.answer(): Answer = suspendCancellableCoroutine { continuation ->
    continuation.invokeOnCancellation { cancel() }
    enqueue(object : Callback {
        override fun onFailure(call: Call, e: IOException) = continuation.resumeWithException(e)

        override fun onResponse(call: Call, response: Response) {
            try {
                val answer = response.use {
                    val source = it.body.source()
                    val tooLarge = source.request(MAX_BYTES + 1)
                    Answer(it.code, if (tooLarge) null else source.buffer.readUtf8())
                }
                continuation.resume(answer)
            } catch (error: IOException) {
                continuation.resumeWithException(error)
            }
        }
    })
}
