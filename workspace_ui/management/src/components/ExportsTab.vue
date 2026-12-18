<template>
  <div class="row items-center q-gutter-sm q-mb-sm">
    <div class="text-body1">Exports</div>
    <q-space />
    <q-btn flat no-caps icon="refresh" label="Refresh" :disable="saving" @click="emit('refresh')" />
    <q-btn v-if="canManage" flat no-caps color="primary" icon="add" label="Add export"
      :disable="saving || exports.filter(entry => entry.source).length >= 20" @click="openCreate" />
  </div>
  <q-table class="my-sticky-header-table management-table-full-height" flat bordered hide-pagination
    :rows="exports" :columns="columns" row-key="name" :rows-per-page-options="[0]"
    no-data-label="No exports are configured.">
    <template #body-cell-source="props">
      <q-td :props="props">{{ props.row.source ? 's3://' + props.row.source.bucket + '/' + props.row.source.prefix : '—' }}</q-td>
    </template>
    <template #body-cell-public="props">
      <q-td :props="props"><q-badge outline :color="props.row.public ? 'orange-10' : 'grey-8'">{{ props.row.public ? 'Public' : 'Private' }}</q-badge></q-td>
    </template>
    <template #body-cell-state="props">
      <q-td :props="props"><q-badge :color="props.row.ready ? 'green-9' : 'grey-7'">{{ props.row.state === 'removing' ? 'Removing' : props.row.ready ? 'Ready' : 'Not ready yet' }}</q-badge></q-td>
    </template>
    <template #body-cell-actions="props">
      <q-td :props="props">
        <q-btn v-if="canManage" flat no-caps color="negative" icon="delete_outline" label="Remove"
          :disable="saving || props.row.state === 'removing' || !resourceVersion" @click="openRemoval(props.row)" />
      </q-td>
    </template>
  </q-table>

  <q-dialog v-model="createOpen" :persistent="saving">
    <q-card style="width: 520px; max-width: 95vw">
      <q-form @submit="addExport">
        <q-card-section class="text-h6">Add export</q-card-section>
        <q-card-section class="q-gutter-md">
          <q-input v-model="name" label="Export name" outlined dense autofocus maxlength="40" :disable="saving"
            :rules="[value => exportNameError(value, exports.map(entry => entry.name)) || true]" />
          <q-input v-model="bucket" label="Source bucket" outlined dense list="export-source-buckets" :disable="saving" />
          <datalist id="export-source-buckets"><option v-for="value in buckets" :key="value" :value="value" /></datalist>
          <q-input v-model="prefix" label="Source prefix (optional)" hint="Leave empty for the whole bucket, or end the relative prefix with /."
            outlined dense :disable="saving" :rules="[() => exportSourceError({ bucket, prefix }) || true]" />
          <q-input v-model="catalogName" label="Catalog name (optional)" outlined dense :disable="saving"
            hint="Name or relative path of the STAC GeoParquet file, e.g. catalog.parquet. Leave empty for no STAC catalog." />
          <q-toggle v-model="isPublic" label="Public — anyone can read this export without signing in" :disable="saving" />
          <div class="text-caption">Exports are read-only. The source bucket and prefix cannot change after creation.</div>
        </q-card-section>
        <q-card-actions align="right">
          <q-btn flat no-caps label="Cancel" v-close-popup :disable="saving" />
          <q-btn type="submit" color="primary" no-caps label="Add export" :loading="saving" :disable="!!creationError" />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>

  <q-dialog v-model="removeOpen" :persistent="saving">
    <q-card style="width: 480px; max-width: 95vw">
      <q-form @submit="deleteExport">
        <q-card-section class="text-h6">Remove {{ selected?.name }}</q-card-section>
        <q-card-section class="q-gutter-md">
          <div>This removes the export's browser and S3 access. Source objects are retained. Previously issued download links can remain usable.</div>
          <q-input v-model="confirmationName" :label="'Enter ' + selected?.name + ' to confirm'" outlined dense autofocus
            :disable="saving" autocomplete="off" />
        </q-card-section>
        <q-card-actions align="right">
          <q-btn flat no-caps label="Cancel" v-close-popup :disable="saving" />
          <q-btn type="submit" color="negative" no-caps label="Remove export" :loading="saving"
            :disable="!selected || confirmationName !== selected.name || !resourceVersion" />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useQuasar, type QTableColumn } from 'quasar'
import type { S3Export } from '@/models/models'
import { createExport, removeExport } from '@/services/api'
import { apiErrorMessage } from '@/services/apiErrors'
import { exportNameError, exportSourceError } from '@/services/exports'
import { useUserStore } from '@/stores/userStore'

const props = defineProps<{ workspaceName: string; exports: S3Export[]; buckets: string[]; resourceVersion?: string | undefined }>()
const emit = defineEmits<{ 'update:exports': [S3Export[]]; refresh: [] }>()
const userStore = useUserStore()
const canManage = computed(() => userStore.hasPermission('MANAGE_EXPORTS'))
const $q = useQuasar()
const saving = ref(false)
const createOpen = ref(false)
const removeOpen = ref(false)
const selected = ref<S3Export>()
const removalVersion = ref('')
const confirmationName = ref('')
const name = ref('')
const bucket = ref('')
const prefix = ref('')
const catalogName = ref('')
const isPublic = ref(false)
const creationError = computed(() => exportNameError(name.value, props.exports.map(entry => entry.name))
  || exportSourceError({ bucket: bucket.value, prefix: prefix.value }))
const columns: QTableColumn<S3Export>[] = [
  { name: 'name', label: 'Name', field: 'name', align: 'left' },
  { name: 'source', label: 'Source', field: entry => entry.source?.bucket, align: 'left' },
  { name: 'catalog', label: 'Catalog', field: entry => entry.catalog_name || '—', align: 'left' },
  { name: 'public', label: 'Visibility', field: 'public', align: 'left' },
  { name: 'state', label: 'Status', field: 'state', align: 'left' },
  { name: 'actions', label: '', field: 'name', align: 'right' },
]

function openCreate() {
  name.value = ''
  bucket.value = ''
  prefix.value = ''
  catalogName.value = ''
  isPublic.value = false
  createOpen.value = true
}

function openRemoval(entry: S3Export) {
  selected.value = entry
  removalVersion.value = props.resourceVersion ?? ''
  confirmationName.value = ''
  removeOpen.value = true
}

async function addExport() {
  if (!canManage.value || saving.value || creationError.value) return
  saving.value = true
  try {
    const entry = await createExport(props.workspaceName, {
      name: name.value, public: isPublic.value, source: { bucket: bucket.value, prefix: prefix.value }, catalog_name: catalogName.value,
    })
    emit('update:exports', [...props.exports, entry])
    createOpen.value = false
    emit('refresh')
    $q.notify({ type: 'positive', message: 'Export request submitted.' })
  } catch (error) {
    $q.notify({ type: 'negative', message: `Could not add export: ${apiErrorMessage(error)}` })
  } finally {
    saving.value = false
  }
}

async function deleteExport() {
  const entry = selected.value
  if (!canManage.value || saving.value || !entry || confirmationName.value !== entry.name || !removalVersion.value) return
  saving.value = true
  try {
    await removeExport(props.workspaceName, entry.name, confirmationName.value, removalVersion.value)
    const removing: S3Export = { ...entry, ready: false, state: 'removing' }
    delete removing.http
    delete removing.s3
    emit('update:exports', props.exports.map(value => value.name === entry.name ? removing : value))
    removeOpen.value = false
    emit('refresh')
    $q.notify({ type: 'positive', message: 'Export removal requested. Source data is retained.' })
  } catch (error) {
    $q.notify({ type: 'negative', message: `Could not remove export: ${apiErrorMessage(error)}` })
    emit('refresh')
  } finally {
    saving.value = false
  }
}
</script>
