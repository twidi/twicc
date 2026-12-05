// Node paths of the JSON tree (JsonViewer): they key the collapsed state and the
// comments. The separator is a control character, so that keys holding dots
// never collide.

export const ROOT_PATH = 'root'
const SEPARATOR = '\u001f'

export function childPath(path, key) {
    return `${path}${SEPARATOR}${key}`
}
