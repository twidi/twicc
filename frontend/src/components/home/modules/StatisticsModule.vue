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
   too, so the cards follow the module's width (its span). */
.statistics-module {
    container: project-detail / inline-size;
}

/* The module already sits inside the home's padding and spacing: no side padding nor outer
   margin of its own. */
.statistics-module :deep(.activity-stats) {
    padding-inline: 0;
    margin-block: 0;
}
</style>
