"use client";

import { Plus, X } from "lucide-react";
import { useId, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, Label, NativeSelect, Textarea } from "@/components/ui/input";
import { Switch } from "@/components/ui/misc";
import {
  AFTER_HOURS,
  defaultSkill,
  getSkill,
  LANGUAGES,
  LEAD_FIELDS,
  PROVIDERS,
  setSkill,
  SKILL_META,
  SKILL_TYPES,
  TONES,
  useVoices,
  type EmployeeConfig,
  type LLMSettings,
  type Persona,
  type Rules,
  type Skill,
  type SkillOf,
  type SkillType,
} from "@/lib/employees";
import { cn } from "@/lib/utils";

type EditorProps = {
  value: EmployeeConfig;
  onChange: (cfg: EmployeeConfig) => void;
  disabled?: boolean;
};

/** An editable list of short strings, one input per item. */
export function ListEditor({
  value,
  onChange,
  placeholder,
  addLabel = "Add",
  disabled,
  label,
}: {
  value: string[];
  onChange: (v: string[]) => void;
  placeholder?: string;
  addLabel?: string;
  disabled?: boolean;
  label: string;
}) {
  return (
    <div className="grid gap-2">
      {value.map((item, i) => (
        <div key={i} className="flex gap-2">
          <Input
            aria-label={`${label} ${i + 1}`}
            value={item}
            placeholder={placeholder}
            disabled={disabled}
            onChange={(e) => onChange(value.map((v, j) => (j === i ? e.target.value : v)))}
          />
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={`Remove ${label.toLowerCase()} ${i + 1}`}
            disabled={disabled}
            onClick={() => onChange(value.filter((_, j) => j !== i))}
          >
            <X />
          </Button>
        </div>
      ))}
      {!disabled && (
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="justify-self-start"
          onClick={() => onChange([...value, ""])}
        >
          <Plus /> {addLabel}
        </Button>
      )}
    </div>
  );
}

function Section({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        {description && <CardDescription>{description}</CardDescription>}
      </CardHeader>
      <CardContent className="grid gap-4">{children}</CardContent>
    </Card>
  );
}

// ---- persona ----------------------------------------------------------------------------
export function PersonaEditor({ value, onChange, disabled }: EditorProps) {
  const id = useId();
  const voices = useVoices();
  const p = value.persona;
  const set = (patch: Partial<typeof p>) => onChange({ ...value, persona: { ...p, ...patch } });
  return (
    <Section title="Persona" description="Who callers talk to: name, voice and how they sound.">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Name" htmlFor={`${id}-name`} hint="What the employee calls themselves.">
          <Input
            id={`${id}-name`}
            value={p.name ?? ""}
            maxLength={40}
            disabled={disabled}
            onChange={(e) => set({ name: e.target.value })}
          />
        </Field>
        <Field label="Voice" htmlFor={`${id}-voice`}>
          <NativeSelect
            id={`${id}-voice`}
            value={p.voice ?? ""}
            disabled={disabled}
            onChange={(e) => set({ voice: e.target.value })}
          >
            {voices.data?.map((v) => (
              <option key={v.id} value={v.id}>
                {v.label}
              </option>
            )) ?? <option value={p.voice}>{p.voice}</option>}
          </NativeSelect>
        </Field>
        <Field label="Language" htmlFor={`${id}-lang`}>
          <NativeSelect
            id={`${id}-lang`}
            value={p.language ?? "en-US"}
            disabled={disabled}
            onChange={(e) => set({ language: e.target.value as Persona["language"] })}
          >
            {LANGUAGES.map((l) => (
              <option key={l.value} value={l.value}>
                {l.label}
              </option>
            ))}
          </NativeSelect>
        </Field>
        <Field label="Tone" htmlFor={`${id}-tone`}>
          <NativeSelect
            id={`${id}-tone`}
            value={p.tone ?? "warm"}
            disabled={disabled}
            onChange={(e) => set({ tone: e.target.value as Persona["tone"] })}
          >
            {TONES.map((t) => (
              <option key={t} value={t}>
                {t[0].toUpperCase() + t.slice(1)}
              </option>
            ))}
          </NativeSelect>
        </Field>
      </div>
      <Field
        label="Greeting"
        htmlFor={`${id}-greeting`}
        hint="The first thing callers hear. {business} and {name} are filled in for you."
      >
        <Textarea
          id={`${id}-greeting`}
          rows={2}
          value={p.greeting ?? ""}
          maxLength={300}
          disabled={disabled}
          onChange={(e) => set({ greeting: e.target.value })}
        />
      </Field>
    </Section>
  );
}

// ---- skills -------------------------------------------------------------------------------
export function SkillsEditor({
  value,
  onChange,
  disabled,
  services,
}: EditorProps & { services: string[] }) {
  return (
    <div className="grid gap-4">
      {SKILL_TYPES.map((type) => (
        <SkillCard key={type} type={type} value={value} onChange={onChange} disabled={disabled} services={services} />
      ))}
    </div>
  );
}

function SkillCard({
  type,
  value,
  onChange,
  disabled,
  services,
}: EditorProps & { type: SkillType; services: string[] }) {
  const id = useId();
  const skill = getSkill(value, type);
  const meta = SKILL_META[type];
  const update = (s: Skill) => onChange(setSkill(value, type, s));
  return (
    <Card className={cn(!skill && "bg-muted/30")}>
      <CardHeader className="flex items-start justify-between gap-4">
        <div className="grid gap-1">
          <CardTitle>
            <label htmlFor={`${id}-on`}>{meta.label}</label>
          </CardTitle>
          <CardDescription>{meta.description}</CardDescription>
        </div>
        <Switch
          id={`${id}-on`}
          checked={!!skill}
          disabled={disabled}
          onCheckedChange={(on) => onChange(setSkill(value, type, on ? defaultSkill(type) : null))}
        />
      </CardHeader>
      {skill && type !== "knowledge" && (
        <CardContent className="grid gap-4 border-t pt-4">
          {skill.type === "booking" && (
            <BookingSettings skill={skill} onChange={update} disabled={disabled} services={services} />
          )}
          {skill.type === "take_message" && (
            <Field label="Urgent when the caller mentions" hint="Messages with these words are flagged urgent.">
              <ListEditor
                label="Keyword"
                value={skill.urgent_keywords ?? []}
                placeholder="e.g. pain, leak, emergency"
                addLabel="Add keyword"
                disabled={disabled}
                onChange={(urgent_keywords) => update({ ...skill, urgent_keywords })}
              />
            </Field>
          )}
          {skill.type === "transfer" && <TransferSettings skill={skill} onChange={update} disabled={disabled} />}
          {skill.type === "lead_capture" && (
            <fieldset className="grid gap-2">
              <legend className="mb-2 text-sm font-medium">Details to collect</legend>
              <div className="grid gap-2 sm:grid-cols-2">
                {Object.entries(LEAD_FIELDS).map(([key, label]) => {
                  const fields = skill.fields ?? [];
                  const on = key === "phone" || fields.includes(key);
                  return (
                    <label key={key} className="flex items-center gap-2 text-sm">
                      <input
                        type="checkbox"
                        className="size-4 accent-primary"
                        checked={on}
                        disabled={disabled || key === "phone"}
                        onChange={(e) =>
                          update({
                            ...skill,
                            fields: e.target.checked ? [...fields, key] : fields.filter((f) => f !== key),
                          })
                        }
                      />
                      {label}
                    </label>
                  );
                })}
              </div>
            </fieldset>
          )}
        </CardContent>
      )}
    </Card>
  );
}

function BookingSettings({
  skill,
  onChange,
  disabled,
  services,
}: {
  skill: SkillOf<"booking">;
  onChange: (s: Skill) => void;
  disabled?: boolean;
  services: string[];
}) {
  const id = useId();
  const chosen = skill.services ?? [];
  return (
    <>
      <fieldset className="grid gap-2">
        <legend className="mb-1 text-sm font-medium">Services it can book</legend>
        {services.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No bookable services yet. Add them in the business profile.
          </p>
        ) : (
          <>
            <p className="text-xs text-muted-foreground">None selected means every bookable service.</p>
            <div className="grid gap-2 sm:grid-cols-2">
              {services.map((name) => (
                <label key={name} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    className="size-4 accent-primary"
                    checked={chosen.includes(name)}
                    disabled={disabled}
                    onChange={(e) =>
                      onChange({
                        ...skill,
                        services: e.target.checked ? [...chosen, name] : chosen.filter((s) => s !== name),
                      })
                    }
                  />
                  {name}
                </label>
              ))}
            </div>
          </>
        )}
      </fieldset>
      <div className="flex flex-wrap gap-6">
        <div className="flex items-center gap-2">
          <Switch
            id={`${id}-cancel`}
            checked={skill.allow_cancel ?? true}
            disabled={disabled}
            onCheckedChange={(allow_cancel) => onChange({ ...skill, allow_cancel })}
          />
          <Label htmlFor={`${id}-cancel`}>Can cancel</Label>
        </div>
        <div className="flex items-center gap-2">
          <Switch
            id={`${id}-resched`}
            checked={skill.allow_reschedule ?? true}
            disabled={disabled}
            onCheckedChange={(allow_reschedule) => onChange({ ...skill, allow_reschedule })}
          />
          <Label htmlFor={`${id}-resched`}>Can reschedule</Label>
        </div>
      </div>
    </>
  );
}

function TransferSettings({
  skill,
  onChange,
  disabled,
}: {
  skill: SkillOf<"transfer">;
  onChange: (s: Skill) => void;
  disabled?: boolean;
}) {
  const targets = skill.targets ?? [];
  const setTarget = (i: number, patch: Partial<(typeof targets)[number]>) =>
    onChange({ ...skill, targets: targets.map((t, j) => (j === i ? { ...t, ...patch } : t)) });
  return (
    <>
      <fieldset className="grid gap-2">
        <legend className="mb-1 text-sm font-medium">Who to transfer to</legend>
        {targets.length === 0 && (
          <p className="text-sm text-muted-foreground">Add at least one person or team to transfer to.</p>
        )}
        {targets.map((t, i) => (
          <div key={i} className="flex gap-2">
            <Input
              aria-label={`Transfer target ${i + 1} name`}
              placeholder="Front desk"
              value={t.label}
              disabled={disabled}
              onChange={(e) => setTarget(i, { label: e.target.value })}
            />
            <Input
              aria-label={`Transfer target ${i + 1} number`}
              placeholder="Extension or +15551234567"
              value={t.number}
              disabled={disabled}
              onChange={(e) => setTarget(i, { number: e.target.value })}
            />
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label={`Remove transfer target ${i + 1}`}
              disabled={disabled}
              onClick={() => onChange({ ...skill, targets: targets.filter((_, j) => j !== i) })}
            >
              <X />
            </Button>
          </div>
        ))}
        {!disabled && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="justify-self-start"
            onClick={() => onChange({ ...skill, targets: [...targets, { label: "", number: "" }] })}
          >
            <Plus /> Add person or team
          </Button>
        )}
      </fieldset>
      <Field label="Transfer when">
        <ListEditor
          label="Transfer condition"
          value={skill.when ?? []}
          placeholder="the caller asks for a person"
          addLabel="Add condition"
          disabled={disabled}
          onChange={(when) => onChange({ ...skill, when })}
        />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Press 0 for" hint="Callers can press 0 at any time to reach this person.">
          <NativeSelect
            aria-label="Press 0 for"
            value={skill.press_zero ?? ""}
            disabled={disabled}
            onChange={(e) => onChange({ ...skill, press_zero: e.target.value || null })}
          >
            <option value="">Off</option>
            {targets
              .filter((t) => t.label.trim())
              .map((t) => (
                <option key={t.label} value={t.label}>
                  {t.label}
                </option>
              ))}
          </NativeSelect>
        </Field>
        <Field label="Ring for (seconds)" hint="If nobody answers, the caller comes back to the employee.">
          <Input
            aria-label="Ring for (seconds)"
            type="number"
            min={10}
            max={60}
            value={skill.ring_seconds ?? 25}
            disabled={disabled}
            onChange={(e) =>
              onChange({ ...skill, ring_seconds: Math.min(60, Math.max(10, Number(e.target.value) || 25)) })
            }
          />
        </Field>
      </div>
    </>
  );
}

// ---- rules ----------------------------------------------------------------------------------
export function RulesEditor({ value, onChange, disabled }: EditorProps) {
  const id = useId();
  const r = value.rules;
  const set = (patch: Partial<typeof r>) => onChange({ ...value, rules: { ...r, ...patch } });
  const llm = value.llm;
  return (
    <div className="grid gap-4">
      <Section title="Guardrails" description="Plain-language rules the employee always follows.">
        <Field label="Never">
          <ListEditor
            label="Never rule"
            value={r.never ?? []}
            placeholder="give medical advice"
            addLabel="Add rule"
            disabled={disabled}
            onChange={(never) => set({ never })}
          />
        </Field>
        <Field label="Always">
          <ListEditor
            label="Always rule"
            value={r.always ?? []}
            placeholder="confirm the caller's phone number"
            addLabel="Add rule"
            disabled={disabled}
            onChange={(always) => set({ always })}
          />
        </Field>
        <Field label="Escalate when" hint="The employee hands off (transfer or message) when these happen.">
          <ListEditor
            label="Escalation"
            value={r.escalate_when ?? []}
            placeholder="the caller is upset"
            addLabel="Add condition"
            disabled={disabled}
            onChange={(escalate_when) => set({ escalate_when })}
          />
        </Field>
      </Section>
      <Section title="Call handling">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="After hours" htmlFor={`${id}-after`} hint="Outside the hours in your business profile.">
            <NativeSelect
              id={`${id}-after`}
              value={r.after_hours ?? "answer_normally"}
              disabled={disabled}
              onChange={(e) => set({ after_hours: e.target.value as Rules["after_hours"] })}
            >
              {AFTER_HOURS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </NativeSelect>
          </Field>
          <Field label="Maximum call length (minutes)" htmlFor={`${id}-max`}>
            <Input
              id={`${id}-max`}
              type="number"
              min={1}
              max={60}
              value={r.max_call_minutes ?? 10}
              disabled={disabled}
              onChange={(e) => set({ max_call_minutes: Number(e.target.value) || 1 })}
            />
          </Field>
          <Field
            label="Check in after silence (seconds)"
            htmlFor={`${id}-silence`}
            hint="Asks “Are you still there?”, then ends the call after a second silence. 0 turns it off."
          >
            <Input
              id={`${id}-silence`}
              type="number"
              min={0}
              max={60}
              value={r.silence_timeout_s ?? 10}
              disabled={disabled}
              onChange={(e) => set({ silence_timeout_s: Math.min(60, Math.max(0, Number(e.target.value) || 0)) })}
            />
          </Field>
        </div>
        <Field
          label="Extra instructions"
          htmlFor={`${id}-extra`}
          hint="Anything else, in your own words. Added to the end of the instructions."
        >
          <Textarea
            id={`${id}-extra`}
            rows={3}
            maxLength={2000}
            value={r.extra_instructions ?? ""}
            disabled={disabled}
            onChange={(e) => set({ extra_instructions: e.target.value })}
          />
        </Field>
      </Section>
      <Section title="Model" description="The language model behind this employee.">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Provider" htmlFor={`${id}-provider`}>
            <NativeSelect
              id={`${id}-provider`}
              value={llm.provider ?? "anthropic"}
              disabled={disabled}
              onChange={(e) => onChange({ ...value, llm: { ...llm, provider: e.target.value as LLMSettings["provider"] } })}
            >
              {PROVIDERS.map((p) => (
                <option key={p.value} value={p.value}>
                  {p.label}
                </option>
              ))}
            </NativeSelect>
          </Field>
          <Field label="Model" htmlFor={`${id}-model`} hint="Leave empty for the provider's default.">
            <Input
              id={`${id}-model`}
              value={llm.model ?? ""}
              placeholder="Default"
              disabled={disabled}
              onChange={(e) => onChange({ ...value, llm: { ...llm, model: e.target.value } })}
            />
          </Field>
        </div>
      </Section>
    </div>
  );
}
