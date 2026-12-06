<script setup>
// HomeSettings.vue - Settings section of the home page (synced): the default
// home, which homes the home switcher offers and in which order, and the
// custom homes (create, copy, rename, delete). Arranging a home's modules is
// done on the home page itself (edit mode).
// Design: docs/plans/2026-12-06-home-modules-design.md.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useHomesStore } from '../../stores/homes'
import ReorderHandle from '../ui/ReorderHandle.vue'
import HomeNameDialog from '../home/HomeNameDialog.vue'

const { t } = useI18n()
const homesStore = useHomesStore()
const nameDialogRef = ref(null)
const deletingId = ref(null)

const homes = computed(() => homesStore.allHomes)
const defaultHomeId = computed(() => homesStore.defaultHomeId)

function onDefaultChange(event) {
    homesStore.setDefaultHome(event.target.value)
}

function onVisibleChange(home, event) {
    homesStore.setHomeHidden(home.id, !event.target.checked)
}

function visibilityHint(home) {
    return home.id === defaultHomeId.value ? t('settings.home.defaultAlwaysVisible') : ''
}

function confirmDelete(home) {
    homesStore.deleteHome(home.id)
    deletingId.value = null
}
</script>

<template>
    <section class="settings-section">
        <h3 class="settings-section-title">{{ $t('settings.sections.home') }} <wa-icon name="cloud" class="synced-icon"></wa-icon></h3>
        <p class="setting-group-hint home-intro">{{ $t('settings.home.intro') }}</p>

        <div class="setting-group">
            <label class="setting-group-label" for="settings-default-home">{{ $t('settings.home.defaultHome') }}</label>
            <wa-select
                id="settings-default-home"
                size="small"
                class="setting-after-label"
                :value.prop="defaultHomeId"
                @change="onDefaultChange"
            >
                <wa-option v-for="home in homes" :key="home.id" :value="home.id">{{ home.name }}</wa-option>
            </wa-select>
            <span class="setting-group-hint setting-after-label">{{ $t('settings.home.defaultHomeHint') }}</span>
        </div>

        <div class="setting-group">
            <div class="home-list-heading">
                <label class="setting-group-label">{{ $t('settings.home.homes') }}</label>
                <wa-button size="small" appearance="outlined" variant="neutral" @click="nameDialogRef?.openCreate()">
                    <wa-icon slot="start" name="plus"></wa-icon>
                    {{ $t('home.switcher.create') }}
                </wa-button>
            </div>
            <span class="setting-group-hint">{{ $t('settings.home.homesHint') }}</span>
            <ul class="home-list" data-reorder-list>
                <li v-for="(home, index) in homes" :key="home.id" class="home-row" data-reorder-row>
                    <ReorderHandle :index="index" :count="homes.length" @reorder="homesStore.moveHome" />
                    <div class="home-row-main">
                        <span class="home-row-name">{{ home.name }}</span>
                        <span class="home-row-tags">
                            <wa-tag v-if="home.official" size="small" variant="neutral">{{ $t('settings.home.official') }}</wa-tag>
                            <wa-tag v-if="home.id === defaultHomeId" size="small" variant="brand">{{ $t('home.switcher.defaultTag') }}</wa-tag>
                        </span>
                    </div>
                    <template v-if="deletingId === home.id">
                        <span class="home-row-confirm">{{ $t('settings.home.deleteConfirm') }}</span>
                        <wa-button size="small" variant="danger" @click="confirmDelete(home)">{{ $t('common.actions.delete') }}</wa-button>
                        <wa-button size="small" appearance="outlined" variant="neutral" @click="deletingId = null">{{ $t('common.actions.cancel') }}</wa-button>
                    </template>
                    <template v-else>
                        <wa-button
                            size="small"
                            appearance="plain"
                            variant="neutral"
                            :aria-label="$t('home.switcher.copy')"
                            :title="$t('home.switcher.copy')"
                            @click="nameDialogRef?.openCopy(home.id)"
                        ><wa-icon name="clone"></wa-icon></wa-button>
                        <wa-button
                            v-if="!home.official"
                            size="small"
                            appearance="plain"
                            variant="neutral"
                            :aria-label="$t('home.switcher.rename')"
                            :title="$t('home.switcher.rename')"
                            @click="nameDialogRef?.openRename(home.id)"
                        ><wa-icon name="i-cursor"></wa-icon></wa-button>
                        <wa-button
                            v-if="!home.official"
                            size="small"
                            appearance="plain"
                            variant="danger"
                            :aria-label="$t('common.actions.delete')"
                            :title="$t('common.actions.delete')"
                            @click="deletingId = home.id"
                        ><wa-icon name="trash"></wa-icon></wa-button>
                        <wa-switch
                            size="small"
                            :checked="!home.hidden || home.id === defaultHomeId"
                            :disabled="home.id === defaultHomeId"
                            :title="visibilityHint(home)"
                            @change="onVisibleChange(home, $event)"
                        >{{ $t('settings.home.visible') }}</wa-switch>
                    </template>
                </li>
            </ul>
            <span class="setting-group-hint">{{ $t('settings.home.arrangeHint') }}</span>
        </div>

        <HomeNameDialog ref="nameDialogRef" />
    </section>
</template>

<style scoped>
.home-intro {
    margin: 0;
}

.home-list-heading {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--wa-space-s);
}

.home-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    border: 1px solid var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-m);
}

.home-row {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--wa-space-xs);
    padding: var(--wa-space-2xs) var(--wa-space-xs);
    background: var(--wa-color-surface-default);
}

.home-row + .home-row {
    border-top: 1px solid var(--wa-color-surface-border);
}

.home-row-main {
    flex: 1;
    min-width: 8rem;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--wa-space-xs);
}

.home-row-name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.home-row-tags {
    display: inline-flex;
    gap: var(--wa-space-2xs);
}

.home-row-confirm {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
}

/* Scoped styles of the parent popover do not reach this component. */
.synced-icon {
    color: var(--wa-color-brand);
}
</style>
