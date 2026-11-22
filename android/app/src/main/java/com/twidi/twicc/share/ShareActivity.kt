package com.twidi.twicc.share

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.OpenableColumns
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.RelativeSizeSpan
import android.widget.Toast
import com.twidi.twicc.Instance
import com.twidi.twicc.InstanceStore
import com.twidi.twicc.MainActivity
import com.twidi.twicc.i18n.NativeMessages
import com.twidi.twicc.i18n.UiMessage
import java.util.UUID
import kotlin.concurrent.thread

/**
 * The exported share target (spec 6.2). It validates what another app shares, lets the owner pick an
 * instance, then hands the share to `BrowserActivity` in TwiCC's own task and finishes.
 */
class ShareActivity : Activity() {
    private val mainHandler = Handler(Looper.getMainLooper())
    private lateinit var store: InstanceStore
    private var chooser: AlertDialog? = null
    private var selectedId: String? = null
    private var intakeToastShown = false

    // The share id whose text file this activity wrote. Deleted at destroy unless the hand-off took it.
    private var textFileShareId: String? = null
    private var handedOff = false

    // Set by every exit that already ended the share (hand-off, toast, redirection).
    private var ended = false

    // Between onStop and onStart. Home (noHistory) or screen off: never hand off from an invisible activity.
    private var stopped = false

    // An intake that finished while stopped. It runs at the next onStart, or onDestroy cancels it.
    private var deferredIntake: IntakeResult? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        SharedTextFiles.cleanOncePerProcess(this)
        store = InstanceStore(this)
        intakeToastShown = savedInstanceState?.getBoolean(STATE_TOAST_SHOWN) ?: false
        selectedId = savedInstanceState?.getString(STATE_SELECTED)
        // A recreation runs the intake again: the destroyed activity deleted the text file it wrote.
        val request = readRequest(intent)
        val context = applicationContext
        thread(name = "twicc-share-intake", isDaemon = true) {
            val intake = ShareIntake.run(context, request)
            mainHandler.post { onIntake(intake) }
        }
    }

    override fun onStart() {
        super.onStart()
        stopped = false
        deferredIntake?.let { intake ->
            deferredIntake = null
            onIntake(intake)
        }
    }

    override fun onStop() {
        stopped = true
        super.onStop()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putBoolean(STATE_TOAST_SHOWN, intakeToastShown)
        outState.putString(STATE_SELECTED, selectedId)
    }

    override fun onDestroy() {
        chooser?.setOnCancelListener(null)
        chooser?.dismiss()
        chooser = null
        if (!handedOff) textFileShareId?.let { SharedTextFiles.delete(applicationContext, it) }
        if (!ended && !isChangingConfigurations) toast(UiMessage("android.share.cancelled"))
        super.onDestroy()
    }

    private fun readRequest(incoming: Intent): IncomingShare {
        val clip = runCatching { incoming.clipData }.getOrNull()
        val clipUris = (0 until (clip?.itemCount ?: 0)).mapNotNull { runCatching { clip!!.getItemAt(it).uri }.getOrNull() }
        val streams = when (incoming.action) {
            Intent.ACTION_SEND -> listOfNotNull(runCatching { streamExtra(incoming) }.getOrNull())
            Intent.ACTION_SEND_MULTIPLE -> runCatching { streamListExtra(incoming) }.getOrNull().orEmpty().filterNotNull()
            else -> emptyList()
        }
        val granted = (incoming.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION) != 0
        val texts = runCatching { incoming.getCharSequenceArrayListExtra(Intent.EXTRA_TEXT) }.getOrNull()
            ?.mapNotNull { it?.toString() }
            ?: listOfNotNull(runCatching { incoming.getCharSequenceExtra(Intent.EXTRA_TEXT) }.getOrNull()?.toString())
        val subject = runCatching { incoming.getCharSequenceExtra(Intent.EXTRA_SUBJECT) }.getOrNull()?.toString()
        return IncomingShare(streams + clipUris, if (granted) clipUris.toSet() else emptySet(), texts, subject)
    }

    private fun streamExtra(incoming: Intent): Uri? =
        if (Build.VERSION.SDK_INT >= 33) incoming.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
        else @Suppress("DEPRECATION") incoming.getParcelableExtra(Intent.EXTRA_STREAM)

    private fun streamListExtra(incoming: Intent): List<Uri?>? =
        if (Build.VERSION.SDK_INT >= 33) incoming.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri::class.java)
        else @Suppress("DEPRECATION") incoming.getParcelableArrayListExtra(Intent.EXTRA_STREAM)

    private fun onIntake(intake: IntakeResult) {
        val share = intake.share
        if (isDestroyed) {
            // The activity went away during the intake: nothing will hand this text file off.
            if (share?.hasTextFile == true) SharedTextFiles.delete(applicationContext, share.id)
            return
        }
        // Recorded first: every early return below leaves the file to onDestroy.
        if (share?.hasTextFile == true) textFileShareId = share.id
        // Back, or a system finish, during the intake: the owner left. onDestroy deletes the file and cancels.
        if (isFinishing) return
        if (stopped) {
            deferredIntake = intake
            return
        }
        if (intake.message != null && !intakeToastShown) {
            intakeToastShown = true
            toast(intake.message)
        }
        if (share == null) {
            end()
            return
        }
        val instances = store.all()
        when (instances.size) {
            0 -> addInstanceFirst()
            1 -> forward(instances.single(), share)
            else -> choose(instances, share)
        }
    }

    private fun addInstanceFirst() {
        try {
            startActivity(Intent(this, MainActivity::class.java).putExtra("manage", true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (error: RuntimeException) {
            // The toast below still tells the owner what to do.
        }
        toast(UiMessage("android.share.addInstanceFirst"))
        end()
    }

    private fun choose(instances: List<Instance>, share: PendingShare<Uri>) {
        val preselected = selectedId?.let { id -> instances.indexOfFirst { it.id == id } }?.takeIf { it >= 0 }
            ?: instances.indexOfFirst { it.id == store.last()?.id }.takeIf { it >= 0 }
            ?: 0
        selectedId = instances[preselected].id
        val rows = instances.map { instance ->
            SpannableStringBuilder(instance.name).append('\n').apply {
                val start = length
                append(instance.address)
                setSpan(RelativeSizeSpan(0.85f), start, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            }
        }.toTypedArray<CharSequence>()
        val dialog = AlertDialog.Builder(this)
            .setTitle(NativeMessages.text(this, UiMessage("android.share.chooserTitle")))
            .setSingleChoiceItems(rows, preselected) { _, which -> selectedId = instances[which].id }
            .setPositiveButton(NativeMessages.text(this, UiMessage("common.actions.ok"))) { _, _ ->
                val chosen = instances.firstOrNull { it.id == selectedId } ?: instances[preselected]
                forward(chosen, share)
            }
            .setNegativeButton(NativeMessages.text(this, UiMessage("common.actions.cancel"))) { _, _ -> cancel() }
            .setOnCancelListener { cancel() }
            .create()
        chooser = dialog
        dialog.show()
        dialog.getButton(AlertDialog.BUTTON_POSITIVE)?.isAllCaps = false
        dialog.getButton(AlertDialog.BUTTON_NEGATIVE)?.isAllCaps = false
    }

    private fun forward(instance: Instance, share: PendingShare<Uri>) {
        if (ended) return
        try {
            startActivity(ShareIntents.forward(this, instance.id, share))
            handedOff = true
        } catch (error: RuntimeException) {
            toast(UiMessage("android.share.cancelled"))
        }
        end()
    }

    private fun cancel() {
        if (ended) return
        toast(UiMessage("android.share.cancelled"))
        end()
    }

    private fun end() {
        ended = true
        finish()
    }

    // The application context keeps the toast alive after this activity finishes.
    private fun toast(message: UiMessage) =
        Toast.makeText(applicationContext, NativeMessages.text(this, message), Toast.LENGTH_LONG).show()

    private companion object {
        const val STATE_TOAST_SHOWN = "intakeToastShown"
        const val STATE_SELECTED = "selectedInstance"
    }
}

/** The parts of the incoming intent the intake reads. Each read survives a malformed extra. */
private class IncomingShare(
    val candidates: List<Uri>,
    val grantedClip: Set<Uri>,
    val texts: List<String>,
    val subject: String?,
)

/** What the background intake produced: the share to hand off, or `null`, and its one toast. */
private class IntakeResult(val share: PendingShare<Uri>?, val message: UiMessage?)

/**
 * Runs off the main thread: provider lookups and metadata queries can be slow (cloud providers). It uses
 * only the application context, never the activity.
 */
private object ShareIntake {
    fun run(context: Context, request: IncomingShare): IntakeResult {
        val collected = collectShareUris(
            request.candidates,
            { uri -> accepts(context, uri, uri in request.grantedClip) },
            { uri -> describe(context, uri) },
        )
        val shareId = UUID.randomUUID().toString()
        val plan = planSharedText(request.texts, request.subject)
        var inlineText = ""
        var textFile: Pair<Uri, ShareFile>? = null
        var textFileFailed = false
        if (plan != null) {
            if (plan.inline) {
                inlineText = plan.content
            } else {
                try {
                    val uri = SharedTextFiles.write(context, shareId, plan.fileName, plan.content)
                    val size = SharedTextFiles.file(context, shareId, plan.fileName)?.length()
                    textFile = uri to ShareFile(plan.fileName, size, SharedTextFiles.MIME_TYPE)
                } catch (error: Exception) {
                    textFileFailed = true
                    SharedTextFiles.delete(context, shareId)
                }
            }
        }
        val accepted = collected.accepted + listOfNotNull(textFile)
        val message = shareIntakeMessage(
            accepted = collected.accepted.size,
            rejected = collected.rejected,
            textKept = inlineText.isNotEmpty() || textFile != null,
            textFileFailed = textFileFailed,
        )
        val share = if (accepted.isEmpty() && inlineText.isEmpty()) null else PendingShare(
            id = shareId,
            uris = accepted.map { it.first },
            files = accepted.map { it.second },
            text = inlineText,
            hasTextFile = textFile != null,
        )
        return IntakeResult(share, message)
    }

    /** Never throws: a failed provider lookup rejects only this URI. */
    private fun accepts(context: Context, uri: Uri, inGrantedClipData: Boolean): Boolean = try {
        val authority = uri.authority
        authority != null && acceptsSharedUri(
            uri.scheme,
            context.packageManager.resolveContentProvider(authority, 0)?.packageName,
            context.packageName,
            inGrantedClipData,
        )
    } catch (error: Exception) {
        false
    }

    private fun describe(context: Context, uri: Uri): ShareFile {
        val described = context.contentResolver
            .query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)
            ?.use { cursor ->
                if (!cursor.moveToFirst()) return@use ShareFile(null, null)
                val nameIndex = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                val sizeIndex = cursor.getColumnIndex(OpenableColumns.SIZE)
                ShareFile(
                    name = if (nameIndex >= 0 && !cursor.isNull(nameIndex)) cursor.getString(nameIndex) else null,
                    size = if (sizeIndex >= 0 && !cursor.isNull(sizeIndex)) cursor.getLong(sizeIndex).takeIf { it >= 0 } else null,
                )
            }
            ?: ShareFile(null, null)
        // Optional: a provider whose getType fails keeps the file, without a preview (spec 6.11).
        val mimeType = runCatching { context.contentResolver.getType(uri) }.getOrNull()?.takeIf(String::isNotBlank)
        return described.copy(mimeType = mimeType)
    }
}
