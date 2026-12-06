import { resolvePublicAssetUrl } from './publicAsset'

// A dashed rounded square: a place with no fixed border. Not a folder and not
// `comment` (the app uses it for message counts and code comments).
export const PROJECTLESS_ICON_SRC = resolvePublicAssetUrl('icons/projectless.svg')
