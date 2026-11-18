<script setup>
// TimelineQuestionAnswers.vue - The answers block of a timeline row: what the user answered to the agent's questions.
// Rendered by TimelineEventLine, under the wording, so it shows in the Timeline and in the chat notices alike.
//   head (optional):  outcome · via the CLI, from <session> · the form message
//   one per question: header (small) / question / description (muted) / the answer
// It decides nothing: the view model comes from `describeQuestionAnswers` (utils/timeline/questionAnswers.js). Every
// string from data is rendered as TEXT with interpolation, never as HTML.
// Questions, options and free texts can be very long: each one shows on a single line, and one that does not fit opens
// on a click (TimelineClampText), so an open block stays short and the user picks what to read.

import TimelineClampText from './TimelineClampText.vue'
import TimelineWordingPart from './TimelineWordingPart.vue'

defineProps({
    /** The record views of `describeQuestionAnswers`. */
    records: { type: Array, required: true },
})
</script>

<template>
    <!-- Real spaces between the pieces: a copied row reads "Database? PostgreSQL SQLite", never glued words. -->
    <div class="timeline-question-answers" role="group" :aria-label="$t('session.timeline.answers.label')">
        <div v-for="record in records" :key="record.key" class="timeline-question-answers__record">
            <div v-if="record.outcomeLabel || record.answerer || record.message" class="timeline-question-answers__head">
                <span v-if="record.outcomeLabel" class="timeline-question-answers__outcome">{{ record.outcomeLabel }}</span>
                <template v-if="record.answerer"><template v-if="record.outcomeLabel">{{ ' ' }}</template><span class="timeline-question-answers__answerer">
                    <TimelineWordingPart v-for="(part, index) in record.answerer.parts" :key="index" :part="part" />
                </span></template>
                <template v-if="record.message"><template v-if="record.outcomeLabel || record.answerer">{{ ' ' }}</template><TimelineClampText block class="timeline-question-answers__message">{{ record.message }}</TimelineClampText></template>
            </div>
            <template v-for="item in record.items" :key="item.key">{{ ' ' }}<div class="timeline-question-answers__item">
                <template v-if="item.header"><TimelineClampText block class="timeline-question-answers__header">{{ item.header }}</TimelineClampText>{{ ' ' }}</template>
                <TimelineClampText block class="timeline-question-answers__question">{{ item.question }}</TimelineClampText>
                <template v-if="item.description">{{ ' ' }}<TimelineClampText block class="timeline-question-answers__description">{{ item.description }}</TimelineClampText></template>
                {{ ' ' }}<span class="timeline-question-answers__answer">
                    <template v-for="(option, index) in item.options" :key="index"><template v-if="index">{{ ' ' }}</template><span class="timeline-question-answers__option"><TimelineClampText>{{ option }}</TimelineClampText></span></template>
                    <template v-if="item.valueText"><template v-if="item.options.length">{{ ' ' }}</template><span class="timeline-question-answers__value">{{ item.valueText }}</span></template>
                    <template v-if="item.quotedParts"><template v-if="item.options.length || item.valueText">{{ ' ' }}</template><TimelineClampText class="timeline-question-answers__free-text">
                        <TimelineWordingPart v-for="(part, index) in item.quotedParts" :key="index" :part="part" />
                    </TimelineClampText>{{ ' ' }}<span class="timeline-question-answers__free-text-label">{{ item.freeTextLabel }}</span></template>
                    <span v-if="item.statusLabel" class="timeline-question-answers__status">{{ item.statusLabel }}</span>
                </span>
            </div></template>
        </div>
    </div>
</template>

<style scoped>
/* A block of its own under the wording (and above the author label: the run elbow ends on the author line). */
.timeline-question-answers {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-xs);
    margin-block: var(--wa-space-2xs);
    font-size: var(--wa-font-size-s);
}

.timeline-question-answers__record {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-2xs);
    padding-inline-start: var(--wa-space-s);
    border-inline-start: var(--wa-border-width-s) solid var(--wa-color-neutral-border-quiet);
}

.timeline-question-answers__head {
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-xs);
}

.timeline-question-answers__outcome {
    font-weight: var(--wa-font-weight-semibold);
}

/* The form message is prose of its own: its own line under the outcome (one line until opened, TimelineClampText). */
.timeline-question-answers__message {
    margin-block-start: 0.1em;
}

.timeline-question-answers__item {
    display: flex;
    flex-direction: column;
    min-width: 0;
}

.timeline-question-answers__header {
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-2xs);
    font-weight: var(--wa-font-weight-semibold);
    text-transform: uppercase;
    letter-spacing: 0.03em;
}

.timeline-question-answers__question {
    font-weight: var(--wa-font-weight-semibold);
}

.timeline-question-answers__description {
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-xs);
}

/* Inline content: the options, the value and the free text wrap like words, with real spaces between them. */
.timeline-question-answers__answer {
    display: block;
}

/* Each selected option is its own chip; the real space between two chips is part of the copied text. A long option
   stays on one line inside its chip (never wider than the answer line) until it is opened. */
.timeline-question-answers__option {
    display: inline-block;
    max-width: 100%;
    padding-inline: var(--wa-space-2xs);
    margin-block: 0.1em;
    border-radius: var(--wa-border-radius-s);
    background: var(--wa-color-neutral-fill-quiet);
    color: var(--wa-color-neutral-on-quiet);
}

.timeline-question-answers__value {
    font-weight: var(--wa-font-weight-semibold);
}

.timeline-question-answers__free-text-label,
.timeline-question-answers__status {
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-xs);
    font-style: italic;
}
</style>
