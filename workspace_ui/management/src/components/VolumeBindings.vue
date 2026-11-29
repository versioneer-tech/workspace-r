<template>
  <q-card-section class="row items-center q-py-sm">
    <div class="text-subtitle1">Volume bindings for {{ instance }}</div>
    <q-space />
    <q-btn flat no-caps icon="refresh" label="Refresh" @click="emit('refresh')" />
    <q-btn v-if="canManage" flat no-caps color="primary" icon="add" label="Add volume binding" @click="openDialog" />
  </q-card-section>
  <q-table flat hide-bottom :rows="rows" :columns="columns" row-key="name" :rows-per-page-options="[0]" no-data-label="No volume bindings are configured.">
    <template #body-cell-actions="cell">
      <q-td :props="cell">
        <q-btn v-if="canManage" flat no-caps color="negative" label="Remove binding" :disable="cell.row.removing || saving" @click="removing = cell.row.name" />
      </q-td>
    </template>
  </q-table>
  <q-dialog v-model="dialogOpen" :persistent="saving">
    <q-card style="width: 560px; max-width: 95vw">
      <q-form @submit="save">
        <q-card-section class="text-h6">Add volume binding for {{ instance }}</q-card-section>
        <q-card-section class="q-gutter-md">
          <q-select v-model="name" :options="options" emit-value map-options label="Volume" outlined dense :disable="saving"
            :rules="[value => available(value) || 'Select an available volume.']" />
          <div class="text-caption">A volume can have one binding across all virtual clusters. Volumes remain unavailable while an old binding is removed.</div>
          <q-input v-model="namespace" label="Target namespace" outlined dense maxlength="63" :disable="saving" :rules="[value => volumeNamespaceError(value) || true]" />
          <q-input v-model="claimName" label="Target PVC name" outlined dense maxlength="63" :disable="saving" :rules="[value => volumeTargetError(value) || true]" />
        </q-card-section>
        <q-card-actions align="right">
          <q-btn flat no-caps label="Cancel" v-close-popup :disable="saving" />
          <q-btn type="submit" color="primary" no-caps label="Add volume binding" :disable="!available(name)" :loading="saving" />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>
  <q-dialog :model-value="removing !== null" @update:model-value="value => { if (!value) removing = null }" :persistent="saving">
    <q-card style="width: 480px; max-width: 95vw">
      <q-card-section class="text-h6">Remove binding for {{ removing }}?</q-card-section>
      <q-card-section>Stop and remove Pods that use this volume. The host volume is kept. Rebinding stays blocked until cleanup finishes.</q-card-section>
      <q-card-actions align="right">
        <q-btn flat no-caps label="Cancel" :disable="saving" @click="removing = null" />
        <q-btn color="negative" no-caps label="Remove binding" :loading="saving" @click="remove" />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useQuasar, type QTableColumn } from 'quasar'
import type { Volume, VolumeBinding } from '@/models/models'
import { createVolumeBinding, removeVolumeBinding } from '@/services/api'
import { apiErrorMessage } from '@/services/apiErrors'
import { volumeBindingOptions, volumeNamespaceError, volumeTargetError } from '@/services/volumeBindings'
import { useUserStore } from '@/stores/userStore'

const props = defineProps<{ workspaceName: string; instance: string; bindings: VolumeBinding[]; volumes: Volume[] }>()
const emit = defineEmits<{ refresh: [] }>()
const user = useUserStore()
const canManage = computed(() => user.hasPermission('MANAGE_VCLUSTERS'))
const $q = useQuasar()
const dialogOpen = ref(false)
const saving = ref(false)
const name = ref<string | null>(null)
const namespace = ref('')
const claimName = ref('')
const removing = ref<string | null>(null)
const options = computed(() => volumeBindingOptions(props.volumes))
const rows = computed(() => [
  ...props.bindings.map(binding => ({ ...binding, state: 'Configured', removing: false })),
  ...props.volumes.filter(volume => volume.binding?.instance === props.instance && volume.binding_state !== 'bound')
    .map(volume => ({ name: volume.name, target: volume.binding!.target, state: volume.binding_message ?? 'Removing', removing: true })),
])
const columns: QTableColumn[] = [
  { name: 'name', label: 'Volume', field: 'name', align: 'left' },
  { name: 'namespace', label: 'Target namespace', field: row => row.target.namespace, align: 'left' },
  { name: 'claim', label: 'Target PVC', field: row => row.target.name, align: 'left' },
  { name: 'state', label: 'Binding status', field: 'state', align: 'left' },
  { name: 'actions', label: '', field: 'name', align: 'right' },
]

function available(value: string | null): boolean {
  return props.volumes.some(volume => volume.name === value && volume.binding_state === 'available')
}

function openDialog() {
  name.value = null
  namespace.value = ''
  claimName.value = ''
  dialogOpen.value = true
  emit('refresh')
}

async function save() {
  if (!canManage.value || saving.value || !name.value || !available(name.value) || volumeNamespaceError(namespace.value) || volumeTargetError(claimName.value)) return
  saving.value = true
  try {
    await createVolumeBinding(props.workspaceName, props.instance, { name: name.value, target: { namespace: namespace.value, name: claimName.value } })
    dialogOpen.value = false
    emit('refresh')
    $q.notify({ type: 'positive', message: 'Volume binding requested.' })
  } catch (error) {
    emit('refresh')
    $q.notify({ type: 'negative', message: `Could not bind volume: ${apiErrorMessage(error)}` })
  } finally {
    saving.value = false
  }
}

async function remove() {
  if (!canManage.value || saving.value || !removing.value) return
  saving.value = true
  try {
    await removeVolumeBinding(props.workspaceName, props.instance, removing.value)
    removing.value = null
    emit('refresh')
    $q.notify({ type: 'positive', message: 'Binding removal requested. The volume stays reserved during cleanup.' })
  } catch (error) {
    $q.notify({ type: 'negative', message: `Could not remove binding: ${apiErrorMessage(error)}` })
  } finally {
    saving.value = false
  }
}
</script>
