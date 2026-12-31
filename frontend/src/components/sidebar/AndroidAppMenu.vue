<script setup>
import { localUiError, resolveUiMessage } from '../../i18n/uiMessages.js'
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import BrandLogo from '../ui/BrandLogo.vue'
import { getAndroidAppClient } from '../../utils/androidAppClient.js'
import { watchAndroidMenuPlacement } from '../../utils/androidMenuPlacement.js'
import { markAndroidApp } from '../../utils/androidEnvironment.js'
import { observeAndroidPush, disposeAndroidPush } from '../../utils/androidPush.js'

const props = defineProps({
    forceFixed: { type: Boolean, default: false },
    backendVersion: { type: String, default: '' },
    sessionId: { type: String, default: null },
    sessionReady: { type: Boolean, default: false },
})
// The menu owns the pending Android share state: App.vue keeps the emitted value for the share dialog.
const emit = defineEmits(['share'])
const target = ref(null)
const railTarget = computed(() => props.forceFixed ? null : target.value)
const state = ref(null)
const expectedVersion = __TWICC_ANDROID_VERSION__
const versionMismatch = computed(() => Boolean(state.value && state.value.version !== expectedVersion))
const compatibilityAccepted = ref(false)
const compatibilityOpen = computed(() => versionMismatch.value && !compatibilityAccepted.value)
const closingApp = ref(false)
const closeFailed = ref(false)
const error = ref('')
const trigger = ref(null)
const dropdown = ref(null)
const confirmDialog = ref(null)
let navigationId = null
let shareId = null, shareReading = false
const owner = `rail-${Math.random().toString(36).slice(2)}`
const actions = new Set(['manageInstances', 'reload', 'serverHome', 'openInBrowser', 'copyUrl', 'copyTerminalClipboardDiagnostics'])
let client, heartbeat, observer, placement, stopVisibilityWatch, stopStateWatch, disposed = false, intersects = false

async function readState() {
    const value = await client.request('getState')
    if (!value || typeof value.version !== 'string' || typeof value.engine !== 'string' ||
        typeof value.activeInstanceId !== 'string' || !Array.isArray(value.instances) ||
        !value.instances.every(item => item && ['id', 'name', 'address'].every(key => typeof item[key] === 'string'))) {
        throw localUiError('navigation.android.unsupportedState')
    }
    if (!disposed) {
        state.value = value
        markAndroidApp()
        observeAndroidPush(value.push)
        handleNavigation(value)
        const share = value.share ?? null
        shareId = share?.id ?? null
        emit('share', share)
    }
}

// A visibility reply carries only the pending share id: a new id needs the full share from getState.
function handleShare(value) {
    const id = value?.share?.id ?? null
    if (disposed || id === shareId) return
    if (id === null) {
        shareId = null
        emit('share', null)
    } else if (!shareReading) {
        shareReading = true
        readState().catch(() => {}).finally(() => { shareReading = false })
    }
}

async function handleNavigation(value) {
    const target = value?.navigation
    if (disposed || !target || target.id === navigationId || document.visibilityState !== 'visible') return
    navigationId = target.id
    try {
        const [{ navigateAndroidNotification }, { router }] = await Promise.all([
            import('../../utils/androidNotificationNavigation.js'), import('../../router.js'),
        ])
        if (!disposed) await navigateAndroidNotification(client, router, target)
    } catch (failure) {
        if (!disposed) error.value = failure.uiMessage || failure.message
    } finally {
        if (navigationId === target.id) navigationId = null
    }
}

function reportVisibility() {
    if (disposed) return
    placement?.refresh()
    const button = trigger.value
    const rect = button?.getBoundingClientRect()
    const triggerVisible = !!(button?.isConnected && intersects &&
        rect.width > 0 && rect.height > 0 && window.getComputedStyle(button).visibility === 'visible')
    // The bridge's visibility lease suppresses the native fallback. TwiCC owns
    // menu placement while its interface is shown, even when it hides the trigger.
    const visible = document.visibilityState === 'visible' && (!props.forceFixed || triggerVisible)
    client.request('menuVisibility', { owner, visible, sessionId: props.sessionReady ? props.sessionId : null, share: 1 })
        .then(value => { observeAndroidPush(value?.push); handleNavigation(value); handleShare(value) }).catch(() => {})
}

onMounted(async () => {
    client = getAndroidAppClient()
    try { await readState() } catch { return } // Ordinary browsers have no Android controls.
    if (disposed) return
    stopStateWatch = client.onStateChanged(reportVisibility)
    if (state.value?.capabilities?.androidPush === 1) {
        const [{ startAndroidPush }, { useSettingsStore }, { useAuthStore }] = await Promise.all([
            import('../../utils/androidPush.js'), import('../../stores/settings.js'), import('../../stores/auth.js'),
        ])
        if (!disposed) startAndroidPush(client, useSettingsStore(), useAuthStore())
    }
    await nextTick()
    if (disposed) return
    placement = watchAndroidMenuPlacement(window, element => { target.value = element })
    if (typeof IntersectionObserver !== 'undefined') {
        observer = new IntersectionObserver(entries => {
            intersects = entries.some(entry => entry.isIntersecting)
            reportVisibility()
        })
        if (trigger.value) observer.observe(trigger.value)
    } else intersects = true
    stopVisibilityWatch = watch([trigger, () => props.forceFixed, () => props.sessionId, () => props.sessionReady],
        ([button], [previousButton]) => {
            if (observer && button !== previousButton) {
                observer.disconnect()
                intersects = false
                if (button) observer.observe(button)
            }
            reportVisibility()
        }, { flush: 'post' })
    document.addEventListener('visibilitychange', reportVisibility)
    window.addEventListener('resize', reportVisibility)
    heartbeat = setInterval(reportVisibility, 2000)
    reportVisibility()
})

onBeforeUnmount(() => {
    disposed = true
    disposeAndroidPush()
    clearInterval(heartbeat)
    stopVisibilityWatch?.()
    stopStateWatch?.()
    observer?.disconnect()
    placement?.stop()
    document.removeEventListener('visibilitychange', reportVisibility)
    window.removeEventListener('resize', reportVisibility)
    if (state.value) client.request('menuVisibility', { owner, visible: false, sessionId: null, share: 1 }).catch(() => {})
})

async function send(command, args) {
    error.value = ''
    try { await client.request(command, args) }
    catch (failure) {
        if (disposed) return
        error.value = failure.uiMessage || failure.message
        if (dropdown.value) dropdown.value.open = true
    }
}

function preventCompatibilityDismissal(event) {
    if (compatibilityOpen.value) event.preventDefault()
}

async function closeAndroidApp() {
    if (closingApp.value) return
    closingApp.value = true
    closeFailed.value = false
    try {
        await client.request('closeApp')
    } catch {
        closeFailed.value = true
        closingApp.value = false
    }
}

async function refreshState() {
    try { await readState() }
    catch (failure) { if (!disposed) error.value = failure.uiMessage || failure.message }
}

async function selectAction(event) {
    const value = event.detail?.item?.value
    if (typeof value !== 'string') return
    if (value.startsWith('instance:')) {
        const id = value.slice('instance:'.length)
        if (id !== state.value.activeInstanceId && state.value.instances.some(item => item.id === id))
            await send('switchInstance', { instanceId: id })
    } else if (value === 'forceRefresh') {
        confirmDialog.value.open = true

    } else if (actions.has(value)) await send(value)
}

async function confirmForceRefresh() {
    confirmDialog.value.open = false
    await send('forceRefresh')
}
</script>

<template>
    <template v-if="state">
        <Teleport v-if="forceFixed || railTarget" :to="railTarget || 'body'" :disabled="forceFixed">
            <div class="android-app-menu-host" :class="{ 'android-app-menu-host--fixed': forceFixed }">
                <wa-dropdown ref="dropdown" class="android-app-menu" placement="right-start"
                    @wa-show.self="refreshState" @wa-select.self="selectAction">
                    <button ref="trigger" slot="trigger" type="button" class="rail-button" :aria-label="$t('navigation.android.menu')">
                        <BrandLogo :size="26" />
                    </button>
                    <!-- eslint-disable-next-line @intlify/vue-i18n/no-raw-text -- TwiCC and Android are product names with version identifiers. -->
                    <wa-dropdown-item disabled>{{ backendVersion ? `TwiCC ${backendVersion}` : 'TwiCC' }} · Android {{ state.version }}</wa-dropdown-item>
                    <wa-divider />
                    <wa-dropdown-item v-for="instance in state.instances" :key="instance.id"
                        :value="`instance:${instance.id}`" type="checkbox"
                        :checked="instance.id === state.activeInstanceId" :disabled="instance.id === state.activeInstanceId">
                        <span class="instance-label">
                            <span>{{ instance.name }}</span>
                            <span class="instance-address">{{ instance.address }}</span>
                        </span>
                        <span v-if="instance.id === state.activeInstanceId" slot="details">{{ $t('navigation.android.active') }}</span>
                    </wa-dropdown-item>
                    <wa-dropdown-item value="manageInstances">
                        <wa-icon slot="icon" name="server" />{{ $t('navigation.android.manage') }}
                    </wa-dropdown-item>
                    <wa-divider />
                    <wa-dropdown-item value="reload"><wa-icon slot="icon" name="rotate-right" />{{ $t('navigation.android.reload') }}</wa-dropdown-item>
                    <wa-dropdown-item value="forceRefresh"><wa-icon slot="icon" name="arrows-rotate" />{{ $t('navigation.android.forceRefresh') }}</wa-dropdown-item>
                    <wa-dropdown-item v-if="forceFixed" value="serverHome"><wa-icon slot="icon" name="house" />{{ $t('navigation.android.serverHome') }}</wa-dropdown-item>
                    <wa-dropdown-item value="openInBrowser"><wa-icon slot="icon" name="arrow-up-right-from-square" />{{ $t('navigation.android.browser') }}</wa-dropdown-item>
                    <wa-dropdown-item v-if="state.capabilities?.copyUrl === 1" value="copyUrl"><wa-icon slot="icon" name="copy" />{{ $t('navigation.android.copyUrl') }}</wa-dropdown-item>
                    <!-- eslint-disable-next-line @intlify/vue-i18n/no-raw-text -- User-requested English-only diagnostic action. -->
                    <wa-dropdown-item v-if="state.capabilities?.terminalClipboardDiagnostics === 1" value="copyTerminalClipboardDiagnostics">Get terminal clipboard diagnostics</wa-dropdown-item>
                    <wa-callout v-if="error" variant="danger" role="alert">{{ resolveUiMessage(error) }}</wa-callout>
                </wa-dropdown>
            </div>
        </Teleport>
        <wa-dialog ref="confirmDialog" :label="$t('navigation.android.refreshQuestion')" class="android-refresh-dialog">
            {{ $t('navigation.android.refreshHint') }}
            <wa-button slot="footer" appearance="plain" @click="confirmDialog.open = false">{{ $t('common.actions.cancel') }}</wa-button>
            <wa-button slot="footer" variant="brand" @click="confirmForceRefresh">{{ $t('navigation.android.refresh') }}</wa-button>
        </wa-dialog>
        <wa-dialog v-if="versionMismatch" :open="compatibilityOpen" without-header
            :label="$t('android.compatibility.title')" class="android-compatibility-dialog"
            @wa-hide.self="preventCompatibilityDismissal">
            <h2>{{ $t('android.compatibility.title') }}</h2>
            <p>{{ $t('android.compatibility.description') }}</p>
            <p>{{ $t('android.compatibility.versions', { installed: state.version, expected: expectedVersion }) }}</p>
            <i18n-t tag="p" keypath="android.compatibility.rebuild" scope="global">
                <template #instructions>
                    <a href="https://github.com/twidi/twicc/blob/v1.99.2/android/README.md#build-and-install" target="_blank" rel="noopener noreferrer">
                        {{ $t('android.compatibility.instructions') }}
                    </a>
                </template>
            </i18n-t>
            <wa-callout variant="warning">{{ $t('android.compatibility.warning') }}</wa-callout>
            <p v-if="state.capabilities?.closeApp !== 1 || closeFailed" class="android-compatibility-manual-close">
                {{ $t('android.compatibility.manualClose') }}
            </p>
            <wa-button v-if="state.capabilities?.closeApp === 1" slot="footer" :loading="closingApp"
                @click="closeAndroidApp">{{ $t('android.compatibility.closeApp') }}</wa-button>
            <wa-button slot="footer" variant="brand"
                @click="compatibilityAccepted = true">{{ $t('android.compatibility.stay') }}</wa-button>
        </wa-dialog>
    </template>
</template>

<style scoped>
.android-compatibility-dialog {
    --width: min(30rem, calc(100vw - 2rem));
}
.android-compatibility-dialog h2 {
    margin-block-start: 0;
}
.android-compatibility-manual-close {
    margin-block-start: var(--wa-space-m);
}

.android-app-menu-host {
    display: contents;
}
.android-app-menu-host--fixed {
    display: block;
    position: fixed;
    top: calc(var(--panel-gap, 4px) + var(--rail-card-padding, 4px) + var(--divider-size, 1px));
    left: calc(var(--panel-gap, 4px) + var(--rail-card-padding, 4px) + var(--divider-size, 1px));
    z-index: 10001; /* Keep the app menu available above the connecting overlay. */
    --rail-button-bg: var(--wa-color-surface-default);
}

.android-app-menu {
    flex: none;
}
.android-app-menu::part(menu) {
    max-width: min(26rem, calc(100vw - 2rem));
    max-height: calc(100dvh - 2rem);
    overflow-y: auto;
}
.instance-label {
    display: flex;
    flex-direction: column;
    min-width: 0;
}
.instance-address {
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
    overflow: hidden;
    text-overflow: ellipsis;
}
.android-app-menu wa-callout {
    margin: 0.5rem;
}
.android-refresh-dialog {
    --width: min(30rem, calc(100vw - 2rem));
}
</style>
