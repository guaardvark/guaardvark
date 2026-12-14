package com.guaardvark.mobile.livecheck.prove

import com.guaardvark.mobile.net.MachineAddress
import com.guaardvark.mobile.net.PairingApi
import kotlinx.coroutines.runBlocking
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import kotlin.system.exitProcess

/**
 * Asks a machine's Remote Access service to prove it holds a pairing, the way the app does before
 * it keeps an address from the away-from-home code. GX_PROVE_URL is the service's address and
 * GX_PHONE_TOKEN a paired phone's token; a token the machine does not know must not be proved.
 */
fun main() {
    val ok = runBlocking {
    val url = System.getenv("GX_PROVE_URL")?.trim().orEmpty().toHttpUrl()
    val token = System.getenv("GX_PHONE_TOKEN")?.trim().orEmpty()
    val address = MachineAddress(url.host, apiPort = url.port, https = url.isHttps)
    val http = OkHttpClient()
    val paired = PairingApi.proves(address, token, http)
    val stranger = PairingApi.proves(address, token + "x", http)
    println("proved for the paired token: $paired")
    println("proved for a token the machine does not know: $stranger")
    paired && !stranger
    }
    exitProcess(if (ok) 0 else 1)
}
