<template>
  <div class="row items-center q-mb-sm">
    <div class="text-body1">Volumes</div>
    <q-space />
    <q-btn flat no-caps icon="refresh" label="Refresh" @click="emit('refresh')" />
    <q-btn v-if="canManage" flat no-caps color="primary" icon="add" label="Add volume" @click="openDialog" />
  </div>
  <q-table flat bordered :rows="volumes" :columns="columns" row-key="name" :rows-per-page-options="[0]" no-data-label="No volumes are configured." />
  <q-dialog v-model="dialogOpen" :persistent="saving">
    <q-card style="width: 480px; max-width: 95vw">
      <q-form @submit="save">
        <q-card-section class="text-h6">Add volume</q-card-section>
        <q-card-section class="q-gutter-md">
          <q-input v-model="name" label="Name" outlined dense autofocus maxlength="30" :disable="saving" :rules="[value => nameError(value) || true]" />
          <q-input v-model="storage" label="Size" hint="For example, 1Gi or 500Mi" outlined dense :disable="saving"
            :rules="[value => /^[1-9][0-9]*(Mi|Gi|Ti)$/.test(value) || 'Enter a positive size in Mi, Gi, or Ti.']" />
          <q-checkbox v-model="backups" label="Enable scheduled backups" :disable="saving" />
          <div class="text-caption">The platform operator must configure backup support.</div>
        </q-card-section>
        <q-card-actions align="right">
          <q-btn flat no-caps label="Cancel" v-close-popup :disable="saving" />
          <q-btn type="submit" color="primary" no-caps label="Add volume" :loading="saving" />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useQuasar, type QTableColumn } from 'quasar'
import type { Volume } from '@/models/models'
import { createVolume } from '@/services/api'
import { apiErrorMessage } from '@/services/apiErrors'
import { resourceNameError } from '@/services/resourceNames'
import { volumeBindingLabel } from '@/services/volumeBindings'
import { useUserStore } from '@/stores/userStore'

const props = defineProps<{ workspaceName: string; volumes: Volume[] }>()
const emit = defineEmits<{ refresh: [] }>()
const user = useUserStore()
const canManage = computed(() => user.hasPermission('MANAGE_VOLUMES'))
const $q = useQuasar()
const dialogOpen = ref(false)
const saving = ref(false)
const name = ref('')
const storage = ref('1Gi')
const backups = ref(false)
const columns: QTableColumn<Volume>[] = [
  { name: 'name', label: 'Name', field: 'name', align: 'left' },
  { name: 'storage', label: 'Requested size', field: row => row.storage ?? 'Platform default', align: 'left' },
  { name: 'phase', label: 'PVC status', field: row => row.phase ?? 'Waiting for provider', align: 'left' },
  { name: 'backups', label: 'Scheduled backups', field: row => row.backups ? 'Enabled' : 'Disabled', align: 'left' },
  { name: 'snapshots', label: 'Ready backups', field: row => row.backup?.ready_snapshots ?? 'Not reported', align: 'left' },
  { name: 'binding', label: 'Binding', field: volumeBindingLabel, align: 'left' },
]

function nameError(value: string): string {
  return resourceNameError(value) || (!/^[a-z]/.test(value) ? 'Start the volume name with a letter.' : '')
    || (props.volumes.some(volume => volume.name === value) ? 'Volume already exists.' : '')
}

function openDialog() {
  name.value = ''
  storage.value = '1Gi'
  backups.value = false
  dialogOpen.value = true
}

async function save() {
  if (!canManage.value || saving.value || nameError(name.value) || !/^[1-9][0-9]*(Mi|Gi|Ti)$/.test(storage.value)) return
  saving.value = true
  try {
    await createVolume(props.workspaceName, { name: name.value, storage: storage.value, backups: backups.value })
    dialogOpen.value = false
    emit('refresh')
    $q.notify({ type: 'positive', message: 'Volume requested.' })
  } catch (error) {
    $q.notify({ type: 'negative', message: `Could not add volume: ${apiErrorMessage(error)}` })
  } finally {
    saving.value = false
  }
}
</script>
