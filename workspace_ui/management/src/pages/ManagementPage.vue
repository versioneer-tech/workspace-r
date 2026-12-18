<template>
  <div class="q-pa-md" style="min-width: 1000px; max-width: calc(80vw); margin: 0 auto;">
    <q-card>
      <q-card-section>
        <q-banner
          v-if="message"
          :class="isError ? 'bg-red-1 text-negative' : 'bg-green-1 text-positive'"
          dense
          rounded
          class="q-mb-md"
        >
          <div class="row items-center no-wrap">
            <q-icon :name="isError ? 'error' : 'check_circle'" class="q-mr-sm"/>
            <div class="col">{{ displayMessage }}</div>
          </div>
        </q-banner>
        <div v-if="loading" class="row justify-center q-my-md">
          <q-spinner size="28px"/>
        </div>
        <q-form v-if="!loading && form.name">
          <q-tabs
            v-model="activeTab"
            class="text-primary q-mb-md"
            align="justify"
            dense
            outside-arrows
            mobile-arrows
          >
            <q-tab v-if="canSeeMembers" name="members" label="Members" :alert="form.memberships.length === 0"/>
            <q-tab v-if="canSeeBuckets" name="buckets" label="Buckets"/>
            <q-tab v-if="canSeeBuckets" name="bucketRequests" label="Requested Buckets"/>
            <q-tab v-if="canSeeStores" name="stores" label="Stores"/>
            <q-tab v-if="canSeeVolumes" name="volumes" label="Volumes"/>
            <q-tab v-if="canSeeVClusters" name="vclusters" label="Vclusters"/>
            <q-tab v-if="canSeeExports" name="exports" label="Exports"/>
          </q-tabs>

          <q-separator/>
          <q-tab-panels v-model="activeTab" animated class="workspace-management-panels">
            <q-tab-panel v-if="canSeeMembers" name="members">
              <MembersTab
                :workspace-name="form.name"
                v-model:memberships="form.memberships"
              />
            </q-tab-panel>
            <q-tab-panel v-if="canSeeBuckets" name="buckets">
              <BucketsTab
                :workspace-name="form.name"
                v-model:buckets="form.buckets"
                v-model:linked-buckets="form.linked_buckets"
              />

            </q-tab-panel>
            <q-tab-panel v-if="canSeeBuckets" name="bucketRequests">
              <BucketRequestsTab
                :workspace-name="form.name"
                v-model:linked-buckets="form.linked_buckets"
              />
            </q-tab-panel>

            <q-tab-panel v-if="canSeeStores" name="stores">
              <StoresTab
                :workspace-name="form.name"
                :datalab-available="form.datalab_available"
                :available-store-types="form.available_store_types"
                v-model:stores="form.stores"
              />
            </q-tab-panel>

            <q-tab-panel v-if="canSeeVClusters" name="vclusters">
              <VClustersTab :workspace-name="form.name" v-model:vclusters="form.vclusters" :volumes="form.volumes" @refresh="refreshVolumeData" />
            </q-tab-panel>

            <q-tab-panel v-if="canSeeVolumes" name="volumes">
              <VolumesTab :workspace-name="form.name" :volumes="form.volumes" @refresh="refreshVolumeData" />
            </q-tab-panel>
            <q-tab-panel v-if="canSeeExports" name="exports">
              <ExportsTab :workspace-name="form.name" v-model:exports="form.exports"
                :buckets="form.buckets.map(bucket => bucket.bucket)" :resource-version="form.datalab_version" @refresh="refreshExportData" />
            </q-tab-panel>



          </q-tab-panels>

        </q-form>
      </q-card-section>
    </q-card>
  </div>
</template>

<script setup lang="ts">
import {computed, onUnmounted, ref} from 'vue'
import type {Bucket, WorkspaceEditUI} from '@/models/models'
import {useLuigiContext} from '@/composables/useLuigi'
import MembersTab from '@/components/MembersTab.vue'
import BucketsTab from '@/components/BucketsTab.vue'
import BucketRequestsTab from '@/components/BucketRequestsTab.vue'
import {useUserStore} from '@/stores/userStore'
import StoresTab from '@/components/StoresTab.vue'
import VClustersTab from '@/components/VClustersTab.vue'
import VolumesTab from '@/components/VolumesTab.vue'
import ExportsTab from '@/components/ExportsTab.vue'
import { apiErrorMessage } from '@/services/apiErrors'
import { getWorkspaceForManagement } from '@/services/api'
import { availableManagementTabs, type ManagementTab } from '@/services/workspaceTabs'

const message = ref<string>('')
const userStore = useUserStore()

const form = ref<WorkspaceEditUI>({
  name: '',
  memberships: [],
  buckets: [],
  linked_buckets: [],
  storage_available: false,
  datalab_available: false,
  available_store_types: [],
  stores: [],
  vclusters: [],
  volumes: [],
  exports: [],
})

const visibleTabs = computed(() => availableManagementTabs(
  userStore.permissions,
  form.value.storage_available,
  form.value.datalab_available,
  form.value.available_store_types,
  form.value.vclusters,
))
const canSeeMembers = computed(() => visibleTabs.value.includes('members'))
const canSeeBuckets = computed(() => visibleTabs.value.includes('buckets'))
const canSeeStores = computed(() => visibleTabs.value.includes('stores'))
const canSeeVClusters = computed(() => visibleTabs.value.includes('vclusters'))
const canSeeVolumes = computed(() => visibleTabs.value.includes('volumes'))
const canSeeExports = computed(() => visibleTabs.value.includes('exports'))
const activeTab = ref<ManagementTab | ''>('')

const isError = computed(() => message.value.startsWith('Error:'))
const displayMessage = computed(() =>
  isError.value ? message.value.substring(7) : message.value
)

const managementLoading = ref(false)
const {loading: contextLoading} = useLuigiContext({
  onReady: async (ctx) => {
    managementLoading.value = true
    try {
      if (ctx && ctx.workspace) {
        const ws = await getWorkspaceForManagement(ctx.workspace.name)
        if (ws.name) {
          message.value = ''
          userStore.setUser(ws.user ?? null)

          form.value = {
            name: ws.name,
            memberships: (ws.datalab?.memberships ?? []).map(m => ({...m, id: crypto.randomUUID(), isNew: false})),
            buckets: (ws.storage?.buckets ?? []).map(b => ({
                bucket: b.name,
                discoverable: b.discoverable,
                lifecycle_rules: (b.lifecycle_rules ?? []).map(rule => ({...rule, id: crypto.randomUUID()})),
                requests: 0,
                grants: 0
              })),
            linked_buckets: ws.storage?.bucket_access_requests ?? [],
            storage_available: ws.storage?.available ?? false,
            datalab_available: ws.datalab?.available ?? false,
            available_store_types: ws.datalab?.available_store_types ?? [],
            stores: (ws.datalab?.stores ?? []).map(m => ({...m, id: crypto.randomUUID(), isNew: false})),
            vclusters: ws.datalab?.vclusters ?? [],
            volumes: ws.datalab?.volumes ?? [],
            exports: ws.datalab?.exports ?? [],
            datalab_version: ws.datalab?.resource_version,
          }

          if (!activeTab.value || !visibleTabs.value.includes(activeTab.value)) {
            activeTab.value = visibleTabs.value[0] ?? ''
          }

          // Show requests and grants on the bucket that owns them.
          form.value.linked_buckets.forEach((b: Bucket) => {
            if (b.workspace !== ws.name) {
              const bucket = form.value.buckets.find((ex => ex.bucket === b.bucket))
              if (bucket) {
                if (b.request_timestamp) {
                  bucket.requests++
                }
                if (b.grant_timestamp) {
                  bucket.grants++
                }
              }
            }
          })
        } else {
          message.value = 'Workspace data is missing.'
          userStore.setUser(null)
        }
      }
    } catch (error) {
      message.value = `Error: Could not load workspace configuration: ${error instanceof Error ? error.message : String(error)}`
      form.value.name = ''
    } finally {
      managementLoading.value = false
    }
  }
})
const loading = computed(() => contextLoading.value || managementLoading.value)

let refreshingVolumes = false
async function refreshVolumeData() {
  if (!form.value.name || refreshingVolumes) return
  refreshingVolumes = true
  try {
    const ws = await getWorkspaceForManagement(form.value.name)
    form.value.volumes = ws.datalab?.volumes ?? []
    form.value.vclusters = ws.datalab?.vclusters ?? []
    if (message.value.startsWith('Error: Could not refresh volumes:')) message.value = ''
  } catch (error) {
    form.value.volumes = form.value.volumes.map(volume => volume.binding_state === 'available'
      ? { ...volume, binding_state: 'unavailable', binding_message: 'Reload the page to check binding availability.' } : volume)
    message.value = `Error: Could not refresh volumes: ${apiErrorMessage(error)}`
  } finally {
    refreshingVolumes = false
  }
}

const volumePoll = setInterval(() => {
  if ((activeTab.value === 'volumes' || activeTab.value === 'vclusters')
    && form.value.volumes.some(volume => volume.binding_state === 'pending' || volume.binding_state === 'removing')) {
    void refreshVolumeData()
  }
}, 4000)
onUnmounted(() => clearInterval(volumePoll))

let refreshingExports = false
async function refreshExportData() {
  if (!form.value.name || refreshingExports) return
  refreshingExports = true
  try {
    const ws = await getWorkspaceForManagement(form.value.name)
    form.value.exports = ws.datalab?.exports ?? []
    form.value.datalab_version = ws.datalab?.resource_version
    if (message.value.startsWith('Error: Could not refresh exports:')) message.value = ''
  } catch (error) {
    form.value.datalab_version = undefined
    message.value = `Error: Could not refresh exports: ${apiErrorMessage(error)}`
  } finally {
    refreshingExports = false
  }
}

const exportPoll = setInterval(() => {
  if (activeTab.value === 'exports' && form.value.exports.some(entry => entry.state !== 'ready')) void refreshExportData()
}, 4000)
onUnmounted(() => clearInterval(exportPoll))

</script>

<style lang="sass">
.workspace-management-panels
  .management-table-full-height
    height: max(180px, calc(100vh - 330px))

  .q-table__bottom--nodata
    min-height: 64px
    padding: 12px 16px

.my-sticky-header-table
  --hdr1: 48px

  .q-table__top,
  .q-table__bottom,
  thead tr th
    background-color: white

  thead tr th
    position: sticky
    z-index: 2

  thead tr:first-child th
    top: 0
    z-index: 3

  &.q-table--loading thead tr:last-child th
    top: calc(var(--hdr1))

  tbody
    scroll-margin-top: calc(var(--hdr1))
</style>
