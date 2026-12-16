<template>
  <q-btn-dropdown
    v-if="options && options.mode === 'device'" class="s3-action" split outline no-caps icon="content_copy"
    label="Copy AWS CLI command" :disable="disabled" @click="copy()"
  >
    <q-list dense>
      <q-item clickable v-close-popup @click="copy('service')">
        <q-item-section>Copy service-account command</q-item-section>
      </q-item>
      <q-item clickable v-close-popup @click="copy('token')">
        <q-item-section>Copy command with an existing export token</q-item-section>
      </q-item>
    </q-list>
  </q-btn-dropdown>
  <q-btn v-else class="s3-action" outline no-caps icon="content_copy" label="Copy AWS CLI command" :disable="disabled || !options" @click="copy()" />
</template>

<script setup lang="ts">
import { copyToClipboard, useQuasar } from 'quasar'
import { awsCliCommand, type S3CommandOptions } from '@/services/awsCli'

const props = defineProps<{ options?: S3CommandOptions | undefined; disabled?: boolean }>()
const $q = useQuasar()

async function copy(mode?: S3CommandOptions['mode']) {
  if (!props.options || props.disabled) return
  try {
    await copyToClipboard(awsCliCommand({ ...props.options, mode: mode ?? props.options.mode }))
    $q.notify({ type: 'positive', color: 'green-9', message: 'AWS CLI command copied. Run it in your terminal.' })
  } catch {
    $q.notify({ type: 'negative', message: 'Could not copy the AWS CLI command.' })
  }
}
</script>
