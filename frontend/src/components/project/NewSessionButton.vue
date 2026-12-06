<script setup>
/**
 * NewSessionButton - Opens a new draft session in a project from the Home page.
 *
 * A small "+" icon button, used on project cards and next to the project badges
 * of workspace cards.
 *
 * With `workspaceId`, the draft opens in workspace mode (as if the sidebar were
 * filtered by that workspace); otherwise it opens in the project alone.
 * The click never reaches the surrounding card.
 */
import { useId } from 'vue'
import { useNewSessionCreation } from '../../composables/useNewSessionCreation'
import AppTooltip from '../ui/AppTooltip.vue'

const props = defineProps({
    projectId: {
        type: String,
        required: true,
    },
    workspaceId: {
        type: String,
        default: null,
    },
})

const buttonId = `new-session-${useId()}`
const createNewSession = useNewSessionCreation()

function handleClick() {
    createNewSession(props.projectId, {
        query: props.workspaceId ? { workspace: props.workspaceId } : {},
    })
}
</script>

<template>
    <span class="new-session-button" @click.stop>
        <wa-button
            :id="buttonId"
            variant="brand"
            appearance="outlined"
            size="small"
            @click="handleClick"
        >
            <wa-icon name="plus" :label="$t('project.card.newSession')"></wa-icon>
        </wa-button>
        <AppTooltip :for="buttonId">{{ $t('project.card.newSessionTooltip') }}</AppTooltip>
    </span>
</template>

<style scoped>
.new-session-button {
    display: inline-flex;
    align-items: center;
    flex-shrink: 0;
}

/* Icon-only, no taller than the project badge line. */
wa-button {
    --wa-form-control-height: 1.5rem;
    &::part(base) {
        padding-inline: var(--wa-space-xs);
        min-height: 0;
    }
}
</style>
