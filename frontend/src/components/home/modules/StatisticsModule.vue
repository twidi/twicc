<script setup>
// Home module: the activity statistics of every project (the same widgets as
// the "All projects" Stats tab: overview cards, heatmaps, graphs).
import { ALL_PROJECTS_ID } from '../../../constants'
import ContributionGraphs from '../../activity/ContributionGraphs.vue'
import HomeModuleHeader from '../HomeModuleHeader.vue'
</script>

<template>
    <div class="statistics-module">
        <HomeModuleHeader :label="$t('home.modules.statistics.label')" />
        <ContributionGraphs :project-id="ALL_PROJECTS_ID" />
    </div>
</template>

<style scoped>
/* The overview cards (ActivityDashboard.vue) pick 1, 2 or 4 columns with
   `@container project-detail` queries: the project page declares that
   container on its panel. The module declares it too, so the cards follow
   the module's width (its span), not a single narrow column. */
.statistics-module {
    container: project-detail / inline-size;
}

/* The provider filter band sticks to the top of the Stats tab's scroll container. In a
   module it would stick across the whole home page: it stays in place here. `relative`,
   not `static`: its glass layer (::before, absolute) must stay inside the band. */
.statistics-module :deep(.sticky-band) {
    position: relative;
}

/* The module already sits inside the home's padding: no side padding of its own. */
.statistics-module :deep(.activity-dashboard) {
    padding-inline: 0;
}

/* The Stats tab switches to 2 / 4 columns of at least 10rem, plus its side padding and its
   panel's scrollbar. The module has neither (the page scrolls), so its thresholds are 3rem
   lower: a one-column-wide module gets 2 columns even with a larger font size. These rules
   win over the tab's own (more specific). */
/* 21rem = 2 columns of 10rem + 1 gap. */
@container project-detail (width >= 21rem) {
    .statistics-module :deep(.dashboard-grid) {
        grid-template-columns: repeat(2, minmax(0, 1fr));
        max-width: 33rem;
    }
}
/* 43rem = 4 columns of 10rem + 3 gaps. */
@container project-detail (width >= 43rem) {
    .statistics-module :deep(.dashboard-grid) {
        grid-template-columns: repeat(4, minmax(0, 1fr));
        max-width: 67rem;
    }
}
</style>
