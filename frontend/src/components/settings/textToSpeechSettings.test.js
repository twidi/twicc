import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createAppI18n } from '../../i18n/index.js'

const { t } = createAppI18n().global

const settingsSource = readFileSync(new URL('./TextToSpeechSettings.vue', import.meta.url), 'utf8')

/** The body of `async function testConfig(config)`, up to the next top-level function. */
function testConfigSource() {
    const start = settingsSource.indexOf('async function testConfig(config)')
    assert.ok(start !== -1, 'testConfig exists')
    const end = settingsSource.indexOf('\nfunction ', start)
    return settingsSource.slice(start, end === -1 ? undefined : end)
}

test('a settings test waits for the end of the speech, after the question', () => {
    const body = testConfigSource()
    const question = body.indexOf('prompts.value[id] = testedFields')
    const ended = body.indexOf('const end = await result.ended')
    assert.ok(question !== -1 && ended > question, 'the end is awaited after the question is set')
})

test('a late error replaces the pending question and shows in the card', () => {
    const body = testConfigSource()
    const late = body.slice(body.indexOf('const end = await result.ended'))
    // An ok end, or a stop / a new test (ABORTED), shows nothing.
    assert.match(late, /if \(end\.ok \|\| end\.aborted\) return/)
    // A config deleted meanwhile shows nothing either.
    assert.match(late, /if \(!store\.configs\.some\(entry => entry\.id === id\)\) return/)
    const dropQuestion = late.indexOf('delete prompts.value[id]')
    const showError = late.indexOf('showTestError(id, end.uiMessage || end.error)')
    assert.ok(dropQuestion !== -1 && showError > dropQuestion, 'the question goes, then the error shows')
})

test('showTestError keeps the error and opens the card', () => {
    assert.match(
        settingsSource,
        /function showTestError\(id, error\) \{\s*testErrors\.value\[id\] = error\s*openIds\.value\[id\] = true/,
    )
})

test('the format switch follows the model facts and says whether the audio streams', () => {
    assert.match(settingsSource, /:options="ttsFormatOptions\(modelFactsOf\(config\)\)"/)
    assert.match(settingsSource, /ttsStreamingNote\(modelFactsOf\(config\), config\.response_format\)/)
    // A model change switches away from a format the new model refuses.
    assert.match(settingsSource, /formatAfterModelChange\(config\.response_format, ttsModelFacts\(store\.models, model\)\)/)
})

test('speed and instructions are not editable in the settings for now', () => {
    assert.doesNotMatch(settingsSource, /tts-\$\{config\.id\}-speed|tts-\$\{config\.id\}-instructions/)
    assert.doesNotMatch(settingsSource, />Speed<|>Instructions</)
})

// The source with its whitespace runs folded to one space: a copy can wrap in the template.
const flatSource = settingsSource.replace(/\s+/g, ' ')

/** The script branch of a card body, up to its `v-else` (the OpenRouter branch). */
function scriptBranchSource() {
    const start = settingsSource.indexOf(`<template v-if="kindOf(config) === 'script'">`)
    assert.ok(start !== -1, 'the card body branches on the script kind')
    const end = settingsSource.indexOf('<template v-else>', start)
    assert.ok(end !== -1, 'the OpenRouter branch follows')
    return settingsSource.slice(start, end)
}

/** The body of `function canTest(config)`, up to the next top-level function. */
function canTestSource() {
    const start = settingsSource.indexOf('function canTest(config)')
    assert.ok(start !== -1, 'canTest exists')
    const end = settingsSource.indexOf('\nfunction ', start)
    return settingsSource.slice(start, end === -1 ? undefined : end)
}

test('a script card shows its own fields, without model, voice or OpenRouter link', () => {
    const body = scriptBranchSource()
    assert.doesNotMatch(body, /FilterableSelect/)
    assert.doesNotMatch(body, /openRouterModelUrl/)
    assert.match(body, /:options="SCRIPT_OUTPUT_OPTIONS"/)
    assert.match(body, /:options="SCRIPT_FORMAT_OPTIONS"/)
    assert.match(body, /scriptStreamingNote\(config\)/)
    assert.match(body, /v-if="config\.audio_format === 'pcm'"/)
    assert.match(body, /:for="`tts-\$\{config\.id\}-pcm-rate`">\{\{ \$t\('settings\.textToSpeech\.sampleRate'\) \}\}<\/label>/)
    assert.match(body, /:for="`tts-\$\{config\.id\}-pcm-channels`">\{\{ \$t\('settings\.textToSpeech\.channels'\) \}\}<\/label>/)
    assert.match(body, /:for="`tts-\$\{config\.id\}-max-chars`">\{\{ \$t\('settings\.textToSpeech\.maxCharacters'\) \}\}<\/label>/)
    assert.match(body, /:placeholder="\$t\('settings\.textToSpeech\.wholeText'\)"/)
})

test('the script number inputs go through positiveIntegerInput with their bounds', () => {
    assert.match(settingsSource, /positiveIntegerInput\(input\.value, max\)/)
    assert.match(settingsSource, /'pcm_rate', MAX_PCM_RATE/)
    assert.match(settingsSource, /'pcm_channels', MAX_PCM_CHANNELS/)
    assert.match(settingsSource, /'max_chars', Number\.MAX_SAFE_INTEGER/)
})

test('the script help states the command contract', () => {
    const help = "The text goes to the command's standard input; the audio (or a file path) comes back on its standard output. The help at the top of this section tells the rest."
    assert.match(scriptBranchSource(), /<p class="setting-group-hint tts-script-help">\s*\{\{ \$t\('settings\.textToSpeech\.scriptHelp'\) \}\}\s*<\/p>/)
    assert.equal(t('settings.textToSpeech.scriptHelp'), help)
})

test('a File path script card offers to delete the returned file', () => {
    const body = scriptBranchSource()
    const flat = body.replace(/\s+/g, ' ')
    assert.match(flat, /<wa-checkbox v-if="config\.output === 'path'"[^>]*:checked="config\.delete_file"[^>]*@change="onDeleteFileChange\(config, \$event\)"[^>]*> \{\{ \$t\('settings\.textToSpeech\.deleteFile'\) \}\} <\/wa-checkbox>/)
    // Scoped to its own element: a bubbling change of a nested element is ignored.
    assert.match(
        settingsSource,
        /function onDeleteFileChange\(config, event\) \{\s*if \(event\.target !== event\.currentTarget\) return\s*const deleteFile = event\.target\.checked\s*if \(deleteFile !== config\.delete_file\) commit\(config\.id, \{ delete_file: deleteFile \}\)/,
    )
})

test('the intro names both kinds and the key callout points to the help page', () => {
    assert.match(flatSource, /<i18n-t tag="p" class="setting-group-hint tts-intro" keypath="settings\.textToSpeech\.intro" scope="global">/)
    assert.equal(t('settings.textToSpeech.intro', { guide: 'GUIDE', models: 'MODELS', help: 'HELP' }), 'Read the chat messages aloud with OpenRouter, or with your own script. See the GUIDE and the MODELS. HELP')
    // One warning, only while the key is missing; no path, no variable name: the help page says how.
    assert.match(
        flatSource,
        /<wa-callout v-if="!store\.keyPresent" variant="warning" size="small"> <wa-icon slot="icon" name="triangle-exclamation"><\/wa-icon> \{\{ \$t\('settings\.textToSpeech\.keyMissing'\) \}\} <HelpFeatureLink help-key="openrouter" :label="\$t\('help\.openrouter'\)" \/> <\/wa-callout>/,
    )
    assert.equal(t('settings.textToSpeech.keyMissing'), 'The OpenRouter key is not set. OpenRouter configs and the OpenRouter adaptation are disabled until then.')
    assert.doesNotMatch(flatSource, /keyLoaded|store\.envPath/)
})

test('two new-config buttons add an OpenRouter config and a script config', () => {
    assert.match(settingsSource, /@click="addConfig\('openrouter'\)"[\s\S]*?\{\{ \$t\('settings\.textToSpeech\.newOpenRouter'\) \}\}/)
    assert.match(settingsSource, /@click="addConfig\('script'\)"[\s\S]*?\{\{ \$t\('settings\.textToSpeech\.newScript'\) \}\}/)
    assert.match(settingsSource, /function addConfig\(kind\) \{\s*openIds\.value\[store\.addConfig\(kind\)\] = true/)
})

test('a script config tests without the key, with its own rule and title', () => {
    const body = canTestSource()
    assert.match(body, /kindOf\(config\) === 'script'/)
    assert.match(body, /canTestScript\(config\)/)
    assert.ok(settingsSource.includes("t('settings.textToSpeech.scriptTestRequirements')"))
})

test('the last test of a script config shows no price', () => {
    // Computed once per config, with the price rule of its kind.
    assert.match(settingsSource, /const priced = isPriced\(config\)/)
    assert.match(settingsSource, /stats: ttsTestStats\(config\.last_test, \{ priced \}\)/)
    assert.match(settingsSource, /facts: ttsLastTestFacts\(config\.last_test, \{ priced \}\)/)
    // The template reads the computed texts: it calls neither helper itself.
    const template = settingsSource.slice(settingsSource.indexOf('<template>'))
    assert.doesNotMatch(template, /ttsTestStats\(|ttsLastTestFacts\(/)
    assert.match(template, /lastTestTexts\[config\.id\]\.stats/)
    assert.match(template, /lastTestTexts\[config\.id\]\.facts/)
    assert.match(settingsSource, /function isPriced\(config\) \{\s*return kindOf\(config\) !== 'script'/)
    assert.ok(settingsSource.includes("t('settings.textToSpeech.scriptTestTitle')"))
})

test('an icon before the name tells an OpenRouter config from a script config', () => {
    assert.match(settingsSource, /openrouter: \{ name: 'globe', label: 'settings.textToSpeech.kind.openrouter' \}/)
    assert.match(settingsSource, /script: \{ name: 'terminal', label: 'settings.textToSpeech.kind.script' \}/)
    assert.match(settingsSource, /<span class="tts-summary-name"><wa-icon\s+class="tts-kind-icon"\s+:name="kindIconOf\(config\)\.name"/)
})

test('the new-config buttons carry the icon of their kind', () => {
    assert.match(settingsSource, /<wa-icon slot="start" :name="KIND_ICONS\.openrouter\.name"><\/wa-icon> \{\{ \$t\('settings\.textToSpeech\.newOpenRouter'\) \}\}/)
    assert.match(settingsSource, /<wa-icon slot="start" :name="KIND_ICONS\.script\.name"><\/wa-icon> \{\{ \$t\('settings\.textToSpeech\.newScript'\) \}\}/)
})

test('a segmented control keeps its content width and one row of segments', () => {
    assert.match(settingsSource, /\.tts-format-row > \.segmented-control \{\s*flex: none;/)
    assert.match(settingsSource, /:deep\(wa-radio-group::part\(form-control-input\)\) \{\s*flex-wrap: nowrap;/)
    // Both the adaptation control and the controls in cards sit in format rows.
    assert.equal(settingsSource.match(/<SegmentedControl/g).length, settingsSource.match(/<div class="tts-format-row(?: setting-after-label)?">\s*<SegmentedControl/g).length)
})

test('the section opens its help page from the top, like the other sections', () => {
    assert.match(settingsSource, /<div class="settings-section-heading">\s*<h3 class="settings-section-title">\{\{ \$t\('settings\.sections\.textToSpeech'\) \}\}[\s\S]*?<\/h3>\s*<HelpFeatureLink help-key="text-to-speech" :label="\$t\('settings\.textToSpeech\.help'\)" \/>/)
    const top = settingsSource.slice(settingsSource.indexOf('settings-section-heading'))
    assert.ok(top.indexOf('HelpFeatureLink') < top.indexOf('keypath="settings.textToSpeech.intro"'), 'the link comes first')
    assert.ok(existsSync(new URL('../../../public/help/text-to-speech.md', import.meta.url)), 'the help page exists')
})

test('the text adaptation choice sits after the introduction, before the test text and the configs', () => {
    const template = settingsSource.slice(settingsSource.indexOf('<template>'))
    const intro = template.indexOf('keypath="settings.textToSpeech.intro"')
    const adapt = template.indexOf("{{ $t('settings.textToSpeech.adapt') }}")
    assert.ok(intro !== -1 && adapt > intro, 'the control follows the introduction')
    assert.ok(adapt < template.indexOf('for="tts-test-text"'), 'the control comes before the test text')
    assert.ok(adapt < template.indexOf('<div class="tts-configs">'), 'the control comes before the configs')
    // Its own container: the narrow-width rule of the segmented controls applies to it too.
    assert.match(flatSource, /<div class="setting-group tts-adapt-group"> <span class="setting-group-label">\{\{ \$t\('settings\.textToSpeech\.adapt'\) \}\} <wa-icon name="cloud" class="synced-icon"><\/wa-icon><\/span>/)
    assert.match(settingsSource, /\.tts-adapt-group \{\s*container-type: inline-size;\s*\}/)
    assert.match(settingsSource, /@container \(max-width: 26rem\) \{\s*\.tts-format-row > \.segmented-control \{/)
    assert.match(
        flatSource,
        /<div class="tts-format-row setting-after-label"> <SegmentedControl fit :label="\$t\('settings\.textToSpeech\.adapt'\)" :model-value="adaptChoice" :options="adaptChoices" @update:model-value="store\.setAdapt\(\$event\)" \/>/,
    )
})

test('the adaptation control shows what really runs, from the enabled providers and the OpenRouter key', () => {
    assert.match(settingsSource, /const enabledProviders = computed\(\(\) => new Set\(settingsStore\.enabledProviders\)\)/)
    assert.match(settingsSource, /const adaptChoice = computed\(\(\) => effectiveAdapt\(store\.adapt, enabledProviders\.value, store\.keyPresent\)\)/)
    assert.match(settingsSource, /const adaptChoices = computed\(\(\) => adaptOptions\(enabledProviders\.value, store\.keyPresent\)\)/)
    assert.match(settingsSource, /const adaptHints = computed\(\(\) => adaptHint\(adaptChoice\.value, enabledProviders\.value, store\.keyPresent\)\)/)
    assert.doesNotMatch(settingsSource, /noAdaptProvider/)
})

test('the adaptation hint or the no-provider hint instead, and a help icon for OpenRouter', () => {
    assert.match(
        flatSource,
        /<span v-if="adaptHints\.noProvider" class="setting-group-hint setting-after-label">\{\{ \$t\('settings\.textToSpeech\.noProvider'\) \}\}<\/span> <span v-else class="setting-group-hint setting-after-label">\{\{ \$t\('settings\.textToSpeech\.adaptHint'\) \}\}<\/span>/,
    )
    // The help page says which model OpenRouter uses and where the text goes.
    assert.match(flatSource, /\{\{ \$t\('settings\.textToSpeech\.adaptHint'\) \}\}<\/span> <HelpFeatureLink help-key="openrouter" :label="\$t\('help\.openrouter'\)" class="setting-after-label" \/>/)
    assert.doesNotMatch(settingsSource, /openRouterAdaptHint|OPENROUTER_MODEL_DESCRIPTION_KEY/)
    assert.doesNotMatch(settingsSource, /Qwen|Cerebras/)
    assert.doesNotMatch(settingsSource, /adaptHintKind/)
})

test('the adaptation segments shrink to fit a narrow adaptation group, the config cards keep their one row', () => {
    // The format controls of the config cards keep their one row of segments.
    assert.match(settingsSource, /\.tts-format-row :deep\(wa-radio-group::part\(form-control-input\)\) \{\s*flex-wrap: nowrap;\s*\}/)
    // The adaptation control uses the fit mode of the segmented control: no wrapping rule of its own.
    assert.match(flatSource, /<SegmentedControl fit :label="\$t\('settings\.textToSpeech\.adapt'\)"/)
    assert.doesNotMatch(settingsSource, /\.tts-adapt-group \.tts-format-row :deep|grid-template-columns: 1fr 1fr/)
})

test('the last test run shows the adaptation facts and the folded adapted text', () => {
    assert.match(settingsSource, /adaptation: ttsAdaptationFacts\(config\.last_test\)/)
    const block = settingsSource.slice(settingsSource.indexOf('<div v-if="lastTestTexts[config.id]?.facts" class="tts-last-test">'))
    const end = block.indexOf('<div class="tts-field">')
    const lastTest = block.slice(0, end).replace(/\s+/g, ' ')
    assert.match(lastTest, /<span v-if="lastTestTexts\[config\.id\]\.adaptation" class="setting-group-hint">\{\{ lastTestTexts\[config\.id\]\.adaptation \}\}<\/span>/)
    assert.match(lastTest, /<details v-if="config\.last_test\.adapted_text" class="tts-adapted-text"> <summary>\{\{ \$t\('settings\.textToSpeech\.adaptedText'\) \}\}<\/summary> <div class="tts-adapted-text-body">\{\{ config\.last_test\.adapted_text \}\}<\/div> <\/details>/)
    assert.match(settingsSource, /\.tts-adapted-text-body \{[^}]*white-space: pre-wrap;/)
})

test('the help page explains the text adaptation', () => {
    const help = readFileSync(new URL('../../../public/help/text-to-speech.md', import.meta.url), 'utf8')
    assert.match(help, /^## Adapting the text$/m)
})

/** The template part of the component. */
function templateSource() {
    return settingsSource.slice(settingsSource.indexOf('<template>'), settingsSource.lastIndexOf('</template>'))
}

/** The `setting-group` div that holds the full download option, up to the next group. */
function fullDownloadGroupSource() {
    const template = templateSource()
    const label = template.indexOf("$t('settings.textToSpeech.fullDownload')")
    assert.ok(label !== -1, 'the full download option exists')
    const start = template.lastIndexOf('<div class="setting-group', label)
    const end = template.indexOf('<div class="setting-group', label)
    return template.slice(start, end === -1 ? undefined : end)
}

test('the full download option is its own group, right after the adaptation group', () => {
    const template = templateSource()
    const adaptGroup = template.indexOf('<div class="setting-group tts-adapt-group">')
    const fullDownloadGroup = template.indexOf(fullDownloadGroupSource())
    assert.ok(adaptGroup !== -1 && fullDownloadGroup > adaptGroup, 'the option follows the adaptation group')
    // No other group between them.
    const between = template.slice(adaptGroup + 1, fullDownloadGroup)
    assert.equal(between.match(/<div class="setting-group/g), null)
    assert.ok(fullDownloadGroup < template.indexOf('for="tts-test-text"'), 'the option comes before the test text')
})

test('the full download switch follows the computed control state and its hints', () => {
    const group = fullDownloadGroupSource()
    const flat = group.replace(/\s+/g, ' ')
    assert.match(flat, /<wa-switch :checked="fullDownload\.checked" :disabled="fullDownload\.disabled \|\| writingFullDownload" @change="onFullDownloadChange">/)
    assert.match(flat, /<small class="setting-group-hint">\{\{ \$t\('settings\.textToSpeech\.fullDownloadHint'\) \}\}<\/small>/)
    assert.match(flat, /<small v-for="hint in fullDownload\.hints" :key="hint" class="setting-group-hint">\{\{ \$t\(hint\) \}\}<\/small>/)
    assert.match(flat, /<wa-callout v-if="store\.nativePreferencesError" variant="danger" size="small">/)
    // A device-local option: no cloud icon.
    assert.doesNotMatch(group, /synced-icon/)
    assert.match(settingsSource, /fullDownloadControl\(\{[\s\S]*?nativeFullDownload: store\.nativePreferences\?\.fullDownload \?\? null,[\s\S]*?webFullDownload: settingsStore\.speechFullDownload,[\s\S]*?platform: currentPlatform\(\),[\s\S]*?\}\)/)
})

test('a full download change writes to the app or to the local settings, then shows the stored value', () => {
    const start = settingsSource.indexOf('async function onFullDownloadChange(event)')
    assert.ok(start !== -1, 'onFullDownloadChange exists')
    const end = settingsSource.indexOf('\nfunction ', start)
    const body = settingsSource.slice(start, end === -1 ? undefined : end)
    assert.match(body, /if \(fullDownload\.value\.source === 'native'\) \{[\s\S]*?await store\.setNativeFullDownload\(checked\)[\s\S]*?\}\s*(?:\/\/[^\n]*\s*)*event\.target\.checked = fullDownload\.value\.checked\s*\} else/)
    assert.match(body, /\} else if \(fullDownload\.value\.source === 'web'\) \{\s*settingsStore\.setSpeechFullDownload\(checked\)\s*\}/)
})

test('the native preference is read when the section opens and when native mode starts', () => {
    assert.match(settingsSource, /onMounted\(\(\) => \{[\s\S]*?if \(store\.nativeMode\) store\.loadNativePreferences\(\)[\s\S]*?\}\)/)
    assert.match(settingsSource, /watch\(\(\) => store\.nativeMode, \(nativeMode\) => \{\s*if \(nativeMode\) store\.loadNativePreferences\(\)\s*\}\)/)
})

test('a mixed section: the cloud icon marks each synced group, not the section title', () => {
    const title = settingsSource.match(/<h3 class="settings-section-title">[\s\S]*?<\/h3>/)[0]
    assert.doesNotMatch(title, /synced-icon/)
    const cloud = '<wa-icon name="cloud" class="synced-icon"></wa-icon>'
    for (const key of ['adapt', 'testText', 'configs']) {
        const label = new RegExp(`class="setting-group-label"[^>]*>\\{\\{ \\$t\\('settings\\.textToSpeech\\.${key}'\\) \\}\\} ${cloud.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&')}`)
        assert.match(settingsSource, label, key)
    }
    // The config list label sits just above the list, shown when there are configs.
    assert.match(
        flatSource,
        new RegExp(`<span v-if="store\\.configs\\.length" class="setting-group-label">\\{\\{ \\$t\\('settings\\.textToSpeech\\.configs'\\) \\}\\} <wa-icon name="cloud" class="synced-icon"><\\/wa-icon><\\/span> <div class="tts-configs">`),
    )
})

test('the settings navigation does not mark the speech section as synced', () => {
    const popover = readFileSync(new URL('../app/SettingsPopover.vue', import.meta.url), 'utf8')
    assert.match(popover, /\{ id: 'tts',\s+label: t\('settings\.sections\.textToSpeech'\) \}/)
})

/** Mount the section with stub stores; returns the switch node, the stores and an unmount. */
async function mountWithSwitch(storeFields, settingsFields = {}) {
    const { h, reactive } = await import('vue')
    const harness = await import('../../../tests/helpers/scrollerComponentHarness.js')
    const stub = { setup: () => () => h('stub') }
    const store = reactive({ configs: [], playback: {}, status: 'idle', models: [], adapt: 'off',
        keyPresent: true, testText: 'Hello', modelsStatus: 'ready', loadModels() {},
        nativeNegotiating: false, nativeMode: false, nativePreferences: null,
        nativePreferencesStatus: 'idle', nativePreferencesError: null, ...storeFields })
    const settings = reactive({ enabledProviders: [], speechFullDownload: false, ...settingsFields })
    const Settings = harness.compileComponent(new URL('./TextToSpeechSettings.vue', import.meta.url), {
        '../../stores/textToSpeech': { useTextToSpeechStore: () => store },
        '../../stores/settings': { useSettingsStore: () => settings },
        '../../i18n/uiMessages.js': await import('../../i18n/uiMessages.js'),
        '../../utils/ttsConfig': await import('../../utils/ttsConfig.js'),
        '../../utils/speechOutcome.js': await import('../../utils/speechOutcome.js'),
        '../../utils/ttsFullDownloadState.js': await import('../../utils/ttsFullDownloadState.js'),
        '../help/HelpFeatureLink.vue': stub, '../help/HelpIconButton.vue': stub, '../ui/FilterableSelect.vue': stub, '../ui/SegmentedControl.vue': stub,
    })
    const { renderer, root } = harness.makeRenderer()
    const app = renderer.createApp(Settings)
    app.mount(root)
    await harness.flush()
    const fullSwitch = () => harness.descendants(root, node => node.type === 'wa-switch')[0]
    return { store, settings, fullSwitch, flush: harness.flush, unmount: () => app.unmount() }
}

test('in a browser, the switch writes the local setting', async () => {
    const writes = []
    const mounted = await mountWithSwitch({}, { setSpeechFullDownload(value) { writes.push(value); this.speechFullDownload = value } })
    try {
        assert.equal(mounted.fullSwitch().props.checked, false)
        assert.equal(mounted.fullSwitch().props.disabled, false)
        await mounted.fullSwitch().props.onChange({ target: { checked: true } })
        await mounted.flush()
        assert.deepEqual(writes, [true])
        assert.equal(mounted.fullSwitch().props.checked, true)
    } finally { mounted.unmount() }
})

test('in native mode, the section reads the app value on open, and a refused write puts the switch back', async () => {
    let reads = 0
    const mounted = await mountWithSwitch({
        nativeMode: true,
        loadNativePreferences() { reads++; this.nativePreferences = { fullDownload: false }; this.nativePreferencesStatus = 'ready' },
        async setNativeFullDownload() { return false },
    })
    try {
        assert.equal(reads, 1)
        await mounted.flush()
        assert.equal(mounted.fullSwitch().props.disabled, false)
        const target = { checked: true }
        await mounted.fullSwitch().props.onChange({ target })
        assert.equal(target.checked, false)
    } finally { mounted.unmount() }
})

test('in native mode, the switch is disabled during a write, and then shows the stored value', async () => {
    const writes = []
    let answer
    const mounted = await mountWithSwitch({
        nativeMode: true,
        loadNativePreferences() { this.nativePreferences = { fullDownload: false }; this.nativePreferencesStatus = 'ready' },
        setNativeFullDownload(value) {
            writes.push(value)
            return new Promise(resolve => { answer = resolve })
        },
    })
    try {
        await mounted.flush()
        assert.equal(mounted.fullSwitch().props.disabled, false)
        const target = { checked: true }
        const change = mounted.fullSwitch().props.onChange({ target })
        await mounted.flush()
        assert.equal(mounted.fullSwitch().props.disabled, true)
        // A second fast toggle sends no second write.
        const again = { checked: false }
        await mounted.fullSwitch().props.onChange({ target: again })
        assert.deepEqual(writes, [true])
        assert.equal(again.checked, false)
        // The app keeps its own value: the switch shows it, even though the computed value did not change.
        answer(true)
        await change
        await mounted.flush()
        assert.equal(target.checked, false)
        assert.equal(mounted.fullSwitch().props.disabled, false)
    } finally { mounted.unmount() }
})

test('native mode starting while the section is open reads the app value', async () => {
    let reads = 0
    const mounted = await mountWithSwitch({ nativeNegotiating: true, loadNativePreferences() { reads++ } })
    try {
        assert.equal(reads, 0)
        assert.equal(mounted.fullSwitch().props.disabled, true)
        mounted.store.nativeNegotiating = false
        mounted.store.nativeMode = true
        await mounted.flush()
        assert.equal(reads, 1)
        // The read is not answered yet: no write possible.
        assert.equal(mounted.fullSwitch().props.disabled, true)
    } finally { mounted.unmount() }
})
