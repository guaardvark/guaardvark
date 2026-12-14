package com.guaardvark.mobile.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class MachineAddressTest {
    @Test fun parsesIpWithDefaults() {
        val a = MachineAddress.parse("192.168.1.20", null, null).getOrThrow()
        assertEquals("http://192.168.1.20:5000/", a.apiBase.toString())
        assertEquals("http://192.168.1.20:5173/chat", a.uiUrl("/chat").toString())
    }

    @Test fun portInTextIsTheApiPort() {
        val a = MachineAddress.parse("http://10.0.0.5:5050", null, 5174).getOrThrow()
        assertEquals(5050, a.apiPort)
        assertEquals(5174, a.uiPort)
    }

    @Test fun httpsAndNames() {
        val a = MachineAddress.parse("https://box.local", null, null).getOrThrow()
        assertTrue(a.https)
        assertEquals("https://box.local:5000/", a.apiBase.toString())
    }

    @Test fun ipv6IsBracketed() {
        val a = MachineAddress.parse("fe80::1", null, null).getOrThrow()
        assertEquals("http://[fe80::1]:5000/", a.apiBase.toString())
        val b = MachineAddress.parse("[fd00::5]:6000", null, null).getOrThrow()
        assertEquals(6000, b.apiPort)
    }

    @Test fun publicLiteralRefusedWithHomeNetworkMessage() {
        val r = MachineAddress.parse("8.8.8.8", null, null)
        assertTrue(r.exceptionOrNull() is HomeNetworkOnlyException)
    }

    @Test fun garbageRefused() {
        listOf("", "not an address", "ftp://x", "1.2.3.4:abc", "box:70000").forEach {
            assertTrue(it, MachineAddress.parse(it, null, null).isFailure)
        }
    }
}
