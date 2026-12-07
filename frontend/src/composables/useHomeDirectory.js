// The server's home directory, fetched once for the whole app: a ref holding
// its path, null until known (or when the request fails).
import { ref } from 'vue'
import { apiFetch } from '../utils/api'

let homeDirectory = null

/** The home directory as a ref shared by every caller: its path, or null until known. */
export function useHomeDirectory() {
    if (!homeDirectory) {
        homeDirectory = ref(null)
        apiFetch('/api/home-directory/')
            .then(res => (res.ok ? res.json() : null))
            .then(data => {
                if (data?.path) homeDirectory.value = data.path
            })
            .catch(() => {
                // Unknown home directory: paths stay absolute.
            })
    }
    return homeDirectory
}
