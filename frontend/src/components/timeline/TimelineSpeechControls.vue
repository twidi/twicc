<script setup>
import { useI18n } from 'vue-i18n'
const { t } = useI18n()
// TimelineSpeechControls.vue - The speech controls of a timeline page: the toggle that reads its new assistant
// messages aloud, the help button, and "Resume reading" while a reading is suspended. Several root elements (a
// fragment): the caller lays them out in its own row, among its other items.
//
// Used by the Timeline tab's band (TimelineFilterBand.vue, which puts its "final messages only" switch in the slot,
// between the toggle and the help) and by the home's timeline module (its header actions).

import { computed } from 'vue'
import { useTimelineSpeechStore } from '../../stores/timelineSpeech'
import { useTextToSpeechStore } from '../../stores/textToSpeech'
import HelpIconButton from '../help/HelpIconButton.vue'

const props = defineProps({
    /** The timeline page read aloud: project id, `ws:<id>` of a workspace, or ALL_PROJECTS_ID. */
    pageId: {
        type: String,
        required: true,
    },
})

const speech = useTimelineSpeechStore()
const tts = useTextToSpeechStore()
const listening = computed(() => speech.activePageId === props.pageId)
const speechLabel = computed(() => !listening.value ? t('timeline.speech.readNew')
    : speech.paused ? t('timeline.speech.paused') : t('timeline.speech.stopReading'))

function toggleSpeech() {
    if (listening.value) speech.disable()
    else if (tts.available) speech.enable(props.pageId)
}
</script>

<template>
    <button
        type="button"
        class="timeline-speech-toggle"
        :aria-pressed="listening"
        :aria-label="speechLabel"
        :title="speechLabel"
        :disabled="!tts.available && !listening"
        @click="toggleSpeech"
    ><wa-icon name="volume-up" aria-hidden="true"></wa-icon></button>
    <slot :listening="listening" />
    <HelpIconButton help-key="timeline-speech" :label="$t('help.timelineSpeech')" />
    <button
        v-if="listening && speech.suspended"
        type="button"
        class="timeline-speech-resume"
        :aria-label="$t('timeline.speech.resumeReading')"
        :disabled="!tts.available"
        @click="speech.resume()"
    >{{ $t('timeline.speech.resumeReading') }}</button>
</template>

<style scoped>
.timeline-speech-toggle {
    display: grid;
    place-items: center;
    flex: none;
    width: var(--wa-form-control-height);
    height: var(--wa-form-control-height);
    padding: 0;
    border: 0;
    border-radius: var(--wa-form-control-border-radius);
    background: transparent;
    color: var(--wa-color-text-quiet);
    font: inherit;
    font-size: var(--wa-font-size-s);
    cursor: pointer;
}

.timeline-speech-toggle:focus-visible {
    outline: var(--wa-focus-ring);
    outline-offset: var(--wa-focus-ring-offset);
}

.timeline-speech-resume {
    max-width: 100%;
    border: 1px solid var(--wa-color-brand-border-normal);
    border-radius: var(--wa-border-radius-m);
    background: var(--wa-color-brand-fill-quiet);
    color: var(--wa-color-text-normal);
    padding: var(--wa-space-xs) var(--wa-space-s);
    font: inherit;
    font-size: var(--wa-font-size-s);
    cursor: pointer;
}

.timeline-speech-resume:focus-visible {
    outline: var(--wa-focus-ring);
    outline-offset: var(--wa-focus-ring-offset);
}

.timeline-speech-resume:disabled {
    opacity: 0.5;
    cursor: not-allowed;
}

.timeline-speech-toggle:hover:not(:disabled) {
    background: var(--wa-color-neutral-fill-quiet);
}

.timeline-speech-toggle[aria-pressed="true"] {
    background: var(--wa-color-brand-fill-quiet);
    color: var(--wa-color-success-60);
}

.timeline-speech-toggle:disabled {
    opacity: 0.5;
    cursor: not-allowed;
}
</style>
