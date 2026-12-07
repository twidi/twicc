// The period of the activity overview (Daily, Weekly, Monthly, Total): one value for the whole app, so the Stats
// tabs and the home statistics module show the same one, and kept on the device. Its selector (ActivityPeriodSelect)
// can sit in the overview or in a header of its own (the home module's).
import { ref, watch } from 'vue'
import { PERIOD_KEYS } from '../utils/activityPeriods.js'

const PERIOD_STORAGE_KEY = 'twicc-activity-overview-period'

function readStoredPeriod() {
    try {
        const stored = localStorage.getItem(PERIOD_STORAGE_KEY)
        return PERIOD_KEYS.includes(stored) ? stored : 'weekly'
    } catch {
        return 'weekly'
    }
}

let period = null

/** The chosen period, a ref shared by every caller: 'daily', 'weekly', 'monthly' or 'total'. */
export function useActivityPeriod() {
    if (!period) {
        period = ref(readStoredPeriod())
        watch(period, (value) => {
            try {
                localStorage.setItem(PERIOD_STORAGE_KEY, value)
            } catch {
                // Storage unavailable (private mode, quota): the choice lasts for this page only.
            }
        })
    }
    return period
}
