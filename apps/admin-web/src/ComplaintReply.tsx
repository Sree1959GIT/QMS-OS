// The reply to a complaint (MVP-4 clean-up slice; ADR 0011 case M9; R-147, R-151, R-163): a person who has a complaint
// open that rests on mail writes the reply to one of its messages (POST /api/v1/complaints/{id}/reply-drafts, a fresh
// step-up). It becomes one of their own message drafts, reviewed under "Message drafts"; nothing is sent. They choose
// which mail evidence it answers, and that evidence's SHA-256 is sent as `in_reply_to`. No attachments in this slice.
// The complaint shows nothing of it: only the person who wrote it is told, once, which draft was saved. The server
// decides who may write one (also whether they can read the message); after a refusal what was typed stays.
import { type FormEvent, useState } from "react";

import { post } from "./api";
import type { Act } from "./digestForm";
import type { Draft } from "./Drafts";
import { Select, typedLines } from "./ui";

const COMPLAINTS = "/api/v1/complaints";

export type MailEvidence = { ref_id: number; sha256: string };

export function ReplyForm({ complaintId, mail, busy, act, onDone }: { complaintId: number; mail: MailEvidence[];
  busy: boolean; act: Act; onDone: (message: string) => void }) {
  const [answers, setAnswers] = useState("");
  const [recipients, setRecipients] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const name = `Draft a reply to complaint ${String(complaintId)}`;
  const chosen = mail.find((m) => String(m.ref_id) === answers);

  async function submit(e: FormEvent) {
    e.preventDefault();
    let draft: Draft | undefined;
    if (await act(async () => {
      draft = await post<Draft>(`${COMPLAINTS}/${String(complaintId)}/reply-drafts`,
        { recipients: typedLines(recipients), subject, body, in_reply_to: chosen?.sha256 });
    })) {
      setAnswers("");
      setRecipients("");
      setSubject("");
      setBody("");
      onDone(`Message draft ${String(draft?.id)} is saved under "Message drafts". Nothing is sent.`);
    }
  }
  return (
    <form aria-label={name} onSubmit={(e) => void submit(e)}>
      <h4>{name}</h4>
      <p>The reply is saved under &quot;Message drafts&quot;, where only you see it and approve or discard it. Nothing is
        sent.</p>
      <Select label="Answers mail message" value={answers} allowNone="(choose)" onChange={setAnswers}
        options={mail.map((m) => ({ value: String(m.ref_id),
          text: `mail_message ${String(m.ref_id)}, SHA-256 ${m.sha256}` }))} />
      <label>Recipients (one address per line)
        <textarea value={recipients} required rows={2} cols={80} onChange={(e) => setRecipients(e.target.value)} />
      </label>
      <label>Subject
        <input value={subject} required maxLength={300} onChange={(e) => setSubject(e.target.value)} /></label>
      <label>Body
        <textarea value={body} required rows={6} cols={80} maxLength={20000} onChange={(e) => setBody(e.target.value)} />
      </label>
      <button type="submit" disabled={busy || chosen === undefined}>Save as message draft</button>
    </form>
  );
}
