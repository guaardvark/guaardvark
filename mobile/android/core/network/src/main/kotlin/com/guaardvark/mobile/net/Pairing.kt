package com.guaardvark.mobile.net

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.net.URLDecoder
import java.security.MessageDigest
import java.security.SecureRandom
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * What the QR code on a machine's Remote Access page says:
 *
 *     guaardvark://pair?v=2&c=<code>&n=<machine name>&f=<fingerprint>&l=<LAN URL>&l=<LAN URL>&r=<ts.net URL>
 *
 * [code] works once, for five minutes. [lan] are the machine's https addresses on the home
 * network and [pin] the fingerprint of the certificate they show ([PinnedTls]); [remote] is
 * its https address through Tailscale, absent until the machine has that set up. A QR code
 * can say anything, so only addresses this app would connect to anyway are kept: https to a
 * home-network IP (and only with a fingerprint to check it by), https to a ts.net name.
 */
data class PairingInvite(
    val code: String,
    val machineName: String,
    val lan: List<MachineAddress>,
    val remote: MachineAddress?,
    /** Fingerprint of the certificate the [lan] addresses show; null when there are none. */
    val pin: String? = null,
) {
    /** In the order they are tried: home network first, Tailscale last. */
    val addresses: List<MachineAddress> get() = lan + listOfNotNull(remote)

    /** Why a scanned text is not a usable invite. The last two are an [AwayInvite]'s. */
    enum class Problem { NOT_A_PAIRING_CODE, NEWER_VERSION, NO_ADDRESS, AWAY_NO_MACHINE, AWAY_NOT_PROVEN }

    class Invalid(val problem: Problem) : IllegalArgumentException(problem.name)

    companion object {
        const val PREFIX = "guaardvark://pair?"
        const val VERSION = 2
        /** Tailscale's domain; a machine there is named <machine>.<tailnet>.<this>. */
        const val TAILNET_DOMAIN = "ts.net"
        private const val TAILNET_SUFFIX = ".$TAILNET_DOMAIN"
        internal const val MAX_LENGTH = 2000

        /** key=value pairs of a link's query, percent-decoded; a part that cannot be read is left out. */
        internal fun linkParams(query: String): List<Pair<String, String>> = query.split('&').mapNotNull { part ->
            val eq = part.indexOf('=')
            if (eq <= 0) null else runCatching {
                part.substring(0, eq) to URLDecoder.decode(part.substring(eq + 1), "UTF-8")
            }.getOrNull()
        }

        fun parse(text: String): Result<PairingInvite> {
            val t = text.trim()
            if (t.length > MAX_LENGTH || !t.startsWith(PREFIX, ignoreCase = true)) {
                return Result.failure(Invalid(Problem.NOT_A_PAIRING_CODE))
            }
            val params = linkParams(t.substring(PREFIX.length))
            fun one(key: String) = params.firstOrNull { it.first == key }?.second
            val version = one("v")?.toIntOrNull() ?: return Result.failure(Invalid(Problem.NOT_A_PAIRING_CODE))
            if (version > VERSION) return Result.failure(Invalid(Problem.NEWER_VERSION))
            val code = one("c")?.takeIf { it.isNotBlank() } ?: return Result.failure(Invalid(Problem.NOT_A_PAIRING_CODE))
            val pin = one("f")?.takeIf(PinnedTls::isFingerprint)
            // Without a fingerprint a home-network address could be anyone, so none is kept.
            val lan = if (pin == null) emptyList() else params.filter { it.first == "l" }.mapNotNull { lanAddress(it.second) }.distinct()
            val remote = one("r")?.let(::remoteAddress)
            if (lan.isEmpty() && remote == null) return Result.failure(Invalid(Problem.NO_ADDRESS))
            val name = one("n")?.filter { !it.isISOControl() }?.trim()?.take(60).orEmpty()
            return Result.success(PairingInvite(code, name, lan, remote, pin.takeIf { lan.isNotEmpty() }))
        }

        /** https://<home-network IP>:<port>, or null. Plain http is not accepted. */
        fun lanAddress(url: String): MachineAddress? {
            val u = url.toHttpUrlOrNull() ?: return null
            if (!u.isHttps || !PinnedTls.isHomeAddress(u.host)) return null
            return MachineAddress(u.host, apiPort = u.port, https = true)
        }

        /** True for a machine's name under Tailscale's domain. */
        fun isTailnetName(host: String): Boolean =
            host.endsWith(TAILNET_SUFFIX, ignoreCase = true) && host.length > TAILNET_SUFFIX.length

        /** https to a name under [TAILNET_DOMAIN], or null. */
        fun remoteAddress(url: String): MachineAddress? {
            val u = url.toHttpUrlOrNull() ?: return null
            if (!u.isHttps || !isTailnetName(u.host)) return null
            return MachineAddress(u.host, apiPort = u.port, https = true)
        }
    }
}

/**
 * The second code on a machine's Remote Access page, for a phone that is already paired with it:
 *
 *     guaardvark://away?v=1&n=<machine name>&r=<ts.net URL>&f=<fingerprint>
 *
 * It carries no pairing code and makes no new pairing. It names the machine's address through
 * Tailscale, which a phone paired before the machine had one would otherwise learn only on its
 * next connection at home. [pin] says which saved machine it is for. A QR code can say anything,
 * so the address is kept only after it has answered [PairingApi.proves].
 */
data class AwayInvite(val machineName: String, val remote: MachineAddress, val pin: String?) {
    companion object {
        const val PREFIX = "guaardvark://away?"
        const val VERSION = 1

        fun isAwayCode(text: String): Boolean = text.trim().startsWith(PREFIX, ignoreCase = true)

        fun parse(text: String): Result<AwayInvite> {
            val t = text.trim()
            if (t.length > PairingInvite.MAX_LENGTH || !isAwayCode(t)) {
                return Result.failure(PairingInvite.Invalid(PairingInvite.Problem.NOT_A_PAIRING_CODE))
            }
            val params = PairingInvite.linkParams(t.substring(PREFIX.length))
            fun one(key: String) = params.firstOrNull { it.first == key }?.second
            val version = one("v")?.toIntOrNull()
                ?: return Result.failure(PairingInvite.Invalid(PairingInvite.Problem.NOT_A_PAIRING_CODE))
            if (version > VERSION) return Result.failure(PairingInvite.Invalid(PairingInvite.Problem.NEWER_VERSION))
            val remote = one("r")?.let(PairingInvite::remoteAddress)
                ?: return Result.failure(PairingInvite.Invalid(PairingInvite.Problem.NO_ADDRESS))
            val name = one("n")?.filter { !it.isISOControl() }?.trim()?.take(60).orEmpty()
            return Result.success(AwayInvite(name, remote, one("f")?.takeIf(PinnedTls::isFingerprint)))
        }
    }
}

/** A phone's place on a machine after its code was accepted. [token] is this phone's own key there. */
data class Pairing(
    val token: String,
    val phoneId: String,
    val machineName: String,
    val addresses: List<MachineAddress>,
    /** Fingerprint the home-network addresses were checked against, to keep with the machine. */
    val pin: String? = null,
)

/**
 * The machine's current addresses, as it tells a paired phone. [pin] is the fingerprint its
 * home-network addresses show now (null when it has none, or sends something that is not one);
 * it is read here and not yet acted on.
 */
data class PairedRoutes(val lan: List<MachineAddress>, val remote: MachineAddress?, val pin: String? = null) {
    val addresses: List<MachineAddress> get() = lan + listOfNotNull(remote)
}

/** Home-network addresses first, the Tailscale name last; otherwise the order given. */
fun List<MachineAddress>.homeFirst(): List<MachineAddress> = sortedBy { PairingInvite.isTailnetName(it.host) }

/** The calls a phone makes to a machine's Remote Access service (not to Guaardvark itself). */
object PairingApi {
    private const val REDEEM = "api/remote-access/phone/redeem"
    private const val ME = "api/remote-access/phone/me"
    private const val FORGET = "api/remote-access/phone/forget"
    private const val PROVE = "api/remote-access/phone/prove"
    private const val PROOF_ID_LABEL = "gvremote-phone:"
    private val JSON = "application/json".toMediaType()

    /**
     * Hands the invite's code to the machine, at the first of its addresses that answers,
     * and returns this phone's token. A refusal (used, expired, unknown code) is final and
     * thrown as the machine worded it; an address that does not answer moves on to the next.
     */
    suspend fun redeem(
        invite: PairingInvite,
        deviceName: String,
        clientFor: (MachineAddress) -> OkHttpClient,
    ): Pairing = withContext(Dispatchers.IO) {
        val body = buildJsonObject { put("code", invite.code); put("device_name", deviceName) }.toString()
        var last: GxError? = null
        for (address in invite.addresses) {
            val url = address.apiBase.resolve(REDEEM) ?: continue
            try {
                clientFor(address).newCall(Request.Builder().url(url).post(body.toRequestBody(JSON)).build()).execute().use { r ->
                    val text = r.body.string()
                    if (!r.isSuccessful) throw RefusalParser.parse(r.code, text, "/$REDEEM")
                    val obj = GxJson.parseToJsonElement(text).jsonObject
                    val token = obj.str("token") ?: throw GxError.Malformed(IllegalStateException("no token in the answer"))
                    return@withContext Pairing(
                        token = token,
                        phoneId = obj.str("phone_id").orEmpty(),
                        machineName = obj.str("machine") ?: invite.machineName,
                        // The address that answered goes first; home-network addresses stay ahead of Tailscale.
                        addresses = (listOf(address) + invite.addresses).distinct().homeFirst(),
                        pin = invite.pin,
                    )
                }
            } catch (t: Throwable) {
                when (val e = GxError.from(t)) {
                    // An address that is not there, or is not the machine, was told nothing: try the next.
                    is GxError.Unreachable, is GxError.HomeNetworkOnly, is GxError.Untrusted -> last = e
                    else -> throw e
                }
            }
        }
        throw last ?: GxError.Unreachable(IllegalStateException("no address to try"))
    }

    /** The machine's addresses now: a phone paired before Tailscale was set up learns the ts.net one here. */
    suspend fun routes(client: GxClient): PairedRoutes = withContext(Dispatchers.IO) {
        val url = client.address.apiBase.resolve(ME) ?: error("bad base")
        try {
            client.http.newCall(Request.Builder().url(url).build()).execute().use { r ->
                val text = r.body.string()
                if (!r.isSuccessful) throw RefusalParser.parse(r.code, text, "/$ME")
                val obj = GxJson.parseToJsonElement(text).jsonObject
                val lan = runCatching { obj["lan"]?.jsonArray?.mapNotNull { it.jsonPrimitive.contentOrNull?.let(PairingInvite::lanAddress) } }
                    .getOrNull().orEmpty()
                PairedRoutes(lan.distinct(), obj.str("remote")?.let(PairingInvite::remoteAddress), obj.str("fingerprint")?.takeIf(PinnedTls::isFingerprint))
            }
        } catch (t: Throwable) {
            throw GxError.from(t)
        }
    }

    /**
     * True when [address] is the machine that holds this phone's pairing. The phone sends a name
     * for itself that only the two of them can make from [token] and a nonce; the machine answers
     * with HMAC-SHA256 of the nonce, keyed by the SHA-256 of the token. The token itself is not
     * sent, so an address that is not the machine learns nothing it could use. [http] must be a
     * client that adds no key to its requests.
     */
    suspend fun proves(address: MachineAddress, token: String, http: OkHttpClient): Boolean = withContext(Dispatchers.IO) {
        val url = address.apiBase.resolve(PROVE) ?: return@withContext false
        val digest = sha256Hex(token)
        val nonce = ByteArray(32).also { SecureRandom().nextBytes(it) }.toHex()
        val body = buildJsonObject { put("phone", sha256Hex(PROOF_ID_LABEL + digest)); put("nonce", nonce) }.toString()
        try {
            http.newCall(Request.Builder().url(url).post(body.toRequestBody(JSON)).build()).execute().use { r ->
                val text = r.body.string()
                if (!r.isSuccessful) throw RefusalParser.parse(r.code, text, "/$PROVE")
                val given = GxJson.parseToJsonElement(text).jsonObject.str("proof").orEmpty()
                val mac = Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(digest.toByteArray(Charsets.US_ASCII), "HmacSHA256")) }
                val want = mac.doFinal(nonce.toByteArray(Charsets.UTF_8)).toHex()
                MessageDigest.isEqual(want.toByteArray(Charsets.US_ASCII), given.lowercase().toByteArray(Charsets.US_ASCII))
            }
        } catch (t: Throwable) {
            throw GxError.from(t)
        }
    }

    private fun sha256Hex(text: String): String =
        MessageDigest.getInstance("SHA-256").digest(text.toByteArray(Charsets.UTF_8)).toHex()

    private fun ByteArray.toHex(): String = joinToString("") { "%02x".format(it) }

    /** Tells the machine to drop this phone's token. */
    suspend fun forget(client: GxClient): Unit = withContext(Dispatchers.IO) {
        val url = client.address.apiBase.resolve(FORGET) ?: error("bad base")
        try {
            client.httpOnce.newCall(Request.Builder().url(url).post("{}".toRequestBody(JSON)).build()).execute().use { r ->
                if (!r.isSuccessful) throw RefusalParser.parse(r.code, r.body.string(), "/$FORGET")
            }
        } catch (t: Throwable) {
            throw GxError.from(t)
        }
    }

    private fun JsonObject.str(key: String): String? = runCatching { this[key]?.jsonPrimitive?.contentOrNull }.getOrNull()
}
