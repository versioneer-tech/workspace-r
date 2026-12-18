<template>
  <q-card class="q-mb-md">
    <q-card-section class="row items-center q-py-sm">
      <div class="text-subtitle1">Buckets</div>
      <q-space />
      <q-badge outline color="grey-8">{{ buckets.length }}</q-badge>
    </q-card-section>
    <q-separator />
    <q-list separator>
      <q-item v-for="bucket in buckets" :key="bucket.name">
        <q-item-section>
          <div class="bucket-summary">
            <span class="text-weight-medium">{{ bucket.name }}</span>
            <q-badge v-if="bucket.discoverable" outline color="grey-8">Discoverable</q-badge>
            <q-badge v-for="rule in bucket.lifecycle_rules || []" :key="rule.target" outline color="grey-8">
              {{ rule.mode }} {{ rule.target }} {{ rule.min_age ? 'after ' + rule.min_age : 'at ' + rule.at }}
            </q-badge>
          </div>
          <S3CommandButton v-if="canReadCredentials" :options="commandOptions(bucket.name)" />
        </q-item-section>
      </q-item>
    </q-list>
    <template v-if="canReadCredentials">
      <q-separator />
      <ConnectionList v-if="connections.length" :connections="connections" :workspace-name="workspaceName">
        <template #connection-actions="{ connection }">
          <div v-if="bucketConnectionSettings(connection)" class="q-px-md q-pt-sm">
            <q-btn class="s3-action" outline no-caps icon="download" label="Download AWS config"
              @click="downloadConfig(connection)" />
          </div>
        </template>
      </ConnectionList>
      <div v-else class="q-pa-md text-grey-7">S3 credentials are not published yet.</div>
    </template>
  </q-card>
</template>

<script setup lang="ts">
import { exportFile, useQuasar } from 'quasar'
import type { BucketNew, Connection } from '@/models/models'
import ConnectionList from '@/components/ConnectionList.vue'
import S3CommandButton from '@/components/S3CommandButton.vue'
import { awsConfigDownload, bucketCommandOptions, bucketConnectionSettings } from '@/services/awsCli'
const props = defineProps<{ buckets: BucketNew[]; connections: Connection[]; workspaceName: string; canReadCredentials: boolean }>()
const $q = useQuasar()

const commandOptions = (bucket: string) => bucketCommandOptions(bucket, props.connections)

function downloadConfig(connection: Connection) {
  try {
    const { filename, data, mimeType } = awsConfigDownload(props.workspaceName, connection)
    const result = exportFile(filename, data, { mimeType })
    if (result !== true) throw result
  } catch {
    $q.notify({ type: 'negative', message: 'Could not download the AWS config.' })
  }
}
</script>

<style scoped>
.bucket-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  overflow-wrap: anywhere;
}
.bucket-summary .q-badge {
  white-space: normal;
}
</style>
