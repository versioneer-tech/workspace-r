<template>
  <q-card class="q-mb-md">
    <q-card-section class="row items-center q-py-sm">
      <div class="text-subtitle1">Exports</div>
      <q-space />
      <q-badge outline color="grey-8">{{ exports.length }}</q-badge>
    </q-card-section>
    <q-separator />
    <q-list separator>
      <q-item v-for="entry in exports" :key="entry.name">
        <q-item-section>
          <div class="row items-center q-gutter-sm">
            <span class="text-weight-medium">{{ entry.name }}</span>
            <q-badge outline :color="entry.public ? 'orange-10' : 'grey-8'">{{ entry.public ? 'Public' : 'Private' }}</q-badge>
            <q-badge :color="entry.ready ? 'green-9' : 'grey-7'">{{ entry.state === 'removing' ? 'Removing' : entry.ready ? 'Ready' : 'Not ready yet' }}</q-badge>
          </div>
          <div class="s3-actions">
            <q-btn v-if="entry.http?.share_url" class="s3-action" outline no-caps icon="folder_open" label="Browse files"
              :href="entry.http.share_url" target="_blank" rel="noopener noreferrer" :disable="!entry.http.ready" />
            <q-btn v-if="entry.http?.catalog_url" class="s3-action" outline no-caps icon="link" label="STAC catalog"
              :href="entry.http.catalog_url" target="_blank" rel="noopener noreferrer" :disable="!entry.http.ready" />
            <S3CommandButton v-if="entry.s3" :options="commandOptions(entry)" :disabled="!entry.s3.ready" :private-export="!entry.public" />
          </div>
          <div v-if="entry.s3?.endpoint_url" class="text-caption q-mt-sm">{{ entry.s3.endpoint_url }} · s3://{{ entry.s3.bucket }}/</div>
          <div v-else-if="entry.state !== 'removing'" class="text-caption q-mt-sm">S3 access is not available.</div>
        </q-item-section>
      </q-item>
    </q-list>
  </q-card>
</template>

<script setup lang="ts">
import type { OAuth2Connection, S3Export } from '@/models/models'
import type { S3CommandOptions } from '@/services/awsCli'
import S3CommandButton from '@/components/S3CommandButton.vue'

const props = defineProps<{ exports: S3Export[]; workspaceName: string; oauth2: OAuth2Connection[] }>()

function commandOptions(entry: S3Export): S3CommandOptions | undefined {
  if (!entry.s3?.ready || !entry.s3.endpoint_url) return undefined
  const client = props.oauth2.find(client => client.name === props.workspaceName && client.ready)
  if (!entry.public && (!client || !entry.s3.signing_id)) return undefined
  return {
    mode: entry.public ? 'public' : 'private',
    endpoint: entry.s3.endpoint_url,
    bucket: entry.s3.bucket,
    region: entry.s3.region,
    signingId: entry.s3.signing_id,
    clientId: client?.name,
    issuer: client?.issuer_url,
    exportName: entry.name,
  }
}
</script>
