<script setup>
/**
 * ProjectlessPathText - a path, shown as `projectless/<folder>/…` when it lies inside the
 * projectless root.
 *
 * The root (`<data_dir>/projectless/`) is an implementation detail: the prefix replaces it,
 * in a distinct color, with a tooltip that says where it is. Any other path renders as is.
 * The prefix is never translated.
 *
 * Inline text only: it inherits font-size and color, and the caller owns the layout
 * (wrapping, left truncation). `emphasizeLast` puts the last segment in bold, like the
 * single-line directory rows. Callers that copy the path copy the absolute one, never this
 * display form.
 */
import { computed, useId } from 'vue'
import { useDataStore } from '../../stores/data'
import { splitProjectlessPath } from '../../utils/projectless'
import AppTooltip from '../ui/AppTooltip.vue'

const props = defineProps({
    path: {
        type: String,
        default: '',
    },
    emphasizeLast: {
        type: Boolean,
        default: false,
    },
})

// Two root nodes (the text and its tooltip): attributes such as `class` go to the text.
defineOptions({ inheritAttrs: false })

const store = useDataStore()
const prefixId = `projectless-prefix-${useId()}`

const parts = computed(() => splitProjectlessPath(props.path, store.projectless.root))

// The text after the prefix (or the whole path), split in head + last segment for `emphasizeLast`.
const text = computed(() => (parts.value ? parts.value.rest : props.path) || '')
const textParts = computed(() => {
    const value = text.value.length > 1 ? text.value.replace(/\/+$/, '') : text.value
    const cut = value.lastIndexOf('/') + 1
    return { head: value.slice(0, cut), last: value.slice(cut) }
})
</script>

<template>
    <span class="projectless-path-text" v-bind="$attrs"><span v-if="parts" :id="prefixId" class="projectless-prefix">{{ parts.prefix }}</span><template v-if="emphasizeLast">{{ textParts.head }}<strong>{{ textParts.last }}</strong></template><template v-else>{{ text }}</template></span>
    <AppTooltip v-if="parts" :for="prefixId">{{ $t('project.projectless.pathPrefixTooltip') }}</AppTooltip>
</template>

<style scoped>
.projectless-prefix {
    color: var(--wa-color-brand-on-quiet);
}

strong {
    color: var(--wa-color-text-normal);
    font-weight: 650;
}
</style>
