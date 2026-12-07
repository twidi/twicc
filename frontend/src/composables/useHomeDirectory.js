// The server's home directory, shown as "~" in project paths: a ref shared by
// the whole app, holding its path or null while unknown. `main.js` seeds it
// from `/api/bootstrap/` (`home_directory`) before the app mounts; without
// that seed (a page with no bootstrap), the first caller fetches it once.
import { ref } from 'vue'
import { apiFetch } from '../utils/api'

const homeDirectory = ref(null)
let fetched = false

/** Seed the home directory (from the bootstrap data). */
export function setHomeDirectory(path) {
    if (path) homeDirectory.value = path
}

/** The home directory as a ref shared by every caller: its path, or null until known. */
export function useHomeDirectory() {
    if (!homeDirectory.value && !fetched) {
        fetched = true
        apiFetch('/api/home-directory/')
            .then(res => (res.ok ? res.json() : null))
            .then(data => setHomeDirectory(data?.path))
            .catch(() => {
                // Unknown home directory: paths stay absolute.
            })
    }
    return homeDirectory
}
