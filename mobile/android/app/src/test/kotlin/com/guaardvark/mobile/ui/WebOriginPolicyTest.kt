package com.guaardvark.mobile.ui

import com.guaardvark.mobile.net.MachineAddress
import com.guaardvark.mobile.ui.web.WebOriginPolicy
import com.guaardvark.mobile.ui.web.WebOriginPolicy.Decision
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.InetAddress

class WebOriginPolicyTest {
    private val policy = WebOriginPolicy(
        listOf(MachineAddress("192.168.1.20", 5000, 5173)),
        resolve = { host ->
            when (host) {
                "box.local" -> listOf(InetAddress.getByName("192.168.1.20"))
                "evil.example" -> listOf(InetAddress.getByName("93.184.216.34"))
                else -> throw java.net.UnknownHostException(host)
            }
        },
    )

    @Test fun machineOriginsStayInTheWebView() {
        assertEquals(Decision.MACHINE, policy.decide("http://192.168.1.20:5173/chat"))
        assertEquals(Decision.MACHINE, policy.decide("http://192.168.1.20:5000/api/outputs/x.png"))
        assertEquals(Decision.MACHINE, policy.decide("blob:http://192.168.1.20:5173/1234"))
        assertEquals(Decision.MACHINE, policy.decide("about:blank"))
    }

    @Test fun otherOriginsGoToTheBrowserOrNowhere() {
        assertEquals(Decision.EXTERNAL, policy.decide("https://github.com/guaardvark/guaardvark"))
        assertEquals(Decision.EXTERNAL, policy.decide("http://192.168.1.20:8080/"))
        assertEquals(Decision.EXTERNAL, policy.decide("http://192.168.1.21:5173/"))
        assertEquals(Decision.BLOCK, policy.decide("file:///sdcard/x"))
        assertEquals(Decision.BLOCK, policy.decide("intent://scan#Intent;end"))
        assertEquals(Decision.BLOCK, policy.decide("javascript:alert(1)"))
        assertEquals(Decision.BLOCK, policy.decide("blob:https://evil.example/1"))
    }

    @Test fun hostMustResolveToTheHomeNetwork() {
        assertTrue(policy.hostAllowed("192.168.1.20"))
        assertTrue(policy.hostAllowed("box.local"))
        assertFalse(policy.hostAllowed("evil.example"))
        assertFalse(policy.hostAllowed("8.8.8.8"))
        assertFalse(policy.hostAllowed("unknown.example"))
    }
}
