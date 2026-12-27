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

    @Test fun aTypedPortWinsOverThePortField() {
        assertEquals(5055, MachineAddress.parse("192.168.1.20:5055", 5000, 5173).getOrThrow().apiPort)
        assertEquals(5055, MachineAddress.parse("http://[fd00::5]:5055/", 5000, 5173).getOrThrow().apiPort)
        assertEquals(5001, MachineAddress.parse("192.168.1.20", 5001, 5173).getOrThrow().apiPort)
    }

    @Test fun theBrowsersPortKeepsTheApiPort() {
        val a = MachineAddress.parse("http://192.168.1.20:5173/settings", 5000, 5173).getOrThrow()
        assertEquals(5000, a.apiPort)
        assertEquals(5173, a.uiPort)
        assertEquals(null, MachineAddress.typedApiPort("192.168.1.20:5173"))
        assertEquals(null, MachineAddress.typedApiPort("fe80::1"))
        assertEquals(5055, MachineAddress.typedApiPort(" http://192.168.1.20:5055/chat "))
    }

    @Test fun mistypedNumbersAreNotTakenForAName() {
        fun problem(text: String) = (MachineAddress.parse(text, 5000, 5173).exceptionOrNull() as InvalidAddress).problem
        listOf("192.168.1.300", "192.168.1", "192.168.1.2.3", "192168120").forEach { assertEquals(it, InvalidAddress.Problem.NUMBERS, problem(it)) }
        assertEquals(InvalidAddress.Problem.PORT, problem("192.168.1.20:70000"))
        assertEquals(InvalidAddress.Problem.PORT, problem("192.168.1.20:abc"))
        assertEquals(InvalidAddress.Problem.NOT_AN_ADDRESS, problem("my computer"))
        assertEquals("box1", MachineAddress.parse("box1", null, null).getOrThrow().host)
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
