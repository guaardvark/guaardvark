package com.guaardvark.mobile.approval

import com.guaardvark.mobile.net.VoiceApprovalDto
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.util.Base64

class ApprovalStatementTest {
    private val run = VoiceApprovalDto(
        id = "a1", nonce = "n0", member = "claude", action = "run", folder = "/srv/site", text = "rm -rf build", created = 1.0, expires = 1766700000.0,
    )

    private fun text(a: VoiceApprovalDto) = approvalStatement(a)!!.decodeToString()

    @Test fun fieldsInOrderEachWithItsLength() = assertEquals(
        "mcbeak-approval-v1\nid:2:a1\nnonce:2:n0\nmember:6:claude\naction:3:run\nfolder:9:/srv/site\ntext:12:rm -rf build\nexpires:10:1766700000\n",
        text(run),
    )

    @Test fun lengthsCountUtf8BytesNotCharacters() {
        val s = text(run.copy(folder = "/srv/Müller", text = "echo 猫 🎹"))
        assertEquals(true, "\nfolder:12:/srv/Müller\ntext:13:echo 猫 🎹\n" in s)
    }

    @Test fun lineFeedsAndColonsInAValueStayInsideIt() {
        val s = text(run.copy(text = "echo one\nexpires:1:9\n"))
        assertEquals(true, s.endsWith("text:21:echo one\nexpires:1:9\n\nexpires:10:1766700000\n"))
    }

    @Test fun anEmptyValueIsStillALine() = assertEquals(true, "\nfolder:0:\n" in text(run.copy(folder = "")))

    @Test fun aMissingOrUnreadableFieldCannotBeSigned() {
        assertNull(approvalStatement(run.copy(nonce = null)))
        assertNull(approvalStatement(run.copy(text = null)))
        assertNull(approvalStatement(run.copy(expires = null)))
        assertNull(approvalStatement(run.copy(expires = 1766700000.5)))
        assertNull("half a surrogate pair", approvalStatement(run.copy(text = "echo \uD83C")))
    }

    @Test fun approverIdIsTheStartOfTheKeysHash() {
        val spki = Base64.getDecoder().decode("MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE")
        val hex = java.security.MessageDigest.getInstance("SHA-256").digest(spki).joinToString("") { "%02x".format(it) }
        assertEquals(hex.take(16), approverId(spki))
        assertEquals(16, approverId(spki).length)
    }

    @Test fun nothingIsLeftToApproveOnlyWhenEveryListedKeyIsAnEndedOne() {
        assertEquals(true, onlyEndedKeysListed(listOf("old1"), setOf("old1")))
        assertEquals(true, onlyEndedKeysListed(listOf("old1", "old2"), setOf("old1", "old2")))
        assertEquals("a security key can approve", false, onlyEndedKeysListed(listOf("old1", "yubi"), setOf("old1")))
        assertEquals("an empty list takes the next key", false, onlyEndedKeysListed(emptyList(), setOf("old1")))
        assertEquals(false, onlyEndedKeysListed(listOf("other"), emptySet()))
    }

    @Test fun hiddenAndReorderingCharactersAreWrittenOut() {
        assertEquals("rm ‹U+202E›gpj.x\n\tok", visibleText("rm \u202Egpj.x\n\tok"))
        assertEquals("a‹U+200B›b‹U+000D›c‹U+00A0›d‹U+3164›", visibleText("a\u200Bb\rc\u00A0d\u3164"))
        assertEquals("‹U+E0041›", visibleText(String(Character.toChars(0xE0041))))
        assertEquals("echo 猫 🎹 Müller", visibleText("echo 猫 🎹 Müller"))
    }

    @Test fun aLongTextIsShortenedAndSaysSo() {
        assertNull(shortened("ls -la"))
        assertNull(shortened("x".repeat(10), maxChars = 10))
        assertEquals("x".repeat(10), shortened("x".repeat(11), maxChars = 10))
        assertEquals("not inside a character", "abc", shortened("abc🎹d", maxChars = 4))
        assertEquals("one\ntwo", shortened("one\ntwo\nthree", maxLines = 2))
        assertNull(shortened("one\ntwo", maxLines = 2))
    }
}
