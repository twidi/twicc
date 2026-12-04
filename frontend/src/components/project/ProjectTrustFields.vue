<script setup>
import { computed } from 'vue'
import { useDataStore } from '../../stores/data'

// Each form owns its draft and decides when to save it.
const props = defineProps({
    project: { type: Object, required: true },
    choice: { type: String, required: true },
    propagation: { type: Boolean, required: true },
    resolvedTrust: { type: Object, default: null },
    disabled: { type: Boolean, default: false },
})
const emit = defineEmits(['update:choice', 'update:propagation'])

const store = useDataStore()
const resolvedSourceName = computed(() => {
    const id = props.resolvedTrust?.sourceId
    if (!id || id === props.project.id) return null
    const source = store.getProject(id)
    return source?.name || source?.directory || id
})
</script>

<template>
    <div class="trust-fields">
        <label class="trust-label">{{ $t('project.trust.label') }}</label>
        <p class="trust-intro">
            {{ $t('project.trust.description') }}
        </p>
        <wa-select
            :value.prop="choice"
            :disabled="disabled"
            @change="emit('update:choice', $event.target.value)"
            size="small"
            class="trust-select"
        >
            <wa-option value="inherit" :label="$t('common.options.inherit')">
                {{ $t('common.options.inherit') }}
                <small>{{ $t('project.trust.inheritHint') }}</small>
            </wa-option>
            <wa-option value="trusted">{{ $t('project.trust.options.trusted') }}</wa-option>
            <wa-option value="untrusted">{{ $t('project.trust.options.untrusted') }}</wa-option>
        </wa-select>
        <div v-if="choice === 'inherit'" class="trust-hint">
            <i18n-t
                v-if="resolvedTrust?.state === true || resolvedTrust?.state === false"
                :keypath="resolvedSourceName ? 'project.trust.inheritedFrom' : 'project.trust.inherited'"
                scope="global"
            >
                <template #status><strong>{{ resolvedTrust.state ? $t('project.trust.resolved.trusted') : $t('project.trust.resolved.untrusted') }}</strong></template>
                <template #source>{{ resolvedSourceName }}</template>
            </i18n-t>
            <template v-else>
                {{ $t('project.trust.unresolvedHint') }}
            </template>
        </div>
        <wa-switch
            v-else
            class="trust-propagate-switch"
            :checked="propagation"
            :disabled="disabled"
            @change="emit('update:propagation', $event.target.checked)"
            size="small"
        >
            {{ $t('project.trust.applyToDescendants') }}
            <span class="trust-propagate-hint">
                {{ $t('project.trust.descendantsHint') }}
            </span>
        </wa-switch>
    </div>
</template>

<style scoped>
.trust-fields {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-xs);
}

.trust-label {
    font-size: var(--wa-font-size-s);
    font-weight: var(--wa-font-weight-semibold);
}

.trust-intro {
    margin: 0;
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
}

.trust-hint {
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
}

/* The explicit option label keeps the dropdown help out of the collapsed select. */
.trust-select small {
    display: block;
    margin-top: var(--wa-space-3xs);
    font-size: var(--wa-font-size-xs);
    opacity: 0.7;
    white-space: normal;
}

.trust-propagate-switch {
    font-size: var(--wa-font-size-s);
}

.trust-propagate-hint {
    color: var(--wa-color-text-quiet);
}
</style>
