<script setup>
// HomeNameDialog.vue - Name a custom home: create an empty one, copy a home, or
// rename one. Emits `saved` with the id of the created / copied / renamed home.
import { computed, nextTick, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useHomesStore } from '../../stores/homes'
import { MAX_HOME_NAME_LENGTH } from '../../homes/homeConfig.js'
import { autoFocusInput } from '../../utils/autoFocusInput'

const emit = defineEmits(['saved'])
const { t } = useI18n()
const homesStore = useHomesStore()

const dialogRef = ref(null)
const inputRef = ref(null)
const saveButtonRef = ref(null)
const formId = 'home-name-dialog-form'

const mode = ref('create')       // 'create' | 'copy' | 'rename'
const sourceId = ref(null)       // copy: the copied home; rename: the renamed home
const name = ref('')
const errorMessage = ref('')

const title = computed(() => {
    if (mode.value === 'copy') return t('home.manage.copyTitle', { name: homesStore.getHome(sourceId.value)?.name ?? '' })
    if (mode.value === 'rename') return t('home.manage.renameTitle')
    return t('home.manage.createTitle')
})

const submitLabel = computed(() => {
    if (mode.value === 'copy') return t('home.manage.copyAction')
    if (mode.value === 'rename') return t('common.actions.save')
    return t('common.actions.create')
})

function show(nextMode, id = null, initialName = '') {
    mode.value = nextMode
    sourceId.value = id
    name.value = initialName
    errorMessage.value = ''
    dialogRef.value.open = true
}

/** Create an empty custom home. */
function openCreate() {
    show('create')
}

/** Copy a home (official or custom) into a new custom home. */
function openCopy(id) {
    show('copy', id, homesStore.proposedCopyName(id))
}

/** Rename a custom home. */
function openRename(id) {
    show('rename', id, homesStore.getHome(id)?.name ?? '')
}

function close() {
    dialogRef.value.open = false
}

function handleDialogShow(event) {
    if (event.target !== dialogRef.value) return
    nextTick(() => saveButtonRef.value?.setAttribute('form', formId))
}

function handleDialogAfterShow(event) {
    if (event.target !== dialogRef.value) return
    autoFocusInput(inputRef.value, { cursorAtEnd: true })
}

function handleSave() {
    const trimmed = name.value.trim()
    if (!trimmed) {
        errorMessage.value = t('home.manage.nameRequired')
        return
    }
    const taken = homesStore.allHomes.some((home) => home.id !== (mode.value === 'rename' ? sourceId.value : null)
        && home.name.toLowerCase() === trimmed.toLowerCase())
    if (taken) {
        errorMessage.value = t('home.manage.nameTaken')
        return
    }
    let id = null
    if (mode.value === 'create') id = homesStore.createHome(trimmed)
    else if (mode.value === 'copy') id = homesStore.copyHome(sourceId.value, trimmed)
    else if (homesStore.renameHome(sourceId.value, trimmed)) id = sourceId.value
    if (!id) {
        errorMessage.value = t('home.manage.saveFailed')
        return
    }
    close()
    emit('saved', { id, mode: mode.value })
}

defineExpose({ openCreate, openCopy, openRename })
</script>

<template>
    <wa-dialog
        ref="dialogRef"
        :label="title"
        class="home-name-dialog"
        @wa-show="handleDialogShow"
        @wa-after-show="handleDialogAfterShow"
    >
        <form :id="formId" class="dialog-content" @submit.prevent="handleSave">
            <p v-if="mode === 'copy'" class="form-hint">{{ $t('home.manage.copyHint') }}</p>
            <div class="form-group">
                <label class="form-label" for="home-name-dialog-input">{{ $t('common.fields.name') }}</label>
                <wa-input
                    id="home-name-dialog-input"
                    ref="inputRef"
                    :value.prop="name"
                    :maxlength="MAX_HOME_NAME_LENGTH"
                    :placeholder="$t('home.manage.namePlaceholder')"
                    @input="name = $event.target.value; errorMessage = ''"
                ></wa-input>
            </div>
            <wa-callout v-if="errorMessage" variant="danger" size="small">{{ errorMessage }}</wa-callout>
        </form>
        <div slot="footer" class="dialog-footer">
            <wa-button variant="neutral" appearance="outlined" @click="close">{{ $t('common.actions.cancel') }}</wa-button>
            <wa-button ref="saveButtonRef" type="submit" variant="brand">{{ submitLabel }}</wa-button>
        </div>
    </wa-dialog>
</template>

<style scoped>
.home-name-dialog {
    --width: min(440px, calc(100vw - 2rem));
}

.dialog-content {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-m);
}

.form-group {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-2xs);
}

.form-label {
    font-size: var(--wa-font-size-s);
    font-weight: 600;
}

.form-hint {
    margin: 0;
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
}

.dialog-footer {
    display: flex;
    justify-content: flex-end;
    gap: var(--wa-space-s);
}
</style>
