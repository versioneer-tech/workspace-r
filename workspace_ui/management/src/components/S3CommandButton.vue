<template>
  <q-btn v-if="!privateExport" class="s3-action" outline no-caps icon="content_copy"
    label="Copy AWS CLI command" :disable="disabled || !options" @click="copy" />
  <q-btn class="s3-action" outline no-caps icon="download" label="Download AWS config" :disable="disabled || !options" @click="download" />
</template>

<script setup lang="ts">
import { copyToClipboard, exportFile, useQuasar } from 'quasar'
import { awsCliCommand, awsConfigDownload, type S3CommandOptions } from '@/services/awsCli'

const props = defineProps<{ options?: S3CommandOptions | undefined; disabled?: boolean; privateExport?: boolean }>()
const $q = useQuasar()

async function copy() {
  if (!props.options || props.disabled) return
  try {
    await copyToClipboard(awsCliCommand(props.options))
    $q.notify({ type: 'positive', color: 'green-9', message: 'AWS CLI command copied. Run it in your terminal.' })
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
