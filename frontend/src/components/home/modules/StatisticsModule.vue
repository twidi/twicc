<script setup>
// Home module: the activity statistics of every project (the same cards as the
// "All projects" Stats tab: overview, history, insights). The overview's period
// selector sits at the right of the module's header.
import { ALL_PROJECTS_ID } from '../../../constants'
import ActivityPeriodSelect from '../../activity/ActivityPeriodSelect.vue'
import ContributionGraphs from '../../activity/ContributionGraphs.vue'
import HomeModuleHeader from '../HomeModuleHeader.vue'
</script>

<template>
    <div class="statistics-module">
        <HomeModuleHeader :label="$t('home.modules.statistics.label')" :to="{ name: 'projects-stats' }" controls>
            <ActivityPeriodSelect />
        </HomeModuleHeader>
        <ContributionGraphs :project-id="ALL_PROJECTS_ID" :show-period-select="false" />
    </div>
</template>

<style scoped>
/* The statistics cards (overview tiles, insights) adapt with `@container project-detail`
   queries: the project page declares that container on its panel. The module declares it
   too, so the cards follow the module's width (its span).
   On a wide screen the cards keep the same maximum width as on the project page. The
   whole module (header and period selector included) takes that maximum, centered, so
   the header lines up with the cards. */
.statistics-module {
    container: project-detail / inline-size;
    box-sizing: border-box;
    width: 100%;
    max-width: 85rem;
    margin-inline: auto;
}

/* The module already sits inside the home's padding and spacing, and carries the maximum
   width itself: no side padding, outer margin or width limit of its own. */
.statistics-module :deep(.activity-stats) {
    padding-inline: 0;
    margin: 0;
    max-width: none;
}
</style>
