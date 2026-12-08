<script setup>
// The global "Shared links" screen. Its body (every link, grouped by the object
// it shares) is ShareLinksContent, shared with the home's "Shared links"
// module; this dialog adds the title and the footer.
import { ref } from 'vue'
import ShareLinksContent from './ShareLinksContent.vue'
import { useDeferredBody } from '../../composables/useDeferredBody'

const props = defineProps({ open: Boolean })
const emit = defineEmits(['close'])
const dialogRef = ref(null)
// The link groups are built at the first idle period or when `open` goes true, whichever
// comes first (useDeferredBody), then stay mounted.
const { bodyMounted } = useDeferredBody(() => props.open)

function onHide(e) { if (e.target === dialogRef.value) emit('close') }
</script>

<template>
    <wa-dialog ref="dialogRef" :open="open" :label="$t('sharing.links.title')"
               style="--width: min(720px, calc(100vw - 2rem))" @wa-hide="onHide">
        <ShareLinksContent v-if="bodyMounted" />
        <div slot="footer" class="dialog-footer"><wa-button @click="emit('close')">{{ $t('common.actions.close') }}</wa-button></div>
    </wa-dialog>
</template>

<style scoped>
.dialog-footer {
    display: flex;
    gap: var(--wa-space-s);
    justify-content: flex-end;
    width: 100%;
    align-items: center;
    flex-wrap: wrap;
}
</style>
