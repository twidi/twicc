<script setup>
// Home module: the timeline of every project (the events of the "All projects" Timeline tab). Its header is the
// one of the other modules (the title, the actions at the right): the speech controls of the global timeline, no
// filters (the panel shows the unfiltered list, without its band). The list scrolls in a box as high as its content, up to the module's maximum height, under
// the header. Its title leads to the Timeline tab of "All projects", never to the tab that scope remembers
// (the rail's explicit scope navigation, as the session header's "open the timeline").
//
// On a home of one column (a phone), the box takes most of the screen, and a finger on it scrolls the list: an
// endless list would never let the scroll reach the home. There, the box holds the newest events only (a few box
// heights), then a link to the Timeline tab: at either end of the list, the scroll goes on with the home. The
// panel waits for the grid's measure: it mounts once, in its mode.
import { computed, inject } from 'vue'
import { useRouter } from 'vue-router'
import { ALL_PROJECTS_ID } from '../../../constants'
import { HOME_GRID_COLUMNS } from '../../../homes/gridColumns.js'
import { createRailScopeNavigation } from '../../../utils/railScopeNavigation.js'
import TimelinePanel from '../../timeline/TimelinePanel.vue'
import TimelineSpeechControls from '../../timeline/TimelineSpeechControls.vue'
import HomeModuleHeader from '../HomeModuleHeader.vue'
import HomeViewAllLink from '../HomeViewAllLink.vue'

/** The number of events of the short list (one column): about 3 heights of the box on a phone, and within the
 *  feed's first page (50 events, `DEFAULT_LIMIT` of the timeline feed), so the list never waits for a next page. */
const SHORT_LIST_EVENTS = 30

const router = useRouter()
const navigateTimelineScope = createRailScopeNavigation(router, () => {})
const openTimeline = () => navigateTimelineScope('all-projects')

const timelineRoute = { name: 'projects-all' }

// Outside a grid (no provider): the full list.
const columns = inject(HOME_GRID_COLUMNS, computed(() => 2))
const short = computed(() => columns.value === 1)
</script>

<template>
    <div class="timeline-module">
        <HomeModuleHeader :label="$t('home.modules.timeline.label')" :to="timelineRoute" :navigate="openTimeline">
            <TimelineSpeechControls :page-id="ALL_PROJECTS_ID" />
        </HomeModuleHeader>
        <div v-if="columns !== null" class="timeline-module-panel">
            <TimelinePanel :project-id="ALL_PROJECTS_ID" :filterable="false" :max-events="short ? SHORT_LIST_EVENTS : null">
                <template #end>
                    <!-- A plain click navigates as the title does. -->
                    <HomeViewAllLink :to="timelineRoute" :navigate="openTimeline">{{ $t('home.modules.timeline.viewAll') }}</HomeViewAllLink>
                </template>
            </TimelinePanel>
        </div>
    </div>
</template>

<style scoped>
.timeline-module-panel {
    max-height: var(--home-module-max-height, 30rem);
    display: flex;
    flex-direction: column;
    overflow: hidden;
}

/* The list is a box inside the scrolling home: at its top or bottom end, the scroll goes on with the home
   (the scroller contains it by default, see VirtualScroller). */
.timeline-module-panel :deep(.virtual-scroller) {
    overscroll-behavior: auto;
}

/* The module already sits inside the home's padding: the event cards and the day separators span its full width
   (the Timeline tab keeps their inset from its panel's edges). */
.timeline-module-panel :deep(.timeline-row) {
    --timeline-card-inset: 0px;
}
.timeline-module-panel :deep(.day-separator) {
    margin-inline: 0;
}
/* The gap between the title and the list is the header's own (the gap of the other modules, see
   HomeModuleHeader), outside the scroll box: the scrolled rows never touch the title. The list's first
   day separator adds no gap of its own on top of it. */
.timeline-module-panel :deep(.timeline-day--first) {
    margin-top: 0;
}
/* The last card already ends with half the gap between two cards (--timeline-block-gap): the "view all" link
   adds nothing on top of it. */
.timeline-module-panel {
    --home-view-all-gap: 0px;
}
</style>
