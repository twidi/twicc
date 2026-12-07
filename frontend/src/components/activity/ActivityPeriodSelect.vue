<script setup>
// ActivityPeriodSelect.vue - The period selector of the activity overview (Daily, Weekly = rolling 7 days, Monthly =
// rolling 30 days, Total = all time), on the shared period (useActivityPeriod). In the overview of the Stats tab,
// or in the header of the home statistics module.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useActivityPeriod } from '../../composables/useActivityPeriod.js'
import SegmentedControl from '../ui/SegmentedControl.vue'

const { t } = useI18n()
const period = useActivityPeriod()

const periodOptions = computed(() => [
    { value: 'daily', label: t('activity.periods.daily'), title: `${t('activity.periods.daily')} (${t('activity.periods.currentDay')})` },
    { value: 'weekly', label: t('activity.periods.weekly'), title: `${t('activity.periods.weekly')} (${t('activity.periods.rollingWeek')})` },
    { value: 'monthly', label: t('activity.periods.monthly'), title: `${t('activity.periods.monthly')} (${t('activity.periods.rollingMonth')})` },
    { value: 'total', label: t('activity.periods.total'), title: `${t('activity.periods.total')} (${t('activity.periods.allTime')})` },
])
</script>

<template>
    <SegmentedControl v-model="period" fit dense :options="periodOptions" :label="$t('activity.overview.period')" />
</template>
