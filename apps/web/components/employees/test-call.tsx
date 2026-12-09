"use client";

import { useQueryClient } from "@tanstack/react-query";
import { Mic, MicOff, Phone, PhoneOff, Wrench } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { NativeSelect } from "@/components/ui/input";
import { api, unwrap } from "@/lib/api/client";
import type { Employee } from "@/lib/employees";
import { cn } from "@/lib/utils";

type Phase = "idle" | "connecting" | "live" | "ended" | "error";
type Line =
  | { kind: "user" | "assistant"; text: string }
  | { kind: "tool"; name: string; ok: boolean; ms: number; result: unknown };
type TurnEvent = { idx: number; ttfa_ms: number | null; interrupted?: boolean };
type LiveEvent =
  | { type: "transcript"; role: "user" | "assistant"; text: string }
  | ({ type: "turn" } & TurnEvent)
  | { type: "tool"; name: string; ok: boolean; ms: number; result: unknown }
  | { type: "ended"; end_reason?: string; outcome?: string };

/** Wait until ICE candidates are in the SDP (the voice server doesn't trickle). */
function iceGathered(pc: RTCPeerConnection, timeoutMs: number) {
  if (pc.iceGatheringState === "complete") return Promise.resolve();
  return new Promise<void>((resolve) => {
    const done = () => {
      pc.removeEventListener("icegatheringstatechange", check);
      resolve();
    };
    const check = () => pc.iceGatheringState === "complete" && done();
    pc.addEventListener("icegatheringstatechange", check);
    setTimeout(done, timeoutMs);
  });
}

function describeError(e: unknown): string {
  if (e instanceof DOMException && e.name === "NotAllowedError") {
    return "Microphone access was blocked. Allow it in the browser's address bar and try again.";
  }
  if (e instanceof DOMException && e.name === "NotFoundError") return "No microphone was found.";
  return e instanceof Error ? e.message : "The call could not be started.";
}

export function TestCall({ slug, employee, dirty }: { slug: string; employee: Employee; dirty: boolean }) {
  const qc = useQueryClient();
  const [phase, setPhase] = useState<Phase>("idle");
  const [error, setError] = useState<string | null>(null);
  const [lines, setLines] = useState<Line[]>([]);
  const [turns, setTurns] = useState<TurnEvent[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<string | null>(null);
  const [muted, setMuted] = useState(false);
  const [target, setTarget] = useState<"draft" | "published">("draft");
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [now, setNow] = useState(0);
  const audioRef = useRef<HTMLAudioElement>(null);
  const transcriptRef = useRef<HTMLDivElement>(null);
  const session = useRef<{ pc?: RTCPeerConnection; stream?: MediaStream; es?: EventSource }>({});

  const stopMedia = useCallback(() => {
    const { pc, stream } = session.current;
    stream?.getTracks().forEach((t) => t.stop());
    pc?.close();
    session.current.pc = undefined;
    session.current.stream = undefined;
  }, []);

  const stopAll = useCallback(() => {
    stopMedia();
    session.current.es?.close();
    session.current.es = undefined;
  }, [stopMedia]);

  useEffect(() => stopAll, [stopAll]); // leaving the page hangs up

  useEffect(() => {
    if (phase !== "live") return;
    const t = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(t);
  }, [phase]);

  useEffect(() => {
    transcriptRef.current?.scrollTo({ top: transcriptRef.current.scrollHeight, behavior: "smooth" });
  }, [lines]);

  const follow = (cid: string) => {
    const es = new EventSource(`/api/w/${slug}/conversations/${cid}/events`);
    session.current.es = es;
    es.onmessage = (m) => {
      const ev = JSON.parse(m.data) as LiveEvent;
      if (ev.type === "transcript") setLines((l) => [...l, { kind: ev.role, text: ev.text }]);
      else if (ev.type === "tool")
        setLines((l) => [...l, { kind: "tool", name: ev.name, ok: ev.ok, ms: ev.ms, result: ev.result }]);
      else if (ev.type === "turn") setTurns((t) => [...t, ev]);
      else if (ev.type === "ended") {
        setOutcome(ev.outcome ?? null);
        setPhase("ended");
        stopAll();
        qc.invalidateQueries({ queryKey: ["ws", slug, "conversations"] });
      }
    };
  };

  const start = async () => {
    setError(null);
    setLines([]);
    setTurns([]);
    setOutcome(null);
    setConversationId(null);
    setMuted(false);
    setPhase("connecting");
    try {
      const tok = await unwrap(
        api.POST("/api/w/{slug}/employees/{employee_id}/test-call", {
          params: { path: { slug, employee_id: employee.id } },
          body: { target },
        }),
      );
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      const pc = new RTCPeerConnection();
      session.current.pc = pc;
      session.current.stream = stream;
      stream.getTracks().forEach((t) => pc.addTrack(t, stream));
      pc.ontrack = (e) => {
        if (audioRef.current) audioRef.current.srcObject = e.streams[0] ?? new MediaStream([e.track]);
      };
      pc.onconnectionstatechange = () => {
        if (pc.connectionState === "connected") {
          setStartedAt(Date.now());
          setNow(Date.now());
          setPhase("live");
        } else if (pc.connectionState === "failed") {
          setError("The audio connection failed.");
          setPhase("error");
          stopAll();
        }
      };
      await pc.setLocalDescription(await pc.createOffer());
      await iceGathered(pc, 2000);
      const local = pc.localDescription!;
      const res = await fetch(tok.offer_url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: tok.token, sdp: local.sdp, type: local.type }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        const detail = typeof body.detail === "string" ? body.detail : `Voice server error (${res.status})`;
        throw new Error(
          res.status === 503 ? `${detail}. Add the keys to .env and restart the voice service.` : detail,
        );
      }
      await pc.setRemoteDescription({ sdp: body.sdp, type: body.type });
      setConversationId(body.conversation_id);
      follow(body.conversation_id);
    } catch (e) {
      stopAll();
      setError(describeError(e));
      setPhase("error");
    }
  };

  const hangUp = () => {
    stopMedia(); // the server notices, ends the call and sends "ended"
    setPhase("ended");
    const es = session.current.es;
    setTimeout(() => es?.close(), 5000);
  };

  const toggleMute = () => {
    const next = !muted;
    session.current.stream?.getAudioTracks().forEach((t) => (t.enabled = !next));
    setMuted(next);
  };

  const measured = turns.filter((t) => t.ttfa_ms != null && !t.interrupted && t.idx > 0);
  const avg = measured.length
    ? Math.round(measured.reduce((a, t) => a + (t.ttfa_ms ?? 0), 0) / measured.length)
    : null;
  const elapsed = startedAt ? Math.max(0, Math.floor((now - startedAt) / 1000)) : 0;
  const inCall = phase === "connecting" || phase === "live";

  return (
    <div className="grid gap-4 lg:grid-cols-[20rem_1fr]">
      <Card className="self-start">
        <CardHeader>
          <CardTitle>Test call</CardTitle>
          <CardDescription>Talk to {employee.name} through your browser&apos;s microphone.</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4">
          <label className="grid gap-1.5 text-sm">
            <span className="font-medium">Version</span>
            <NativeSelect
              value={target}
              disabled={inCall}
              onChange={(e) => setTarget(e.target.value as "draft" | "published")}
            >
              <option value="draft">Draft (last saved)</option>
              {employee.published_version && (
                <option value="published">Live version {employee.published_version}</option>
              )}
            </NativeSelect>
          </label>
          {dirty && target === "draft" && (
            <p className="text-xs text-muted-foreground">You have unsaved changes; the test uses the last saved draft.</p>
          )}
          <div className="flex flex-col items-center gap-3 rounded-lg bg-muted/50 py-6">
            <div
              className={cn(
                "grid size-16 place-items-center rounded-full bg-primary/15 text-2xl font-semibold text-primary",
                phase === "live" && "ring-4 ring-primary/30 motion-safe:animate-pulse",
              )}
            >
              {employee.name.slice(0, 1).toUpperCase()}
            </div>
            <div className="text-sm text-muted-foreground" aria-live="polite">
              {phase === "idle" && "Ready"}
              {phase === "connecting" && "Connecting…"}
              {phase === "live" &&
                `In call · ${Math.floor(elapsed / 60)}:${String(elapsed % 60).padStart(2, "0")}`}
              {phase === "ended" && "Call ended"}
              {phase === "error" && "Couldn't connect"}
            </div>
            <div className="flex gap-2">
              {inCall ? (
                <>
                  <Button
                    variant="outline"
                    size="icon"
                    onClick={toggleMute}
                    disabled={phase !== "live"}
                    aria-label={muted ? "Unmute" : "Mute"}
                    aria-pressed={muted}
                  >
                    {muted ? <MicOff /> : <Mic />}
                  </Button>
                  <Button variant="destructive" onClick={hangUp}>
                    <PhoneOff /> Hang up
                  </Button>
                </>
              ) : (
                <Button onClick={start}>
                  <Phone /> {phase === "idle" ? "Start call" : "Call again"}
                </Button>
              )}
            </div>
          </div>
          {error && (
            <p role="alert" className="rounded-md bg-destructive/10 p-3 text-sm text-destructive">
              {error}
            </p>
          )}
          <dl className="grid grid-cols-2 gap-2 text-sm">
            <div className="rounded-md border p-2">
              <dt className="text-xs text-muted-foreground">Response time (avg)</dt>
              <dd className="font-semibold tabular-nums">{avg != null ? `${avg} ms` : "—"}</dd>
            </div>
            <div className="rounded-md border p-2">
              <dt className="text-xs text-muted-foreground">Turns</dt>
              <dd className="font-semibold tabular-nums">{turns.length}</dd>
            </div>
          </dl>
          {phase === "ended" && conversationId && (
            <Button variant="link" className="justify-self-start px-0" asChild>
              <Link href={`/w/${slug}/conversations/${conversationId}`}>
                Open the conversation{outcome ? ` (${outcome})` : ""}
              </Link>
            </Button>
          )}
          <audio ref={audioRef} autoPlay />
        </CardContent>
      </Card>

      <Card className="min-h-80">
        <CardHeader>
          <CardTitle>Live transcript</CardTitle>
          <CardDescription>Each turn appears once it finishes, with the tools it used.</CardDescription>
        </CardHeader>
        <CardContent>
          <div ref={transcriptRef} className="grid max-h-[28rem] gap-2 overflow-y-auto" aria-live="polite">
            {lines.length === 0 && (
              <p className="py-10 text-center text-sm text-muted-foreground">
                {inCall ? "Listening…" : "Start a call and say hello."}
              </p>
            )}
            {lines.map((l, i) =>
              l.kind === "tool" ? (
                <div key={i} className="flex items-center gap-2 text-xs text-muted-foreground">
                  <Wrench className="size-3.5" />
                  <code>{l.name}</code>
                  <Badge variant={l.ok ? "success" : "destructive"}>{l.ok ? "ok" : "error"}</Badge>
                  <span className="tabular-nums">{l.ms} ms</span>
                </div>
              ) : (
                <div
                  key={i}
                  className={cn(
                    "max-w-[85%] rounded-2xl px-3 py-2 text-sm",
                    l.kind === "user"
                      ? "justify-self-end rounded-br-sm bg-primary text-primary-foreground"
                      : "justify-self-start rounded-bl-sm bg-muted",
                  )}
                >
                  {l.text}
                </div>
              ),
            )}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
