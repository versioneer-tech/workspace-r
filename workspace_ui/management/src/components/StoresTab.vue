<template>
  <div class="row items-center q-gutter-sm">
    <div class="text-body1 q-mb-sm">Stores</div>
    <q-space />
    <q-btn color="primary" flat no-caps class="q-mt-sm" icon="add" label="Add Store"
      @click="openStoreDialog" :disable="!canAddStore || saving" />
  </div>

  <q-banner v-if="!datalabAvailable" class="bg-orange-1 text-orange-10 q-mb-md" dense>
    Datalab is not available for this workspace.
  </q-banner>
  <q-banner v-else-if="availableStoreTypes.length === 0" class="bg-orange-1 text-orange-10 q-mb-md" dense>
    Stores are disabled for this cluster.
  </q-banner>

  <q-table class="my-sticky-header-table management-table-full-height"
    :rows="myStores" :columns="columns" row-key="name" flat bordered :rows-per-page-options="[0]"
    no-data-label="No stores are configured.">
    <template #body-cell-backups="props">
      <q-td :props="props">{{ props.row.backups ? 'Enabled' : 'Disabled' }}</q-td>
    </template>
  </q-table>

  <q-dialog v-model="storeDialogOpen" :persistent="saving">
    <q-card style="width: 480px; max-width: 95vw">
      <q-form @submit="createStore">
        <q-card-section class="text-h6">Add Store</q-card-section>
        <q-card-section class="q-gutter-md">
          <q-select v-model="storeType" :options="availableStoreTypeOptions" emit-value map-options
            label="Type" outlined dense :disable="saving" />
          <q-input v-model="storeName" label="Name" outlined dense autofocus maxlength="30" :disable="saving"
            :rules="[value => storeNameError(value) || true]" />
          <q-input v-model="storage" label="Size" hint="For example, 1Gi or 500Mi" outlined dense :disable="saving" />
          <q-input v-model="storeNames" label="Database names / key prefixes" hint="Separate names with commas."
            outlined dense :disable="saving" />
          <q-checkbox v-model="backups" label="Enable scheduled backups" :disable="saving" />
        </q-card-section>
        <q-card-actions align="right">
          <q-btn flat no-caps label="Cancel" v-close-popup :disable="saving" />
          <q-btn type="submit" color="primary" no-caps label="Add Store" :loading="saving" :disable="!canAddStore" />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useQuasar, type QTableColumn } from 'quasar'
import type { Store, StoreType } from '@/models/models'
import { saveStores } from '@/services/api'
import { apiErrorMessage } from '@/services/apiErrors'
import { resourceNameError } from '@/services/resourceNames'
import { useUserStore } from '@/stores/userStore'

const props = defineProps<{
  workspaceName: string
  stores: Store[]
  datalabAvailable: boolean
  availableStoreTypes: StoreType[]
}>()

const $q = useQuasar()
const userStore = useUserStore()
const canAddStore = computed(() => userStore.canManageStores && props.datalabAvailable && props.availableStoreTypes.length > 0)
const myStores = ref<Store[]>([])
watch(() => props.stores, stores => { myStores.value = stores.map(store => ({ ...store })) }, { immediate: true })

const storeDialogOpen = ref(false)
const saving = ref(false)
const storeName = ref('')
const storeType = ref<StoreType>('database')
const storage = ref('1Gi')
const storeNames = ref('default')
const backups = ref(false)
const storeTypeOptions: { label: string; value: StoreType }[] = [
  { label: 'Database (Postgres)', value: 'database' },
  { label: 'Cache (Valkey)', value: 'cache' },
]
const availableStoreTypeOptions = computed(() => storeTypeOptions.filter(option => props.availableStoreTypes.includes(option.value)))
const columns: QTableColumn<Store>[] = [
  { name: 'type', label: 'Type', field: row => storeTypeOptions.find(option => option.value === row.type)?.label ?? row.type, align: 'left' },
  { name: 'name', label: 'Name', field: 'name', align: 'left' },
  { name: 'storage', label: 'Storage', field: row => row.storage || '1Gi', align: 'left' },
  { name: 'names', label: 'Database names / key prefixes', field: row => (row.names ?? ['default']).join(', '), align: 'left' },
  { name: 'backups', label: 'Backups', field: 'backups', align: 'left' },
  { name: 'status', label: 'Status', field: row => row.isPending ? 'Pending' : '', align: 'left' },
]

function storeNameError(value: string): string {
  return resourceNameError(value) || (myStores.value.some(store => store.name === value) ? 'Store instance names must be unique.' : '')
}

function openStoreDialog() {
  if (!canAddStore.value || saving.value) return
  storeName.value = ''
  storeType.value = props.availableStoreTypes[0]!
  storage.value = '1Gi'
  storeNames.value = 'default'
  backups.value = false
  storeDialogOpen.value = true
}

async function createStore() {
  if (!canAddStore.value || saving.value || storeNameError(storeName.value)
    || !props.availableStoreTypes.includes(storeType.value)) return
  const added: Store = {
    id: crypto.randomUUID(),
    name: storeName.value,
    type: storeType.value,
    storage: storage.value.trim() || '1Gi',
    names: storeNames.value.split(',').map(name => name.trim()).filter(Boolean),
    backups: backups.value,
    isPending: true,
  }
  if (!added.names?.length) added.names = ['default']
  saving.value = true
  try {
    await saveStores(props.workspaceName, [added])
    myStores.value = [...myStores.value, added]
    storeDialogOpen.value = false
    $q.notify({ type: 'positive', message: 'Store submitted.' })
  } catch (error) {
    $q.notify({ type: 'negative', message: `Could not add store: ${apiErrorMessage(error)}` })
  } finally {
    saving.value = false
  }
}
</script>
