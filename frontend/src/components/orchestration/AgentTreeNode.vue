<script setup>
import { useI18n } from 'vue-i18n'
const { t } = useI18n()
// One subagent card of the Orchestration tree: one row of the panel's virtual scroller, its children are rows of
// their own (``buildTreeRows``, utils/orchestrationRows.js). Same card as OrchestrationNode (treeNode.css):
// title + working robot, the model the subagent last used, time bar, dates/duration/turns/context with the
// cost at the right. What an agent has no equivalent of — settings, project, annotations — is simply absent.
// A stopped subagent shows no icon; there is no ``background`` badge. The row gives the indentation and the
// connectors (OrchestrationRowGuides); the collapse state lives in the panel: the toggle only emits ``toggle``.
//
// The tree comes from the agent-link cache (``buildAgentTree``), kept live by the WS ``agent_link_created`` /
// ``agent_stopped`` events, so this view needs no polling of its own. Numbers come from the agent's own
// ``Session`` row when it is loaded (live), else from the ``metrics`` block / ``model`` of the ``/subagents/``
// snapshot — historical agents have no row in the store.
import { inject } from 'vue'
import { useRoute } from 'vue-router'
import AppTooltip from '../ui/AppTooltip.vue'
import CostDisplay from '../ui/CostDisplay.vue'
import ProviderIcon from '../ui/ProviderIcon.vue'
import OrchestrationTimeBar from './OrchestrationTimeBar.vue'
import OrchestrationRowGuides from './OrchestrationRowGuides.vue'
import { useDataStore } from '../../stores/data'
import { useSettingsStore } from '../../stores/settings'
import { getProviderHelpers } from '../../providers'
import { getAgentDisplay } from '../../utils/agentLabel'
import { agentOwnCost, agentSubtreeCost } from '../../utils/agentTreeMetrics'
import { formatDate, formatDuration } from '../../utils/date'
import { agentModelLabel, BUCKET_BORDER_COLORS, flattenTree } from '../../utils/orchestrationView'
import { sessionRouteLocation } from '../../utils/sessionRoute'
import { AGENT_TREE_CONTEXT } from './orchestrationKeys.js'
import { useVisibleComputed } from './useVisibleComputed.js'

const store = useDataStore()
const settingsStore = useSettingsStore()
const route = useRoute()

const props = defineProps({
    // Tree node from ``buildAgentTree``: { id, entry, children: [...] }
    node: { type: Object, required: true },
    // The session that owns the tree (the root of every agent route here).
    sessionId: { type: String, required: true },
    projectId: { type: String, required: true },
    // TreeRow (utils/orchestrationRows.js): depth, connectors, expanded state. Read-only.
    row: { type: Object, required: true },
})
const emit = defineEmits(['toggle'])
// Seeded: a card the scroller mounts while its view is suspended still shows current data.
const { active, timeline, now } = inject(AGENT_TREE_CONTEXT)
const visibleComputed = useVisibleComputed(active, { seedWhenHidden: true })
const showCosts = visibleComputed(() => settingsStore.areCostsShown)

const entry = visibleComputed(() => props.node.entry)
const hasChildren = visibleComputed(() => (props.node.children?.length ?? 0) > 0)
const descendantCount = visibleComputed(() => flattenTree(props.node).length - 1)

// The name the launcher gave this agent (see utils/agentLabel.js); ``Subagent "<short id>"`` when nothing
// named it — this tab says "subagent" throughout, to tell these apart from the sessions in the other tree.
const label = visibleComputed(() => {
    const { name, isFallback } = getAgentDisplay(props.node.id, store)
    return isFallback ? t('session.orchestration.subagentFallback', { name }) : name
})

// A running agent carries a process state — real, or the synthetic one the agent-link cache maintains.
const isRunning = visibleComputed(() => !!store.getProcessState(props.node.id))
const borderColor = visibleComputed(() => BUCKET_BORDER_COLORS[isRunning.value ? 'working' : 'stopped'])

// Opening an agent goes through the regular subagent route (the one the in-chat "View Agent" button uses).
const agentRoute = visibleComputed(() => sessionRouteLocation(
    { id: props.sessionId, project_id: props.projectId },
    route,
    { subagentId: props.node.id },
))

// ── Model (spec 5.4): the subagent's own last used model ─────────────────────
const provider = visibleComputed(() => store.getSessionProvider(props.sessionId))
const modelLabel = visibleComputed(() => agentModelLabel(store.getSession(props.node.id)?.model ?? entry.value?.model))

// ── Numbers ─────────────────────────────────────────────────────────────────
// Own cost = the agent's own items; Σ = its total, which already includes every agent it launched.
const ownCost = visibleComputed(() => agentOwnCost(store, props.node.id, entry.value?.metrics))
const cumulativeCost = visibleComputed(() => agentSubtreeCost(store, props.node))

const turnsLabel = visibleComputed(() => {
    const row = store.getSession(props.node.id)
    return row?.user_message_count ?? entry.value?.metrics?.userMessageCount ?? null
})

// Context window: an agent has no settings of its own — it runs inside its launcher's session, so the
// window is the root session's effective one. Usage is the agent's own.
const contextUsage = visibleComputed(() => {
    const row = store.getSession(props.node.id)
    return row?.context_usage ?? entry.value?.metrics?.contextUsage ?? null
})
const contextMax = visibleComputed(() => store.getEffectiveContextMax(props.sessionId))
const contextUsagePercentage = visibleComputed(() => {
    const usage = contextUsage.value
    const max = contextMax.value
    if (usage == null || !max) return null
    return Math.round((usage / max) * 100)
})
const contextUsageTooltip = visibleComputed(() => {
    const max = contextMax.value
    if (max == null) return null
    const helpers = provider.value ? getProviderHelpers(provider.value) : null
    const label = helpers?.getChoiceLabel('context_max', max) || `${Math.round(max / 1000)}K`
    return t('session.orchestration.contextUsage', { label })
})
const contextUsageColor = visibleComputed(() => {
    const pct = contextUsagePercentage.value
    if (pct == null) return null
    if (pct > 70) return 'var(--wa-color-danger)'
    if (pct > 50) return 'var(--wa-color-warning)'
    return 'var(--glow-context-ring)'
})

// ── Dates ───────────────────────────────────────────────────────────────────
function fmtDate(iso) {
    if (!iso) return null
    const ms = Date.parse(iso)
    return Number.isNaN(ms) ? null : formatDate(ms / 1000, { smart: true })
}

// The launch is the spawning tool_use's timestamp; the end is the persisted completion when there is one,
// else the agent's own last idle boundary. A running agent ends at the panel's shared clock.
const finishedAt = visibleComputed(() => entry.value?.stoppedAt ?? entry.value?.agentStoppedAt ?? null)
const startLabel = visibleComputed(() => fmtDate(entry.value?.startedAt))
const endLabel = visibleComputed(() => (isRunning.value ? t('session.orchestration.now') : fmtDate(finishedAt.value)))
const durationLabel = visibleComputed(() => {
    const from = entry.value?.startedAt
    const to = isRunning.value ? now.value : Date.parse(finishedAt.value)
    if (!from) return null
    const sec = (to - Date.parse(from)) / 1000
    return sec > 0 ? formatDuration(sec) : null
})

const geometry = visibleComputed(() => timeline.value?.geometry?.[props.node.id] ?? null)
const barTitle = visibleComputed(() => (startLabel.value
    ? (endLabel.value ? `${startLabel.value} → ${endLabel.value}` : startLabel.value)
    : null))
</script>

<template>
    <div class="onode" :class="{ 'is-first': row.isFirst }" :style="{ '--orow-depth': row.depth }">
        <div class="ocard" :style="{ '--ocard-border': borderColor }">
            <div class="ocard-head">
                <span class="ocard-title">
                    <router-link :to="agentRoute" class="orch-title-link ocard-title-text" :title="label">{{ label }}</router-link>
                    <wa-icon
                        v-if="isRunning"
                        name="robot"
                        :title="$t('session.orchestration.working')"
                        :label="$t('session.orchestration.working')"
                        class="orch-status-icon robot-working"
                        style="color: var(--wa-color-blue-60)"
                    ></wa-icon>
                </span>
                <button
                    v-if="hasChildren"
                    type="button"
                    class="ocard-toggle"
                    :aria-expanded="row.expanded"
                    :aria-label="row.expanded ? $t('session.orchestration.collapse') : $t('session.orchestration.expand')"
                    @click="emit('toggle')"
                >
                    <span>{{ descendantCount }}</span>
                    <wa-icon :name="row.expanded ? 'chevron-down' : 'chevron-right'"></wa-icon>
                </button>
            </div>

            <div v-if="modelLabel" class="ocard-settings" :title="$t('session.orchestration.lastModel')">
                <span class="ocard-model">
                    <ProviderIcon :provider="provider" />
                    {{ modelLabel }}
                </span>
            </div>

            <OrchestrationTimeBar v-if="geometry" :geometry="geometry" :title="barTitle" />

            <div class="ocard-facts">
                <span class="ocard-facts-main">
                    <span v-if="startLabel" class="ocard-dates">
                        <wa-icon auto-width name="calendar" variant="regular"></wa-icon>
                        {{ startLabel }}
                        <template v-if="endLabel">
                            <wa-icon auto-width name="arrow-right" class="ocard-arrow"></wa-icon>
                            {{ endLabel }}
                        </template>
                    </span>
                    <span v-if="startLabel && durationLabel">
                        <wa-icon auto-width name="clock" variant="regular"></wa-icon> {{ durationLabel }}
                    </span>
                    <span v-if="turnsLabel">
                        <wa-icon auto-width name="comment" variant="regular"></wa-icon> {{ turnsLabel }}
                    </span>
                    <span v-if="contextUsagePercentage != null">
                        <wa-progress-ring
                            :id="`atree-context-${node.id}`"
                            class="onode-context-ring"
                            :value="Math.min(contextUsagePercentage, 100)"
                            :style="{ '--indicator-color': contextUsageColor }"
                        ><span class="wa-font-weight-bold">{{ contextUsagePercentage }}%</span></wa-progress-ring>
                        <AppTooltip :for="`atree-context-${node.id}`">{{ contextUsageTooltip }}</AppTooltip>
                    </span>
                </span>
                <span v-if="showCosts" class="orch-cost">
                    <CostDisplay :cost="ownCost" />
                    <span v-if="hasChildren" class="orch-cost-sub" :title="$t('session.orchestration.agentsCostTooltip')">
                        <!-- eslint-disable @intlify/vue-i18n/no-raw-text -- Sigma denotes a mathematical sum in every locale. -->
                        Σ <CostDisplay :cost="cumulativeCost" />
                        <!-- eslint-enable @intlify/vue-i18n/no-raw-text -->
                    </span>
                </span>
            </div>
        </div>

        <OrchestrationRowGuides :row="row" />
    </div>
</template>

<style scoped src="./treeNode.css"></style>

<style scoped>
.ocard-model {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    text-transform: capitalize;
}
</style>
