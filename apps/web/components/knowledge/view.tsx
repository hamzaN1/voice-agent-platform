"use client";

import { BookOpen, FileText, Globe, MoreHorizontal, RefreshCw, Search, Trash2, Type, Upload } from "lucide-react";
import { useId, useRef, useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, Textarea } from "@/components/ui/input";
import {
  Dialog,
  EmptyState,
  Menu,
  MenuContent,
  MenuItem,
  MenuTrigger,
  Skeleton,
  Spinner,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/ui/misc";
import { useCurrentWorkspace } from "@/components/workspace/context";
import { PageHeader } from "@/components/workspace/shell";
import { useDocuments, useKnowledgeActions, useSources, type Hit, type Source } from "@/lib/knowledge";
import { atLeast, toastError } from "@/lib/queries";
import { formatDateTime } from "@/lib/utils";

const KIND_ICON = { website: Globe, text: Type, file: FileText } as const;
const STATUS: Record<string, { label: string; variant: "outline" | "success" | "warning" | "destructive" }> = {
  pending: { label: "Queued", variant: "outline" },
  syncing: { label: "Syncing", variant: "warning" },
  ready: { label: "Ready", variant: "success" },
  failed: { label: "Failed", variant: "destructive" },
};

export function KnowledgeView() {
  const ws = useCurrentWorkspace();
  const sources = useSources(ws.slug);
  const canEdit = atLeast(ws.role, "editor");
  const [adding, setAdding] = useState(false);
  const [docsFor, setDocsFor] = useState<Source | null>(null);
  return (
    <>
      <PageHeader
        title="Knowledge"
        description="Websites, documents and notes your employees can look things up in during calls."
        actions={
          canEdit && (
            <Button onClick={() => setAdding(true)}>
              <BookOpen /> Add knowledge
            </Button>
          )
        }
      />
      <div className="grid gap-6 lg:grid-cols-[3fr_2fr]">
        <div className="grid content-start gap-3">
          {sources.isPending ? (
            <Skeleton className="h-40" />
          ) : !sources.data?.length ? (
            <EmptyState
              icon={<BookOpen />}
              title="No knowledge yet"
              action={canEdit && <Button onClick={() => setAdding(true)}>Add your website</Button>}
            >
              Add your website and the employees with the “Answer questions” skill can use every page of it.
            </EmptyState>
          ) : (
            sources.data.map((s) => (
              <SourceRow key={s.id} source={s} canEdit={canEdit} onShowDocs={() => setDocsFor(s)} />
            ))
          )}
        </div>
        <AskBox hasSources={!!sources.data?.some((s) => s.status === "ready")} />
      </div>
      <AddSourceDialog open={adding} onOpenChange={setAdding} />
      <DocumentsDialog source={docsFor} onClose={() => setDocsFor(null)} />
    </>
  );
}

function SourceRow({ source: s, canEdit, onShowDocs }: { source: Source; canEdit: boolean; onShowDocs: () => void }) {
  const ws = useCurrentWorkspace();
  const actions = useKnowledgeActions(ws.slug);
  const Icon = KIND_ICON[s.kind as keyof typeof KIND_ICON] ?? FileText;
  const st = STATUS[s.status] ?? STATUS.pending;
  const busy = s.status === "pending" || s.status === "syncing";
  const docs = Number(s.stats.documents ?? 0);
  return (
    <Card className="flex items-start gap-3 p-4">
      <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-accent text-accent-foreground">
        <Icon className="size-4" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="truncate font-medium">{s.name}</span>
          <Badge variant={st.variant}>
            {busy && <Spinner className="size-3" />} {st.label}
          </Badge>
        </div>
        <div className="mt-0.5 text-xs text-muted-foreground">
          {s.status === "ready" || s.last_synced_at ? (
            <button type="button" className="hover:underline" onClick={onShowDocs}>
              {docs} {docs === 1 ? "document" : "documents"}, {String(s.stats.chunks ?? 0)} {s.stats.chunks === 1 ? "passage" : "passages"}
              {s.last_synced_at && ` · synced ${formatDateTime(s.last_synced_at, ws.timezone)}`}
            </button>
          ) : busy ? (
            s.kind === "website" ? "Reading the site (up to 30 pages)…" : "Indexing…"
          ) : null}
        </div>
        {s.error && <p className="mt-1 text-sm text-destructive">{s.error}</p>}
      </div>
      {canEdit && (
        <Menu>
          <MenuTrigger asChild>
            <Button variant="ghost" size="icon" aria-label={`Actions for ${s.name}`}>
              <MoreHorizontal />
            </Button>
          </MenuTrigger>
          <MenuContent align="end">
            <MenuItem
              disabled={busy}
              onSelect={() => actions.resync.mutate(s.id, { onError: toastError })}
            >
              <RefreshCw /> Sync again
            </MenuItem>
            <MenuItem
              className="text-destructive"
              onSelect={() =>
                actions.remove.mutate(s.id, { onSuccess: () => toast.success(`${s.name} removed`), onError: toastError })
              }
            >
              <Trash2 /> Remove
            </MenuItem>
          </MenuContent>
        </Menu>
      )}
    </Card>
  );
}

function AskBox({ hasSources }: { hasSources: boolean }) {
  const ws = useCurrentWorkspace();
  const id = useId();
  const actions = useKnowledgeActions(ws.slug);
  const [q, setQ] = useState("");
  const [results, setResults] = useState<Hit[] | null>(null);
  return (
    <Card className="self-start">
      <CardHeader>
        <CardTitle>Ask the knowledge base</CardTitle>
        <CardDescription>See what an employee would find for a caller&apos;s question.</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3">
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (q.trim()) actions.search.mutate(q.trim(), { onSuccess: setResults, onError: toastError });
          }}
        >
          <Input
            id={`${id}-q`}
            aria-label="Question"
            placeholder="Do you take Cigna?"
            value={q}
            disabled={!hasSources}
            onChange={(e) => setQ(e.target.value)}
          />
          <Button type="submit" disabled={!hasSources || actions.search.isPending} aria-label="Search">
            {actions.search.isPending ? <Spinner /> : <Search />}
          </Button>
        </form>
        {!hasSources && <p className="text-sm text-muted-foreground">Add a source to try it.</p>}
        {results && results.length === 0 && <p className="text-sm text-muted-foreground">Nothing found.</p>}
        <ol className="grid gap-2">
          {results?.map((h, i) => (
            <li key={i} className="rounded-lg border p-3 text-sm">
              <div className="mb-1 flex items-center justify-between gap-2 text-xs text-muted-foreground">
                <span className="truncate font-medium text-foreground">{h.title || h.url}</span>
                <span className="tabular-nums">{h.score.toFixed(2)}</span>
              </div>
              <p className="line-clamp-5 whitespace-pre-line">{h.text}</p>
              {h.url.startsWith("http") && (
                <a className="mt-1 block truncate text-xs text-primary hover:underline" href={h.url} target="_blank" rel="noreferrer">
                  {h.url}
                </a>
              )}
            </li>
          ))}
        </ol>
      </CardContent>
    </Card>
  );
}

export function AddSourceDialog({
  open,
  onOpenChange,
  defaultTab = "website",
  draftByDefault = false,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  defaultTab?: "website" | "text" | "file";
  draftByDefault?: boolean;
}) {
  const ws = useCurrentWorkspace();
  const id = useId();
  const actions = useKnowledgeActions(ws.slug);
  const [url, setUrl] = useState("");
  const [draft, setDraft] = useState(draftByDefault);
  const [name, setName] = useState("");
  const [text, setText] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const done = (msg: string) => {
    toast.success(msg);
    setUrl("");
    setName("");
    setText("");
    onOpenChange(false);
  };
  const pending = actions.addWebsite.isPending || actions.addText.isPending || actions.upload.isPending;
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Add knowledge">
      <Tabs defaultValue={defaultTab}>
        <TabsList className="mb-4">
          <TabsTrigger value="website">
            <Globe className="mr-1 inline size-4" /> Website
          </TabsTrigger>
          <TabsTrigger value="text">
            <Type className="mr-1 inline size-4" /> Text
          </TabsTrigger>
          <TabsTrigger value="file">
            <Upload className="mr-1 inline size-4" /> File
          </TabsTrigger>
        </TabsList>
        <TabsContent value="website">
          <form
            className="grid gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              actions.addWebsite.mutate(
                { url, draft_profile: draft },
                {
                  onSuccess: () =>
                    done(draft ? "Reading your site. The profile draft appears on the Business profile page." : "Reading your site"),
                  onError: toastError,
                },
              );
            }}
          >
            <Field label="Website address" htmlFor={`${id}-url`} hint="Up to 30 pages on the same site, respecting robots.txt.">
              <Input id={`${id}-url`} placeholder="www.example.com" value={url} required onChange={(e) => setUrl(e.target.value)} />
            </Field>
            <label className="flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                className="mt-0.5 size-4 accent-primary"
                checked={draft}
                onChange={(e) => setDraft(e.target.checked)}
              />
              <span>
                Also draft my business profile from it
                <span className="block text-xs text-muted-foreground">
                  Hours, services, policies and FAQs, for you to review before anything changes.
                </span>
              </span>
            </label>
            <Button type="submit" disabled={pending || !url.trim()} className="justify-self-end">
              {pending && <Spinner />} Add website
            </Button>
          </form>
        </TabsContent>
        <TabsContent value="text">
          <form
            className="grid gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              actions.addText.mutate({ name: name || "Notes", text }, { onSuccess: () => done("Added"), onError: toastError });
            }}
          >
            <Field label="Title" htmlFor={`${id}-name`}>
              <Input id={`${id}-name`} placeholder="Pricing notes" value={name} onChange={(e) => setName(e.target.value)} />
            </Field>
            <Field label="Text" htmlFor={`${id}-text`}>
              <Textarea id={`${id}-text`} rows={8} value={text} required onChange={(e) => setText(e.target.value)} />
            </Field>
            <Button type="submit" disabled={pending || !text.trim()} className="justify-self-end">
              {pending && <Spinner />} Add text
            </Button>
          </form>
        </TabsContent>
        <TabsContent value="file">
          <div className="grid gap-4">
            <p className="text-sm text-muted-foreground">PDF, Markdown, text, HTML or CSV, up to 5 MB.</p>
            <input
              ref={fileRef}
              type="file"
              aria-label="File"
              accept=".pdf,.txt,.md,.markdown,.html,.htm,.csv"
              className="text-sm file:mr-3 file:rounded-md file:border file:bg-card file:px-3 file:py-1.5 file:text-sm"
            />
            <Button
              className="justify-self-end"
              disabled={pending}
              onClick={() => {
                const f = fileRef.current?.files?.[0];
                if (!f) return toast.error("Choose a file first");
                actions.upload.mutate(f, { onSuccess: () => done(`${f.name} added`), onError: toastError });
              }}
            >
              {pending && <Spinner />} Upload
            </Button>
          </div>
        </TabsContent>
      </Tabs>
    </Dialog>
  );
}

function DocumentsDialog({ source, onClose }: { source: Source | null; onClose: () => void }) {
  const ws = useCurrentWorkspace();
  const docs = useDocuments(ws.slug, source?.id ?? null);
  return (
    <Dialog open={!!source} onOpenChange={(o) => !o && onClose()} title={source?.name ?? ""} description="What was read and indexed.">
      {docs.isPending ? (
        <Skeleton className="h-32" />
      ) : (
        <ul className="max-h-[60vh] divide-y overflow-auto text-sm">
          {docs.data?.map((d) => (
            <li key={d.id} className="flex items-center gap-3 py-2">
              <div className="min-w-0 flex-1">
                <div className="truncate font-medium">{d.title || d.url}</div>
                <div className="truncate text-xs text-muted-foreground">{d.url}</div>
              </div>
              <span className="shrink-0 text-xs tabular-nums text-muted-foreground">{d.chunks} {d.chunks === 1 ? "passage" : "passages"}</span>
            </li>
          ))}
        </ul>
      )}
    </Dialog>
  );
}
