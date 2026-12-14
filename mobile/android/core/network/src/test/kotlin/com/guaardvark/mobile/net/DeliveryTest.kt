package com.guaardvark.mobile.net

import org.junit.Assert.assertEquals
import org.junit.Test
import java.io.IOException
import java.net.ConnectException
import java.net.SocketTimeoutException
import java.net.UnknownHostException

class DeliveryTest {
    @Test fun failuresBeforeConnectingAreNotSent() {
        assertEquals(Delivery.NOT_SENT, deliveryOf(ConnectException("Failed to connect to /192.168.1.20:5000")))
        assertEquals(Delivery.NOT_SENT, deliveryOf(UnknownHostException("gx.local")))
        assertEquals(Delivery.NOT_SENT, deliveryOf(SocketTimeoutException("Connect timed out")))
        assertEquals(Delivery.NOT_SENT, deliveryOf(GxError.from(ConnectException("refused"))))
        assertEquals(Delivery.NOT_SENT, deliveryOf(GxError.from(IOException("wrapped", HomeNetworkOnlyException("example.com", "8.8.8.8")))))
    }

    @Test fun anythingAfterConnectingIsUnknown() {
        assertEquals(Delivery.UNKNOWN, deliveryOf(SocketTimeoutException("timeout")))
        assertEquals(Delivery.UNKNOWN, deliveryOf(SocketTimeoutException("Read timed out")))
        assertEquals(Delivery.UNKNOWN, deliveryOf(IOException("unexpected end of stream on http://192.168.1.20:5000/...")))
        assertEquals(Delivery.UNKNOWN, deliveryOf(GxError.from(java.net.SocketException("Connection reset"))))
    }
}
