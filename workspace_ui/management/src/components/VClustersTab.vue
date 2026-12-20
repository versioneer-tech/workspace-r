<template>
  <div class="row items-center q-gutter-sm">
    <div class="text-body1 q-mb-sm">Vclusters</div>
  </div>
  <div v-if="!vclusters.length" class="q-pa-md text-grey-7">No virtual clusters are configured.</div>
  <q-card v-for="cluster in vclusters" :key="cluster.name" flat bordered class="q-mb-md">
    <q-card-section class="row items-center q-py-sm">
      <div class="text-subtitle1">Access profiles for {{ cluster.name }}</div>
      <q-space />
      <q-btn v-if="canManage" color="primary" flat no-caps icon="add" label="Add access profile" :disable="saving" @click="openDialog(cluster.name)" />
    </q-card-section>
    <q-table
      flat hide-pagination
      :rows="cluster.groups" :columns="columns" row-key="name"
      :visible-columns="canManage ? undefined : ['name', 'namespace', 'role']"
      :rows-per-page-options="[0]" no-data-label="No additional access profiles are configured."
    >
      <template #body-cell-actions="cell">
        <q-td :props="cell">
          <q-btn v-if="canManage" flat no-caps color="negative" label="Remove" :aria-label="`Remove access profile ${cell.row.name}`"
            :disable="saving" @click="removing = { instance: cluster.name, name: cell.row.name }" />
        </q-td>
      </template>
    </q-table>
    <q-separator />
    <VolumeBindings :workspace-name="workspaceName" :instance="cluster.name" :bindings="cluster.volume_bindings ?? []" :volumes="volumes" @refresh="emit('refresh')" />
  </q-card>

  <q-dialog v-model="dialogOpen" :persistent="saving">
    <q-card style="width: 480px; max-width: 95vw">
      <q-form @submit="addAccessProfile">
        <q-card-section class="text-h6">Add access profile for {{ instance }}</q-card-section>
        <q-card-section class="q-gutter-md">
          <q-input
            v-model="profileName" label="Name" outlined dense autofocus maxlength="30"
            :disable="saving" :rules="[value => nameError(value) || true]"
          />
          <q-input
            v-model="namespace" label="Namespace" outlined dense maxlength="30"
            :disable="saving" :rules="[value => namespaceError(value) || true]"
          />
          <q-select v-model="role" :options="roleOptions" label="Role" outlined dense :disable="saving" />
        </q-card-section>
        <q-card-actions align="right">
          <q-btn flat no-caps label="Cancel" v-close-popup :disable="saving" />
          <q-btn type="submit" color="primary" no-caps label="Add access profile" :loading="saving" />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>

  <q-dialog :model-value="removing !== null" :persistent="saving" @update:model-value="value => { if (!value) removing = null }">
    <q-card style="width: 480px; max-width: 95vw">
      <q-card-section class="text-h6">Remove {{ removing?.name }} from {{ removing?.instance }}?</q-card-section>
      <q-card-section>New kubeconfig downloads for this profile will be blocked. Issued tokens can still work until they expire.</q-card-section>
      <q-card-actions align="right">
        <q-btn flat no-caps label="Cancel" :disable="saving" @click="removing = null" />
        <q-btn color="negative" no-caps label="Remove access profile" :loading="saving" @click="removeAccessProfile" />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<script setup lang="ts">
import { apiErrorMessage } from '@/services/apiErrors'
import { computed, ref } from 'vue'
import { useQuasar, type QTableColumn } from 'quasar'
import type { VCluster, VClusterGroup, Volume } from '@/models/models'
import { createVClusterGroup, removeVClusterGroup } from '@/services/api'
import { namespaceError, profileNameError } from '@/services/vclusterGroups'
import { useUserStore } from '@/stores/userStore'
import VolumeBindings from '@/components/VolumeBindings.vue'

const props = defineProps<{ workspaceName: string; vclusters: VCluster[]; volumes: Volume[] }>()
const emit = defineEmits<{ 'update:vclusters': [VCluster[]]; refresh: [] }>()
const userStore = useUserStore()
const canManage = computed(() => userStore.hasPermission('MANAGE_VCLUSTERS'))
const $q = useQuasar()
const dialogOpen = ref(false)
const saving = ref(false)
const instance = ref('')
const namespace = ref('')
const profileName = ref('')
const removing = ref<{ instance: string; name: string } | null>(null)
const role = ref<'view' | 'edit' | 'admin'>('edit')
const roleOptions = ['view', 'edit', 'admin']
const columns: QTableColumn<VClusterGroup>[] = [
  { name: 'name', label: 'Name', field: 'name', align: 'left' },
  { name: 'namespace', label: 'Namespace', field: 'namespace', align: 'left' },
  { name: 'role', label: 'Role', field: 'role', align: 'left' },
  { name: 'actions', label: '', field: 'name', align: 'right' },
]

function openDialog(name: string) {
  instance.value = name
  namespace.value = ''
  profileName.value = ''
  role.value = 'edit'
  dialogOpen.value = true
}

function nameError(value: string): string {
  const names = props.vclusters.find(cluster => cluster.name === instance.value)?.groups.map(group => group.name) ?? []
  return profileNameError(value, names)
}

async function addAccessProfile() {
  if (!canManage.value || saving.value || nameError(profileName.value) || namespaceError(namespace.value)) return
  saving.value = true
  try {
    const group = await createVClusterGroup(props.workspaceName, instance.value, { name: profileName.value, namespace: namespace.value, role: role.value })
    emit('update:vclusters', props.vclusters.map(cluster => cluster.name === instance.value
      ? { ...cluster, groups: [...cluster.groups, group] }
      : cluster))
    dialogOpen.value = false
    $q.notify({ type: 'positive', message: 'Access profile request submitted.' })
  } catch (error) {
    const message = apiErrorMessage(error)
    $q.notify({ type: 'negative', message: `Could not add access profile: ${message}` })
  } finally {
    saving.value = false
  }
}

async function removeAccessProfile() {
  const profile = removing.value
  if (!canManage.value || saving.value || !profile) return
  saving.value = true
  try {
    await removeVClusterGroup(props.workspaceName, profile.instance, profile.name)
    emit('update:vclusters', props.vclusters.map(cluster => cluster.name === profile.instance
      ? { ...cluster, groups: cluster.groups.filter(group => group.name !== profile.name) }
      : cluster))
    removing.value = null
    emit('refresh')
    $q.notify({ type: 'positive', message: 'Access profile removal requested.' })
  } catch (error) {
    $q.notify({ type: 'negative', message: `Could not remove access profile: ${apiErrorMessage(error)}` })
  } finally {
    saving.value = false
  }
}
</script>
