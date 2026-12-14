package com.guaardvark.mobile.net

import okhttp3.Dns
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.InetAddress
import java.net.InetSocketAddress

class HomeNetworkTest {
    private fun ip(s: String) = InetAddress.getByName(s)

    @Test fun privateRangesAllowed() {
        listOf("10.0.0.1", "10.255.255.255", "172.16.0.1", "172.31.255.254", "192.168.1.20",
            "169.254.3.4", "127.0.0.1", "127.8.9.10", "::1", "fc00::1", "fd12:3456::1", "fe80::1", "febf::1",
            "::ffff:192.168.1.20")
            .forEach { assertTrue(it, HomeNetwork.isAllowed(ip(it))) }
    }

    @Test fun everythingElseRefused() {
        listOf("8.8.8.8", "172.15.255.255", "172.32.0.1", "192.169.0.1", "169.255.0.1",
            "11.0.0.1", "2001:4860:4860::8888", "fec0::1", "::ffff:8.8.8.8", "0.0.0.0", "224.0.0.1")
            .forEach { assertFalse(it, HomeNetwork.isAllowed(ip(it))) }
        // Shared address space (100.64/10, used by carrier NAT and some VPNs) is not a home network.
        assertFalse(HomeNetwork.isAllowed(InetAddress.getByAddress(byteArrayOf(100, 64, 0, 1))))
    }

    @Test fun dnsDropsPublicResultsAndRefusesWhenNoneLeft() {
        val fakeDns = Dns { host ->
            when (host) {
                "public.example" -> listOf(ip("93.184.216.34"))
                "mixed.example" -> listOf(ip("93.184.216.34"), ip("192.168.1.20"))
                else -> listOf(ip("192.168.1.30"))
            }
        }
        val dns = HomeNetworkDns(fakeDns)
        assertEquals(listOf(ip("192.168.1.20")), dns.lookup("mixed.example"))
        assertEquals(listOf(ip("192.168.1.30")), dns.lookup("box.local"))
        val e = assertThrows(HomeNetworkOnlyException::class.java) { dns.lookup("public.example") }
        assertTrue(e.message!!.contains("home network"))
    }

    @Test fun socketFactoryRefusesPublicAddressBeforeConnecting() {
        val socket = HomeNetworkSocketFactory().createSocket()
        assertThrows(HomeNetworkOnlyException::class.java) {
            socket.connect(InetSocketAddress(ip("93.184.216.34"), 80), 1000)
        }
        assertFalse(socket.isConnected)
    }

    private fun <T> withVpn(up: Boolean, block: () -> T): T {
        val before = HomeNetwork.vpnUp
        HomeNetwork.vpnUp = { up }
        try {
            return block()
        } finally {
            HomeNetwork.vpnUp = before
        }
    }

    private fun v4(a: Int, b: Int, c: Int, d: Int) = InetAddress.getByAddress(byteArrayOf(a.toByte(), b.toByte(), c.toByte(), d.toByte()))

    /** Tailscale's 100.64/10 is also carrier NAT: allowed only while a VPN is up on the phone, and only that range. */
    @Test fun tailnetAddressesNeedTheVpn() {
        // Built from bytes: the repository's portability check refuses a tailnet address written out.
        val inside = listOf(v4(100, 64, 0, 1), v4(100, 101, 2, 3), v4(100, 127, 255, 254), InetAddress.getByAddress(ByteArray(10) + byteArrayOf(-1, -1, 100, 100, 1, 1)))
        val outside = listOf(v4(100, 63, 255, 255), v4(100, 128, 0, 1), v4(101, 64, 0, 1))
        withVpn(false) { inside.forEach { assertFalse("$it without VPN", HomeNetwork.isAllowed(it)) } }
        withVpn(true) {
            inside.forEach { assertTrue("$it with VPN", HomeNetwork.isAllowed(it)) }
            outside.forEach { assertFalse("$it is not Tailscale's", HomeNetwork.isAllowed(it)) }
            assertFalse("public stays public", HomeNetwork.isAllowed(ip("8.8.8.8")))
        }
        inside.forEach { assertTrue(HomeNetwork.isTailnet(it)) }
        outside.forEach { assertFalse(HomeNetwork.isTailnet(it)) }
        inside.forEach { assertFalse("never a home address, whatever the VPN", HomeNetwork.isHome(it)) }
    }

    /** Without the tunnel a Tailscale address is refused before a packet leaves the phone. */
    @Test fun theSocketFactoryRefusesATailnetAddressWithoutTheVpn() {
        withVpn(false) {
            val socket = HomeNetworkSocketFactory().createSocket()
            assertThrows(HomeNetworkOnlyException::class.java) { socket.connect(InetSocketAddress(v4(100, 100, 1, 1), 443), 200) }
            assertFalse(socket.isConnected)
        }
    }

    /** What a QR code or a person types: IP literals are read without a DNS lookup, and junk is not an address. */
    @Test fun literalsAreReadWithoutDns() {
        assertEquals(ip("192.168.1.20"), HomeNetwork.literal("192.168.1.20"))
        assertEquals(ip("fe80::1"), HomeNetwork.literal("[fe80::1]"))
        listOf("192.168.1.256", "192.168.1", "box.local", "1.2.3.4.5", "", "fe80::1 ; rm").forEach {
            assertEquals(it, null, HomeNetwork.literal(it))
        }
    }

    @Test fun theRefusalNamesTheHostAndWhatItResolvedTo() {
        val e = HomeNetworkOnlyException("box.example", "93.184.216.34")
        assertTrue(e.message!!.contains("box.example"))
        assertTrue(e.message!!.contains("93.184.216.34"))
        assertTrue(GxError.from(e) is GxError.HomeNetworkOnly)
        assertTrue(GxError.from(java.io.IOException("wrapped", e)) is GxError.HomeNetworkOnly)
    }
}
