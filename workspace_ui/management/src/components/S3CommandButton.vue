<template>
  <q-btn v-if="!copyOnly" class="s3-action self-start q-mt-sm" outline no-caps icon="download"
    label="Download AWS config" :disable="disabled || !options" @click="download" />
  <div v-if="endpoint || options?.endpoint" class="s3-address q-mt-sm">
    <span class="text-caption">{{ endpoint || options?.endpoint }} · s3://{{ bucket || options?.bucket }}/</span>
    <q-btn flat round dense size="sm" icon="content_copy" aria-label="Copy AWS CLI command"
      :disable="disabled || !options" @click="copy">
      <q-tooltip>Copy AWS CLI command</q-tooltip>
    </q-btn>
  </div>
</template>

<script setup lang="ts">
import { copyToClipboard, exportFile, useQuasar } from 'quasar'
import { awsCliCommand, awsConfigDownload, type S3CommandOptions } from '@/services/awsCli'

const props = defineProps<{
  options?: S3CommandOptions | undefined
  endpoint?: string | undefined
  bucket?: string
  disabled?: boolean
  copyOnly?: boolean
}>()
const $q = useQuasar()

async function copy() {
  if (!props.options || props.disabled) return
  try {
    await copyToClipboard(awsCliCommand(props.options))
    const message = props.options.mode === 'private'
      ? 'AWS CLI command copied. Get the config from your profile menu and run the command from the download directory.'
      : 'AWS CLI command copied. Run it in your terminal.'
    $q.notify({ type: 'positive', color: 'green-9', message })
  } catch {
    $q.notify({ type: 'negative', message: 'Could not copy the AWS CLI command.' })
  }
}

function download() {
  if (!props.options || props.disabled) return
  try {
    const { filename, data, mimeType } = awsConfigDownload(props.options)
    const result = exportFile(filename, data, { mimeType })
    if (result !== true) throw result
  } catch {
    $q.notify({ type: 'negative', message: 'Could not download the AWS config.' })
  }
}
</script>

<style scoped>
.s3-address {
  display: flex;
  align-items: center;
  gap: 4px;
}

.s3-address > span {
  min-width: 0;
  overflow-wrap: anywhere;
}

.s3-address .q-btn {
  flex: none;
}
</style>
