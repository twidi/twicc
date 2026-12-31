package com.twidi.twicc

import android.content.res.Configuration
import android.util.Log
import android.os.Build
import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.content.Context
import android.content.ComponentName
import android.content.ServiceConnection
import android.os.IBinder
import android.os.Handler
import android.os.Looper
import java.util.concurrent.FutureTask
import com.twidi.twicc.i18n.AndroidLanguageStore
import com.twidi.twicc.i18n.NativeMessages
import com.twidi.twicc.i18n.UiMessage
import com.twidi.twicc.tts.*
import java.util.UUID
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.os.SystemClock
import org.json.JSONArray
import org.json.JSONObject
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.widget.Button
import android.widget.ImageButton
import android.widget.ImageView
import android.util.TypedValue
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.ProgressBar
import android.widget.Toast
import com.twidi.twicc.browser.BrowserEvents
import com.twidi.twicc.browser.BrowserSession
import com.twidi.twicc.browser.EngineProvider
import com.twidi.twicc.platform.BrowserDownloads
import com.twidi.twicc.platform.DownloadSource
import com.twidi.twicc.platform.ExternalLinks
import com.twidi.twicc.platform.NativeRequests
import com.twidi.twicc.push.AndroidPush
import com.twidi.twicc.push.NotificationSounds
import com.twidi.twicc.share.EndedShare
import com.twidi.twicc.share.PendingShare
import com.twidi.twicc.share.ShareBridge
import com.twidi.twicc.share.ShareEnd
import com.twidi.twicc.share.ShareIntents
import com.twidi.twicc.share.SharePreviews
import com.twidi.twicc.share.ShareSession
import com.twidi.twicc.share.ShareStore
import com.twidi.twicc.share.SharedTextFiles

/** Remote web client with a small, origin-scoped app command bridge. */
class BrowserActivity : Activity() {
    private val nativeConfiguration = NativeConfiguration()
    private var lastConfiguration = Configuration()
    private lateinit var instance: Instance
    private lateinit var store: InstanceStore
    private lateinit var root: FrameLayout
    private lateinit var menuButton: ImageButton
    private lateinit var progress: ProgressBar
    private lateinit var errorPanel: LinearLayout
    private var browser: BrowserSession? = null
    private var requests: NativeRequests? = null
    private var canGoBack = false
    private var fullScreen = false
    private var failed = false
    private var foreground = false
    private var documentLoaded = false
    private var displayedSessionId: String? = null
    private val pushVisibilityOwner = Any()
    private var rendererRecovery = RendererRecovery()
    private var safeUrl = ""
    private lateinit var appBridge: AndroidAppBridge
    private lateinit var languageStore: AndroidLanguageStore
    private var languageObserver: AutoCloseable? = null
    private val ownerHandler = Handler(Looper.getMainLooper())
    private val menuLease = AppMenuLease()
    private val notificationNavigation = NotificationNavigation()
    private var documentGeneration = 0
    private val expireMenu = Runnable { updateNativeMenu() }
    private var documentLanguageHandshake = false
    private var nativeMenu: PopupMenu? = null
    private val menuMessages = mutableMapOf<Int, UiMessage>()
    private var refreshConfirmation: AlertDialog? = null
    private var ttsBinder: TtsService.LocalBinder? = null
    private var ttsBound = false
    private var ttsSource: TtsActivationSource? = null
    private lateinit var ttsDocument: DocumentOwner
    private var speechSettingsDialog: AlertDialog? = null
    private var speechSettingsError: TtsActionError? = null
    private var batteryAdviceDialog: AlertDialog? = null
    private var batteryAdviceCommand: TtsCommand.Listen? = null
    private var batteryAdviceConfirmed = false
    // Assigned first in onCreate: onDestroy and disposeBrowser read it after an early finish().
    private lateinit var shares: ShareSession<Uri>
    private lateinit var shareBridge: ShareBridge<Uri>
    private val ttsConnection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName, binder: IBinder) {
            ttsBinder = binder as TtsService.LocalBinder
            attachNativeTtsDocument()
        }
        override fun onServiceDisconnected(name: ComponentName) { ttsBinder = null }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        shares = ShareSession(ShareStore(this).load())
        shareBridge = ShareBridge(shares, { id, reason -> endShare(id, reason, null) }, SharePreviews::status)
        SharedTextFiles.cleanOncePerProcess(this)
        SharePreviews.cleanOncePerProcess(this)
        // The URI grants and the text are not restored: the share ended with the destroyed activity.
        savedInstanceState?.getString(STATE_SHARE_INTERRUPTED)?.let { id ->
            shares.record(id)
            ShareStore(this).record(listOf(id))
            SharedTextFiles.delete(this, id)
            // The destroyed activity left its preview job running: a configuration change is not an end.
            SharePreviews.end(this, id)
            shareToast(UiMessage("android.share.interrupted"))
        }
        TerminalClipboardDiagnostics.restore(this)
        lastConfiguration = Configuration(resources.configuration)
        Log.i("BrowserLifecycle", "create activity=${System.identityHashCode(this)} restored=${savedInstanceState != null}")
        if (!acceptSpeechNotification(intent)) { finish(); return }
        AndroidPush.reconcilePayloadSupport(this)
        rendererRecovery = RendererRecovery(savedInstanceState?.takeIf { it.containsKey("rendererRecoveryAt") }
            ?.getLong("rendererRecoveryAt"))
        store = InstanceStore(this)
        instance = store.find(intent.getStringExtra("instance")) ?: run {
            dropShareForMissingInstance(intent)
            finish()
            return
        }
        store.last()?.takeIf { it.id != instance.id }?.let { TtsService.stopForInstance(it.id) }
        store.select(instance)
        val session = notificationSession(intent)
        safeUrl = savedInstanceState?.getString("url")
            ?.takeIf { instance.url.allowsNavigation(it) }
            ?: store.page(instance)
            ?: session?.let { "${instance.address}${it.path}" }
            ?: "${instance.address}/"
        // A share skips queueNotification(): that call would clear a pending notification tap.
        if (intent.action == ShareIntents.ACTION_SHARE) {
            // A recreation must not read the share again: the saved id above already ended it.
            if (savedInstanceState == null) receiveShare(intent) else ShareIntents.clear(intent)
        } else {
            queueNotification(intent)
        }
        buildLayout()
        val ttsBridge = com.twidi.twicc.tts.NativeTtsBridge(
            { browser?.nativeTtsSupported == true },
            ::nativeTtsDocumentOwner, ::nativeTtsSnapshot, { browser?.nativeTtsDocumentToken },
            fullDownload = { TtsPreferences.of(this).fullDownload },
            setFullDownload = { TtsPreferences.of(this).fullDownload = it },
            dispatch = ::dispatchNativeTts)
        languageStore = AndroidLanguageStore(this)
        val languageBridge = AppLanguageBridge(languageStore::read, { browser?.nativeTtsDocumentToken }, languageStore::select)
        appBridge = AndroidAppBridge(::appState, ::reportWebMenu, ::queueAppAction, ttsBridge::receive,
            { command, request -> AndroidPush.receive(this, instance, command, request) }, { id ->
                notificationNavigation.acknowledge(id)
                if (notificationNavigation.pending == null) clearNotificationIntent()
            }, sessionVisibility = { id -> displayedSessionId = id; reportPushSession() }, appLanguage = languageBridge::receive,
            terminalClipboardDiagnostic = TerminalClipboardDiagnostics.process::record, share = shareBridge::receive,
            shareHeartbeat = { supported ->
                shares.heartbeat(supported)?.let { onShareEnded(it, UiMessage("android.share.updateServer")) }
            }, shareLink = ::shareLink)
        languageObserver = languageStore.observe {
            // Store observers hold a shared lock. Post without waiting for the activity thread.
            ownerHandler.post {
                if (languageObserver != null && !isFinishing && !isDestroyed) {
                    NotificationChannels.refresh(this)
                    NotificationSounds.publishAsync(this)
                    refreshNativeUi()
                    browser?.notifyAppStateChanged()
                }
            }
        }
        ttsDocument = DocumentOwner(instance.id, UUID.randomUUID().toString(), TtsService.nextDocumentGeneration())
        openBrowser()
        ttsBound = bindService(Intent(this, TtsService::class.java), ttsConnection, Context.BIND_AUTO_CREATE)
    }

    private fun notificationSession(request: Intent): SessionLink? =
        if (request.action == AndroidPush.ACTION_OPEN) SessionLink.parse(request.getStringExtra(AndroidPush.EXTRA_PATH)) else null

    private fun acceptSpeechNotification(request: Intent): Boolean {
        if (request.action != TtsNotification.ACTION_REOPEN) return true
        val id = request.getStringExtra("instance") ?: return false
        if (!TtsService.isCurrentSession(request.getStringExtra(TtsNotification.EXTRA_EPOCH), id)) return false
        // Consume the tap so later Activity recreation does not recheck an expired speech session.
        request.action = null
        request.data = null
        request.removeExtra(TtsNotification.EXTRA_EPOCH)
        return true
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (!acceptSpeechNotification(intent)) return
        val target = store.find(intent.getStringExtra("instance")) ?: run {
            dropShareForMissingInstance(intent)
            return
        }
        if (intent.action == ShareIntents.ACTION_SHARE) {
            receiveShare(intent)
            // Another instance: switchInstance() forwarded the share, or the replay guard ignored it.
            if (target.id != instance.id) return
            setIntent(intent)
            if (browser == null || failed) openBrowser()
            browser?.notifyAppStateChanged()
            return
        }
        if (target.id != instance.id) {
            switchInstance(target, intent.takeIf { it.action == AndroidPush.ACTION_OPEN })
            return
        }
        setIntent(intent)
        if (browser == null || failed) {
            queueNotification(intent)
            openBrowser()
            return
        }
        queueNotification(intent)
    }

    /**
     * Reads a share intent, then removes the share from it. An ended id is a replay. A share for another
     * instance goes to that instance's new activity; a share for this one becomes the pending share.
     */
    private fun receiveShare(intent: Intent) {
        if (intent.action != ShareIntents.ACTION_SHARE) return
        val target = store.find(intent.getStringExtra("instance")) ?: run {
            dropShareForMissingInstance(intent)
            return
        }
        val share = ShareIntents.read(intent)
        ShareIntents.clear(intent)
        if (share == null || share.id in shares.endedIds) return
        if (target.id != instance.id) {
            switchInstance(target, share = share)
            return
        }
        val alreadyPending = shares.pending?.id == share.id
        shares.receive(share)?.let { onShareEnded(it, null) }
        // Off the activity thread: share.preview only reads the files this job writes.
        if (!alreadyPending && shares.pending?.id == share.id) SharePreviews.start(this, share)
    }

    /** A share for an instance removed meanwhile: dropped, with the existing instance-removed message. */
    private fun dropShareForMissingInstance(intent: Intent) {
        if (intent.action != ShareIntents.ACTION_SHARE) return
        val id = intent.getStringExtra(ShareIntents.EXTRA_SHARE_ID)?.takeIf(String::isNotEmpty)
        ShareIntents.clear(intent)
        if (id == null || id in shares.endedIds || id == shares.pending?.id) return
        shares.record(id)
        ShareStore(this).record(listOf(id))
        SharedTextFiles.delete(this, id)
        SharePreviews.end(this, id)
        shareToast(UiMessage("android.browser.errors.instanceRemoved"))
    }

    /**
     * The single place that persists an end, deletes an undelivered text file, ends the image previews
     * and shows the end message.
     */
    private fun onShareEnded(ended: EndedShare<Uri>, toast: UiMessage?) {
        ShareStore(this).record(listOf(ended.share.id))
        if (ended.deleteTextFileNow) SharedTextFiles.delete(this, ended.share.id)
        SharePreviews.end(this, ended.share.id)
        toast?.let(::shareToast)
    }

    private fun endShare(id: String, reason: ShareEnd, toast: UiMessage?) = shares.end(id, reason)?.let { onShareEnded(it, toast) }

    /** Ends the pending share when this activity leaves for good, before its browser session closes. */
    private fun endPendingShare(forwarded: Boolean) {
        val id = shares.pending?.id ?: return
        if (forwarded) endShare(id, ShareEnd.REPLACED, null)
        else endShare(id, ShareEnd.CANCELLED, UiMessage("android.share.cancelled"))
    }

    // The application context keeps the message alive after this activity finishes.
    private fun shareToast(message: UiMessage) =
        Toast.makeText(applicationContext, NativeMessages.text(this, message), Toast.LENGTH_LONG).show()

    private fun queueNotification(request: Intent) {
        notificationNavigation.open(request.getStringExtra(AndroidPush.EXTRA_NAVIGATION_ID) ?: UUID.randomUUID().toString(),
            notificationSession(request)?.path, safeUrl,
            request.getStringExtra(AndroidPush.EXTRA_ACTION), request.getStringExtra(AndroidPush.EXTRA_DETAIL))
        if (notificationNavigation.pending == null) clearNotificationIntent()
        else browser?.notifyAppStateChanged()
    }

    private fun clearNotificationIntent() {
        listOf(AndroidPush.EXTRA_PATH, AndroidPush.EXTRA_ACTION, AndroidPush.EXTRA_DETAIL, AndroidPush.EXTRA_NAVIGATION_ID)
            .forEach { intent.removeExtra(it) }
    }

    private fun buildLayout() {
        root = FrameLayout(this)
        fitSystemInsets(root)
        setContentView(root)
        errorPanel = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(dp(24), dp(24), dp(24), dp(24))
            visibility = View.GONE
            isClickable = true
            setBackgroundColor(getColor(R.color.twicc_canvas))
        }
        root.addView(errorPanel, FrameLayout.LayoutParams(-1, -1))
        progress = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100
            visibility = View.GONE
        }
        root.addView(progress, FrameLayout.LayoutParams(-1, dp(3), Gravity.TOP))
        menuButton = ImageButton(this).apply {
            setImageResource(R.drawable.twicc_robot)
            scaleType = ImageView.ScaleType.FIT_CENTER
            setPadding(dp(11), dp(11), dp(11), dp(11))
            val ripple = TypedValue()
            theme.resolveAttribute(android.R.attr.selectableItemBackgroundBorderless, ripple, true)
            setBackgroundResource(ripple.resourceId)
            id = R.id.browser_menu_button
            bindUiDescription(UiMessage("android.browser.menuDescription", mapOf("name" to instance.name)))
            setOnClickListener { showMenu() }
        }
        root.addView(menuButton, FrameLayout.LayoutParams(dp(48), dp(48), Gravity.TOP or Gravity.LEFT).apply {
            leftMargin = dp(3)
            topMargin = dp(3)
        })
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        val changes = lastConfiguration.diff(newConfig)
        super.onConfigurationChanged(newConfig)
        lastConfiguration = Configuration(newConfig)
        Log.i("BrowserLifecycle", "configuration activity=${System.identityHashCode(this)} changes=0x${changes.toString(16)} browser=${browser?.let { System.identityHashCode(it) }}")
        theme.applyStyle(R.style.AppTheme, true)
        // The browser remains attached. Android dispatches configuration changes to its view.
        errorPanel.setPadding(dp(24), dp(24), dp(24), dp(24))
        errorPanel.setBackgroundColor(getColor(R.color.twicc_canvas))
        nativeConfiguration.update(errorPanel)
        menuButton.setPadding(dp(11), dp(11), dp(11), dp(11))
        menuButton.layoutParams = FrameLayout.LayoutParams(dp(48), dp(48), Gravity.TOP or Gravity.LEFT).apply {
            leftMargin = dp(3)
            topMargin = dp(3)
        }
        progress.layoutParams = FrameLayout.LayoutParams(-1, dp(3), Gravity.TOP)
        val ripple = TypedValue()
        theme.resolveAttribute(android.R.attr.selectableItemBackgroundBorderless, ripple, true)
        menuButton.setBackgroundResource(ripple.resourceId)
        window.setBackgroundDrawableResource(R.drawable.twicc_canvas)
        val night = newConfig.uiMode and Configuration.UI_MODE_NIGHT_MASK == Configuration.UI_MODE_NIGHT_YES
        if (Build.VERSION.SDK_INT >= 30) {
            val appearance = android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or
                android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS
            window.insetsController?.setSystemBarsAppearance(if (night) 0 else appearance, appearance)
        } else {
            @Suppress("DEPRECATION")
            val appearance = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR or View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR
            @Suppress("DEPRECATION")
            window.decorView.systemUiVisibility = if (night) window.decorView.systemUiVisibility and appearance.inv()
                else window.decorView.systemUiVisibility or appearance
        }
        root.layoutDirection = View.LAYOUT_DIRECTION_LOCALE
        listOfNotNull(refreshConfirmation, speechSettingsDialog, batteryAdviceDialog).forEach {
            nativeConfiguration.update(this, it)
        }
        requests?.onConfigurationChanged()
        // PopupMenu has no public in-place styling API. Only this transient menu closes.
        nativeMenu?.dismiss()
        refreshNativeUi()
        root.requestApplyInsets()
        root.requestLayout()
    }

    private fun openBrowser(force: Boolean = false) {
        Log.i("BrowserLifecycle", "openBrowser force=$force")
        disposeBrowser()
        failed = false
        canGoBack = false
        errorPanel.visibility = View.GONE
        try {
            val nativeRequests = NativeRequests(this) { id -> shares.urisForToken(id) }
            requests = nativeRequests
            val page = EngineProvider.engine.createSession(this, instance, events(), nativeRequests)
            browser = page
            root.addView(page.view, 0, FrameLayout.LayoutParams(-1, -1))
            page.load(safeUrl, force)
        } catch (_: RuntimeException) {
            disposeBrowser()
            showError(UiMessage("android.browser.errors.engineStart", mapOf("engine" to EngineProvider.engine.displayName)))
        }
    }

    private fun events() = object : BrowserEvents {
        override fun onNavigationRequest(request: NavigationRequest): NavigationDecision {
            val decision = NavigationPolicy.decide(instance.url, request)
            if (decision == NavigationDecision.OPEN_EXTERNAL) openExternal(request.url)
            if (decision == NavigationDecision.BLOCK && (!request.newWindow || request.userGesture))
                toast(NativeMessages.text(this@BrowserActivity, UiMessage("android.browser.errors.linkUnsupported")))
            return decision
        }
        override fun onPageStarted(url: String) {
            setFullScreen(false)
            documentLoaded = false
            displayedSessionId = null
            reportPushSession()
            resetWebMenu()
            failed = false
            errorPanel.visibility = View.GONE
            progress.progress = 0
            progress.visibility = View.VISIBLE
        }
        override fun onLocationChanged(url: String) {
            if (instance.url.allowsNavigation(url)) {
                safeUrl = url
                store.rememberPage(instance, url)
                reportPushSession()
            }
        }
        override fun onProgressChanged(progress: Int) {
            this@BrowserActivity.progress.progress = progress
            this@BrowserActivity.progress.visibility = if (progress < 100 && !failed) View.VISIBLE else View.GONE
        }
        override fun onPageFinished() {
            progress.visibility = View.GONE
            documentLoaded = true
            reportPushSession()
        }
        override fun onHistoryChanged(canGoBack: Boolean) { this@BrowserActivity.canGoBack = canGoBack }
        override fun onFailure(message: UiMessage) { showError(message) }
        override fun onRendererStopped(crashed: Boolean) {
            Log.w("BrowserLifecycle", "rendererStopped crashed=$crashed")
            android.util.Log.w("TwiCCBrowser", "Renderer ${if (crashed) "crashed" else "was killed"}; foreground=$foreground")
            rendererRecovery.stopped()
            disposeBrowser()
            showError(UiMessage("android.browser.errors.rendererStopped"))
            recoverRenderer()
        }
        override fun onAppMessage(message: String): String {
            if (Looper.myLooper() == ownerHandler.looper) return receiveAppMessage(message)
            val response = FutureTask { receiveAppMessage(message) }
            ownerHandler.post(response)
            return response.get()
        }
        override fun onDownload(source: DownloadSource) { BrowserDownloads.save(this@BrowserActivity, source) }
        override fun onFullScreen(fullScreen: Boolean) { setFullScreen(fullScreen) }
    }

    /** DOM full screen: immersive system bars and no native menu button over the page. */
    private fun setFullScreen(value: Boolean) {
        if (fullScreen == value) return
        fullScreen = value
        if (Build.VERSION.SDK_INT >= 30) {
            window.insetsController?.let { controller ->
                if (value) {
                    controller.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                    controller.hide(WindowInsets.Type.systemBars())
                } else controller.show(WindowInsets.Type.systemBars())
            }
        } else {
            @Suppress("DEPRECATION")
            val immersive = View.SYSTEM_UI_FLAG_FULLSCREEN or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
            @Suppress("DEPRECATION")
            window.decorView.systemUiVisibility = if (value) window.decorView.systemUiVisibility or immersive
                else window.decorView.systemUiVisibility and immersive.inv()
        }
        updateNativeMenu()
    }

    private fun leaveFullScreen() {
        setFullScreen(false)
        browser?.exitFullScreen()
    }

    /** Only an explicit, valid locale.get marks this document as language-aware. */
    private fun receiveAppMessage(message: String): String {
        val response = appBridge.receive(message)
        if (runCatching { JSONObject(message).optString("command") == "locale.get" &&
                JSONObject(response).optBoolean("ok") }.getOrDefault(false)) {
            documentLanguageHandshake = true
            nativeMenu?.menu?.removeItem(R.id.browser_menu_language_limitation)
            menuMessages.remove(R.id.browser_menu_language_limitation)
            updateNativeMenu()
        }
        return response
    }

    private fun refresh(force: Boolean) {
        Log.i("BrowserLifecycle", "refresh force=$force")
        rendererRecovery.reset()
        if (force || browser == null) { openBrowser(force); return }
        failed = false
        documentLoaded = false
        reportPushSession()
        errorPanel.visibility = View.GONE
        browser?.load(safeUrl)
    }

    private fun showError(message: UiMessage, canRetry: Boolean = true) {
        leaveFullScreen()
        failed = true
        reportPushSession()
        resetWebMenu()
        progress.visibility = View.GONE
        errorPanel.removeAllViews()
        errorPanel.addView(label("").apply { bindUiMessage(message) })
        if (canRetry) errorPanel.addView(Button(this).apply {
            id = R.id.browser_retry
            isAllCaps = false
            bindUiMessage(UiMessage("common.actions.retry"))
            setOnClickListener { refresh(false) }
        })
        errorPanel.addView(Button(this).apply {
            id = R.id.browser_manage
            isAllCaps = false
            bindUiMessage(UiMessage("navigation.android.manage"))
            setOnClickListener { manageInstances() }
        })
        nativeConfiguration.remember(errorPanel)
        errorPanel.visibility = View.VISIBLE
    }

    private fun showMenu() {
        nativeMenu?.dismiss()
        val popup = PopupMenu(this, menuButton)
        nativeMenu = popup
        menuMessages.clear()
        fun item(id: Int, key: String, params: Map<String, Any?> = emptyMap()): android.view.MenuItem {
            val message = UiMessage(key, params)
            menuMessages[id] = message
            return popup.menu.add(0, id, 0, NativeMessages.text(this, message))
        }
        item(R.id.browser_menu_version, "android.browser.version",
            mapOf("version" to BuildConfig.VERSION_NAME, "engine" to EngineProvider.engine.displayName)).isEnabled = false
        if (documentLoaded && !documentLanguageHandshake)
            item(R.id.browser_menu_language_limitation, "android.language.errors.updateServer").isEnabled = false
        store.all().forEach { saved ->
            popup.menu.add(saved.name).apply {
                isCheckable = true
                isChecked = saved.id == instance.id
                setOnMenuItemClickListener { switchInstance(saved); true }
            }
        }
        item(R.id.browser_menu_manage, "navigation.android.manage").setOnMenuItemClickListener { manageInstances(); true }
        item(R.id.browser_menu_reload, "navigation.android.reload").setOnMenuItemClickListener { refresh(false); true }
        item(R.id.browser_menu_force_refresh, "navigation.android.forceRefresh").setOnMenuItemClickListener {
            showRefreshConfirmation()
            true
        }
        item(R.id.browser_menu_home, "navigation.android.serverHome").setOnMenuItemClickListener {
            safeUrl = "${instance.address}/"
            refresh(false)
            true
        }
        item(R.id.browser_menu_external, "navigation.android.browser").setOnMenuItemClickListener { openExternal(safeUrl); true }
        item(R.id.browser_menu_copy_url, "navigation.android.copyUrl").setOnMenuItemClickListener { copyCurrentUrl(); true }
        if (TerminalClipboardDiagnostics.process.enabled) {
            popup.menu.add(TerminalClipboardDiagnostics.MENU_LABEL).setOnMenuItemClickListener {
                copyTerminalClipboardDiagnostics()
                true
            }
        }
        popup.setOnDismissListener { if (nativeMenu === popup) { nativeMenu = null; menuMessages.clear() } }
        popup.show()
    }

    private fun showRefreshConfirmation() {
        if (refreshConfirmation != null) return
        val dialog = AlertDialog.Builder(this)
            .setTitle(NativeMessages.text(this, UiMessage("navigation.android.refreshQuestion")))
            .setMessage(NativeMessages.text(this, UiMessage("navigation.android.refreshHint")))
            .setNegativeButton(NativeMessages.text(this, UiMessage("common.actions.cancel")), null)
            .setPositiveButton(NativeMessages.text(this, UiMessage("navigation.android.refresh"))) { _, _ -> refresh(true) }.create()
        refreshConfirmation = dialog
        dialog.setOnDismissListener { if (refreshConfirmation === dialog) refreshConfirmation = null }
        dialog.show()
        nativeConfiguration.remember(dialog)
        refreshNativeUi()
    }

    private fun refreshNativeUi() {
        if (!::root.isInitialized) return
        root.refreshNativeMessages()
        requests?.refreshMessages()
        batteryAdviceDialog?.let { TtsNotification.refreshBatteryAdvice(this, it) }
        speechSettingsDialog?.let { dialog ->
            speechSettingsError?.let { TtsNotification.refreshSettings(this, dialog, it) }
        }
        menuMessages.forEach { (id, message) -> nativeMenu?.menu?.findItem(id)?.title = NativeMessages.text(this, message) }
        refreshConfirmation?.let { dialog ->
            dialog.setTitle(NativeMessages.text(this, UiMessage("navigation.android.refreshQuestion")))
            dialog.setMessage(NativeMessages.text(this, UiMessage("navigation.android.refreshHint")))
            dialog.getButton(AlertDialog.BUTTON_NEGATIVE)?.apply { isAllCaps = false; bindUiMessage(UiMessage("common.actions.cancel")) }
            dialog.getButton(AlertDialog.BUTTON_POSITIVE)?.apply { isAllCaps = false; bindUiMessage(UiMessage("navigation.android.refresh")) }
        }
    }

    private fun appState(): JSONObject = JSONObject()
        .put("version", BuildConfig.VERSION_NAME)
        .put("engine", EngineProvider.engine.displayName)
        .put("activeInstanceId", instance.id)
        .apply {
            notificationNavigation.pending?.let { put("navigation", JSONObject().put("id", it.id).put("path", it.path).put("action", it.action).put("detail", it.detail)) }
        }
        .put("push", AndroidPush.state(this, instance))
        .put("capabilities", JSONObject().apply {
            put("androidPush", 1)
            put("share", 1)
            put("copyUrl", 1)
            put("closeApp", 1)
            if (TerminalClipboardDiagnostics.process.enabled) put("terminalClipboardDiagnostics", 1)
            if (browser?.nativeTtsSupported == true) { put("nativeTts", 1); put("nativeTtsPreferences", 1) }
        })
        .apply { shareBridge.state()?.let { put("share", it) } }
        .put("instances", JSONArray().apply {
            store.all().forEach { saved -> put(JSONObject()
                .put("id", saved.id).put("name", saved.name).put("address", saved.address)) }
        })

    private fun reportWebMenu(owner: String, visible: Boolean) {
        menuLease.report(owner, visible && !failed, SystemClock.uptimeMillis())
        updateNativeMenu()
        root.removeCallbacks(expireMenu)
        val remaining = menuLease.remainingMs(SystemClock.uptimeMillis())
        if (remaining > 0) root.postDelayed(expireMenu, remaining)
    }

    private fun updateNativeMenu() {
        menuButton.visibility = if (fullScreen ||
            !failed && documentLanguageHandshake && menuLease.isVisible(SystemClock.uptimeMillis())) View.GONE else View.VISIBLE
    }

    private fun resetWebMenu() {
        clearBatteryAdvice()
        documentLanguageHandshake = false
        documentGeneration++
        if (::instance.isInitialized) {
            ttsDocument = DocumentOwner(instance.id, UUID.randomUUID().toString(), TtsService.nextDocumentGeneration())
            attachNativeTtsDocument()
        }
        menuLease.reset()
        if (::root.isInitialized) root.removeCallbacks(expireMenu)
        if (::menuButton.isInitialized) updateNativeMenu()
    }

    private fun queueAppAction(command: AppCommand, instanceId: String?): UiMessage? {
        if (command == AppCommand.COPY_TERMINAL_CLIPBOARD_DIAGNOSTICS && !TerminalClipboardDiagnostics.process.enabled)
            return UiMessage("common.android.errors.actionFailed")
        val target = if (command == AppCommand.SWITCH_INSTANCE)
            store.find(instanceId) ?: return UiMessage("android.browser.errors.instanceRemoved") else null
        val source = browser ?: return UiMessage("android.browser.errors.sessionClosed")
        val generation = documentGeneration
        // Return the transport reply before a navigation can destroy its document.
        root.post {
            if (browser !== source || documentGeneration != generation || isFinishing) return@post
            when (command) {
                AppCommand.SWITCH_INSTANCE -> target?.let { switchInstance(it) }
                AppCommand.MANAGE_INSTANCES -> manageInstances()
                AppCommand.RELOAD -> refresh(false)
                AppCommand.FORCE_REFRESH -> refresh(true)
                AppCommand.SERVER_HOME -> { safeUrl = "${instance.address}/"; refresh(false) }
                AppCommand.OPEN_IN_BROWSER -> openExternal(safeUrl)
                AppCommand.COPY_URL -> copyCurrentUrl()
                AppCommand.COPY_TERMINAL_CLIPBOARD_DIAGNOSTICS -> copyTerminalClipboardDiagnostics()
                AppCommand.CLOSE_APP -> finishAffinity()
                else -> Unit
            }
        }
        return null
    }

    private fun copyCurrentUrl() {
        try {
            getSystemService(android.content.ClipboardManager::class.java).setPrimaryClip(
                android.content.ClipData.newPlainText("TwiCC", safeUrl))
            // Android 13+ shows its own clipboard confirmation.
            if (android.os.Build.VERSION.SDK_INT < 33) toast(NativeMessages.text(this, UiMessage("navigation.android.urlCopied")))
        } catch (_: Exception) {
            toast(NativeMessages.text(this, UiMessage("common.android.errors.actionFailed")))
        }
    }

    private fun copyTerminalClipboardDiagnostics() {
        if (!TerminalClipboardDiagnostics.process.enabled) return
        try {
            val environment = JSONObject().put("appVersion", BuildConfig.VERSION_NAME)
                .put("engine", EngineProvider.engine.displayName)
                .put("androidVersion", android.os.Build.VERSION.RELEASE).put("androidApi", android.os.Build.VERSION.SDK_INT)
            getSystemService(android.content.ClipboardManager::class.java).setPrimaryClip(
                android.content.ClipData.newPlainText(TerminalClipboardDiagnostics.MENU_LABEL,
                    TerminalClipboardDiagnostics.process.report(environment)))
            if (android.os.Build.VERSION.SDK_INT < 33) toast(NativeMessages.text(this, UiMessage("session.terminal.copied")))
        } catch (_: Exception) {
            toast(NativeMessages.text(this, UiMessage("common.android.errors.actionFailed")))
        }
    }

    private fun switchInstance(target: Instance, notification: Intent? = null, share: PendingShare<Uri>? = null) {
        if (target.id == instance.id) return
        // A forwarded share replaces this activity's own share. Without one, the owner left this share.
        endPendingShare(forwarded = share != null)
        TtsService.stopForInstance(instance.id)
        store.rememberPage(instance, safeUrl)
        store.select(target)
        disposeBrowser()
        startActivity(Intent(this, BrowserActivity::class.java).putExtra("instance", target.id).apply {
            if (notification != null) {
                action = AndroidPush.ACTION_OPEN
                listOf(AndroidPush.EXTRA_PATH, AndroidPush.EXTRA_ACTION, AndroidPush.EXTRA_DETAIL, AndroidPush.EXTRA_NAVIGATION_ID)
                    .forEach { key -> notification.getStringExtra(key)?.let { putExtra(key, it) } }
            }
            // Before finish(): this activity still holds the URI grants it forwards. Not an end: no message.
            if (share != null) ShareIntents.putShare(this, share)
        })
        finish()
    }

    private fun manageInstances() {
        endPendingShare(forwarded = false)
        disposeBrowser()
        startActivity(Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            .putExtra("manage", true))
        finish()
    }

    private fun openExternal(url: String) = ExternalLinks.open(this, url)

    private fun shareLink(url: String) {
        val intent = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, url)
        startActivity(Intent.createChooser(intent, null))
    }

    @Deprecated("Legacy back handling is enabled in the manifest for this Activity.")
    override fun onBackPressed() {
        // Back leaves DOM full screen first, like Android browsers. A history back keeps the
        // document in full screen behind the next route, and nothing else can exit it.
        if (fullScreen) { leaveFullScreen(); return }
        if (browser != null && !failed && canGoBack) browser?.goBack() else manageInstances()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putString("url", safeUrl)
        shares.pending?.let { outState.putString(STATE_SHARE_INTERRUPTED, it.id) }
        rendererRecovery.lastAttemptMs?.let { outState.putLong("rendererRecoveryAt", it) }
        super.onSaveInstanceState(outState)
    }

    private fun reportPushSession() {
        if (::instance.isInitialized && foreground && documentLoaded && browser != null && !failed &&
            displayedSessionId != null && SessionLink.fromLocation(safeUrl)?.sessionId == displayedSessionId)
            AndroidPush.showSession(this, pushVisibilityOwner, instance.id, safeUrl)
        else AndroidPush.hideSession(pushVisibilityOwner)
    }

    override fun onPause() {
        foreground = false
        reportPushSession()
        if (::instance.isInitialized) store.rememberPage(instance, safeUrl)
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        NotificationChannels.refresh(this)
        NotificationSounds.publishAsync(this)
        AndroidPush.reconcilePayloadSupport(this)
        foreground = true
        refreshNativeUi()
        reportPushSession()
        recoverRenderer()
    }

    private fun recoverRenderer() {
        // Start the replacement after the engine callback returns.
        root.post {
            if (!isFinishing && !isDestroyed && browser == null &&
                rendererRecovery.takeAttempt(SystemClock.elapsedRealtime(), foreground)) openBrowser()
        }
    }

    override fun onStart() {
        super.onStart()
        browser?.setVisible(true)
    }

    override fun onStop() {
        AndroidPush.hideSession(pushVisibilityOwner)
        clearBatteryAdvice()
        browser?.setVisible(false)
        super.onStop()
    }

    @Deprecated("The platform file picker still uses this Activity result API.")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        requests?.onActivityResult(requestCode, resultCode, data)
    }

    private fun disposeBrowser() {
        documentLoaded = false
        displayedSessionId = null
        AndroidPush.hideSession(pushVisibilityOwner)
        resetWebMenu()
        val page = browser
        browser = null
        (page?.view?.parent as? ViewGroup)?.removeView(page.view)
        page?.close()
        requests?.close()
        requests = null
        canGoBack = false
        setFullScreen(false)
        // Delivered text files of ended shares: the closed page can no longer read their File.
        shares.onBrowserSessionClosed().forEach { SharedTextFiles.delete(this, it) }
    }

    override fun onDestroy() {
        Log.i("BrowserLifecycle", "destroy activity=${System.identityHashCode(this)} configuration=$isChangingConfigurations finishing=$isFinishing")
        shares.pending?.id?.let { id ->
            when {
                // Also a system finish: the task removed from Recents while TtsService keeps the process.
                isFinishing -> endShare(id, ShareEnd.CANCELLED, UiMessage("android.share.cancelled"))
                // On a configuration change, the recreated activity reports the interruption from its saved id.
                !isChangingConfigurations -> endShare(id, ShareEnd.INTERRUPTED, null)
            }
        }
        nativeMenu?.dismiss()
        refreshConfirmation?.dismiss()
        speechSettingsDialog?.dismiss()
        languageObserver?.close()
        languageObserver = null
        ttsSource?.let { ttsBinder?.detachSource(it) }
        if (ttsBound) { unbindService(ttsConnection); ttsBound = false }
        ttsBinder = null
        disposeBrowser()
        super.onDestroy()
    }

    private fun attachNativeTtsDocument() {
        val binder = ttsBinder ?: return
        val page = browser ?: return
        val source = TtsActivationSource(instance.id, instance.name, instance.address, page::exportTtsCookies)
        if (binder.configure(source)) {
            ttsSource = source
            binder.dispatch(TtsCommand.AttachDocument(ttsDocument))
        }
    }

    private fun showSpeechSettings(error: TtsActionError) {
        speechSettingsDialog?.dismiss()
        val dialog = TtsNotification.showSettings(this, error) ?: return
        nativeConfiguration.remember(dialog)
        speechSettingsDialog = dialog
        speechSettingsError = error
        dialog.setOnDismissListener {
            if (speechSettingsDialog === dialog) {
                speechSettingsDialog = null
                speechSettingsError = null
            }
        }
    }

    /** Task 8 uses these methods after validating the current top-level bridge request. */
    fun nativeTtsDocumentOwner(): DocumentOwner = ttsDocument
    fun nativeTtsSnapshot(): NativeTtsSnapshot = ttsBinder?.snapshot() ?: TtsService.cachedSnapshot(instance.id)
    fun dispatchNativeTts(command: TtsCommand): Acceptance {
        if (command is TtsCommand.Manual || command is TtsCommand.Listen || command is TtsCommand.Disable || command == TtsCommand.StopAll)
            clearBatteryAdvice()
        if (command is TtsCommand.Manual || command is TtsCommand.Listen) {
            TtsNotification.visiblePreflight(this, ::showSpeechSettings)?.let { return Acceptance(false, error = it) }
            if (command is TtsCommand.Listen && TtsNotification.batteryAdviceNeeded(this)) {
                batteryAdviceCommand = command
                val dialog = TtsNotification.showBatteryAdvice(this) {
                    if (batteryAdviceCommand === command) batteryAdviceConfirmed = true
                }
                nativeConfiguration.remember(dialog)
                batteryAdviceDialog = dialog
                dialog.setOnDismissListener {
                    if (batteryAdviceDialog === dialog) {
                        batteryAdviceDialog = null
                        if (!batteryAdviceConfirmed) batteryAdviceCommand = null
                    }
                }
                return Acceptance(false, error = TtsActionError("confirmation_required", "Choose how to continue in the battery advice dialog.", uiMessage = ttsUiMessage("android.speech.errors.batteryChoiceRequired")))
            }
            attachNativeTtsDocument()
        }
        return ttsBinder?.dispatch(command) ?: Acceptance(false,
            error = TtsActionError("initializing", "Speech is getting ready. Try again in a moment.", uiMessage = ttsUiMessage("common.android.errors.speechPreparing")))
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) reportPushSession()
        if (!hasFocus || !batteryAdviceConfirmed) return
        val command = batteryAdviceCommand ?: return
        clearBatteryAdvice()
        // Dialog dismissal restores window focus asynchronously. Never revive a stopped or replaced page.
        if (isFinishing || isDestroyed || command.owner != ttsDocument) return
        val acceptance = dispatchNativeTts(command)
        if (!acceptance.accepted) acceptance.error?.let { error ->
            toast(error.uiMessage?.let { com.twidi.twicc.i18n.UiMessageJson.decode(JSONObject(it)) }
                ?.let { NativeMessages.text(this, it) } ?: error.message)
        }
    }

    private fun clearBatteryAdvice() {
        batteryAdviceCommand = null
        batteryAdviceConfirmed = false
        batteryAdviceDialog?.setOnDismissListener(null)
        batteryAdviceDialog?.dismiss()
        batteryAdviceDialog = null
    }

    private fun toast(message: String) = Toast.makeText(this, message, Toast.LENGTH_LONG).show()

    private companion object {
        const val STATE_SHARE_INTERRUPTED = "shareInterrupted"
    }
}
