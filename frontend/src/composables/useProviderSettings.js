import { computed, reactive, ref } from "vue";
import { useAppStore } from "../stores/app.js";
import { confirmDialog, notify, promptDialog } from "../lib/ui.js";
import {
  DEFAULT_CONFIG, deleteProvider, getActiveProvider, getProviders,
  listAvailableModels, saveProvider, setActiveProvider,
} from "../lib/api.js";

export function useProviderSettings(form, restoreForm) {
  const store = useAppStore();
  const errors = reactive({ api_base: "", api_key: "", model: "", temperature: "" });

  function validateField(field) {
    const v = String(form[field] || "").trim();
    if (field === "api_base") {
      if (!v) { errors.api_base = "请填写 API Base 地址"; return false; }
      try {
        const u = new URL(v);
        if (!["http:", "https:"].includes(u.protocol)) { errors.api_base = "仅支持 http/https 协议"; return false; }
      } catch {
        errors.api_base = "URL 格式不正确"; return false;
      }
      errors.api_base = "";
      return true;
    }
    if (field === "api_key" && !v) { errors.api_key = "请填写 API Key"; return false; }
    if (field === "model" && !v) { errors.model = "请选择或填写模型名称"; return false; }
    if (field === "temperature") {
      if (v === "") { errors.temperature = ""; return true; }
      const num = Number(v);
      if (!Number.isFinite(num)) { errors.temperature = "Temperature 必须是数字"; return false; }
      if (num < 0 || num > 2) { errors.temperature = "Temperature 取值范围为 0–2"; return false; }
      errors.temperature = "";
      return true;
    }
    errors[field] = "";
    return true;
  }

  // "测试连接" 仅验证当前配置与 LLM 服务的连通性，不会替换模型下拉，避免
  // 把已选好的模型被一次成功的连通性测试覆盖掉。
  const testing = ref(false);
  async function onTestConnection() {
    if (!validateField("api_base") || !validateField("api_key")) {
      notify("请先填写 API Base 与 API Key", "error");
      return;
    }
    testing.value = true;
    try {
      const res = await listAvailableModels(form.api_base, form.api_key);
      notify(`连接成功：检测到 ${res.models.length} 个可用模型`, "success");
    } catch (err) {
      notify("连接失败：" + (err.message || "未知错误"), "error");
    } finally {
      testing.value = false;
    }
  }

  const availableModels = ref([]);
  const fetchingModels = ref(false);
  let fetchModelsSeq = 0;
  const providers = ref([]);
  const activeProviderId = ref("");
  const modelOptions = computed(() => {
    if (!availableModels.value.length) return [];
    const opts = [...availableModels.value];
    if (form.model && !opts.includes(form.model)) opts.unshift(form.model);
    return opts;
  });
  const manualModelEntry = ref(false);

  function onModelSelectChange() {
    if (form.model === "__custom__") {
      form.model = "";
      manualModelEntry.value = true;
    }
  }

  async function onFetchModels(silent = false) {
    const seq = ++fetchModelsSeq;
    const { api_base: base, api_key: key } = form;
    if (silent && (!base || !key)) {
      fetchingModels.value = false;
      return;
    }
    const isCurrent = () => seq === fetchModelsSeq && base === form.api_base && key === form.api_key;
    fetchingModels.value = true;
    try {
      const res = await listAvailableModels(base, key);
      if (!isCurrent()) return;
      availableModels.value = res.models;
      if (!silent) notify(`已获取 ${res.models.length} 个可用模型`, "success");
    } catch (err) {
      if (isCurrent() && !silent) notify(err.message, "error");
    } finally {
      if (seq === fetchModelsSeq) fetchingModels.value = false;
    }
  }

  function applyProvider(provider) {
    activeProviderId.value = provider?.id || "";
    if (provider) {
      form.api_base = provider.api_base || "";
      form.api_key = provider.api_key || "";
      form.model = provider.model || "";
      form.temperature = String(provider.temperature ?? "");
      form.model_modality = provider.model_modality || "auto";
    }
    availableModels.value = [];
    manualModelEntry.value = false;
    onFetchModels(true);
  }

  function loadProviders() {
    providers.value = getProviders();
    if (providers.value.length === 0) {
      const provider = saveProvider({
        id: "",
        name: "默认",
        api_base: DEFAULT_CONFIG.api_base,
        api_key: "",
        model: DEFAULT_CONFIG.model,
        temperature: DEFAULT_CONFIG.temperature,
      });
      setActiveProvider(provider.id);
      providers.value = getProviders();
    }
    applyProvider(getActiveProvider());
  }

  async function onSwitchProvider() {
    const provider = providers.value.find((p) => p.id === activeProviderId.value);
    if (!provider) return;
    setActiveProvider(provider.id);
    store.configVersion += 1;
    await restoreForm(() => applyProvider(provider));
  }

  async function onAddProvider() {
    const name = await promptDialog({
      title: "新建 Provider",
      message: "请输入新 provider 名称：",
      placeholder: "例如：deepseek-prod",
      okText: "创建",
    });
    if (!name || !name.trim()) return;
    const provider = saveProvider({
      id: "",
      name: name.trim(),
      api_base: DEFAULT_CONFIG.api_base,
      api_key: "",
      model: DEFAULT_CONFIG.model,
      temperature: DEFAULT_CONFIG.temperature,
      model_modality: DEFAULT_CONFIG.model_modality || "auto",
    });
    providers.value = getProviders();
    activeProviderId.value = provider.id;
    await onSwitchProvider();
  }

  async function onDeleteProvider() {
    const provider = providers.value.find((p) => p.id === activeProviderId.value);
    if (!provider) return;
    if (providers.value.length <= 1) {
      notify("至少保留一个 provider", "error");
      return;
    }
    const confirmed = await confirmDialog({
      title: "删除 Provider",
      message: `将删除 Provider「${provider.name}」及其 API Key 等配置，此操作不可撤销。`,
      okText: "删除",
    });
    if (!confirmed) return;
    deleteProvider(provider.id);
    store.configVersion += 1;
    await restoreForm(loadProviders);
    notify(`Provider「${provider.name}」已删除`, "success");
  }

  function saveActiveProvider() {
    const active = getActiveProvider();
    if (active) {
      const missing = ["api_base", "api_key", "model"].filter((f) => !String(form[f] || "").trim());
      if (missing.length) {
        notify(`模型服务信息不完整：${missing.map((m) => ({ api_base: "API Base", api_key: "API Key", model: "模型" }[m])).join("、")} 未填写，但已保存其它设置`, "warning");
      }
      // 保存本身不再被拦截（见 81e34a5），但越界的 temperature 也不能就这么
      // 存下去：后端 schema 限定 0–2，存进去的 5 会让之后每次解析都 422。
      // 和非数字一样回退到默认值，字段旁的标红提示负责告诉用户为什么。
      const temp = parseFloat(form.temperature);
      const tempInRange = Number.isFinite(temp) && temp >= 0 && temp <= 2;
      const saved = saveProvider({
        ...active,
        api_base: form.api_base,
        api_key: form.api_key,
        model: form.model,
        temperature: tempInRange ? temp : DEFAULT_CONFIG.temperature,
        model_modality: form.model_modality || "auto",
      });
      providers.value = providers.value.map((provider) => provider.id === saved.id ? saved : provider);
    }
  }

  return {
    errors, validateField, testing, onTestConnection,
    fetchingModels, modelOptions, manualModelEntry, onModelSelectChange, onFetchModels,
    providers, activeProviderId, onSwitchProvider, onAddProvider, onDeleteProvider,
    loadProviders, saveActiveProvider,
  };
}
