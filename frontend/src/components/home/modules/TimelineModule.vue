<script setup>
// Home module: the timeline of every project (the events of the "All projects" Timeline tab). Its header is the
// one of the other modules (the title, the actions at the right): the speech controls of the global timeline, no
// filters (the panel shows the unfiltered list, without its band). The list scrolls in a box of fixed height, under
// the header. Its title leads to the Timeline tab of "All projects", never to the tab that scope remembers
// (the rail's explicit scope navigation, as the session header's "open the timeline").
import { useRouter } from 'vue-router'
import { ALL_PROJECTS_ID } from '../../../constants'
import { createRailScopeNavigation } from '../../../utils/railScopeNavigation.js'
import TimelinePanel from '../../timeline/TimelinePanel.vue'
import TimelineSpeechControls from '../../timeline/TimelineSpeechControls.vue'
import HomeModuleHeader from '../HomeModuleHeader.vue'

const navigateTimelineScope = createRailScopeNavigation(useRouter(), () => {})
const openTimeline = () => navigateTimelineScope('all-projects')
</script>

<template>
    <div class="timeline-module">
        <HomeModuleHeader :label="$t('home.modules.timeline.label')" :to="{ name: 'projects-all' }" :navigate="openTimeline">
            <TimelineSpeechControls :page-id="ALL_PROJECTS_ID" />
        </HomeModuleHeader>
        <div class="timeline-module-panel">
            <TimelinePanel :project-id="ALL_PROJECTS_ID" :filterable="false" />
        </div>
    </div>
</template>

<style scoped>
/* The list starts with a day separator, whose own top margin is the gap to the title (the gap of the other
   modules): the header adds none, from the bottom of its title's capitals (see HomeModuleHeader). */
.timeline-module > .home-module-header {
    margin-bottom: calc((1cap - 1lh) / 2);
}

.timeline-module-panel {
    height: 600px;
    display: flex;
    flex-direction: column;
    overflow: hidden;
}

/* The module already sits inside the home's padding: the event cards and the day separators span its full width
   (the Timeline tab keeps their inset from its panel's edges). */
.timeline-module-panel :deep(.timeline-row) {
    --timeline-card-inset: 0px;
}
.timeline-module-panel :deep(.day-separator) {
    margin-inline: 0;
}
</style>
