package com.guaardvark.mobile.net

import okhttp3.Dns
import java.io.IOException
import java.net.Inet4Address
import java.net.Inet6Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketAddress
import javax.net.SocketFactory

/**
 * The addresses this version connects to: a home network (private, loopback and
 * link-local ranges), and a Tailscale address while a VPN is up on the phone.
 * Android's network_security_config cannot express ranges, so the check runs
 * here, on the address actually connected.
 */
object HomeNetwork {

    /**
     * Whether a VPN is up on this phone, set once by the app. Tailscale's IPv4 range is
     * also what mobile carriers hand out, so without the tunnel such an address is a
     * stranger on the carrier's network and is refused.
     */
    @Volatile
    var vpnUp: () -> Boolean = { false }

    /** True for 10/8, 172.16/12, 192.168/16, 169.254/16, 127/8, ::1, fc00::/7, fe80::/10, and Tailscale's range while a VPN is up. */
    fun isAllowed(address: InetAddress): Boolean = isHome(address) || (isTailnet(address) && vpnUp())

    /** True for Tailscale's IPv4 range (RFC 6598 shared address space); its IPv6 range is inside fc00::/7. */
    fun isTailnet(address: InetAddress): Boolean {
        val b = (address as? Inet4Address)?.address ?: (address as? Inet6Address)?.let { embeddedV4(it.address) } ?: return false
        return (b[0].toInt() and 0xff) == 100 && (b[1].toInt() and 0xc0) == 0x40
    }

    /** True for the home-network ranges alone, whatever the VPN state. */
    fun isHome(address: InetAddress): Boolean {
        val b = address.address
        return when (address) {
            is Inet4Address -> isAllowedV4(b)
            is Inet6Address -> {
                val v4 = embeddedV4(b)
                when {
                    v4 != null -> isAllowedV4(v4)
                    address.isLoopbackAddress -> true
                    (b[0].toInt() and 0xfe) == 0xfc -> true
                    (b[0].toInt() and 0xff) == 0xfe && (b[1].toInt() and 0xc0) == 0x80 -> true
                    else -> false
                }
            }
            else -> false
        }
    }

    private fun isAllowedV4(b: ByteArray): Boolean {
        val a0 = b[0].toInt() and 0xff
        val a1 = b[1].toInt() and 0xff
        return a0 == 10 || a0 == 127 ||
            (a0 == 172 && a1 in 16..31) ||
            (a0 == 192 && a1 == 168) ||
            (a0 == 169 && a1 == 254)
    }

    /** The IPv4 address inside an IPv4-mapped IPv6 address (::ffff:a.b.c.d), else null. */
    private fun embeddedV4(b: ByteArray): ByteArray? {
        if (b.size != 16) return null
        for (i in 0 until 10) if (b[i].toInt() != 0) return null
        if ((b[10].toInt() and 0xff) != 0xff || (b[11].toInt() and 0xff) != 0xff) return null
        return b.copyOfRange(12, 16)
    }

    /** True when [host] is an IP literal (v4, or v6 with or without brackets). */
    fun isIpLiteral(host: String): Boolean = literal(host) != null

    /** The address for an IP literal without a DNS lookup, else null. */
    fun literal(host: String): InetAddress? {
        val h = host.removePrefix("[").removeSuffix("]")
        val v4 = Regex("""^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$""").matchEntire(h)
        if (v4 != null) {
            val parts = v4.groupValues.drop(1).map { it.toInt() }
            if (parts.any { it > 255 }) return null
            return InetAddress.getByAddress(parts.map { it.toByte() }.toByteArray())
        }
        if (h.contains(':') && h.all { it.isLetterOrDigit() || it == ':' || it == '.' || it == '%' }) {
            return runCatching { InetAddress.getByName(h.substringBefore('%')) }.getOrNull()
        }
        return null
    }
}

/** Thrown when a machine's address, as connected, is outside the home network. */
class HomeNetworkOnlyException(val host: String, val resolved: String?) : IOException(
    "This version connects to machines on your home network only; $host" +
        (if (resolved != null && resolved != host) " is $resolved, which" else "") +
        " is not a home-network address."
)

/** Keeps only home-network results of a lookup; none left is a refusal, before any byte is sent. */
class HomeNetworkDns(private val delegate: Dns = Dns.SYSTEM) : Dns {
    override fun lookup(hostname: String): List<InetAddress> {
        val all = delegate.lookup(hostname)
        val allowed = all.filter(HomeNetwork::isAllowed)
        if (allowed.isEmpty()) throw HomeNetworkOnlyException(hostname, all.firstOrNull()?.hostAddress)
        return allowed
    }
}

/**
 * Checks the address of every socket at connect time, so nothing that bypasses
 * [HomeNetworkDns] (a literal, a proxy route) reaches an address outside the range.
 */
class HomeNetworkSocketFactory : SocketFactory() {
    override fun createSocket(): Socket = GuardedSocket()
    override fun createSocket(host: String, port: Int): Socket =
        GuardedSocket().apply { connect(InetSocketAddress(host, port)) }
    override fun createSocket(host: String, port: Int, localHost: InetAddress?, localPort: Int): Socket =
        GuardedSocket().apply {
            bind(InetSocketAddress(localHost, localPort))
            connect(InetSocketAddress(host, port))
        }
    override fun createSocket(host: InetAddress, port: Int): Socket =
        GuardedSocket().apply { connect(InetSocketAddress(host, port)) }
    override fun createSocket(address: InetAddress, port: Int, localAddress: InetAddress?, localPort: Int): Socket =
        GuardedSocket().apply {
            bind(InetSocketAddress(localAddress, localPort))
            connect(InetSocketAddress(address, port))
        }

    private class GuardedSocket : Socket() {
        override fun connect(endpoint: SocketAddress?, timeout: Int) {
            val target = endpoint as? InetSocketAddress
            val address = target?.address
            if (address == null || !HomeNetwork.isAllowed(address)) {
                throw HomeNetworkOnlyException(target?.hostString ?: "?", address?.hostAddress)
            }
            super.connect(endpoint, timeout)
        }
    }
}
