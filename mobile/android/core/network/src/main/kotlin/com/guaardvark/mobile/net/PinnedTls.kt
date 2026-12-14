package com.guaardvark.mobile.net

import okhttp3.OkHttpClient
import java.net.Socket
import java.security.KeyStore
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.Base64
import javax.net.ssl.HostnameVerifier
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLEngine
import javax.net.ssl.SSLSession
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509ExtendedTrustManager
import javax.net.ssl.X509TrustManager

/**
 * How a paired machine proves itself on the home network. Its Remote Access service shows a
 * certificate no authority signed; the pairing QR, read off the machine's own screen, carries
 * that certificate's SHA-256 fingerprint ([pin], base64url without padding).
 *
 * For a home-network address (an IP literal in the private ranges) the connection is accepted
 * only when the certificate shown is exactly the pinned one; the system's authorities are not
 * consulted, so nothing else on the network can stand in for the machine. For every other host
 * (the machine's Tailscale name, a picture link) the system's authorities and the usual name
 * check apply, and the pinned certificate proves nothing there.
 */
class PinnedTls(val pin: String) {

    fun matches(certificate: java.security.cert.Certificate?): Boolean =
        certificate != null && MessageDigest.isEqual(fingerprint(certificate).toByteArray(), pin.toByteArray())

    /** Accepts the pinned certificate; anything else goes to the system's trust manager unchanged. */
    private inner class Trust(private val system: X509TrustManager) : X509ExtendedTrustManager() {
        private val extended = system as? X509ExtendedTrustManager

        override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
            if (!matches(chain.firstOrNull())) system.checkServerTrusted(chain, authType)
        }

        override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String, socket: Socket?) {
            if (matches(chain.firstOrNull())) return
            if (extended != null) extended.checkServerTrusted(chain, authType, socket) else system.checkServerTrusted(chain, authType)
        }

        override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String, engine: SSLEngine?) {
            if (matches(chain.firstOrNull())) return
            if (extended != null) extended.checkServerTrusted(chain, authType, engine) else system.checkServerTrusted(chain, authType)
        }

        override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) =
            throw CertificateException("client certificates are not used")

        override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String, socket: Socket?) =
            throw CertificateException("client certificates are not used")

        override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String, engine: SSLEngine?) =
            throw CertificateException("client certificates are not used")

        override fun getAcceptedIssuers(): Array<X509Certificate> = system.acceptedIssuers
    }

    /**
     * The second half of the rule, where the host is known: a home-network address must show the
     * pinned certificate whatever else would vouch for it, and no other host may use it.
     */
    private val usual: HostnameVerifier = OkHttpClient.Builder().build().hostnameVerifier

    val hostnameVerifier = HostnameVerifier { hostname: String, session: SSLSession ->
        val shown = runCatching { session.peerCertificates.firstOrNull() }.getOrNull()
        if (isHomeAddress(hostname)) matches(shown) else usual.verify(hostname, session)
    }

    fun applyTo(builder: OkHttpClient.Builder): OkHttpClient.Builder {
        val trust = Trust(systemTrustManager())
        val context = SSLContext.getInstance("TLS").apply { init(null, arrayOf(trust), null) }
        return builder.sslSocketFactory(context.socketFactory, trust).hostnameVerifier(hostnameVerifier)
    }

    companion object {
        /** SHA-256 of the certificate's DER bytes, base64url without padding: the form the QR carries. */
        fun fingerprint(certificate: java.security.cert.Certificate): String =
            Base64.getUrlEncoder().withoutPadding().encodeToString(MessageDigest.getInstance("SHA-256").digest(certificate.encoded))

        /** True for text that could be a fingerprint: 32 bytes in base64url. */
        fun isFingerprint(text: String): Boolean =
            text.length == 43 && runCatching { Base64.getUrlDecoder().decode(text).size == 32 }.getOrDefault(false)

        /** True for an IP literal in the home-network ranges (never Tailscale's). */
        fun isHomeAddress(host: String): Boolean {
            val ip = HomeNetwork.literal(host) ?: return false
            return HomeNetwork.isHome(ip) && !HomeNetwork.isTailnet(ip)
        }

        private fun systemTrustManager(): X509TrustManager {
            val factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
            factory.init(null as KeyStore?)
            return factory.trustManagers.filterIsInstance<X509TrustManager>().first()
        }
    }
}
