"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, unwrap, type Schemas } from "@/lib/api/client";

export type Employee = Schemas["EmployeeOut"];
export type EmployeeSummary = Schemas["EmployeeSummary"];
export type EmployeeStatus = Schemas["EmployeeStatus"];
/** As the API returns it: persona, skills, rules and llm are always present. */
export type EmployeeConfig = Required<Schemas["EmployeeConfig"]>;
export type Persona = Schemas["Persona"];
export type Rules = Schemas["Rules"];
export type LLMSettings = Schemas["LLMSettings"];
/** The API fills every default, so treat its configs as complete. */
export const fullConfig = (c: Schemas["EmployeeConfig"]) => c as EmployeeConfig;
export type Skill = EmployeeConfig["skills"][number];
export type SkillType = Skill["type"];
export type SkillOf<T extends SkillType> = Extract<Skill, { type: T }>;
export type RoleTemplate = Schemas["RoleTemplateOut"];
export type BusinessProfile = Schemas["BusinessProfile"];
export type Conversation = Schemas["ConversationOut"];
export type ConversationDetail = Schemas["ConversationDetail"];
export type Turn = Schemas["TurnOut"];

// ---- catalog ------------------------------------------------------------------------
export const SKILL_TYPES: SkillType[] = ["knowledge", "booking", "take_message", "transfer", "lead_capture"];

export const SKILL_META: Record<SkillType, { label: string; description: string }> = {
  knowledge: {
    label: "Answer questions",
    description: "Answers from the business profile: hours, services, prices, policies and FAQs.",
  },
  booking: {
    label: "Book appointments",
    description: "Checks real availability, books, finds and cancels appointments.",
  },
  take_message: {
    label: "Take messages",
    description: "Writes down who called, their number and what they need, flagging urgent ones.",
  },
  transfer: {
    label: "Transfer calls",
    description: "Hands the caller to a person when your conditions are met.",
  },
  lead_capture: {
    label: "Capture leads",
    description: "Qualifies new customers and saves their details for follow-up.",
  },
};

export const LEAD_FIELDS: Record<string, string> = {
  name: "Full name",
  phone: "Callback number",
  email: "Email address",
  need: "What they need",
  timeframe: "When they need it",
  budget: "Budget",
  address: "Service address",
  how_heard: "How they heard about us",
};

export const TONES = ["warm", "professional", "upbeat", "calm"] as const;
export const LANGUAGES = [
  { value: "en-US", label: "English (US)" },
  { value: "en-GB", label: "English (UK)" },
];
export const AFTER_HOURS = [
  { value: "answer_normally", label: "Answer normally" },
  { value: "take_message", label: "Take a message" },
  { value: "transfer", label: "Transfer to a person" },
];
export const PROVIDERS = [
  { value: "anthropic", label: "Claude (Anthropic)" },
  { value: "openai", label: "OpenAI" },
  { value: "gemini", label: "Gemini" },
  { value: "openrouter", label: "OpenRouter" },
  { value: "grok", label: "Grok" },
];

export const STATUS_LABEL: Record<EmployeeStatus, string> = { draft: "Draft", live: "Live", paused: "Paused" };
export const STATUS_VARIANT = { draft: "outline", live: "success", paused: "warning" } as const;

export function defaultSkill(type: SkillType): Skill {
  switch (type) {
    case "booking":
      return { type, services: [], allow_reschedule: true, allow_cancel: true };
    case "take_message":
      return { type, urgent_keywords: [] };
    case "transfer":
      return { type, targets: [], when: ["the caller asks for a person"], press_zero: null, ring_seconds: 25 };
    case "lead_capture":
      return { type, fields: ["name", "phone", "need"] };
    case "knowledge":
      return { type, sources: [] };
  }
}

export function getSkill<T extends SkillType>(cfg: EmployeeConfig, type: T): SkillOf<T> | undefined {
  return cfg.skills.find((s): s is SkillOf<T> => s.type === type);
}

export function setSkill(cfg: EmployeeConfig, type: SkillType, skill: Skill | null): EmployeeConfig {
  const rest = cfg.skills.filter((s) => s.type !== type);
  const skills = skill ? [...rest, skill] : rest;
  skills.sort((a, b) => SKILL_TYPES.indexOf(a.type) - SKILL_TYPES.indexOf(b.type));
  return { ...cfg, skills };
}

export const sameConfig = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

// ---- queries ------------------------------------------------------------------------
export const ekeys = {
  roles: ["catalog", "roles"] as const,
  voices: ["catalog", "voices"] as const,
  presets: ["catalog", "presets"] as const,
  employees: (slug: string) => ["ws", slug, "employees"] as const,
  employee: (slug: string, id: string) => ["ws", slug, "employees", id] as const,
  preview: (slug: string, id: string) => ["ws", slug, "employees", id, "preview"] as const,
  versions: (slug: string, id: string) => ["ws", slug, "employees", id, "versions"] as const,
  version: (slug: string, id: string, v: number) => ["ws", slug, "employees", id, "versions", v] as const,
  profile: (slug: string) => ["ws", slug, "profile"] as const,
  conversations: (slug: string, employeeId?: string) =>
    ["ws", slug, "conversations", employeeId ?? "all"] as const,
  conversation: (slug: string, id: string) => ["ws", slug, "conversation", id] as const,
  appointments: (slug: string) => ["ws", slug, "appointments"] as const,
  messages: (slug: string) => ["ws", slug, "messages"] as const,
};

const forever = { staleTime: Infinity, gcTime: Infinity };

export const useRoles = () =>
  useQuery({ queryKey: ekeys.roles, queryFn: () => unwrap(api.GET("/api/roles")), ...forever });
export const useVoices = () =>
  useQuery({ queryKey: ekeys.voices, queryFn: () => unwrap(api.GET("/api/voices")), ...forever });
export const usePresets = () =>
  useQuery({ queryKey: ekeys.presets, queryFn: () => unwrap(api.GET("/api/presets")), ...forever });

const ws = (slug: string) => ({ params: { path: { slug } } });
const emp = (slug: string, employee_id: string) => ({ params: { path: { slug, employee_id } } });

export const useEmployees = (slug: string) =>
  useQuery({
    queryKey: ekeys.employees(slug),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/employees", ws(slug))),
  });

export const useEmployee = (slug: string, id: string) =>
  useQuery({
    queryKey: ekeys.employee(slug, id),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/employees/{employee_id}", emp(slug, id))),
  });

export const usePreview = (slug: string, id: string, enabled = true) =>
  useQuery({
    queryKey: ekeys.preview(slug, id),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/employees/{employee_id}/preview", emp(slug, id))),
    enabled,
  });

export const useVersions = (slug: string, id: string) =>
  useQuery({
    queryKey: ekeys.versions(slug, id),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/employees/{employee_id}/versions", emp(slug, id))),
  });

export const useVersion = (slug: string, id: string, version: number | null) =>
  useQuery({
    queryKey: ekeys.version(slug, id, version ?? 0),
    queryFn: () =>
      unwrap(
        api.GET("/api/w/{slug}/employees/{employee_id}/versions/{version}", {
          params: { path: { slug, employee_id: id, version: version ?? 0 } },
        }),
      ),
    enabled: version !== null,
    staleTime: Infinity, // versions are immutable
  });

export const useProfile = (slug: string) =>
  useQuery({
    queryKey: ekeys.profile(slug),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/profile", ws(slug))),
  });

export const useConversations = (slug: string, employeeId?: string) =>
  useQuery({
    queryKey: ekeys.conversations(slug, employeeId),
    queryFn: () =>
      unwrap(
        api.GET("/api/w/{slug}/conversations", {
          params: { path: { slug }, query: { employee_id: employeeId, limit: 100 } },
        }),
      ),
  });

export const useConversation = (slug: string, id: string) =>
  useQuery({
    queryKey: ekeys.conversation(slug, id),
    queryFn: () =>
      unwrap(
        api.GET("/api/w/{slug}/conversations/{conversation_id}", {
          params: { path: { slug, conversation_id: id } },
        }),
      ),
  });

export const useAppointments = (slug: string) =>
  useQuery({
    queryKey: ekeys.appointments(slug),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/appointments", ws(slug))),
  });

export const useMessages = (slug: string) =>
  useQuery({
    queryKey: ekeys.messages(slug),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/messages", ws(slug))),
  });

/** Mutations on one employee; each keeps the cached employee in sync. */
export function useEmployeeActions(slug: string, id: string) {
  const qc = useQueryClient();
  const settle = (data?: Employee) => {
    if (data) qc.setQueryData(ekeys.employee(slug, id), data);
    qc.invalidateQueries({ queryKey: ekeys.employees(slug), exact: true });
    qc.invalidateQueries({ queryKey: ekeys.preview(slug, id) });
  };
  const path = emp(slug, id);
  return {
    save: useMutation({
      mutationFn: (body: Schemas["EmployeePatch"]) =>
        unwrap(api.PATCH("/api/w/{slug}/employees/{employee_id}", { ...path, body })),
      onSuccess: settle,
    }),
    publish: useMutation({
      mutationFn: (notes: string) =>
        unwrap(
          api.POST("/api/w/{slug}/employees/{employee_id}/publish", {
            ...path,
            body: { notes: notes || null },
          }),
        ),
      onSuccess: (data) => {
        settle(data);
        qc.invalidateQueries({ queryKey: ekeys.versions(slug, id) });
      },
    }),
    restore: useMutation({
      mutationFn: (version: number) =>
        unwrap(
          api.POST("/api/w/{slug}/employees/{employee_id}/versions/{version}/restore", {
            params: { path: { slug, employee_id: id, version } },
          }),
        ),
      onSuccess: settle,
    }),
    remove: useMutation({
      mutationFn: () => unwrap(api.DELETE("/api/w/{slug}/employees/{employee_id}", path)),
      onSuccess: () => {
        qc.removeQueries({ queryKey: ekeys.employee(slug, id) });
        qc.invalidateQueries({ queryKey: ekeys.employees(slug), exact: true });
      },
    }),
  };
}

// ---- formatting -----------------------------------------------------------------------
export function formatDuration(startIso: string, endIso?: string | null): string {
  if (!endIso) return "—";
  const s = Math.max(0, Math.round((Date.parse(endIso) - Date.parse(startIso)) / 1000));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

export const OUTCOME_LABEL: Record<string, string> = {
  booked: "Booked",
  cancelled: "Cancelled",
  message: "Message taken",
  lead: "Lead captured",
  transferred: "Transferred",
  answered: "Answered",
  no_answer: "No answer",
};
