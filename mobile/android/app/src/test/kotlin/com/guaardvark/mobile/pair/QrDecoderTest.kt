package com.guaardvark.mobile.pair

import com.google.zxing.BarcodeFormat
import com.google.zxing.qrcode.QRCodeWriter
import com.guaardvark.mobile.net.PairingInvite
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** Frames as the camera hands them over: a brightness plane whose rows may be wider than the picture. */
class QrDecoderTest {
    private val decoder = QrDecoder()

    /** Paints dark modules into a white frame, each [scale] pixels wide, with [pad] spare bytes per row. */
    private fun frame(modules: List<BooleanArray>, scale: Int = 6, margin: Int = 40, pad: Int = 0): Triple<ByteArray, Int, Pair<Int, Int>> {
        val side = modules.size * scale + margin * 2
        val stride = side + pad
        val luma = ByteArray(stride * side) { 0xF0.toByte() }
        for ((y, row) in modules.withIndex()) for ((x, dark) in row.withIndex()) {
            if (!dark) continue
            for (dy in 0 until scale) for (dx in 0 until scale) luma[(margin + y * scale + dy) * stride + margin + x * scale + dx] = 0x10
        }
        return Triple(luma, stride, side to side)
    }

    private fun zxingModules(text: String): List<BooleanArray> {
        val m = QRCodeWriter().encode(text, BarcodeFormat.QR_CODE, 0, 0, mapOf(com.google.zxing.EncodeHintType.MARGIN to 0))
        return (0 until m.height).map { y -> BooleanArray(m.width) { x -> m[x, y] } }
    }

    /** A code drawn by the machine's own encoder (gvremote/qr.py): its text, then one row of 0/1 per line. */
    private fun machineCode(name: String): Pair<String, List<BooleanArray>> {
        val lines = javaClass.getResource("/pair/$name.txt")!!.readText().trim().lines()
        return lines.first() to lines.drop(1).map { row -> BooleanArray(row.length) { row[it] == '1' } }
    }

    @Test fun readsACodeFromAFrame() {
        val text = "guaardvark://pair?v=2&c=abc&n=box&l=https://10.42.0.1:8211"
        val (luma, stride, size) = frame(zxingModules(text))
        assertEquals(text, decoder.decode(luma, stride, size.first, size.second))
    }

    @Test fun rowPaddingIsNotReadAsPicture() {
        val text = "guaardvark://pair?v=2&c=abc&n=box&l=https://10.42.0.1:8211"
        val (luma, stride, size) = frame(zxingModules(text), pad = 24)
        assertEquals(text, decoder.decode(luma, stride, size.first, size.second))
    }

    @Test fun readsTheCodeTheMachineDraws() {
        val (text, modules) = machineCode("box_qr")
        val (luma, stride, size) = frame(modules)
        assertEquals(text, decoder.decode(luma, stride, size.first, size.second))
        val invite = PairingInvite.parse(text).getOrThrow()
        assertEquals("studio-box", invite.machineName)
        assertEquals(listOf("192.168.1.20", "10.42.0.1"), invite.lan.map { it.host })
        assertEquals("CpbpY9Uo-eyS0fjlxCQ_8UPF2GuvZaPCnqWNHeWqZzw", invite.pin)
    }

    @Test fun readsALargeCodeTheMachineDraws() {
        val (text, modules) = machineCode("box_qr_long")
        val (luma, stride, size) = frame(modules, scale = 4)
        assertEquals(text, decoder.decode(luma, stride, size.first, size.second))
    }

    @Test fun aFrameWithoutACodeIsNull() {
        assertNull(decoder.decode(ByteArray(320 * 240) { (it % 251).toByte() }, 320, 320, 240))
        assertNull(decoder.decode(ByteArray(10), 320, 320, 240))
        assertNull(decoder.decode(ByteArray(0), 0, 0, 0))
    }
}
