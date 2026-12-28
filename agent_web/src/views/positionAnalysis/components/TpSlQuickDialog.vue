<template>
  <el-dialog
    :model-value="modelValue"
    title="一键设置策略止盈止损（OKX Algo Order）"
    width="520px"
    :close-on-click-modal="false"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <template v-if="position">
      <div class="pos-banner">
        <div>
          <strong>{{ position.symbol }}</strong>
          <el-tag :type="position.side === 'long' ? 'success' : 'danger'" size="small" style="margin-left: 8px">
            {{ position.side === 'long' ? '多头' : '空头' }} {{ position.lever }}x
          </el-tag>
          <span class="meta-text">{{ position.accountRemark }}</span>
        </div>
        <div class="px-meta">
          <span>成本 {{ fmtPx(position.costPrice) }}</span>
          <span>现价 <strong>{{ fmtPx(position.markPrice) }}</strong></span>
          <span v-if="position.liqPrice != null" class="is-loss">强平 {{ fmtPx(position.liqPrice) }}</span>
        </div>
      </div>

      <el-form label-position="top" class="tpsl-form">
        <el-form-item label="委托模式">
          <el-radio-group v-model="form.ordType" size="small">
            <el-radio-button value="oco">双向止盈止损 (OCO)</el-radio-button>
            <el-radio-button value="conditional">单向条件触发 (Conditional)</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <div class="two-cols">
          <el-form-item label="止损触发价 (SL)">
            <el-input-number
              v-model="form.slTriggerPx"
              :precision="pricePrecision"
              :controls="false"
              placeholder="输入止损触发价"
              style="width: 100%"
            />
            <div class="field-hint">
              <span v-if="slPreview">
                距现价 {{ slPreview.distPct >= 0 ? '+' : '' }}{{ slPreview.distPct.toFixed(2) }}% · 预计盈亏
                <strong :class="slPreview.pnlUsd >= 0 ? 'is-profit' : 'is-loss'">
                  {{ slPreview.pnlUsd >= 0 ? '+' : '-' }}${{ fmtMoney(slPreview.pnlUsd) }}
                </strong>
              </span>
              <span v-else>留空则不挂止损</span>
            </div>
          </el-form-item>

          <el-form-item label="止盈触发价 (TP)">
            <el-input-number
              v-model="form.tpTriggerPx"
              :precision="pricePrecision"
              :controls="false"
              placeholder="输入止盈触发价"
              style="width: 100%"
            />
            <div class="field-hint">
              <span v-if="tpPreview">
                距现价 {{ tpPreview.distPct >= 0 ? '+' : '' }}{{ tpPreview.distPct.toFixed(2) }}% · 预计盈亏
                <strong :class="tpPreview.pnlUsd >= 0 ? 'is-profit' : 'is-loss'">
                  {{ tpPreview.pnlUsd >= 0 ? '+' : '-' }}${{ fmtMoney(tpPreview.pnlUsd) }}
                </strong>
              </span>
              <span v-else>留空则不挂止盈</span>
            </div>
          </el-form-item>
        </div>

        <el-form-item :label="`保护仓位覆盖比例：${form.coveragePct}%（委托数量 ${orderSize}）`">
          <el-slider v-model="form.coveragePct" :min="25" :max="100" :step="25" :marks="{ 25: '25%', 50: '50%', 75: '75%', 100: '100%' }" />
        </el-form-item>

        <div v-if="dynamicRr != null" class="rr-bar">
          <span>基于当前标记价测算动态盈亏比：</span>
          <strong class="is-primary">1 : {{ dynamicRr.toFixed(2) }}</strong>
        </div>

        <el-alert v-if="validationWarning" :title="validationWarning" type="error" :closable="false" show-icon class="mt-8" />
      </el-form>
    </template>

    <template #footer>
      <el-button @click="$emit('update:modelValue', false)">取消</el-button>
      <el-button type="primary" :loading="submitting" :disabled="Boolean(validationWarning) || !hasAnyTrigger" @click="submit">
        确认下发策略单
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { positionAnalysisApi, type AnalyzedPositionItem } from '@/api/positionAnalysis'

const props = defineProps<{
  modelValue: boolean
  position: AnalyzedPositionItem | null
  presetSl?: number | null
  presetTp?: number | null
}>()

const emit = defineEmits<{
  'update:modelValue': [val: boolean]
  submitted: []
}>()

const submitting = ref(false)
const form = reactive<{
  ordType: 'oco' | 'conditional'
  slTriggerPx: number | undefined
  tpTriggerPx: number | undefined
  coveragePct: number
}>({
  ordType: 'oco',
  slTriggerPx: undefined,
  tpTriggerPx: undefined,
  coveragePct: 100,
})

const pricePrecision = computed(() => {
  const px = props.position?.markPrice ?? 100
  return px >= 1000 ? 1 : px >= 100 ? 2 : 4
})

const orderSize = computed(() => {
  if (!props.position) return 0
  return Number(((props.position.quantity * form.coveragePct) / 100).toFixed(4))
})

const hasAnyTrigger = computed(() => form.slTriggerPx != null || form.tpTriggerPx != null)

function calcPreview(targetPx?: number) {
  if (!props.position || targetPx == null || !Number.isFinite(targetPx)) return null
  const dir = props.position.side === 'long' ? 1 : -1
  const distPct = ((targetPx - props.position.markPrice) / props.position.markPrice) * 100
  const pnlUsd = (targetPx - props.position.costPrice) * orderSize.value * dir
  return { distPct, pnlUsd }
}

const slPreview = computed(() => calcPreview(form.slTriggerPx))
const tpPreview = computed(() => calcPreview(form.tpTriggerPx))

const dynamicRr = computed(() => {
  if (!props.position || form.slTriggerPx == null || form.tpTriggerPx == null) return null
  const risk = Math.abs(props.position.markPrice - form.slTriggerPx)
  const reward = Math.abs(form.tpTriggerPx - props.position.markPrice)
  if (risk <= 0) return null
  return reward / risk
})

const validationWarning = computed(() => {
  const pos = props.position
  if (!pos) return ''
  if (form.ordType === 'oco' && (form.slTriggerPx == null || form.tpTriggerPx == null)) {
    return '双向 OCO 模式需要同时填写止损价与止盈价，或切换为「单向条件触发」模式'
  }
  if (form.slTriggerPx != null) {
    if (pos.side === 'long' && form.slTriggerPx >= pos.markPrice) return '多头止损价必须低于当前标记价'
    if (pos.side === 'short' && form.slTriggerPx <= pos.markPrice) return '空头止损价必须高于当前标记价'
    if (pos.liqPrice != null) {
      if (pos.side === 'long' && form.slTriggerPx <= pos.liqPrice) {
        return `止损价低于强平价 (${fmtPx(pos.liqPrice)})，强平会先于止损触发，请调高止损价！`
      }
      if (pos.side === 'short' && form.slTriggerPx >= pos.liqPrice) {
        return `止损价高于强平价 (${fmtPx(pos.liqPrice)})，强平会先于止损触发，请调低止损价！`
      }
    }
  }
  if (form.tpTriggerPx != null) {
    if (pos.side === 'long' && form.tpTriggerPx <= pos.markPrice) return '多头止盈价必须高于当前标记价'
    if (pos.side === 'short' && form.tpTriggerPx >= pos.markPrice) return '空头止盈价必须低于当前标记价'
  }
  return ''
})

watch(
  () => [props.modelValue, props.position, props.presetSl, props.presetTp],
  ([open]) => {
    if (!open || !props.position) return
    const existing = props.position.protectionOrders[0]
    const dir = props.position.side === 'long' ? 1 : -1
    const defaultSl = Number((props.position.markPrice * (1 - dir * 0.03)).toFixed(pricePrecision.value))
    const defaultTp = Number((props.position.markPrice * (1 + dir * 0.055)).toFixed(pricePrecision.value))

    form.slTriggerPx = props.presetSl ?? existing?.slTriggerPx ?? defaultSl
    form.tpTriggerPx = props.presetTp ?? existing?.tpTriggerPx ?? defaultTp
    form.ordType = form.slTriggerPx != null && form.tpTriggerPx != null ? 'oco' : 'conditional'
    form.coveragePct = 100
  },
  { immediate: true }
)

function fmtMoney(val: number): string {
  return Math.abs(val).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function fmtPx(val?: number | null): string {
  if (val == null || !Number.isFinite(val)) return '—'
  return val.toLocaleString('en-US', { maximumFractionDigits: val >= 100 ? 2 : 4 })
}

async function submit() {
  if (!props.position || validationWarning.value || !hasAnyTrigger.value) return
  submitting.value = true
  try {
    const res = await positionAnalysisApi.setPositionTpSl({
      accountId: props.position.accountId,
      positionId: props.position.id,
      symbol: props.position.symbol,
      side: props.position.side,
      ordType: form.ordType,
      slTriggerPx: form.slTriggerPx ?? null,
      tpTriggerPx: form.tpTriggerPx ?? null,
      coveragePct: form.coveragePct,
      sz: orderSize.value,
    })
    ElMessage.success(res.message)
    emit('update:modelValue', false)
    emit('submitted')
  } catch (e: any) {
    ElMessage.error(e?.message || '设置策略单失败')
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.pos-banner {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 10px 12px;
  margin-bottom: 14px;
  font-variant-numeric: tabular-nums;
}
.meta-text {
  margin-left: 8px;
  font-size: 11px;
  color: #64748b;
}
.px-meta {
  display: flex;
  gap: 14px;
  margin-top: 6px;
  font-size: 12px;
  color: #475569;
}
.two-cols {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.field-hint {
  margin-top: 4px;
  font-size: 11px;
  color: #64748b;
  line-height: 1.35;
}
.rr-bar {
  margin-top: 8px;
  padding: 8px 10px;
  background: #eff6ff;
  border-radius: 8px;
  font-size: 12px;
  color: #1e293b;
}
.mt-8 { margin-top: 8px; }
.is-profit { color: #16a34a; }
.is-loss { color: #dc2626; }
.is-primary { color: #2563eb; }
</style>
