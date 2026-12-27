package com.guaardvark.mobile.ui.approvals

import android.content.Context
import android.util.Base64
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.approval.approvalStatement
import com.guaardvark.mobile.approval.approverId
import com.guaardvark.mobile.approval.onlyEndedKeysListed
import com.guaardvark.mobile.data.ApproverKeyInvalid
import com.guaardvark.mobile.data.ApproverKeys
import com.guaardvark.mobile.data.Biometrics
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.VoiceAnswerBody
import com.guaardvark.mobile.net.VoiceApprovalDto
import com.guaardvark.mobile.net.VoiceApprovals
import com.guaardvark.mobile.net.VoiceEnrollBody
import com.guaardvark.mobile.net.isMcBeakRefusal
import com.guaardvark.mobile.net.voiceApprovals
import com.guaardvark.mobile.pair.deviceName
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.security.GeneralSecurityException
import java.security.ProviderException
import java.security.Signature
import javax.inject.Inject

/** What this phone is to the machine's voice team. */
enum class PhoneRole {
    /** No key here. */
    NONE,
    /** It has a key the machine does not list: waiting to be approved, or taken off the list. */
    NOT_LISTED,
    APPROVER,
    /** Its key ended when a fingerprint or face was added. */
    KEY_ENDED,
    /** Its new key waits to be approved, and the only keys the machine lists are this phone's ended ones. */
    NO_KEY_LEFT,
}

/** What the last action came to. A refusal goes with the machine's own words. */
enum class VoiceNote(val isError: Boolean) {
    APPROVED(false), DECLINED(false), ADDED(false), ADDED_WAITING(false),
    GONE(true), NOT_RUNNING(true), SIGNATURE_REFUSED(true), CODE_REFUSED(true),
    KEY_ENDED(true), KEY_FAILED(true), NOT_CONFIRMED(true), PROMPT_ERROR(true), ERROR(true),
}

data class VoiceTeamState(
    val machine: SavedMachine? = null,
    /** Null until the machine has answered, and on a machine without McBeak: nothing is shown. */
    val approvals: VoiceApprovals? = null,
    /** McBeak is there, but answers a phone only when it is paired through Remote Access. */
    val needsPairing: Boolean = false,
    /** The last read failed; [approvals] is what was read before it. */
    val readError: GxError? = null,
    val role: PhoneRole = PhoneRole.NONE,
    val biometrics: Biometrics = Biometrics.READY,
    /** The id being answered, or [ENROLLING]. */
    val busy: String? = null,
    val note: VoiceNote? = null,
    val noteError: GxError? = null,
    /** The phone's own words for why its prompt gave up. */
    val noteText: String? = null,
) {
    /** The machine runs McBeak, as far as this phone was told. */
    val present: Boolean get() = approvals != null || needsPairing
    val pending: List<VoiceApprovalDto> get() = approvals?.data?.pending.orEmpty()

    companion object { const val ENROLLING = "enroll" }
}

/** One approval ready for the biometric prompt: what was shown, and the signature the prompt unlocks. */
class SigningRequest(
    val approval: VoiceApprovalDto,
    val machine: SavedMachine,
    internal val statement: ByteArray,
    internal val approver: String,
    val signature: Signature,
)

/**
 * Approvals the voice team (McBeak) waits for. An approval is signed on this phone with a key only a
 * fingerprint unlocks, over exactly the fields that were shown.
 */
@HiltViewModel
class VoiceTeamViewModel @Inject constructor(
    @ApplicationContext private val context: Context,
    private val store: MachineStore,
    private val connections: Connections,
    private val keys: ApproverKeys,
) : ViewModel() {
    private val _state = MutableStateFlow(VoiceTeamState())
    val state: StateFlow<VoiceTeamState> = _state.asStateFlow()

    private suspend fun machine(): SavedMachine? =
        combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()

    /** Reads the list again. [checkKey] also asks the key store whether the key still works, when the page comes to the front. */
    suspend fun refresh(checkKey: Boolean = false) {
        val m = machine() ?: return
        if (_state.value.machine?.id != m.id) _state.value = VoiceTeamState(machine = m)
        try {
            val read = connections.client(m).voiceApprovals()
            val listed = read?.data?.approvers.orEmpty().mapNotNull { it.id?.lowercase() }
            val ended = _state.value.role == PhoneRole.KEY_ENDED
            val (role, biometrics) = withContext(Dispatchers.IO) {
                val spki = if (read == null) null else keys.publicKey(m.id)
                val role = when {
                    spki == null -> PhoneRole.NONE
                    if (checkKey) !keys.works(m.id) else ended -> PhoneRole.KEY_ENDED
                    approverId(spki) in listed -> PhoneRole.APPROVER
                    // With an empty list the first key is added by the code alone, a key kept here included.
                    listed.isEmpty() -> PhoneRole.NONE
                    keys.waitingId(m.id) == approverId(spki) && onlyEndedKeysListed(listed, keys.endedIds(m.id)) -> PhoneRole.NO_KEY_LEFT
                    else -> PhoneRole.NOT_LISTED
                }
                role to keys.biometrics()
            }
            _state.update {
                val startedAgain = it.note == VoiceNote.NOT_RUNNING && read?.data?.running == true
                it.copy(approvals = read, needsPairing = false, readError = null, role = role, biometrics = biometrics, note = if (startedAgain) null else it.note)
            }
        } catch (e: GxError) {
            _state.update {
                if (e.isMcBeakRefusal) VoiceTeamState(machine = m, needsPairing = true) else it.copy(readError = e)
            }
        }
    }

    fun clearNote() = note(null)

    private fun note(note: VoiceNote?, error: GxError? = null, text: String? = null) =
        _state.update { it.copy(note = note, noteError = error, noteText = text) }

    /** Readies the key for [a] and hands it to [prompt]; the statement is fixed here, from what was on the screen. */
    fun approve(a: VoiceApprovalDto, prompt: (SigningRequest) -> Unit) = viewModelScope.launch {
        val m = _state.value.machine ?: return@launch
        val statement = approvalStatement(a) ?: return@launch
        note(null)
        val request = try {
            withContext(Dispatchers.IO) {
                val spki = keys.publicKey(m.id) ?: throw ApproverKeyInvalid()
                SigningRequest(a, m, statement, approverId(spki), keys.signature(m.id))
            }
        } catch (_: ApproverKeyInvalid) {
            _state.update { it.copy(role = PhoneRole.KEY_ENDED) }
            return@launch note(VoiceNote.KEY_ENDED)
        } catch (_: GeneralSecurityException) {
            return@launch note(VoiceNote.KEY_FAILED)
        } catch (_: ProviderException) {
            return@launch note(VoiceNote.KEY_FAILED)
        }
        prompt(request)
    }

    /** The prompt was passed: signs, and sends the approval. */
    fun confirmed(r: SigningRequest) = answering(r.approval, r.machine, VoiceNote.APPROVED) {
        val der = withContext(Dispatchers.IO) { r.signature.run { update(r.statement); sign() } }
        VoiceAnswerBody(r.approval.id.orEmpty(), true, r.approver, Base64.encodeToString(der, Base64.NO_WRAP))
    }

    /** The prompt ended without a fingerprint. [text] is the phone's reason when the person did not close it themselves. */
    fun notConfirmed(text: String?) = if (text == null) note(VoiceNote.NOT_CONFIRMED) else note(VoiceNote.PROMPT_ERROR, text = text)

    fun decline(a: VoiceApprovalDto) {
        val m = _state.value.machine ?: return
        answering(a, m, VoiceNote.DECLINED) { VoiceAnswerBody(a.id.orEmpty(), false) }
    }

    private fun answering(a: VoiceApprovalDto, m: SavedMachine, done: VoiceNote, body: suspend () -> VoiceAnswerBody) {
        viewModelScope.launch {
            _state.update { it.copy(busy = a.id) }
            try {
                val c = connections.client(m)
                val send = body()
                c.on(c.mcbeak, "/api/mcbeak/approvals/answer") { answer(send) }
                note(done)
            } catch (e: GxError) {
                val status = (e as? GxError.Server)?.status
                when {
                    e.isMcBeakRefusal -> note(VoiceNote.SIGNATURE_REFUSED, e)
                    status == 404 -> note(VoiceNote.GONE)
                    status == 409 -> note(VoiceNote.NOT_RUNNING)
                    else -> note(VoiceNote.ERROR, e)
                }
            } catch (_: GeneralSecurityException) {
                note(VoiceNote.KEY_FAILED)
            } catch (_: ProviderException) {
                note(VoiceNote.KEY_FAILED)
            } finally {
                _state.update { it.copy(busy = null) }
                refresh()
            }
        }
    }

    /**
     * Makes this phone's key for the machine and hands its public half over with the [code] the
     * computer shows. A key that still works is offered again, so an answer lost on the way does not
     * leave the machine listing a key the phone has replaced.
     */
    fun enroll(code: String) = viewModelScope.launch {
        val m = _state.value.machine ?: return@launch
        _state.update { it.copy(busy = VoiceTeamState.ENROLLING) }
        note(null)
        var made = false
        try {
            val spki = withContext(Dispatchers.IO) {
                keys.publicKey(m.id)?.takeIf { keys.works(m.id) } ?: keys.create(m.id).also { made = true }
            }
            _state.update { it.copy(role = PhoneRole.NOT_LISTED) }
            val c = connections.client(m)
            val r = c.on(c.mcbeak, "/api/mcbeak/approvals/enroll") {
                enroll(VoiceEnrollBody(code, deviceName(context), Base64.encodeToString(spki, Base64.NO_WRAP)))
            }
            val added = r.data?.state == "added"
            withContext(Dispatchers.IO) { keys.setWaiting(m.id, if (added) null else approverId(spki)) }
            note(if (added) VoiceNote.ADDED else VoiceNote.ADDED_WAITING)
        } catch (e: GxError) {
            // The machine said no, so it does not hold the key just made for it.
            if (made && (e is GxError.Server || e is GxError.Refused)) withContext(Dispatchers.IO) { runCatching { keys.discard(m.id) } }
            when {
                e.isMcBeakRefusal -> note(VoiceNote.CODE_REFUSED, e)
                (e as? GxError.Server)?.status == 409 -> note(VoiceNote.NOT_RUNNING)
                else -> note(VoiceNote.ERROR, e)
            }
        } catch (_: GeneralSecurityException) {
            note(VoiceNote.KEY_FAILED)
        } catch (_: ProviderException) {
            note(VoiceNote.KEY_FAILED)
        } finally {
            _state.update { it.copy(busy = null) }
            refresh()
        }
    }
}
