<script setup>
// The pending auto-resume of a session after a provider error, and its Cancel
// button. Shown under the last error card, or in the session header when the
// session ends without one (design 2026-12-02-provider-error-auto-resume, §4.11).
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useDataStore } from '../../../stores/data'
import { toast } from '../../../composables/useToast'
import { localUiMessage } from '../../../i18n/uiMessages.js'
import { autoResumeNotice } from '../../../utils/autoResume.js'

const props = defineProps({
    projectId: {
        type: String,
        required: true,
    },
    sessionId: {
        type: String,
        required: true,
    },
    // 'card': inside the error callout. 'header': a compact row of the session header.
    placement: {
        type: String,
        default: 'card',
    },
})

const { t, locale } = useI18n()
const store = useDataStore()
const cancelling = ref(false)

const notice = computed(() => autoResumeNotice(store.getSession(props.sessionId)?.auto_resume, locale.value))
const text = computed(() => (notice.value ? t(notice.value.key, notice.value.params) : ''))

async function cancel() {
    if (cancelling.value) return
    cancelling.value = true
    try {
        await store.cancelSessionAutoResume(props.projectId, props.sessionId)
    } catch (error) {
        toast.error(error?.uiMessage || localUiMessage('session.autoResume.cancelError'))
    } finally {
        cancelling.value = false
    }
}
</script>

<template>
    <div v-if="notice" class="auto-resume-notice" :class="`auto-resume-notice--${placement}`">
        <span class="auto-resume-text">
            <wa-icon name="clock" variant="regular" auto-width></wa-icon>
            {{ text }}
        </span>
        <wa-button
            size="small"
            :variant="placement === 'card' ? 'danger' : 'neutral'"
            appearance="outlined"
            :class="{ 'reduced-height': placement === 'header' }"
            :loading="cancelling"
            :disabled="cancelling"
            @click="cancel"
        >
            <wa-icon slot="start" name="xmark"></wa-icon>
            {{ $t('session.autoResume.cancel') }}
        </wa-button>
    </div>
</template>

<style scoped>
.auto-resume-notice {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: var(--wa-space-xs) var(--wa-space-s);
}

.auto-resume-notice--card {
    margin-top: var(--wa-space-s);
}

.auto-resume-notice--header {
    font-size: var(--wa-font-size-s);
}

.auto-resume-text {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-2xs);
}
</style>
