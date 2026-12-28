<template>
  <el-dialog
    :model-value="modelValue"
    :title="isEdit ? `编辑自选计划 · ${form.symbol}` : `加入全局自选 · ${form.symbol}`"
    width="560px"
    :close-on-click-modal="false"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <el-form ref="formRef" :model="form" label-position="top" class="watchlist-form">
      <div class="meta-strip">
        <span class="meta-symbol">{{ form.symbol }}</span>
        <el-tag size="small" :type="form.instType === 'SWAP' ? 'primary' : 'info'" effect="plain">
          {{ form.instType === 'SWAP' ? '永续合约' : '现货' }}
        </el-tag>
        <el-tag v-if="form.opportunityScore != null" size="small" type="success" effect="plain">
          机会分 {{ form.opportunityScore }}
        </el-tag>
        <span v-if="form.addedPrice" class="meta-price">参考入池价：{{ formatPrice(form.addedPrice) }}</span>
      </div>

      <el-row :gutter="14">
        <el-col :span="12">
          <el-form-item label="自选分组">
            <el-select
              v-model="form.groupName"
              filterable
              allow-create
              default-first-option
              placeholder="选择或新建分组"
              style="width: 100%"
            >
              <el-option v-for="g in groupOptions" :key="g" :label="g" :value="g" />
            </el-select>
          </el-form-item>
        </el-col>
        <el-col :span="12">
          <el-form-item label="方向倾向">
            <el-radio-group v-model="form.bias" style="width: 100%">
              <el-radio-button value="long">偏多</el-radio-button>
              <el-radio-button value="short">偏空</el-radio-button>
              <el-radio-button value="neutral">观望</el-radio-button>
            </el-radio-group>
          </el-form-item>
        </el-col>
      </el-row>

      <el-row :gutter="14">
        <el-col :span="12">
          <el-form-item label="关注区间下沿（可选）">
            <el-input-number
              v-model="form.targetEntryLow"
              :controls="false"
              :precision="6"
              placeholder="如回踩低点"
              style="width: 100%"
            />
          </el-form-item>
        </el-col>
        <el-col :span="12">
          <el-form-item label="关注区间上沿（可选）">
            <el-input-number
              v-model="form.targetEntryHigh"
              :controls="false"
              :precision="6"
              placeholder="如触发上沿"
              style="width: 100%"
            />
          </el-form-item>
        </el-col>
      </el-row>

      <el-row :gutter="14">
        <el-col :span="12">
          <el-form-item label="结构失效/止损位（可选）">
            <el-input-number
              v-model="form.invalidationPrice"
              :controls="false"
              :precision="6"
              placeholder="跌破/突破即失效"
              style="width: 100%"
            />
          </el-form-item>
        </el-col>
        <el-col :span="12">
          <el-form-item label="第一目标参考位（可选）">
            <el-input-number
              v-model="form.targetPrice"
              :controls="false"
              :precision="6"
              placeholder="预期第一目标"
              style="width: 100%"
            />
          </el-form-item>
        </el-col>
      </el-row>

      <el-form-item label="入池逻辑 / 交易备忘">
        <el-input
          v-model="form.thesis"
          type="textarea"
          :rows="3"
          maxlength="500"
          show-word-limit
          placeholder="记录为什么关注该标的、触发条件或风险点..."
        />
      </el-form-item>

      <div class="footer-switches">
        <el-checkbox v-model="form.pinned">置顶展示</el-checkbox>
        <div v-if="form.tags.length" class="tag-preview">
          <el-tag v-for="t in form.tags" :key="t" size="small" effect="plain">{{ t }}</el-tag>
        </div>
      </div>
    </el-form>

    <template #footer>
      <el-button @click="emit('update:modelValue', false)">取消</el-button>
      <el-button type="primary" :loading="submitting" @click="handleSubmit">
        {{ isEdit ? '保存计划' : '确认加入自选' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  DEFAULT_WATCHLIST_GROUPS,
  marketApi,
  type AddFavoritePayload,
  type FavoriteBias,
  type FavoriteSource,
  type FavoriteSymbolItem,
} from '@/api/market'

export interface WatchlistDraft {
  id?: number
  symbol: string
  name?: string
  instType?: 'SWAP' | 'SPOT'
  groupName?: string
  pinned?: boolean
  source?: FavoriteSource
  bias?: FavoriteBias
  addedPrice?: number | null
  targetEntryLow?: number | null
  targetEntryHigh?: number | null
  invalidationPrice?: number | null
  targetPrice?: number | null
  opportunityScore?: number | null
  thesis?: string
  tags?: string[]
}

const props = defineProps<{
  modelValue: boolean
  draft: WatchlistDraft | null
  existingGroups?: string[]
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', val: boolean): void
  (e: 'saved', item: FavoriteSymbolItem): void
}>()

const submitting = ref(false)
const isEdit = computed(() => Boolean(props.draft?.id))

const form = reactive<{
  id?: number
  symbol: string
  name: string
  instType: 'SWAP' | 'SPOT'
  groupName: string
  pinned: boolean
  source: FavoriteSource
  bias: FavoriteBias
  addedPrice?: number | null
  targetEntryLow?: number | null
  targetEntryHigh?: number | null
  invalidationPrice?: number | null
  targetPrice?: number | null
  opportunityScore?: number | null
  thesis: string
  tags: string[]
}>({
  id: undefined,
  symbol: '',
  name: '',
  instType: 'SWAP',
  groupName: '重点观察',
  pinned: false,
  source: 'manual',
  bias: 'neutral',
  addedPrice: undefined,
  targetEntryLow: undefined,
  targetEntryHigh: undefined,
  invalidationPrice: undefined,
  targetPrice: undefined,
  opportunityScore: undefined,
  thesis: '',
  tags: [],
})

const groupOptions = computed(() => {
  const set = new Set<string>([...DEFAULT_WATCHLIST_GROUPS, ...(props.existingGroups || [])])
  if (form.groupName) set.add(form.groupName)
  return Array.from(set).filter((g) => g && g !== '全部' && g !== 'all')
})

watch(
  () => [props.modelValue, props.draft] as const,
  ([open, d]) => {
    if (!open || !d) return
    form.id = d.id
    form.symbol = d.symbol
    form.name = d.name || ''
    form.instType = d.instType || (d.symbol.toUpperCase().endsWith('-SWAP') ? 'SWAP' : 'SPOT')
    form.groupName = d.groupName || (d.source === 'opportunity' ? '重点观察' : '默认自选')
    form.pinned = Boolean(d.pinned)
    form.source = d.source || 'manual'
    form.bias = d.bias || 'neutral'
    form.addedPrice = d.addedPrice ?? undefined
    form.targetEntryLow = d.targetEntryLow ?? undefined
    form.targetEntryHigh = d.targetEntryHigh ?? undefined
    form.invalidationPrice = d.invalidationPrice ?? undefined
    form.targetPrice = d.targetPrice ?? undefined
    form.opportunityScore = d.opportunityScore ?? undefined
    form.thesis = d.thesis || ''
    form.tags = Array.isArray(d.tags) ? [...d.tags] : []
  },
  { immediate: true },
)

function formatPrice(val?: number | null) {
  if (val == null || !Number.isFinite(val)) return '—'
  return val.toLocaleString('en-US', { maximumFractionDigits: Math.abs(val) >= 1 ? 4 : 6 })
}

async function handleSubmit() {
  if (!form.symbol) return
  submitting.value = true
  try {
    let saved: FavoriteSymbolItem
    if (form.id) {
      saved = await marketApi.updateFavorite(form.id, {
        groupName: form.groupName,
        pinned: form.pinned,
        bias: form.bias,
        targetEntryLow: form.targetEntryLow ?? null,
        targetEntryHigh: form.targetEntryHigh ?? null,
        invalidationPrice: form.invalidationPrice ?? null,
        targetPrice: form.targetPrice ?? null,
        thesis: form.thesis,
        tags: form.tags,
      })
      ElMessage.success('自选计划已更新')
    } else {
      const payload: AddFavoritePayload = {
        symbol: form.symbol,
        name: form.name || undefined,
        instType: form.instType,
        groupName: form.groupName,
        pinned: form.pinned,
        source: form.source,
        bias: form.bias,
        addedPrice: form.addedPrice ?? null,
        targetEntryLow: form.targetEntryLow ?? null,
        targetEntryHigh: form.targetEntryHigh ?? null,
        invalidationPrice: form.invalidationPrice ?? null,
        targetPrice: form.targetPrice ?? null,
        opportunityScore: form.opportunityScore ?? null,
        thesis: form.thesis,
        tags: form.tags,
      }
      saved = await marketApi.addFavorite(payload)
      ElMessage.success(`已将 ${saved.symbol} 加入「${saved.groupName}」`)
    }
    emit('saved', saved)
    emit('update:modelValue', false)
  } catch (err: any) {
    ElMessage.error(err?.message || (isEdit.value ? '更新自选失败' : '加入自选失败'))
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.meta-strip {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 10px 12px;
  margin-bottom: 14px;
  background: #f8fafd;
  border: 1px solid #e4eaf2;
  border-radius: 8px;
}
.meta-symbol {
  font-size: 15px;
  font-weight: 700;
  color: #152036;
}
.meta-price {
  margin-left: auto;
  font-size: 12px;
  color: #64748b;
  font-variant-numeric: tabular-nums;
}
.watchlist-form :deep(.el-form-item) {
  margin-bottom: 14px;
}
.watchlist-form :deep(.el-input-number .el-input__inner) {
  text-align: left;
}
.footer-switches {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.tag-preview {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
</style>
