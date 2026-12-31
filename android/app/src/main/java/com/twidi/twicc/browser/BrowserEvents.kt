package com.twidi.twicc.browser

import com.twidi.twicc.i18n.UiMessage
import com.twidi.twicc.NavigationDecision
import com.twidi.twicc.NavigationRequest
import com.twidi.twicc.platform.DownloadSource

/** Events carry application data, never engine-specific objects or callbacks. */
interface BrowserEvents {
    fun onNavigationRequest(request: NavigationRequest): NavigationDecision
    fun onPageStarted(url: String)
    fun onLocationChanged(url: String)
    fun onProgressChanged(progress: Int)
    fun onPageFinished()
    fun onHistoryChanged(canGoBack: Boolean)
    fun onFailure(message: UiMessage)
    fun onRendererStopped(crashed: Boolean)
    fun onAppMessage(message: String): String
    fun onDownload(source: DownloadSource)
    /** The page entered or left DOM full screen. Engines without full screen never call it. */
    fun onFullScreen(fullScreen: Boolean) {}
}
