<template>
  <div class="model-management-page page-content">
    <!-- 健康状态卡片 -->
    <div class="health-overview">
      <div class="health-card">
        <div class="health-icon" :class="healthStatus">
          <el-icon :size="24"><Monitor /></el-icon>
        </div>
        <div class="health-info">
          <span class="health-label">服务状态</span>
          <span class="health-value" :class="healthStatus">{{ healthStatusText }}</span>
        </div>
      </div>
      <div class="stat-card">
        <div class="stat-icon" style="--sc: #38BDF8">
          <el-icon :size="20"><Cpu /></el-icon>
        </div>
        <div class="stat-body">
          <span class="stat-label">模型总数</span>
          <span class="stat-value">{{ healthData?.total_models ?? 0 }}</span>
        </div>
      </div>
      <div class="stat-card">
        <div class="stat-icon" style="--sc: #22C55E">
          <el-icon :size="20"><CircleCheck /></el-icon>
        </div>
        <div class="stat-body">
          <span class="stat-label">可用模型</span>
          <span class="stat-value">{{ healthData?.available_models ?? 0 }}</span>
        </div>
      </div>
      <div class="stat-card">
        <div class="stat-icon" style="--sc: #F59E0B">
          <el-icon :size="20"><Key /></el-icon>
        </div>
        <div class="stat-body">
          <span class="stat-label">API 配置</span>
          <span class="stat-value">{{ healthData?.total_api_configs ?? 0 }}</span>
        </div>
      </div>
    </div>

    <!-- Tab 切换 -->
    <div class="page-card">
      <el-tabs v-model="activeTab" class="management-tabs">
        <!-- 模型列表 Tab -->
        <el-tab-pane label="模型列表" name="models">
          <div class="tab-content">
            <div class="toolbar">
              <div class="toolbar-left">
                <el-button type="primary" @click="showModelDialog()">
                  <el-icon><Plus /></el-icon>添加模型
                </el-button>
                <el-button @click="handleTestAllModels" :loading="testingAll">
                  <el-icon><VideoPlay /></el-icon>测试全部
                </el-button>
              </div>
              <div class="toolbar-right">
                <el-select v-model="modelFilter.provider" placeholder="供应商" clearable style="width: 120px">
                  <el-option v-for="p in providers" :key="p" :label="p" :value="p" />
                </el-select>
                <el-select v-model="modelFilter.tool" placeholder="可用工具" clearable style="width: 132px">
                  <el-option
                    v-for="t in MODEL_TOOL_OPTIONS"
                    :key="t.code"
                    :label="`支持${t.label}`"
                    :value="t.code"
                  />
                </el-select>
                <el-select v-model="modelFilter.status" placeholder="状态" clearable style="width: 100px">
                  <el-option label="可用" value="available" />
                  <el-option label="不可用" value="unavailable" />
                  <el-option label="未知" value="unknown" />
                </el-select>
              </div>
            </div>

            <el-table table-layout="auto" :data="filteredModels" class="data-table" stripe row-key="id">
              <el-table-column prop="name" label="模型名称" min-width="180">
                <template #default="{ row }">
                  <div class="model-name-cell">
                    <span class="model-name">{{ row.name }}</span>
                    <span class="model-id">{{ row.model_id }}</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column prop="provider" label="供应商" min-width="108">
                <template #default="{ row }">
                  {{ resolveModelProvider(row) }}
                </template>
              </el-table-column>
              <el-table-column prop="status" label="状态" min-width="108" align="center">
                <template #default="{ row }">
                  <el-tag :type="statusTagType(row.status)" size="small">
                    {{ statusLabel(row.status) }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="tags" label="标签" min-width="140">
                <template #default="{ row }">
                  <el-tag
                    v-for="tag in (row.tags || []).slice(0, 3)"
                    :key="tag"
                    size="small"
                    class="model-tag"
                  >
                    {{ tag }}
                  </el-tag>
                  <span v-if="(row.tags || []).length > 3" class="more-tags">
                    +{{ row.tags.length - 3 }}
                  </span>
                </template>
              </el-table-column>
              <el-table-column label="思考程度" min-width="116" align="center">
                <template #default="{ row }">
                  <el-tag
                    v-if="row.supports_thinking"
                    :type="thinkingTagType(row.thinking_effort)"
                    size="small"
                    effect="light"
                  >
                    {{ getThinkingEffortLabel(row.thinking_effort) }}
                  </el-tag>
                  <span v-else class="muted">-</span>
                </template>
              </el-table-column>
              <el-table-column label="可用工具" min-width="168">
                <template #default="{ row }">
                  <div v-if="(row.supported_tools || []).length" class="tool-badges">
                    <el-tag
                      v-for="toolCode in (row.supported_tools || []).slice(0, 3)"
                      :key="toolCode"
                      size="small"
                      :type="toolCode === 'web_search' ? 'primary' : toolCode === 'read_url' ? 'success' : 'info'"
                      class="tool-tag"
                    >
                      {{ getModelToolLabel(toolCode) }}
                    </el-tag>
                    <span v-if="(row.supported_tools || []).length > 3" class="more-tags">
                      +{{ row.supported_tools.length - 3 }}
                    </span>
                  </div>
                  <span v-else class="muted">未配置</span>
                </template>
              </el-table-column>
              <el-table-column label="价格($/M)" min-width="148" align="right">
                <template #default="{ row }">
                  <div class="price-cell">
                    <span>入: {{ row.input_price_per_1m.toFixed(2) }}</span>
                    <span>出: {{ row.output_price_per_1m.toFixed(2) }}</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column prop="max_output_tokens" label="输出上限" min-width="108" align="right">
                <template #default="{ row }">
                  {{ row.max_output_tokens ?? row.max_tokens ?? '-' }}
                </template>
              </el-table-column>
              <el-table-column prop="last_test_latency_ms" label="延迟" min-width="96" align="right">
                <template #default="{ row }">
                  {{ row.last_test_latency_ms ? `${row.last_test_latency_ms}ms` : '-' }}
                </template>
              </el-table-column>
              <el-table-column prop="is_default" label="默认" min-width="88" align="center">
                <template #default="{ row }">
                  <el-tag v-if="row.is_default" type="success" size="small">默认</el-tag>
                  <span v-else class="muted">-</span>
                </template>
              </el-table-column>
              <el-table-column prop="is_active" label="启用" min-width="88" align="center">
                <template #default="{ row }">
                  <el-switch v-model="row.is_active" size="small" @change="handleToggleModel(row)" />
                </template>
              </el-table-column>
              <el-table-column label="操作" width="272" align="center" fixed="right">
                <template #default="{ row }">
                  <el-button
                    link
                    type="primary"
                    size="small"
                    :disabled="row.is_default"
                    @click="handleSetDefaultModel(row)"
                  >
                    设为默认
                  </el-button>
                  <el-button link type="primary" size="small" @click="handleTestModel(row)">测试</el-button>
                  <el-button link type="primary" size="small" @click="showModelDialog(row)">编辑</el-button>
                  <el-button link type="primary" size="small" @click="handleCloneModel(row)">复制</el-button>
                  <el-button link type="danger" size="small" @click="handleDeleteModel(row)">删除</el-button>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </el-tab-pane>

        <!-- API 配置 Tab -->
        <el-tab-pane label="API 配置" name="api-configs">
          <div class="tab-content">
            <div class="toolbar">
              <el-button type="primary" @click="showApiConfigDialog()">
                <el-icon><Plus /></el-icon>添加配置
              </el-button>
            </div>

            <el-table table-layout="auto" :data="apiConfigs" class="data-table" stripe>
              <el-table-column prop="name" label="配置名称" min-width="150" />
              <el-table-column prop="provider" label="供应商" min-width="128" />
              <el-table-column prop="api_type" label="API 类型" min-width="116" />
              <el-table-column prop="api_key" label="API Key" min-width="208">
                <template #default="{ row }">
                  <span class="api-key-masked">{{ maskApiKey(row.api_key) }}</span>
                </template>
              </el-table-column>
              <el-table-column prop="api_url" label="API URL" min-width="200">
                <template #default="{ row }">
                  <span class="api-url">{{ row.api_url || '-' }}</span>
                </template>
              </el-table-column>
              <el-table-column prop="is_default" label="默认" min-width="88" align="center">
                <template #default="{ row }">
                  <el-icon v-if="row.is_default" class="default-icon"><Select /></el-icon>
                </template>
              </el-table-column>
              <el-table-column prop="is_active" label="启用" min-width="88" align="center">
                <template #default="{ row }">
                  <el-switch v-model="row.is_active" size="small" @change="handleToggleApiConfig(row)" />
                </template>
              </el-table-column>
              <el-table-column label="操作" width="180" align="center" fixed="right">
                <template #default="{ row }">
                  <el-button link type="primary" size="small" @click="handleSetDefaultConfig(row)" :disabled="row.is_default">
                    设为默认
                  </el-button>
                  <el-button link type="primary" size="small" @click="showApiConfigDialog(row)">编辑</el-button>
                  <el-button link type="danger" size="small" @click="handleDeleteApiConfig(row)">删除</el-button>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </el-tab-pane>

        <!-- 标签管理 Tab -->
        <el-tab-pane label="标签管理" name="tags">
          <div class="tab-content">
            <div class="toolbar">
              <el-button type="primary" @click="showTagDialog()">
                <el-icon><Plus /></el-icon>添加标签
              </el-button>
            </div>

            <el-table table-layout="auto" :data="tags" class="data-table" stripe>
              <el-table-column prop="name" label="标签名称" min-width="156">
                <template #default="{ row }">
                  <el-tag :color="row.color" effect="dark" size="default">{{ row.name }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="color" label="颜色" min-width="108">
                <template #default="{ row }">
                  <div class="color-preview" :style="{ background: row.color || '#909399' }"></div>
                </template>
              </el-table-column>
              <el-table-column prop="description" label="描述" min-width="200">
                <template #default="{ row }">{{ row.description || '-' }}</template>
              </el-table-column>
              <el-table-column prop="sort_order" label="排序" min-width="96" align="center" />
              <el-table-column prop="is_active" label="启用" min-width="88" align="center">
                <template #default="{ row }">
                  <el-switch v-model="row.is_active" size="small" @change="handleToggleTag(row)" />
                </template>
              </el-table-column>
              <el-table-column label="操作" width="140" align="center">
                <template #default="{ row }">
                  <el-button link type="primary" size="small" @click="showTagDialog(row)">编辑</el-button>
                  <el-button link type="danger" size="small" @click="handleDeleteTag(row)">删除</el-button>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </el-tab-pane>
      </el-tabs>
    </div>

    <!-- 模型编辑对话框 -->
    <el-dialog
      v-model="modelDialogVisible"
      :title="modelForm.id ? '编辑模型' : '添加模型'"
      width="780px"
      class="model-editor-dialog"
      destroy-on-close
    >
      <el-form
        ref="modelFormRef"
        :model="modelForm"
        :rules="modelRules"
        label-position="top"
        class="model-editor-form"
      >
        <el-tabs v-model="editorTab" class="editor-tabs">
          <!-- Tab 1: 基础配置 -->
          <el-tab-pane label="基础配置" name="basic">
            <el-row :gutter="20">
              <el-col :span="12">
                <el-form-item label="API 配置">
                  <div class="api-config-row">
                    <el-select
                      v-model="modelForm.api_config_id"
                      placeholder="选择 API 配置"
                      clearable
                      style="flex: 1"
                      @change="handleModelApiConfigChange"
                    >
                      <el-option
                        v-for="c in apiConfigs"
                        :key="c.id"
                        :label="`${c.name} (${c.provider})`"
                        :value="c.id"
                      />
                    </el-select>
                    <el-button
                      v-if="modelForm.api_config_id"
                      :loading="fetchingRemoteModels"
                      @click="handleFetchRemoteModels"
                    >
                      拉取模型
                    </el-button>
                  </div>
                </el-form-item>
              </el-col>
              <el-col :span="12">
                <el-form-item label="供应商" prop="provider">
                  <el-input
                    v-model="modelForm.provider"
                    :disabled="!!modelForm.api_config_id"
                    :placeholder="modelForm.api_config_id ? '已自动同步所选 API 配置的供应商' : '如 OpenAI'"
                  />
                </el-form-item>
              </el-col>
            </el-row>

            <el-row :gutter="20">
              <el-col :span="12">
                <el-form-item label="模型 ID" prop="model_id">
                  <el-select
                    v-if="remoteModelIds.length > 0"
                    v-model="modelForm.model_id"
                    filterable
                    allow-create
                    default-first-option
                    placeholder="选择或输入模型 ID（如 deepseek-chat）"
                    style="width: 100%"
                    @change="handleRemoteModelSelect"
                  >
                    <el-option
                      v-for="mid in remoteModelIds"
                      :key="mid"
                      :label="mid"
                      :value="mid"
                    />
                  </el-select>
                  <el-input
                    v-else
                    v-model="modelForm.model_id"
                    placeholder="如 deepseek-chat / gpt-5.2"
                  />
                </el-form-item>
              </el-col>
              <el-col :span="12">
                <el-form-item label="显示名称" prop="name">
                  <el-input v-model="modelForm.name" placeholder="如 DeepSeek V4 (高思考)" />
                </el-form-item>
              </el-col>
            </el-row>

            <el-form-item label="标签">
              <el-select v-model="modelForm.tags" multiple placeholder="选择标签" style="width: 100%">
                <el-option v-for="t in tags" :key="t.id" :label="t.name" :value="t.name" />
              </el-select>
            </el-form-item>

            <el-form-item label="描述">
              <el-input v-model="modelForm.description" type="textarea" :rows="3" placeholder="模型用途说明（如：适合 CIO 战略规划 / 快速入场终审）" />
            </el-form-item>
          </el-tab-pane>

          <!-- Tab 2: 思考与推理 -->
          <el-tab-pane label="思考与推理" name="thinking">
            <div class="thinking-section">
              <div class="tool-section-head">
                <div>
                  <div class="tool-section-title">深度思考控制</div>
                  <div class="tool-section-desc">开启后，系统会按对应协议自动注入思考程度参数，无需手写 JSON。</div>
                </div>
                <el-switch v-model="modelForm.supports_thinking" />
              </div>

              <template v-if="modelForm.supports_thinking">
                <el-form-item label="默认思考程度">
                  <el-radio-group v-model="modelForm.thinking_effort" class="effort-radio-group">
                    <el-radio-button
                      v-for="opt in THINKING_EFFORT_OPTIONS"
                      :key="opt.value"
                      :value="opt.value"
                    >
                      {{ opt.shortLabel }}
                    </el-radio-button>
                  </el-radio-group>
                  <div class="field-hint">{{ activeEffortDesc }}</div>
                </el-form-item>

                <el-row :gutter="20">
                  <el-col :span="14">
                    <el-form-item label="思考参数协议">
                      <el-select v-model="modelForm.thinking_protocol" style="width: 100%">
                        <el-option
                          v-for="p in THINKING_PROTOCOL_OPTIONS"
                          :key="p.value"
                          :label="p.label"
                          :value="p.value"
                        />
                      </el-select>
                      <div class="field-hint">
                        当前生效方言：<code>{{ resolvedThinkingProtocol }}</code>（若中转站使用标准 reasoning_effort，可手动切为 OpenAI 兼容）
                      </div>
                    </el-form-item>
                  </el-col>
                  <el-col :span="10">
                    <el-form-item label="思考 Token 预算（可选）">
                      <el-input-number
                        v-model="modelForm.thinking_budget_tokens"
                        :min="1"
                        :step="1024"
                        :placeholder="budgetPlaceholder"
                        style="width: 100%"
                      />
                      <div class="field-hint">通义 / Claude 生效，留空按档位自动映射</div>
                    </el-form-item>
                  </el-col>
                </el-row>

                <div class="web-tool-preview">
                  <span class="preview-badge">思考参数预览</span>
                  <span class="preview-code">{{ thinkingPreviewText }}</span>
                </div>
              </template>
              <div v-else class="thinking-disabled-tip">
                关闭时不会向模型额外注入思考参数；若模型本身支持推理强度调节（如 DeepSeek、Qwen3、GPT-5、o3/o4、Claude、Gemini），请开启此开关。
              </div>
            </div>

            <div class="runtime-section">
              <div class="tool-section-title" style="margin-bottom: 12px">运行时参数与兼容性</div>
              <el-row :gutter="20">
                <el-col :span="12">
                  <el-form-item label="单次请求超时（秒）">
                    <el-input-number
                      v-model="modelForm.timeout_seconds"
                      :min="5"
                      :max="600"
                      :step="10"
                      placeholder="留空默认 90 秒"
                      style="width: 100%"
                    />
                    <div class="field-hint">高思考模型建议设为 150 ~ 240 秒</div>
                  </el-form-item>
                </el-col>
                <el-col :span="12">
                  <el-form-item label="允许传递 temperature">
                    <div class="switch-with-hint">
                      <el-switch v-model="modelForm.supports_temperature" />
                      <span class="field-hint" style="margin-top: 0">
                        部分推理/思考模型拒绝自定义温度时可关闭（底层亦会在 HTTP 400 时自动降级重试）
                      </span>
                    </div>
                  </el-form-item>
                </el-col>
              </el-row>
            </div>
          </el-tab-pane>

          <!-- Tab 3: 工具能力 -->
          <el-tab-pane label="工具能力" name="tools">
            <div class="tool-capability-section" style="margin-top: 4px">
              <div class="tool-section-head">
                <div>
                  <div class="tool-section-title">可用工具能力</div>
                  <div class="tool-section-desc">声明该模型能否使用对应工具；开启「联网搜索」后，消息面采集将自动注入对话内嵌搜索参数。</div>
                </div>
                <span class="tool-selected-count">已启用 {{ modelForm.supported_tools.length }} 项</span>
              </div>

              <div class="tool-grid">
                <div
                  v-for="tool in MODEL_TOOL_OPTIONS"
                  :key="tool.code"
                  class="tool-card"
                  :class="{ active: modelForm.supported_tools.includes(tool.code) }"
                  @click="toggleModelTool(tool.code)"
                >
                  <div class="tool-card-copy">
                    <div class="tool-card-title">{{ tool.label }}</div>
                    <div class="tool-card-desc">{{ tool.description }}</div>
                  </div>
                  <el-switch
                    :model-value="modelForm.supported_tools.includes(tool.code)"
                    size="small"
                    @click.stop
                    @change="setModelTool(tool.code, Boolean($event))"
                  />
                </div>
              </div>

              <div v-if="webToolPreviewText" class="web-tool-preview">
                <span class="preview-badge">自动注入预览</span>
                <span class="preview-code">{{ webToolPreviewText }}</span>
              </div>
            </div>
          </el-tab-pane>

          <!-- Tab 4: 计费与高级 -->
          <el-tab-pane label="计费与高级" name="advanced">
            <el-row :gutter="20">
              <el-col :span="12">
                <el-form-item label="输入价格 ($/1M tokens)">
                  <el-input-number v-model="modelForm.input_price_per_1m" :precision="4" :min="0" style="width: 100%" />
                </el-form-item>
              </el-col>
              <el-col :span="12">
                <el-form-item label="输出价格 ($/1M tokens)">
                  <el-input-number v-model="modelForm.output_price_per_1m" :precision="4" :min="0" style="width: 100%" />
                </el-form-item>
              </el-col>
            </el-row>

            <el-row :gutter="20">
              <el-col :span="8">
                <el-form-item label="上下文 Tokens">
                  <el-input-number v-model="modelForm.max_tokens" :min="1" placeholder="如 128000" style="width: 100%" />
                </el-form-item>
              </el-col>
              <el-col :span="8">
                <el-form-item label="最大输出 Tokens">
                  <el-input-number
                    v-model="modelForm.max_output_tokens"
                    :min="1"
                    placeholder="如 16384"
                    style="width: 100%"
                  />
                </el-form-item>
              </el-col>
              <el-col :span="8">
                <el-form-item label="排序权重">
                  <el-input-number v-model="modelForm.sort_order" :min="0" style="width: 100%" />
                </el-form-item>
              </el-col>
            </el-row>

            <el-row :gutter="16" class="capability-row">
              <el-col :span="12">
                <el-form-item label="流式输出">
                  <el-switch v-model="modelForm.supports_streaming" />
                </el-form-item>
              </el-col>
              <el-col :span="12">
                <el-form-item label="强制使用 max_completion_tokens">
                  <div class="switch-with-hint">
                    <el-switch v-model="modelForm.use_max_completion_tokens" />
                    <span class="field-hint" style="margin-top: 0">o1/o3/o4/gpt-5 已自动识别，特殊中转可手动开启</span>
                  </div>
                </el-form-item>
              </el-col>
            </el-row>

            <el-form-item label="高级自定义参数（custom_params，JSON，可选）" class="custom-params-item" style="margin-top: 16px">
              <el-input
                v-model="modelForm.custom_params_text"
                type="textarea"
                :rows="3"
                placeholder='留空即可；若填写同名思考/工具键，将优先生效于自动注入参数'
              />
            </el-form-item>
          </el-tab-pane>
        </el-tabs>
      </el-form>
      <template #footer>
        <el-button @click="modelDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="handleSaveModel">保存</el-button>
      </template>
    </el-dialog>

    <!-- API 配置对话框 -->
    <el-dialog
      v-model="apiConfigDialogVisible"
      :title="apiConfigForm.id ? '编辑 API 配置' : '添加 API 配置'"
      width="580px"
      destroy-on-close
    >
      <el-form :model="apiConfigForm" :rules="apiConfigRules" ref="apiConfigFormRef" label-width="108px">
        <el-form-item label="配置名称" prop="name">
          <el-input v-model="apiConfigForm.name" placeholder="如 OpenAI 官方 / DeepSeek 中转" />
        </el-form-item>
        <el-form-item label="供应商" prop="provider">
          <el-input v-model="apiConfigForm.provider" placeholder="如 OpenAI / DeepSeek / DashScope" />
        </el-form-item>
        <el-form-item label="API 协议" prop="api_type">
          <el-select v-model="apiConfigForm.api_type" style="width: 100%">
            <el-option label="OpenAI 兼容（推荐）" value="openai" />
            <el-option label="DeepSeek" value="deepseek" />
            <el-option label="通用兼容" value="generic" />
          </el-select>
        </el-form-item>
        <el-form-item label="API Key" :prop="apiConfigForm.id ? '' : 'api_key'">
          <el-input
            v-model="apiConfigForm.api_key"
            type="password"
            show-password
            :placeholder="apiConfigForm.id ? '留空表示保持原 API Key 不变' : 'sk-xxx'"
          />
        </el-form-item>
        <el-form-item label="API URL">
          <el-input v-model="apiConfigForm.api_url" placeholder="https://api.openai.com/v1" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="apiConfigForm.description" type="textarea" :rows="2" placeholder="配置描述" />
        </el-form-item>
        <el-form-item label="额外请求头">
          <el-input
            v-model="apiConfigForm.extra_headers_text"
            type="textarea"
            :rows="2"
            placeholder='可选 JSON 对象，如 {"HTTP-Referer": "https://example.com"}'
          />
        </el-form-item>
        <el-form-item label="额外请求参数">
          <el-input
            v-model="apiConfigForm.extra_params_text"
            type="textarea"
            :rows="2"
            placeholder='可选 JSON 对象，应用于该配置下的所有模型'
          />
        </el-form-item>
        <el-form-item label="设为默认">
          <el-switch v-model="apiConfigForm.is_default" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="apiConfigDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="handleSaveApiConfig">保存</el-button>
      </template>
    </el-dialog>

    <!-- 标签对话框 -->
    <el-dialog
      v-model="tagDialogVisible"
      :title="tagForm.id ? '编辑标签' : '添加标签'"
      width="450px"
      destroy-on-close
    >
      <el-form :model="tagForm" :rules="tagRules" ref="tagFormRef" label-width="80px">
        <el-form-item label="标签名称" prop="name">
          <el-input v-model="tagForm.name" placeholder="如 对话" />
        </el-form-item>
        <el-form-item label="颜色">
          <el-color-picker v-model="tagForm.color" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="tagForm.description" type="textarea" :rows="2" placeholder="标签描述" />
        </el-form-item>
        <el-form-item label="排序权重">
          <el-input-number v-model="tagForm.sort_order" :min="0" style="width: 100%" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="tagDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="handleSaveTag">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import type { FormInstance, FormRules } from 'element-plus'
import { Plus, Monitor, Cpu, CircleCheck, Key, VideoPlay, Select } from '@element-plus/icons-vue'
import {
  modelManagementApi,
  MODEL_TOOL_OPTIONS,
  THINKING_EFFORT_OPTIONS,
  THINKING_PROTOCOL_OPTIONS,
  getModelToolLabel,
  getThinkingEffortLabel,
  modelHasTool,
} from '@/api/modelManagement'
import type {
  ModelItem,
  ModelToolCode,
  ThinkingEffort,
  ThinkingProtocol,
  ApiConfigItem,
  TagItem,
  HealthCheckResponse,
} from '@/api/modelManagement'

// ============================================================================
// 状态定义
// ============================================================================

const activeTab = ref('models')
const testingAll = ref(false)

// 健康数据
const healthData = ref<HealthCheckResponse | null>(null)

// 模型列表
const models = ref<ModelItem[]>([])
const modelFilter = ref({ provider: '', tool: '' as '' | ModelToolCode, status: '' })

// API 配置
const apiConfigs = ref<ApiConfigItem[]>([])

// 标签
const tags = ref<TagItem[]>([])

// 模型对话框
const modelDialogVisible = ref(false)
const editorTab = ref('basic')
const fetchingRemoteModels = ref(false)
const remoteModelIds = ref<string[]>([])
const modelFormRef = ref<FormInstance>()
const modelForm = ref({
  id: null as number | null,
  model_id: '',
  name: '',
  provider: '',
  description: '',
  max_tokens: undefined as number | undefined,
  max_output_tokens: undefined as number | undefined,
  supports_streaming: true,
  supports_thinking: false,
  thinking_effort: 'auto' as ThinkingEffort,
  thinking_budget_tokens: undefined as number | undefined,
  thinking_protocol: 'auto' as ThinkingProtocol,
  supports_temperature: true,
  timeout_seconds: undefined as number | undefined,
  use_max_completion_tokens: false,
  input_price_per_1m: 0,
  output_price_per_1m: 0,
  api_config_id: undefined as number | undefined,
  supported_tools: [] as string[],
  custom_params_text: '',
  tags: [] as string[],
  sort_order: 0,
})
const modelRules: FormRules = {
  model_id: [{ required: true, message: '请输入模型 ID', trigger: 'blur' }],
  name: [{ required: true, message: '请输入显示名称', trigger: 'blur' }],
  provider: [{ required: true, message: '请输入供应商', trigger: 'blur' }],
}

// API 配置对话框
const apiConfigDialogVisible = ref(false)
const apiConfigFormRef = ref<FormInstance>()
const apiConfigForm = ref({
  id: null as number | null,
  name: '',
  provider: '',
  api_type: 'openai',
  api_key: '',
  api_url: '',
  description: '',
  extra_headers_text: '',
  extra_params_text: '',
  is_default: false,
})
const apiConfigRules: FormRules = {
  name: [{ required: true, message: '请输入配置名称', trigger: 'blur' }],
  provider: [{ required: true, message: '请输入供应商', trigger: 'blur' }],
  api_key: [{ required: true, message: '请输入 API Key', trigger: 'blur' }],
}

// 标签对话框
const tagDialogVisible = ref(false)
const tagFormRef = ref<FormInstance>()
const tagForm = ref({
  id: null as number | null,
  name: '',
  color: '#409EFF',
  description: '',
  sort_order: 0,
})
const tagRules: FormRules = {
  name: [{ required: true, message: '请输入标签名称', trigger: 'blur' }],
}

// ============================================================================
// 计算属性
// ============================================================================

const healthStatus = computed(() => {
  if (!healthData.value) return 'unknown'
  return healthData.value.status === 'healthy' ? 'healthy' : 'unhealthy'
})

const healthStatusText = computed(() => {
  if (!healthData.value) return '加载中...'
  return healthData.value.status === 'healthy' ? '正常' : '异常'
})

const apiConfigMap = computed(() => {
  const map = new Map<number, ApiConfigItem>()
  for (const cfg of apiConfigs.value) {
    map.set(cfg.id, cfg)
  }
  return map
})

function resolveModelProvider(model: ModelItem): string {
  if (model.api_config_id != null) {
    const cfg = apiConfigMap.value.get(model.api_config_id)
    if (cfg?.provider) return cfg.provider
  }
  return model.provider
}

const providers = computed(() => {
  const set = new Set(models.value.map((m) => resolveModelProvider(m)).filter(Boolean))
  return Array.from(set)
})

const filteredModels = computed(() => {
  let result = models.value
  if (modelFilter.value.provider) {
    result = result.filter((m) => resolveModelProvider(m) === modelFilter.value.provider)
  }
  if (modelFilter.value.tool) {
    result = result.filter((m) => modelHasTool(m, modelFilter.value.tool as ModelToolCode))
  }
  if (modelFilter.value.status) {
    result = result.filter((m) => m.status === modelFilter.value.status)
  }
  return result
})

const webToolPreviewText = computed(() => {
  const tools = modelForm.value.supported_tools || []
  const hasWeb = tools.includes('web_search')
  const hasRead = tools.includes('read_url')
  if (!hasWeb && !hasRead) return ''

  const cfg = modelForm.value.api_config_id != null
    ? apiConfigMap.value.get(modelForm.value.api_config_id)
    : undefined
  const hints = [
    cfg?.api_type,
    cfg?.provider,
    cfg?.api_url,
    modelForm.value.provider,
    modelForm.value.model_id,
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase()

  if (hints.includes('deepseek')) {
    const injected: Array<{ type: string }> = []
    if (hasWeb) injected.push({ type: 'deepseek_web_search' })
    if (hasRead) injected.push({ type: 'deepseek_read_url' })
    return `tools: ${JSON.stringify(injected)}`
  }
  if (hints.includes('dashscope') || hints.includes('qwen') || hints.includes('aliyun')) {
    return hasWeb ? 'enable_search: true' : ''
  }
  if (hints.includes('bigmodel') || hints.includes('zhipu') || hints.includes('glm')) {
    return hasWeb ? 'tools: [{"type":"web_search","web_search":{"enable":true}}]' : ''
  }
  return hasWeb ? 'tools: [{"type":"web_search"}]' : ''
})

const activeEffortDesc = computed(() => {
  const found = THINKING_EFFORT_OPTIONS.find((o) => o.value === modelForm.value.thinking_effort)
  return found?.description || ''
})

const budgetPlaceholder = computed(() => {
  const found = THINKING_EFFORT_OPTIONS.find((o) => o.value === modelForm.value.thinking_effort)
  return found?.defaultBudget ? `默认 ${found.defaultBudget}` : '留空按档位映射'
})

const resolvedThinkingProtocol = computed<Exclude<ThinkingProtocol, 'auto'>>(() => {
  const configured = modelForm.value.thinking_protocol
  if (configured && configured !== 'auto') return configured
  const cfg = modelForm.value.api_config_id != null
    ? apiConfigMap.value.get(modelForm.value.api_config_id)
    : undefined
  const hints = [
    cfg?.api_type,
    cfg?.provider,
    cfg?.api_url,
    modelForm.value.provider,
    modelForm.value.model_id,
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase()

  if (hints.includes('dashscope') || hints.includes('aliyuncs') || hints.includes('qwen')) {
    return 'dashscope_thinking'
  }
  if (hints.includes('anthropic') || hints.includes('claude')) {
    return 'anthropic_thinking'
  }
  if (
    hints.includes('deepseek')
    || hints.includes('volces')
    || hints.includes('ark.')
    || hints.includes('doubao')
    || hints.includes('bigmodel')
    || hints.includes('zhipu')
    || hints.includes('glm')
  ) {
    return 'deepseek_thinking'
  }
  return 'openai_effort'
})

const thinkingPreviewText = computed(() => {
  if (!modelForm.value.supports_thinking) return '不注入'
  const effort = modelForm.value.thinking_effort || 'auto'
  const budget = modelForm.value.thinking_budget_tokens
  if (effort === 'auto' && !budget) {
    return '跟随模型/网关默认行为（不额外注入参数）'
  }
  const protocol = resolvedThinkingProtocol.value
  const defaultBudgetMap: Record<string, number> = {
    minimal: 512,
    low: 1024,
    medium: 4096,
    high: 16384,
    xhigh: 32768,
  }
  if (protocol === 'openai_effort') {
    if (effort === 'off') return JSON.stringify({ reasoning_effort: 'none' })
    if (effort !== 'auto') return JSON.stringify({ reasoning_effort: effort })
    return '跟随模型默认'
  }
  if (protocol === 'deepseek_thinking') {
    return JSON.stringify({ thinking: { type: effort === 'off' ? 'disabled' : 'enabled' } })
  }
  if (protocol === 'dashscope_thinking') {
    if (effort === 'off') return JSON.stringify({ enable_thinking: false })
    const b = budget || defaultBudgetMap[effort]
    return JSON.stringify(b ? { enable_thinking: true, thinking_budget: b } : { enable_thinking: true })
  }
  if (protocol === 'anthropic_thinking') {
    if (effort === 'off') return JSON.stringify({ thinking: { type: 'disabled' } })
    const b = Math.max(1024, budget || defaultBudgetMap[effort] || 4096)
    return JSON.stringify({ thinking: { type: 'enabled', budget_tokens: b } })
  }
  return '跟随模型默认'
})

function thinkingTagType(effort?: string): 'success' | 'warning' | 'danger' | 'info' | 'primary' {
  switch (effort) {
    case 'off':
      return 'info'
    case 'minimal':
    case 'low':
      return 'success'
    case 'medium':
      return 'primary'
    case 'high':
      return 'warning'
    case 'xhigh':
      return 'danger'
    default:
      return 'info'
  }
}

// ============================================================================
// 工具函数
// ============================================================================

function statusTagType(status: string): 'success' | 'danger' | 'info' {
  const map: Record<string, 'success' | 'danger' | 'info'> = {
    available: 'success',
    unavailable: 'danger',
    unknown: 'info',
  }
  return map[status] || 'info'
}

function statusLabel(status: string): string {
  const map: Record<string, string> = {
    available: '可用',
    unavailable: '不可用',
    unknown: '未知',
  }
  return map[status] || status
}

function maskApiKey(key: string): string {
  if (!key || key.length < 10) return key
  return key.slice(0, 6) + '****' + key.slice(-4)
}

// ============================================================================
// 数据获取
// ============================================================================

async function fetchHealthData() {
  try {
    healthData.value = await modelManagementApi.healthCheck()
  } catch (e: any) {
    console.error('获取健康数据失败', e)
  }
}

async function fetchModels() {
  try {
    const res = await modelManagementApi.getModels()
    models.value = res.items || []
  } catch (e: any) {
    ElMessage.error(e?.message ?? '获取模型列表失败')
  }
}

async function fetchApiConfigs() {
  try {
    const res = await modelManagementApi.getApiConfigs()
    apiConfigs.value = res.items || []
  } catch (e: any) {
    ElMessage.error(e?.message ?? '获取 API 配置失败')
  }
}

async function fetchTags() {
  try {
    const res = await modelManagementApi.getTags()
    tags.value = res.items || []
  } catch (e: any) {
    ElMessage.error(e?.message ?? '获取标签失败')
  }
}

// ============================================================================
// 模型操作
// ============================================================================

function handleModelApiConfigChange(configId?: number) {
  remoteModelIds.value = []
  if (configId == null) return
  const cfg = apiConfigMap.value.get(configId)
  if (cfg?.provider) {
    modelForm.value.provider = cfg.provider
    modelFormRef.value?.clearValidate('provider')
  }
}

async function handleFetchRemoteModels() {
  if (!modelForm.value.api_config_id) return
  fetchingRemoteModels.value = true
  try {
    const res = await modelManagementApi.fetchRemoteModels(modelForm.value.api_config_id)
    remoteModelIds.value = res.items || []
    if (remoteModelIds.value.length > 0) {
      ElMessage.success(`已拉取 ${remoteModelIds.value.length} 个远端模型，可在「模型 ID」下拉选择`)
    } else {
      ElMessage.warning('远端未返回可用模型列表')
    }
  } catch (e: any) {
    ElMessage.error(e?.message ?? '拉取远端模型失败')
  } finally {
    fetchingRemoteModels.value = false
  }
}

function handleRemoteModelSelect(modelId: string) {
  if (!modelForm.value.name && modelId) {
    modelForm.value.name = modelId
  }
}

function toggleModelTool(code: ModelToolCode) {
  const exists = modelForm.value.supported_tools.includes(code)
  setModelTool(code, !exists)
}

function setModelTool(code: ModelToolCode, enabled: boolean) {
  const list = [...modelForm.value.supported_tools]
  const idx = list.indexOf(code)
  if (enabled && idx === -1) {
    list.push(code)
  } else if (!enabled && idx !== -1) {
    list.splice(idx, 1)
  }
  modelForm.value.supported_tools = list
}

function showModelDialog(item?: ModelItem) {
  editorTab.value = 'basic'
  remoteModelIds.value = []
  if (item) {
    const customParamsObj = item.custom_params && Object.keys(item.custom_params).length > 0
      ? item.custom_params
      : null
    modelForm.value = {
      id: item.id,
      model_id: item.model_id,
      name: item.name,
      provider: resolveModelProvider(item),
      description: item.description || '',
      max_tokens: item.max_tokens ?? undefined,
      max_output_tokens: item.max_output_tokens ?? undefined,
      supports_streaming: item.supports_streaming,
      supports_thinking: item.supports_thinking,
      thinking_effort: (item.thinking_effort || 'auto') as ThinkingEffort,
      thinking_budget_tokens: item.thinking_budget_tokens ?? undefined,
      thinking_protocol: (item.thinking_protocol || 'auto') as ThinkingProtocol,
      supports_temperature: item.supports_temperature ?? true,
      timeout_seconds: item.timeout_seconds ?? undefined,
      use_max_completion_tokens: item.use_max_completion_tokens,
      input_price_per_1m: item.input_price_per_1m,
      output_price_per_1m: item.output_price_per_1m,
      api_config_id: item.api_config_id,
      supported_tools: [...(item.supported_tools || [])],
      custom_params_text: customParamsObj ? JSON.stringify(customParamsObj, null, 2) : '',
      tags: item.tags || [],
      sort_order: item.sort_order,
    }
  } else {
    modelForm.value = {
      id: null,
      model_id: '',
      name: '',
      provider: '',
      description: '',
      max_tokens: undefined,
      max_output_tokens: undefined,
      supports_streaming: true,
      supports_thinking: false,
      thinking_effort: 'auto',
      thinking_budget_tokens: undefined,
      thinking_protocol: 'auto',
      supports_temperature: true,
      timeout_seconds: undefined,
      use_max_completion_tokens: false,
      input_price_per_1m: 0,
      output_price_per_1m: 0,
      api_config_id: undefined,
      supported_tools: [],
      custom_params_text: '',
      tags: [],
      sort_order: 0,
    }
  }
  modelDialogVisible.value = true
}

function handleCloneModel(item: ModelItem) {
  showModelDialog(item)
  modelForm.value.id = null
  modelForm.value.name = `${item.name} (副本)`
  modelForm.value.model_id = `${item.model_id}`
}

async function handleSaveModel() {
  const valid = await modelFormRef.value?.validate().catch(() => false)
  if (!valid) {
    editorTab.value = 'basic'
    return
  }

  let parsedCustomParams: Record<string, any> = {}
  const rawJson = modelForm.value.custom_params_text.trim()
  if (rawJson) {
    try {
      const parsed = JSON.parse(rawJson)
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        editorTab.value = 'advanced'
        ElMessage.warning('自定义参数必须是 JSON 对象，例如 {"thinking": {"type": "enabled"}}')
        return
      }
      parsedCustomParams = parsed
    } catch {
      editorTab.value = 'advanced'
      ElMessage.warning('自定义参数 JSON 格式有误，请检查括号与引号')
      return
    }
  } else {
    parsedCustomParams = {}
  }

  try {
    if (modelForm.value.id) {
      await modelManagementApi.updateModel(modelForm.value.id, {
        model_id: modelForm.value.model_id.trim(),
        name: modelForm.value.name,
        provider: modelForm.value.provider,
        description: modelForm.value.description || null,
        max_tokens: modelForm.value.max_tokens ?? null,
        max_output_tokens: modelForm.value.max_output_tokens ?? null,
        supports_streaming: modelForm.value.supports_streaming,
        supports_thinking: modelForm.value.supports_thinking,
        thinking_effort: modelForm.value.thinking_effort,
        thinking_budget_tokens: modelForm.value.thinking_budget_tokens ?? null,
        thinking_protocol: modelForm.value.thinking_protocol,
        supports_temperature: modelForm.value.supports_temperature,
        timeout_seconds: modelForm.value.timeout_seconds ?? null,
        use_max_completion_tokens: modelForm.value.use_max_completion_tokens,
        input_price_per_1m: modelForm.value.input_price_per_1m,
        output_price_per_1m: modelForm.value.output_price_per_1m,
        api_config_id: modelForm.value.api_config_id ?? null,
        supported_tools: [...modelForm.value.supported_tools],
        custom_params: parsedCustomParams,
        tags: modelForm.value.tags,
        sort_order: modelForm.value.sort_order,
      })
      ElMessage.success('更新成功')
    } else {
      await modelManagementApi.createModel({
        model_id: modelForm.value.model_id.trim(),
        name: modelForm.value.name,
        provider: modelForm.value.provider,
        description: modelForm.value.description || undefined,
        max_tokens: modelForm.value.max_tokens ?? undefined,
        max_output_tokens: modelForm.value.max_output_tokens ?? undefined,
        supports_streaming: modelForm.value.supports_streaming,
        supports_thinking: modelForm.value.supports_thinking,
        thinking_effort: modelForm.value.thinking_effort,
        thinking_budget_tokens: modelForm.value.thinking_budget_tokens ?? undefined,
        thinking_protocol: modelForm.value.thinking_protocol,
        supports_temperature: modelForm.value.supports_temperature,
        timeout_seconds: modelForm.value.timeout_seconds ?? undefined,
        use_max_completion_tokens: modelForm.value.use_max_completion_tokens,
        input_price_per_1m: modelForm.value.input_price_per_1m,
        output_price_per_1m: modelForm.value.output_price_per_1m,
        api_config_id: modelForm.value.api_config_id,
        supported_tools: [...modelForm.value.supported_tools],
        custom_params: Object.keys(parsedCustomParams).length ? parsedCustomParams : undefined,
        tags: modelForm.value.tags,
        sort_order: modelForm.value.sort_order,
      })
      ElMessage.success('创建成功')
    }
    modelDialogVisible.value = false
    fetchModels()
    fetchHealthData()
  } catch (e: any) {
    ElMessage.error(e?.message ?? '保存失败')
  }
}

async function handleSetDefaultModel(item: ModelItem) {
  try {
    await modelManagementApi.setDefaultModel(item.id)
    ElMessage.success('已设为默认模型（重启后端后对启动期 Agent 生效）')
    fetchModels()
  } catch (e: any) {
    ElMessage.error(e?.message ?? '设置失败')
  }
}

async function handleToggleModel(item: ModelItem) {
  try {
    await modelManagementApi.updateModel(item.id, { is_active: item.is_active })
    ElMessage.success(item.is_active ? '已启用' : '已停用')
    fetchHealthData()
  } catch (e: any) {
    item.is_active = !item.is_active
    ElMessage.error(e?.message ?? '操作失败')
  }
}

async function handleDeleteModel(item: ModelItem) {
  try {
    await ElMessageBox.confirm(`确定删除模型「${item.name}」吗？`, '删除确认', { type: 'warning' })
    await modelManagementApi.deleteModel(item.id)
    ElMessage.success('删除成功')
    fetchModels()
    fetchHealthData()
  } catch {
    // cancelled
  }
}

async function handleTestModel(item: ModelItem) {
  try {
    ElMessage.info(`正在测试模型「${item.name}」...`)
    const res = await modelManagementApi.testModels({ model_ids: [item.id] })
    const result = res.results[0]
    if (result.status === 'available') {
      ElMessage.success(`模型可用，延迟 ${result.latency_ms}ms`)
    } else {
      ElMessage.error(`模型不可用: ${result.error}`)
    }
    fetchModels()
    fetchHealthData()
  } catch (e: any) {
    ElMessage.error(e?.message ?? '测试失败')
  }
}

async function handleTestAllModels() {
  testingAll.value = true
  try {
    ElMessage.info('正在测试所有模型...')
    const res = await modelManagementApi.testModels({})
    ElMessage.success(`测试完成：${res.available} 可用，${res.unavailable} 不可用`)
    fetchModels()
    fetchHealthData()
  } catch (e: any) {
    ElMessage.error(e?.message ?? '测试失败')
  } finally {
    testingAll.value = false
  }
}

// ============================================================================
// API 配置操作
// ============================================================================

function showApiConfigDialog(item?: ApiConfigItem) {
  if (item) {
    const headersObj = item.extra_headers && Object.keys(item.extra_headers).length > 0 ? item.extra_headers : null
    const paramsObj = item.extra_params && Object.keys(item.extra_params).length > 0 ? item.extra_params : null
    apiConfigForm.value = {
      id: item.id,
      name: item.name,
      provider: item.provider,
      api_type: item.api_type,
      api_key: '',
      api_url: item.api_url || '',
      description: item.description || '',
      extra_headers_text: headersObj ? JSON.stringify(headersObj, null, 2) : '',
      extra_params_text: paramsObj ? JSON.stringify(paramsObj, null, 2) : '',
      is_default: item.is_default,
    }
  } else {
    apiConfigForm.value = {
      id: null,
      name: '',
      provider: '',
      api_type: 'openai',
      api_key: '',
      api_url: '',
      description: '',
      extra_headers_text: '',
      extra_params_text: '',
      is_default: false,
    }
  }
  apiConfigDialogVisible.value = true
}

function parseOptionalJsonObject(raw: string, label: string): Record<string, any> | null | false {
  const trimmed = raw.trim()
  if (!trimmed) return null
  try {
    const parsed = JSON.parse(trimmed)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      ElMessage.warning(`${label} 必须是 JSON 对象`)
      return false
    }
    return parsed
  } catch {
    ElMessage.warning(`${label} JSON 格式有误，请检查括号与引号`)
    return false
  }
}

async function handleSaveApiConfig() {
  const valid = await apiConfigFormRef.value?.validate().catch(() => false)
  if (!valid) return

  const parsedHeaders = parseOptionalJsonObject(apiConfigForm.value.extra_headers_text, '额外请求头')
  if (parsedHeaders === false) return
  const parsedParams = parseOptionalJsonObject(apiConfigForm.value.extra_params_text, '额外请求参数')
  if (parsedParams === false) return

  try {
    if (apiConfigForm.value.id) {
      const updateData: Record<string, any> = {
        name: apiConfigForm.value.name,
        provider: apiConfigForm.value.provider,
        api_type: apiConfigForm.value.api_type,
        api_url: apiConfigForm.value.api_url || null,
        description: apiConfigForm.value.description || null,
        extra_headers: parsedHeaders,
        extra_params: parsedParams,
        is_default: apiConfigForm.value.is_default,
      }
      if (apiConfigForm.value.api_key) {
        updateData.api_key = apiConfigForm.value.api_key
      }
      await modelManagementApi.updateApiConfig(apiConfigForm.value.id, updateData)
      ElMessage.success('更新成功')
    } else {
      await modelManagementApi.createApiConfig({
        name: apiConfigForm.value.name,
        provider: apiConfigForm.value.provider,
        api_type: apiConfigForm.value.api_type,
        api_key: apiConfigForm.value.api_key,
        api_url: apiConfigForm.value.api_url || undefined,
        description: apiConfigForm.value.description || undefined,
        extra_headers: parsedHeaders ?? undefined,
        extra_params: parsedParams ?? undefined,
        is_default: apiConfigForm.value.is_default,
      })
      ElMessage.success('创建成功')
    }
    apiConfigDialogVisible.value = false
    await Promise.all([fetchApiConfigs(), fetchModels(), fetchHealthData()])
  } catch (e: any) {
    ElMessage.error(e?.message ?? '保存失败')
  }
}

async function handleToggleApiConfig(item: ApiConfigItem) {
  try {
    await modelManagementApi.updateApiConfig(item.id, { is_active: item.is_active })
    ElMessage.success(item.is_active ? '已启用' : '已停用')
  } catch (e: any) {
    item.is_active = !item.is_active
    ElMessage.error(e?.message ?? '操作失败')
  }
}

async function handleSetDefaultConfig(item: ApiConfigItem) {
  try {
    await modelManagementApi.setDefaultApiConfig(item.id)
    ElMessage.success('设置成功')
    fetchApiConfigs()
  } catch (e: any) {
    ElMessage.error(e?.message ?? '设置失败')
  }
}

async function handleDeleteApiConfig(item: ApiConfigItem) {
  try {
    await ElMessageBox.confirm(`确定删除配置「${item.name}」吗？`, '删除确认', { type: 'warning' })
    await modelManagementApi.deleteApiConfig(item.id)
    ElMessage.success('删除成功')
    fetchApiConfigs()
    fetchHealthData()
  } catch {
    // cancelled
  }
}

// ============================================================================
// 标签操作
// ============================================================================

function showTagDialog(item?: TagItem) {
  if (item) {
    tagForm.value = {
      id: item.id,
      name: item.name,
      color: item.color || '#409EFF',
      description: item.description || '',
      sort_order: item.sort_order,
    }
  } else {
    tagForm.value = {
      id: null,
      name: '',
      color: '#409EFF',
      description: '',
      sort_order: 0,
    }
  }
  tagDialogVisible.value = true
}

async function handleSaveTag() {
  const valid = await tagFormRef.value?.validate().catch(() => false)
  if (!valid) return

  try {
    if (tagForm.value.id) {
      await modelManagementApi.updateTag(tagForm.value.id, {
        name: tagForm.value.name,
        color: tagForm.value.color,
        description: tagForm.value.description,
        sort_order: tagForm.value.sort_order,
      })
      ElMessage.success('更新成功')
    } else {
      await modelManagementApi.createTag({
        name: tagForm.value.name,
        color: tagForm.value.color,
        description: tagForm.value.description,
        sort_order: tagForm.value.sort_order,
      })
      ElMessage.success('创建成功')
    }
    tagDialogVisible.value = false
    fetchTags()
  } catch (e: any) {
    ElMessage.error(e?.message ?? '保存失败')
  }
}

async function handleToggleTag(item: TagItem) {
  try {
    await modelManagementApi.updateTag(item.id, { is_active: item.is_active })
    ElMessage.success(item.is_active ? '已启用' : '已停用')
  } catch (e: any) {
    item.is_active = !item.is_active
    ElMessage.error(e?.message ?? '操作失败')
  }
}

async function handleDeleteTag(item: TagItem) {
  try {
    await ElMessageBox.confirm(`确定删除标签「${item.name}」吗？`, '删除确认', { type: 'warning' })
    await modelManagementApi.deleteTag(item.id)
    ElMessage.success('删除成功')
    fetchTags()
  } catch {
    // cancelled
  }
}

// ============================================================================
// Tab 切换加载
// ============================================================================

watch(activeTab, (tab) => {
  if (tab === 'models') {
    fetchModels()
  } else if (tab === 'api-configs') {
    fetchApiConfigs()
  } else if (tab === 'tags') {
    fetchTags()
  }
})

// ============================================================================
// 初始化
// ============================================================================

onMounted(async () => {
  await Promise.all([fetchHealthData(), fetchModels(), fetchApiConfigs(), fetchTags()])
})
</script>

<style scoped>
.model-management-page {
  max-width: 1400px;
}

.page-card {
  background: var(--color-bg-card);
  
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-card);
  padding: var(--spacing-lg);
  border: 1px solid var(--color-border);
}

/* 健康状态区域 */
.health-overview {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: var(--spacing-md);
  margin-bottom: var(--spacing-lg);
}

.health-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: var(--spacing-md);
  display: flex;
  align-items: center;
  gap: 14px;
}

.health-icon {
  width: 48px;
  height: 48px;
  border-radius: var(--radius-md);
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all var(--transition-normal);
}

.health-icon.healthy {
  background: rgba(34, 197, 94, 0.15);
  color: #22c55e;
}

.health-icon.unhealthy {
  background: rgba(239, 68, 68, 0.15);
  color: #ef4444;
}

.health-icon.unknown {
  background: rgba(148, 163, 184, 0.15);
  color: #94a3b8;
}

.health-info {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.health-label {
  font-size: var(--font-size-caption);
  color: var(--color-text-muted);
}

.health-value {
  font-size: 18px;
  font-weight: 600;
}

.health-value.healthy {
  color: #22c55e;
}

.health-value.unhealthy {
  color: #ef4444;
}

.health-value.unknown {
  color: #94a3b8;
}

.stat-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: var(--spacing-md);
  display: flex;
  align-items: center;
  gap: 14px;
}

.stat-icon {
  width: 42px;
  height: 42px;
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--sc) 15%, transparent);
  color: var(--sc);
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.stat-body {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.stat-label {
  font-size: var(--font-size-caption);
  color: var(--color-text-muted);
}

.stat-value {
  font-size: 20px;
  font-weight: 700;
  color: var(--color-text-primary);
}

/* Tab 内容 */
.tab-content {
  min-height: 400px;
}

/* 工具栏 */
.toolbar {
  margin-bottom: var(--spacing-md);
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.toolbar-left {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
}

.toolbar-right {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
}

/* 表格 */
.data-table {
  width: 100%;
}

/* 模型名称单元格 */
.model-name-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.model-name {
  font-weight: 500;
  color: var(--color-text-primary);
}

.model-id {
  font-size: 12px;
  color: var(--color-text-muted);
  font-family: 'Monaco', 'Menlo', monospace;
}

/* 标签 */
.model-tag {
  margin-right: 4px;
  margin-bottom: 2px;
}

.more-tags {
  font-size: 12px;
  color: var(--color-text-muted);
}

/* 价格单元格 */
.price-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  color: var(--color-text-secondary);
}

/* API Key 显示 */
.api-key-masked {
  font-family: 'Monaco', 'Menlo', monospace;
  font-size: 12px;
  color: var(--color-text-secondary);
}

.api-url {
  font-size: 12px;
  color: var(--color-text-muted);
  word-break: break-all;
}

/* 默认图标 */
.default-icon {
  color: #22c55e;
  font-size: 18px;
}

/* 颜色预览 */
.color-preview {
  width: 24px;
  height: 24px;
  border-radius: 4px;
  border: 1px solid var(--color-border);
}


/* 模型编辑弹窗：顶部标签避免数字输入控件被标签挤压 */
:global(.model-editor-dialog) {
  max-width: calc(100vw - 32px);
}
:global(.model-editor-dialog .el-dialog__body) {
  max-height: min(70vh, 680px);
  overflow-y: auto;
}
:global(.model-editor-form .el-form-item) { margin-bottom: 18px; }
:global(.model-editor-form .el-form-item__label) {
  height: auto;
  padding: 0 0 7px;
  line-height: 1.3;
}
:global(.model-editor-form .el-input-number),
:global(.model-editor-form .el-select) { width: 100%; }
:global(.model-editor-form .el-input-number .el-input__wrapper),
:global(.model-editor-form .el-input__wrapper),
:global(.model-editor-form .el-select__wrapper) { min-height: 38px; }
:global(.model-editor-form .capability-row) {
  margin-top: 2px;
  padding: 12px 8px 0;
  background: #f8fafc;
  border: 1px solid var(--color-border);
  border-radius: 9px;
}
:global(.model-editor-form .capability-row .el-form-item) { margin-bottom: 12px; }
:global(.model-editor-form .capability-row .el-form-item__content) { min-height: 24px; }

.tool-badges {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}

.tool-tag {
  margin: 0;
}

.muted {
  font-size: 12px;
  color: var(--color-text-muted);
}

:global(.model-editor-form .tool-capability-section) {
  margin: 16px 0 18px;
  padding: 14px 16px;
  background: #f8fafc;
  border: 1px solid var(--color-border);
  border-radius: 10px;
}

:global(.model-editor-form .tool-section-head) {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

:global(.model-editor-form .tool-section-title) {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--color-text-primary);
}

:global(.model-editor-form .tool-section-desc) {
  margin-top: 2px;
  font-size: 12px;
  color: var(--color-text-muted);
  line-height: 1.45;
}

:global(.model-editor-form .tool-selected-count) {
  flex-shrink: 0;
  font-size: 12px;
  font-weight: 600;
  color: var(--color-primary);
  background: var(--color-primary-ghost);
  border: 1px solid #dbeafe;
  padding: 2px 8px;
  border-radius: 999px;
}

:global(.model-editor-form .tool-grid) {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

:global(.model-editor-form .tool-card) {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #ffffff;
  border: 1px solid var(--color-border);
  cursor: pointer;
  transition: border-color 140ms ease, background 140ms ease;
}

:global(.model-editor-form .tool-card:hover) {
  border-color: #93c5fd;
}

:global(.model-editor-form .tool-card.active) {
  border-color: var(--color-primary);
  background: #eff6ff;
}

:global(.model-editor-form .tool-card-copy) {
  min-width: 0;
  flex: 1;
}

:global(.model-editor-form .tool-card-title) {
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-primary);
  line-height: 1.35;
}

:global(.model-editor-form .tool-card-desc) {
  margin-top: 3px;
  font-size: 11.5px;
  color: var(--color-text-muted);
  line-height: 1.4;
}

:global(.model-editor-form .web-tool-preview) {
  margin-top: 12px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #ffffff;
  border: 1px dashed #93c5fd;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

:global(.model-editor-form .preview-badge) {
  font-size: 11px;
  font-weight: 600;
  color: var(--color-primary);
  background: var(--color-primary-ghost);
  padding: 2px 6px;
  border-radius: 4px;
}

:global(.model-editor-form .preview-code) {
  font-size: 12px;
  color: var(--color-text-secondary);
  font-family: 'Monaco', 'Menlo', monospace;
  word-break: break-all;
}

:global(.model-editor-form .custom-params-item) {
  margin-bottom: 4px;
}

:global(.model-editor-form .editor-tabs .el-tabs__header) {
  margin-bottom: 16px;
}

:global(.model-editor-form .api-config-row) {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
}

:global(.model-editor-form .thinking-section),
:global(.model-editor-form .runtime-section) {
  padding: 14px 16px;
  background: #f8fafc;
  border: 1px solid var(--color-border);
  border-radius: 10px;
  margin-bottom: 14px;
}

:global(.model-editor-form .effort-radio-group) {
  display: flex;
  flex-wrap: wrap;
}

:global(.model-editor-form .field-hint) {
  margin-top: 6px;
  font-size: 12px;
  color: var(--color-text-muted);
  line-height: 1.45;
}

:global(.model-editor-form .field-hint code) {
  font-family: 'Monaco', 'Menlo', monospace;
  font-size: 11.5px;
  padding: 1px 5px;
  border-radius: 4px;
  background: #e2e8f0;
  color: var(--color-text-primary);
}

:global(.model-editor-form .thinking-disabled-tip) {
  font-size: 12.5px;
  color: var(--color-text-muted);
  line-height: 1.5;
  padding: 4px 0 2px;
}

:global(.model-editor-form .switch-with-hint) {
  display: flex;
  align-items: center;
  gap: 10px;
}

@media (max-width: 640px) {
  :global(.model-editor-form .tool-grid) {
    grid-template-columns: 1fr;
  }
}
/* 响应式 */
@media (max-width: 1200px) {
  .health-overview {
    grid-template-columns: repeat(2, 1fr);
  }
}

@media (max-width: 768px) {
  .health-overview {
    grid-template-columns: 1fr;
  }

  .toolbar {
    flex-direction: column;
    align-items: flex-start;
    gap: var(--spacing-sm);
  }
}
</style>


