<template>
  <div class="bg-[#2C2C2E] rounded p-3 text-sm">
    <div class="flex items-center mb-2">
      <div class="text-xs uppercase tracking-wide text-gray-500">Ask about this listing</div>
      <button v-if="messages.length" @click="clear" class="ml-auto text-xs text-gray-500 hover:text-gray-300">Clear chat</button>
    </div>

    <!-- Thread -->
    <div v-if="messages.length" class="space-y-3 mb-3">
      <div v-for="m in messages" :key="m.id" :class="m.role === 'user' ? 'flex justify-end' : ''">
        <div v-if="m.role === 'user'" class="max-w-[85%] bg-blue-600/80 text-white rounded-lg px-3 py-2 whitespace-pre-line">{{ m.content }}</div>
        <div v-else class="text-gray-200">
          <div class="chat-md" v-html="render(m.content)"></div>
          <div v-if="m.sources?.length" class="flex flex-wrap gap-1.5 mt-1.5">
            <a v-for="(s, i) in m.sources" :key="i" :href="s.url" target="_blank" rel="noopener noreferrer"
               class="text-[11px] px-1.5 py-0.5 rounded bg-gray-700 text-gray-300 hover:text-white">{{ s.title }}</a>
          </div>
        </div>
      </div>
      <div v-if="sending" class="text-gray-400 italic flex items-center gap-2">
        <span class="inline-block w-3 h-3 border-2 border-gray-500 border-t-transparent rounded-full animate-spin"></span>
        Thinking… (checks photos + looks up specs, ~10s)
      </div>
    </div>

    <!-- Suggestions -->
    <div v-if="!messages.length && !sending" class="flex flex-wrap gap-1.5 mb-2">
      <button v-for="q in suggestions" :key="q" @click="send(q)"
              class="text-xs px-2 py-1 rounded-full border border-gray-600 text-gray-300 hover:border-gray-400 hover:text-white text-left">
        {{ q }}
      </button>
    </div>
    <div v-if="!messages.length && sending" class="text-gray-400 italic mb-2 flex items-center gap-2">
      <span class="inline-block w-3 h-3 border-2 border-gray-500 border-t-transparent rounded-full animate-spin"></span>
      Thinking…
    </div>

    <div v-if="error" class="text-red-400 text-xs mb-2">{{ error }}</div>

    <!-- Input -->
    <form @submit.prevent="send()" class="flex gap-2">
      <textarea v-model="draft" rows="1" :disabled="sending"
                @keydown.enter.exact.prevent="send()"
                placeholder="Ask anything — specs, fit, condition, what to offer…"
                class="flex-1 resize-none bg-[#1C1C1E] border border-gray-700 rounded px-3 py-2 text-sm focus:outline-none focus:border-blue-500"></textarea>
      <button type="submit" :disabled="sending || !draft.trim()"
              class="px-3 py-2 rounded bg-blue-600 hover:bg-blue-500 disabled:opacity-40 text-white text-sm">Send</button>
    </form>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { clearChat, fetchChat, sendChat, type ChatMessage, type Deal } from '@/services/gearApi'

const props = defineProps<{ listing: Deal }>()

const messages = ref<ChatMessage[]>([])
const draft = ref('')
const sending = ref(false)
const error = ref('')

const suggestions = computed(() => {
  const base = ['Would this fit me?', 'What are the specs?', 'What should I check in person?']
  const offer = props.listing.asking_price ? ['Draft a message to the seller with an offer'] : []
  const flip = Number(props.listing.est_profit) > 0 ? ['How fast would this resell, and where?'] : ['Why is this not a good flip?']
  return [...base, ...offer, ...flip]
})

const render = (md: string) =>
  DOMPurify.sanitize(marked.parse(md, { async: false, breaks: true }) as string)

async function load(id: number) {
  messages.value = []
  error.value = ''
  try {
    messages.value = await fetchChat(id)
  } catch {
    /* empty thread is fine */
  }
}

async function send(text?: string) {
  const msg = (text ?? draft.value).trim()
  if (!msg || sending.value) return
  const listingId = props.listing.id
  draft.value = ''
  error.value = ''
  sending.value = true
  messages.value.push({ id: -Date.now(), role: 'user', content: msg, sources: [], model: '', created_at: new Date().toISOString() })
  try {
    const answer = await sendChat(listingId, msg)
    if (props.listing.id === listingId) messages.value.push(answer)
  } catch (e: any) {
    error.value = e?.response?.data?.error || `Chat failed: ${e?.message || e}`
  } finally {
    sending.value = false
  }
}

async function clear() {
  await clearChat(props.listing.id)
  messages.value = []
}

watch(() => props.listing.id, id => load(id), { immediate: true })
</script>

<style scoped>
.chat-md :deep(p) { margin: 0.35rem 0; }
.chat-md :deep(ul), .chat-md :deep(ol) { margin: 0.35rem 0; padding-left: 1.2rem; }
.chat-md :deep(ul) { list-style: disc; }
.chat-md :deep(ol) { list-style: decimal; }
.chat-md :deep(li) { margin: 0.15rem 0; }
.chat-md :deep(h1), .chat-md :deep(h2), .chat-md :deep(h3), .chat-md :deep(h4) {
  font-weight: 600; color: #fff; margin: 0.6rem 0 0.25rem; font-size: 0.9rem;
}
.chat-md :deep(strong) { color: #fff; }
.chat-md :deep(hr) { border-color: #3a3a3c; margin: 0.5rem 0; }
.chat-md :deep(a) { color: #60a5fa; text-decoration: underline; }
.chat-md :deep(code) { background: #1c1c1e; padding: 0 0.25rem; border-radius: 3px; }
.chat-md :deep(table) { border-collapse: collapse; margin: 0.4rem 0; }
.chat-md :deep(th), .chat-md :deep(td) { border: 1px solid #3a3a3c; padding: 0.15rem 0.4rem; }
</style>
