import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fullDownloadControl } from './ttsFullDownloadState.js'

const BROWSER = 'settings.textToSpeech.fullDownloadBrowser'
const APP = 'settings.textToSpeech.fullDownloadApp'
const IOS = 'settings.textToSpeech.fullDownloadIos'
const SAFARI = 'settings.textToSpeech.fullDownloadSafari'
const UPDATE_APP = 'settings.textToSpeech.fullDownloadUpdateApp'

/** A web-path state on the given platform, with the stored local value. */
function web(platform, webFullDownload) {
    return {
        nativeNegotiating: false,
        nativeMode: false,
        nativePreferencesStatus: 'idle',
        nativeFullDownload: null,
        webFullDownload,
        platform,
    }
}

/** A native-mode state with the given preference read status and native value. */
function native(nativePreferencesStatus, nativeFullDownload = null) {
    return {
        nativeNegotiating: false,
        nativeMode: true,
        nativePreferencesStatus,
        nativeFullDownload,
        webFullDownload: true,
        platform: 'android',
    }
}

test('while the native speech negotiates, the control is off and disabled, without a hint', () => {
    assert.deepEqual(
        fullDownloadControl({ ...web('android', true), nativeNegotiating: true }),
        { checked: false, disabled: true, source: null, hints: [] },
    )
})

test('an app without the preference command asks for an update', () => {
    assert.deepEqual(
        fullDownloadControl(native('unsupported', true)),
        { checked: false, disabled: true, source: null, hints: [UPDATE_APP] },
    )
})

test('while the native preference is not read yet, the control waits, off and disabled', () => {
    for (const status of ['idle', 'loading']) {
        assert.deepEqual(
            fullDownloadControl(native(status, true)),
            { checked: false, disabled: true, source: 'native', hints: [APP] },
            status,
        )
    }
})

test('a read native preference binds the control to the app value', () => {
    for (const value of [true, false]) {
        assert.deepEqual(
            fullDownloadControl(native('ready', value)),
            { checked: value, disabled: false, source: 'native', hints: [APP] },
        )
    }
})

test('a failed native read keeps the control usable, with the last known value or off', () => {
    assert.deepEqual(
        fullDownloadControl(native('failed', null)),
        { checked: false, disabled: false, source: 'native', hints: [APP] },
    )
    assert.deepEqual(
        fullDownloadControl(native('failed', true)),
        { checked: true, disabled: false, source: 'native', hints: [APP] },
    )
})

test('iOS always downloads the whole audio: checked and disabled, whatever the local value', () => {
    for (const value of [true, false]) {
        assert.deepEqual(
            fullDownloadControl(web('ios', value)),
            { checked: true, disabled: true, source: null, hints: [IOS] },
        )
    }
})

test('desktop Safari binds the local value and says MP3 is always whole there', () => {
    for (const value of [true, false]) {
        assert.deepEqual(
            fullDownloadControl(web('safari', value)),
            { checked: value, disabled: false, source: 'web', hints: [BROWSER, SAFARI] },
        )
    }
})

test('other browsers, the Android app without native speech included, bind the local value', () => {
    for (const platform of ['desktop', 'android']) {
        for (const value of [true, false]) {
            assert.deepEqual(
                fullDownloadControl(web(platform, value)),
                { checked: value, disabled: false, source: 'web', hints: [BROWSER] },
                `${platform} ${value}`,
            )
        }
    }
})

test('every hint key exists in each catalog', () => {
    const states = [
        ...['idle', 'loading', 'ready', 'failed', 'unsupported'].map(status => native(status, true)),
        ...['ios', 'android', 'safari', 'desktop'].map(platform => web(platform, true)),
    ]
    const keys = new Set(states.flatMap(state => fullDownloadControl(state).hints))
    assert.deepEqual([...keys].sort(), [APP, BROWSER, IOS, SAFARI, UPDATE_APP].sort())
    for (const locale of ['en', 'de', 'es', 'fr', 'pt-BR']) {
        const catalog = JSON.parse(readFileSync(new URL(`../i18n/locales/${locale}.json`, import.meta.url), 'utf8'))
        for (const key of keys) {
            assert.equal(typeof catalog[key], 'string', `${locale}: ${key}`)
            assert.ok(catalog[key].trim(), `${locale}: ${key} is not empty`)
        }
    }
})
