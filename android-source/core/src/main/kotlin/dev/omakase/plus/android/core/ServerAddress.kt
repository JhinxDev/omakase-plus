package dev.omakase.plus.android.core

import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/**
 * A server the app may talk to: an HTTPS origin without a page path, query or user name.
 * The same rules as the Apple apps (FixtureOrigin).
 */
class ServerAddress private constructor(private val url: HttpUrl) {
    /** `https://host` or `https://host:port`, as it is saved and shown. */
    val origin: String = url.toString().removeSuffix("/")

    val host: String = url.host

    /** An address under the library interface, for example `device` or `profile`. */
    fun endpoint(path: String): HttpUrl =
        url.newBuilder().addPathSegments("$LIBRARY_PATH/$path").build()

    /** The web page where a signed-in person approves the code. */
    fun approvalUrl(code: String): String =
        url.newBuilder()
            .addPathSegments("plus/native-tv-library")
            .addQueryParameter("code", code)
            .build()
            .toString()

    override fun equals(other: Any?): Boolean = other is ServerAddress && other.url == url

    override fun hashCode(): Int = url.hashCode()

    override fun toString(): String = origin

    companion object {
        /** What the address field holds before anyone types. */
        const val PREFIX = "https://"

        private const val LIBRARY_PATH = "plus/api/native-tv-test/v1/library"

        /** Null when the text is not a plain HTTPS server address. */
        fun parse(text: String): ServerAddress? {
            val value = text.trim()
            if (!value.startsWith(PREFIX, ignoreCase = true)) return null
            val authority = value.substring(PREFIX.length).removeSuffix("/")
            // Checked on the text: the parser would quietly repair a backslash or an empty user name.
            if (authority.isEmpty() || authority.any { it.isWhitespace() || it.isISOControl() || it in "/\\?#@" }) {
                return null
            }
            val url = (PREFIX + authority).toHttpUrlOrNull() ?: return null
            return ServerAddress(url)
        }
    }
}
