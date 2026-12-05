export type ProviderId =
  | "openai"
  | "anthropic"
  | "gemini"
  | "groq"
  | "openrouter"
  | "mistral"
  | "deepseek"
  | "xai"
  | "ollama"
  | "lmstudio"
  | "custom";

export type ProviderKind = "cloud" | "local" | "custom";

export interface ProviderSpec {
  id: ProviderId;
  label: string;
  blurb: string;
  recipient: string;
  kind: ProviderKind;
  helpUrl: string;
  helpLabel: string;
  keyPlaceholder: string;
  defaultBaseUrl: string;
}

export const PROVIDERS: readonly ProviderSpec[] = [
  {
    id: "openai",
    label: "OpenAI",
    blurb: "GPT models",
    recipient: "OpenAI",
    kind: "cloud",
    helpUrl: "https://platform.openai.com/api-keys",
    helpLabel: "Get an OpenAI key",
    keyPlaceholder: "sk-…",
    defaultBaseUrl: "",
  },
  {
    id: "anthropic",
    label: "Anthropic",
    blurb: "Claude models",
    recipient: "Anthropic",
    kind: "cloud",
    helpUrl: "https://console.anthropic.com/settings/keys",
    helpLabel: "Get an Anthropic key",
    keyPlaceholder: "sk-ant-…",
    defaultBaseUrl: "",
  },
  {
    id: "gemini",
    label: "Gemini",
    blurb: "Gemini models",
    recipient: "Google",
    kind: "cloud",
    helpUrl: "https://aistudio.google.com/apikey",
    helpLabel: "Get a Gemini key",
    keyPlaceholder: "AIza…",
    defaultBaseUrl: "",
  },
  {
    id: "groq",
    label: "Groq",
    blurb: "Open models, very fast",
    recipient: "Groq",
    kind: "cloud",
    helpUrl: "https://console.groq.com/keys",
    helpLabel: "Get a Groq key",
    keyPlaceholder: "gsk_…",
    defaultBaseUrl: "",
  },
  {
    id: "openrouter",
    label: "OpenRouter",
    blurb: "Many providers, one key",
    recipient: "OpenRouter and the model's maker",
    kind: "cloud",
    helpUrl: "https://openrouter.ai/keys",
    helpLabel: "Get an OpenRouter key",
    keyPlaceholder: "sk-or-…",
    defaultBaseUrl: "",
  },
  {
    id: "mistral",
    label: "Mistral",
    blurb: "Mistral models",
    recipient: "Mistral",
    kind: "cloud",
    helpUrl: "https://console.mistral.ai/api-keys",
    helpLabel: "Get a Mistral key",
    keyPlaceholder: "Mistral API key",
    defaultBaseUrl: "",
  },
  {
    id: "deepseek",
    label: "DeepSeek",
    blurb: "DeepSeek models",
    recipient: "DeepSeek",
    kind: "cloud",
    helpUrl: "https://platform.deepseek.com/api_keys",
    helpLabel: "Get a DeepSeek key",
    keyPlaceholder: "sk-…",
    defaultBaseUrl: "",
  },
  {
    id: "xai",
    label: "xAI",
    blurb: "Grok models",
    recipient: "xAI",
    kind: "cloud",
    helpUrl: "https://console.x.ai",
    helpLabel: "Get an xAI key",
    keyPlaceholder: "xai-…",
    defaultBaseUrl: "",
  },
  {
    id: "ollama",
    label: "Ollama",
    blurb: "On this computer",
    recipient: "",
    kind: "local",
    helpUrl: "https://ollama.com/download",
    helpLabel: "Download Ollama",
    keyPlaceholder: "",
    defaultBaseUrl: "http://localhost:11434/v1",
  },
  {
    id: "lmstudio",
    label: "LM Studio",
    blurb: "On this computer",
    recipient: "",
    kind: "local",
    helpUrl: "https://lmstudio.ai",
    helpLabel: "Download LM Studio",
    keyPlaceholder: "",
    defaultBaseUrl: "http://localhost:1234/v1",
  },
  {
    id: "custom",
    label: "Custom",
    blurb: "Any OpenAI-compatible server",
    recipient: "",
    kind: "custom",
    helpUrl: "",
    helpLabel: "",
    keyPlaceholder: "Optional",
    defaultBaseUrl: "",
  },
];

export function providerSpec(id: ProviderId): ProviderSpec {
  return PROVIDERS.find((p) => p.id === id) ?? PROVIDERS[0];
}

export function isProviderId(value: string): value is ProviderId {
  return PROVIDERS.some((p) => p.id === value);
}

export function secretName(id: ProviderId): string {
  return `${id}_api_key`;
}
