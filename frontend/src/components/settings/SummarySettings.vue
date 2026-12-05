<script setup>
import { useI18n } from 'vue-i18n'
const { t } = useI18n()
import { computed } from 'vue'
import { useSettingsStore } from '../../stores/settings'
import { useTextToSpeechStore } from '../../stores/textToSpeech'
import { adaptOptions, effectiveAdapt, adaptHint } from '../../utils/ttsConfig'
import { OPENROUTER_MODEL_DESCRIPTION_KEY, TITLE_SUGGESTION_MODEL_LABELS } from '../../constants'
import SegmentedControl from '../ui/SegmentedControl.vue'
import HelpFeatureLink from '../help/HelpFeatureLink.vue'

const settings = useSettingsStore()
const speech = useTextToSpeechStore()
const enabled = computed(() => new Set(settings.enabledProviders))
// The stored choice is never rewritten here: the control shows the engine that really runs, which is the
// first enabled agent while nothing was chosen ('auto').
const effective = computed(() => effectiveAdapt(settings.summaryModel === 'auto' ? null : settings.summaryModel, enabled.value, speech.keyPresent))
const choices = computed(() => adaptOptions(enabled.value, speech.keyPresent)
    .filter(option => option.value !== 'off')
    .map(option => option.value === 'openrouter' && !option.disabled
        ? { ...option, title: `${option.label}: ${t(OPENROUTER_MODEL_DESCRIPTION_KEY)}` } : option))
const choice = computed(() => effective.value === 'off' ? '' : effective.value)
const hints = computed(() => adaptHint(effective.value, enabled.value, speech.keyPresent))
const displacedPreference = computed(() => settings.summaryModel !== 'auto' && settings.summaryModel !== effective.value
    ? choices.value.find(option => option.value === settings.summaryModel) : null)
</script>

<template>
    <section class="settings-section">
        <h3 class="settings-section-title">{{ $t('settings.sections.summaries') }}</h3>
        <p class="setting-group-hint summary-intro">{{ $t('settings.summaries.hint') }}</p>
        <div class="setting-group">
            <span class="setting-group-label">{{ $t('settings.summaries.model') }}</span>
            <div class="summary-model-row setting-after-label">
                <SegmentedControl fit :model-value="choice" :options="choices" :label="$t('settings.summaries.model')" @update:model-value="settings.setSummaryModel($event)" />
            </div>
            <HelpFeatureLink help-key="openrouter" :label="$t('help.openrouter')" class="setting-after-label summary-help" />
            <small v-if="displacedPreference" class="setting-group-hint setting-after-label">
                {{ $t('settings.summaries.storedPreference', { preference: displacedPreference.label, reason: displacedPreference.title, engine: TITLE_SUGGESTION_MODEL_LABELS[effective] || $t('settings.summaries.unavailable') }) }}
            </small>
            <small v-if="hints.noProvider" class="setting-group-hint setting-after-label">{{ $t('settings.summaries.noProvider') }}</small>
            <small v-if="!speech.keyPresent" class="setting-group-hint setting-after-label">{{ $t('settings.summaries.noKey') }}</small>
        </div>
        <div class="setting-group">
            <wa-switch :checked="settings.timelineSummaryEnabled" @change="settings.setTimelineSummaryEnabled($event.target.checked)">
                {{ $t('settings.summaries.timelineSpeech') }}
            </wa-switch>
            <small class="setting-group-hint">{{ $t('settings.summaries.timelineSpeechHint') }}</small>
        </div>
    </section>
</template>

<style scoped>
/* The segmented control keeps its content width and its one row of segments, as in the speech settings. */
.summary-model-row { display: flex; flex-wrap: wrap; align-items: center; }
.summary-model-row > .segmented-control { flex: none; max-width: 100%; }
.summary-help { align-self: flex-start; }
.summary-intro { margin: 0; }
</style>
