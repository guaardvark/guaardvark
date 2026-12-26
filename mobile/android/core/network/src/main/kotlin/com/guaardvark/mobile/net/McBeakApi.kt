package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST

/**
 * The approval routes of the McBeak extension (its docs/APPROVALS.md). A machine without McBeak,
 * or with one from before approvals, answers 404.
 */
interface McBeakApi {
    @GET("api/mcbeak/approvals")
    suspend fun approvals(): Response<Envelope<VoiceApprovalsDto>>

    /** 403 for a signature that does not match or a key that is not on the list, 404 for an approval that is gone or has lapsed, 409 when McBeak is not running. */
    @POST("api/mcbeak/approvals/answer")
    suspend fun answer(@Body body: VoiceAnswerBody): Response<Envelope<VoiceStateDto>>

    /** 403 for a wrong or lapsed code, and for a key McBeak cannot use. */
    @POST("api/mcbeak/approvals/enroll")
    suspend fun enroll(@Body body: VoiceEnrollBody): Response<Envelope<VoiceStateDto>>
}

@Serializable
data class VoiceApprovalsDto(
    val running: Boolean = false,
    val pending: List<VoiceApprovalDto> = emptyList(),
    val approvers: List<VoiceApproverDto> = emptyList(),
)

/** One action an assistant is waiting to take. Times are Unix seconds on the machine's clock. */
@Serializable
data class VoiceApprovalDto(
    val id: String? = null,
    val nonce: String? = null,
    val member: String? = null,
    val action: String? = null,
    val folder: String? = null,
    val text: String? = null,
    val created: Double? = null,
    val expires: Double? = null,
)

@Serializable
data class VoiceApproverDto(val id: String? = null, val name: String? = null, val kind: String? = null)

/** [approver] and [signature] (base64 DER) go with an approval only; declining needs neither. */
@Serializable
data class VoiceAnswerBody(val id: String, val approve: Boolean, val approver: String? = null, val signature: String? = null)

/** [publicKey] is the base64 SubjectPublicKeyInfo. */
@Serializable
data class VoiceEnrollBody(val code: String, val name: String, @SerialName("public_key") val publicKey: String, val kind: String = "phone")

@Serializable
data class VoiceStateDto(val state: String? = null, val approver: String? = null)

/** The voice team's approvals as one machine told them, with how far its clock is ahead of this phone's when it said the time. */
data class VoiceApprovals(val data: VoiceApprovalsDto, val clockAheadMs: Long?) {
    /** How long [a] still has, or null when that cannot be told. */
    fun timeLeftMs(a: VoiceApprovalDto, phoneNow: Long = System.currentTimeMillis()): Long? =
        a.expires?.let { (it * 1000).toLong() - phoneNow - (clockAheadMs ?: 0) }
}

/**
 * True when McBeak itself said no with a 403. Its routes answer through the backend's
 * response_utils.error_response, whose 403 carries the code FORBIDDEN. A machine that asks for an API
 * key (auth_guard) or a Remote Access that refuses the phone sends a code of its own, such as
 * local_only or phone_not_paired. When reading the approvals McBeak refuses for one reason only: the
 * phone is not paired, since it answers this machine and paired phones.
 */
val GxError.isMcBeakRefusal: Boolean get() = this is GxError.Server && status == 403 && code == "FORBIDDEN"

/** What the voice team is waiting for, or null on a machine without McBeak. */
suspend fun GxClient.voiceApprovals(): VoiceApprovals? {
    var ahead: Long? = null
    return try {
        val data = on(mcbeak, "/api/mcbeak/approvals") {
            approvals().also { r -> ahead = r.headers().getDate("Date")?.let { it.time - System.currentTimeMillis() } }
        }.data
        data?.let { VoiceApprovals(it, ahead) }
    } catch (e: GxError) {
        if (e is GxError.NotFound || (e is GxError.Server && e.status == 404)) null else throw e
    }
}
