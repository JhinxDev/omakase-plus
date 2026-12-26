package dev.omakase.plus.android.core

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonPrimitive

/*
 * The server's answers. Examples of each are in contracts/native-app/ and the tests read them.
 * A newer server may add fields, so unknown ones are ignored.
 */
internal val wireJson = Json { ignoreUnknownKeys = true }

private val DEVICE_TOKEN = Regex("[A-Za-z0-9_-]{43}")
private val USER_CODE = Regex("[A-Z2-9]{4}-[A-Z2-9]{4}")
private const val PAIRING_SECONDS = 300
private const val LINK_SECONDS = 30 * 86_400

internal fun String.isDeviceToken(): Boolean = DEVICE_TOKEN.matches(this)

/** A new code. [deviceToken] is the secret that becomes the sign-in once a person approves. */
@Serializable
data class DeviceBegin(
    @SerialName("device_token") val deviceToken: String,
    @SerialName("user_code") val userCode: String,
    @SerialName("expires_in") val expiresIn: Int,
) {
    val isValid: Boolean
        get() = deviceToken.isDeviceToken() && USER_CODE.matches(userCode) && expiresIn in 1..PAIRING_SECONDS

    // Never print the token.
    override fun toString(): String = "DeviceBegin(userCode=$userCode, expiresIn=$expiresIn)"
}

@Serializable
data class DevicePending(val pending: Boolean)

@Serializable
data class DeviceLinked(@SerialName("expires_in") val expiresIn: Int) {
    val isValid: Boolean get() = expiresIn in 1..LINK_SECONDS
}

/** Who this device is signed in as. */
@Serializable
data class Profile(
    val id: String,
    val name: String,
    @SerialName("has_avatar") val hasAvatar: Boolean,
) {
    /** The profile as it can be shown, or null when the server sent something it never should. */
    fun checked(): Profile? {
        val number = id.toLongOrNull() ?: return null
        if (number <= 0 || number.toString() != id || name.encodeToByteArray().size > 256) return null
        return copy(name = name.trim().ifEmpty { "Profile" })
    }
}

@Serializable
data class Unlinked(val unlinked: Boolean)

/** How the server says no. `detail` is usually a sentence, for a rejected field a list. */
@Serializable
data class ErrorAnswer(val detail: JsonElement? = null) {
    val message: String? get() = (detail as? JsonPrimitive)?.takeIf { it.isString }?.content
}
