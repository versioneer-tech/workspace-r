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
          <div v-if="entry.http?.share_url || entry.http?.catalog_url" class="s3-actions">
            <q-btn v-if="entry.http?.share_url" class="s3-action" outline no-caps icon="folder_open" label="Browse files"
              :href="entry.http.share_url" target="_blank" rel="noopener noreferrer" :disable="!entry.http.ready" />
            <q-btn v-if="entry.http?.catalog_url" class="s3-action" outline no-caps icon="link" label="STAC catalog"
              :href="entry.http.catalog_url" target="_blank" rel="noopener noreferrer" :disable="!entry.http.ready" />
          </div>
          <S3CommandButton v-if="entry.s3?.endpoint_url" :endpoint="entry.s3.endpoint_url" :bucket="entry.s3.bucket"
            :options="commandOptions(entry)" />
          <div v-else-if="entry.state !== 'removing'" class="text-caption q-mt-sm">S3 access is not available.</div>
        </q-item-section>
      </q-item>
    </q-list>
  </q-card>
</template>

<script setup lang="ts">
import type { S3Export } from '@/models/models'
import type { S3CommandOptions } from '@/services/awsCli'
import S3CommandButton from '@/components/S3CommandButton.vue'

const props = defineProps<{ exports: S3Export[]; username?: string | undefined }>()

function commandOptions(entry: S3Export): S3CommandOptions | undefined {
  if (!entry.s3?.ready || !entry.s3.endpoint_url) return undefined
  if (!entry.public && !entry.s3.signing_id) return undefined
  return {
    mode: entry.public ? 'public' : 'private',
    endpoint: entry.s3.endpoint_url,
    bucket: entry.s3.bucket,
    region: entry.s3.region,
    signingId: entry.s3.signing_id,
    username: props.username,
  }
}
</script>
