export type Environment = "personal" | "memory" | "map";
export type MemoryKind = "semantic" | "episodic" | "project" | "behavioral";
export type Account = {
  id: string;
  name: string;
  login: string;
  memory_enabled: number;
};
export type Provider = {
  model: string;
  host: string;
  location: string;
  local: boolean;
  disclosure: string;
};
export type Context = {
  id: string;
  content: string;
  source: string;
  kind?: string;
  project?: string;
  active?: number;
  confirmed?: number;
};
export type Memory = Context & {
  kind: MemoryKind;
  active: number;
  confirmed: number;
  confidence: number;
  conflict: string | null;
  created: number;
  updated: number;
  project: string;
};
export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  context: Context[];
  created?: number;
  model?: string;
  attachments?: Attachment[];
};
export type Conversation = {
  id: string;
  title: string;
  updated: number;
  messages?: Message[];
};
export type Attachment = { id: string; name: string; mime: string };
export const kindNames: Record<MemoryKind, string> = {
  semantic: "Knowledge",
  episodic: "Experiences",
  project: "Projects",
  behavioral: "Preferences",
};
