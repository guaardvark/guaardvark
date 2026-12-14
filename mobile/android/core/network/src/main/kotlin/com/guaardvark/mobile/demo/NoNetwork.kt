package com.guaardvark.mobile.demo

import okhttp3.Dns
import java.io.IOException
import java.net.InetAddress
import java.net.Socket
import javax.net.SocketFactory

/** Thrown when a demo client is asked to look a name up or open a socket. */
class DemoHasNoNetworkException(what: String) : IOException("The demo does not use the network ($what).")

/**
 * The lookup and the socket factory of a demo client. [DemoMachine.interceptor]
 * answers every request before either is reached; these refuse if one ever is.
 */
object NoNetwork {
    val dns = Dns { host -> throw DemoHasNoNetworkException("lookup of $host") }

    val sockets: SocketFactory = object : SocketFactory() {
        override fun createSocket(): Socket = throw DemoHasNoNetworkException("socket")
        override fun createSocket(host: String, port: Int): Socket = throw DemoHasNoNetworkException("socket to $host")
        override fun createSocket(host: String, port: Int, localHost: InetAddress?, localPort: Int): Socket = throw DemoHasNoNetworkException("socket to $host")
        override fun createSocket(host: InetAddress, port: Int): Socket = throw DemoHasNoNetworkException("socket")
        override fun createSocket(address: InetAddress, port: Int, localAddress: InetAddress?, localPort: Int): Socket = throw DemoHasNoNetworkException("socket")
    }
}
