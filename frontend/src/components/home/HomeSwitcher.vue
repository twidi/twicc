<script setup>
// HomeSwitcher.vue - The home page's home menu: switch to another home, edit
// the shown one, create or copy a home, make the shown one the default, or
// open the Home settings. The actions that need a dialog are emitted.
import { computed } from 'vue'
import { useHomesStore } from '../../stores/homes'

const emit = defineEmits(['edit', 'create', 'copy', 'rename', 'manage'])
const homesStore = useHomesStore()

const current = computed(() => homesStore.currentHome)
const isDefault = computed(() => current.value?.id === homesStore.defaultHomeId)

function onSelect(event) {
    const value = event.detail?.item?.value
    if (!value) return
    if (value.startsWith('home:')) {
        homesStore.showHome(value.slice('home:'.length))
    } else if (value === 'edit') {
        emit('edit')
    } else if (value === 'create') {
        emit('create')
    } else if (value === 'copy') {
        emit('copy', current.value.id)
    } else if (value === 'rename') {
        emit('rename', current.value.id)
    } else if (value === 'default') {
        homesStore.setDefaultHome(current.value.id)
    } else if (value === 'manage') {
        emit('manage')
    }
}
</script>

<template>
    <wa-dropdown v-if="current" class="home-switcher" placement="bottom-start" @wa-select="onSelect">
        <wa-button slot="trigger" size="small" appearance="plain" variant="neutral" with-caret class="home-switcher-trigger">
            <wa-icon slot="start" name="table-cells-large"></wa-icon>
            <span class="home-switcher-name">{{ current.name }}</span>
        </wa-button>
        <h3 class="home-switcher-heading">{{ $t('home.switcher.homes') }}</h3>
        <wa-dropdown-item
            v-for="home in homesStore.switcherHomes"
            :key="home.id"
            type="checkbox"
            :checked="home.id === current.id"
            :value="`home:${home.id}`"
        >
            {{ home.name }}
            <span v-if="home.id === homesStore.defaultHomeId" slot="details" class="home-switcher-default">{{ $t('home.switcher.defaultTag') }}</span>
        </wa-dropdown-item>
        <wa-divider></wa-divider>
        <wa-dropdown-item value="edit">
            <wa-icon slot="icon" :name="current.official ? 'copy' : 'pen'"></wa-icon>
            {{ current.official ? $t('home.switcher.customize') : $t('home.switcher.edit') }}
        </wa-dropdown-item>
        <wa-dropdown-item v-if="!current.official" value="rename">
            <wa-icon slot="icon" name="i-cursor"></wa-icon>
            {{ $t('home.switcher.rename') }}
        </wa-dropdown-item>
        <wa-dropdown-item v-if="!current.official" value="copy">
            <wa-icon slot="icon" name="clone"></wa-icon>
            {{ $t('home.switcher.copy') }}
        </wa-dropdown-item>
        <wa-dropdown-item value="create">
            <wa-icon slot="icon" name="plus"></wa-icon>
            {{ $t('home.switcher.create') }}
        </wa-dropdown-item>
        <wa-dropdown-item v-if="!isDefault" value="default">
            <wa-icon slot="icon" name="star"></wa-icon>
            {{ $t('home.switcher.setDefault') }}
        </wa-dropdown-item>
        <wa-divider></wa-divider>
        <wa-dropdown-item value="manage">
            <wa-icon slot="icon" name="gear"></wa-icon>
            {{ $t('home.switcher.manage') }}
        </wa-dropdown-item>
    </wa-dropdown>
</template>

<style scoped>
.home-switcher-name {
    max-width: 18rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.home-switcher-heading {
    margin: 0;
    padding: var(--wa-space-2xs) var(--wa-space-s);
    font-size: var(--wa-font-size-xs);
    font-weight: 600;
    color: var(--wa-color-text-quiet);
    text-transform: uppercase;
    letter-spacing: 0.04em;
}

.home-switcher-default {
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
}
</style>
