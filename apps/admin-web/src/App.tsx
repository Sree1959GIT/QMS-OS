// The application shell (MVP-1 slice 10): restores the session on load (GET /api/v1/auth/session), signs in and
// out, shows the step-up dialog when a request needs a fresh authenticator code, and opens one screen at a time.
// The hints from the session only hide the org screens' menu and the authors' workflow buttons; the server decides
// every request (R-68). Each screen loads its data when it opens and keeps nothing after it closes (docs/ROADMAP.md,
// Slice 10 steps). The record screens (MVP-3 slices 7 and 8; R-112, R-122, R-123) are offered to every signed-in
// person: the server decides which rows each person sees and every review or approval. So are the screens for
// complaints, CAPAs, message drafts and a person's own mailbox scopes (MVP-4 slice 12; R-138, R-152, R-163).
import { useCallback, useEffect, useState } from "react";

import { type ApiError, loadSession, type SessionInfo, setStepUpHandler, signOut } from "./api";
import { Access } from "./Access";
import { Agents } from "./Agents";
import { Approvals } from "./Approvals";
import { Connectors, WaitingForMe } from "./Connections";
import { Departments } from "./Departments";
import { Drafts } from "./Drafts";
import { Grants } from "./Grants";
import { Guidelines } from "./Guidelines";
import { MailboxScopes, MyMailboxScopes } from "./MailboxScopes";
import { People } from "./People";
import { Projects } from "./Projects";
import { Proposals } from "./Proposals";
import { Documents, RoleProfiles, SkillVersions } from "./Records";
import { SignIn } from "./SignIn";
import { StepUpDialog } from "./StepUpDialog";
import { Structure } from "./Structure";
import { StructureChanges } from "./StructureChanges";
import { StructureLimits } from "./StructureLimits";
import { ErrorMessage } from "./ui";
import { WorkflowGrants } from "./WorkflowGrants";
import { Capas, Complaints } from "./WorkItems";

type State = { kind: "loading" } | { kind: "signed-out" } | { kind: "signed-in"; session: SessionInfo }
  | { kind: "error"; error: ApiError };

const SCREENS = {
  departments: { title: "Departments", view: Departments },
  people: { title: "People", view: People },
  grants: { title: "Role grants", view: Grants },
  workflowGrants: { title: "Workflow grants", view: WorkflowGrants },
  projects: { title: "Projects", view: Projects },
  access: { title: "Access preview", view: Access },
  agents: { title: "Agents", view: Agents },
  mailboxScopes: { title: "Mailbox scopes", view: MailboxScopes },
};
// the organisation's structure (MVP-4 slice 13b; R-158): offered to org admins and to people who hold a position
const STRUCTURE_SCREENS = {
  structure: { title: "Structure", view: Structure },
  structureChanges: { title: "Structure changes", view: StructureChanges },
  structureLimits: { title: "Time limits and holidays", view: StructureLimits },
};
// technical connections (MVP-4 slice 14a; R-160): the IT admin's connectors, and what waits for a person who holds or
// stands in for a position
const CONNECTION_SCREENS = {
  connectors: { title: "Connectors", view: Connectors, hint: "account_admin" },
  waitingForMe: { title: "Waiting for me", view: WaitingForMe, hint: "connection_approver" },
} as const;
// the workflow screens (slice steps 10e and 10f, guidelines in commit F); `author` hides the button from people who
// are not authors (a hint)
const WORKFLOW_SCREENS = {
  guidelines: { title: "Guidelines", view: Guidelines, author: true },
  proposals: { title: "Proposals", view: Proposals, author: true },
  approvals: { title: "Approval inbox", view: Approvals, author: false },
};
// the record screens (MVP-3 slices 7 and 8): lists and details, and on a record the review and approve actions
const RECORD_SCREENS = {
  documents: { title: "Documents", view: Documents },
  skillVersions: { title: "Skill versions", view: SkillVersions },
  roleProfiles: { title: "Role profiles", view: RoleProfiles },
};
// the MVP-4 screens (slice 12): complaints and CAPAs with their actions, the person's own message drafts to review, and
// the scopes of the person's own mailbox
const MESSAGE_SCREENS = {
  complaints: { title: "Complaints", view: Complaints },
  capas: { title: "CAPAs", view: Capas },
  drafts: { title: "Message drafts", view: Drafts },
  myMailboxScopes: { title: "My mailbox scopes", view: MyMailboxScopes },
};
type Screen = keyof typeof SCREENS | keyof typeof WORKFLOW_SCREENS | keyof typeof RECORD_SCREENS
  | keyof typeof MESSAGE_SCREENS | keyof typeof STRUCTURE_SCREENS | keyof typeof CONNECTION_SCREENS;
const ALL_SCREENS = { ...SCREENS, ...STRUCTURE_SCREENS, ...CONNECTION_SCREENS, ...WORKFLOW_SCREENS, ...RECORD_SCREENS,
  ...MESSAGE_SCREENS };

export function App() {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [screen, setScreen] = useState<Screen | null>(null);
  const [stepUpPending, setStepUpPending] = useState<((confirmed: boolean) => void) | null>(null);

  const refresh = useCallback(() => {
    loadSession()
      .then((session) => setState(session ? { kind: "signed-in", session } : { kind: "signed-out" }))
      .catch((error: ApiError) => setState({ kind: "error", error }));
  }, []);

  useEffect(() => {
    refresh();
    setStepUpHandler(() => new Promise<boolean>((resolve) => setStepUpPending(() => resolve)));
    return () => setStepUpHandler(null);
  }, [refresh]);

  function stepUpDone(confirmed: boolean) {
    stepUpPending?.(confirmed);
    setStepUpPending(null);
  }

  async function doSignOut() {
    try {
      await signOut();
    } finally {
      setScreen(null);
      setState({ kind: "signed-out" });
    }
  }

  const View = screen ? ALL_SCREENS[screen].view : null;

  return (
    <main>
      <h1>QMS OS Admin</h1>
      <p>Synthetic data only.</p>
      {state.kind === "loading" && <p>Loading…</p>}
      {state.kind === "signed-out" && (
        <>
          <p>Not signed in.</p>
          <SignIn onSignedIn={refresh} />
        </>
      )}
      {state.kind === "signed-in" && (
        <>
          <p>Signed in as {state.session.user.name}.</p>
          <button type="button" onClick={() => void doSignOut()}>Sign out</button>
          {state.session.hints.org_admin && (
            <nav aria-label="Organisation">
              {(Object.keys(SCREENS) as (keyof typeof SCREENS)[]).map((key) => (
                <button key={key} type="button" aria-pressed={screen === key} onClick={() => setScreen(key)}>
                  {SCREENS[key].title}
                </button>
              ))}
            </nav>
          )}
          {(state.session.hints.org_admin || state.session.hints.position_holder) && (
            <nav aria-label="Structure">
              {(Object.keys(STRUCTURE_SCREENS) as (keyof typeof STRUCTURE_SCREENS)[]).map((key) => (
                <button key={key} type="button" aria-pressed={screen === key} onClick={() => setScreen(key)}>
                  {STRUCTURE_SCREENS[key].title}
                </button>
              ))}
            </nav>
          )}
          {(state.session.hints.account_admin || state.session.hints.connection_approver) && (
            <nav aria-label="Technical connections">
              {(Object.keys(CONNECTION_SCREENS) as (keyof typeof CONNECTION_SCREENS)[])
                .filter((key) => state.session.hints[CONNECTION_SCREENS[key].hint])
                .map((key) => (
                  <button key={key} type="button" aria-pressed={screen === key} onClick={() => setScreen(key)}>
                    {CONNECTION_SCREENS[key].title}
                  </button>
                ))}
            </nav>
          )}
          <nav aria-label="Workflow">
            {(Object.keys(WORKFLOW_SCREENS) as (keyof typeof WORKFLOW_SCREENS)[])
              .filter((key) => !WORKFLOW_SCREENS[key].author || state.session.hints.workflow_author)
              .map((key) => (
                <button key={key} type="button" aria-pressed={screen === key} onClick={() => setScreen(key)}>
                  {WORKFLOW_SCREENS[key].title}
                </button>
              ))}
          </nav>
          <nav aria-label="Records">
            {(Object.keys(RECORD_SCREENS) as (keyof typeof RECORD_SCREENS)[]).map((key) => (
              <button key={key} type="button" aria-pressed={screen === key} onClick={() => setScreen(key)}>
                {RECORD_SCREENS[key].title}
              </button>
            ))}
          </nav>
          <nav aria-label="Complaints and messages">
            {(Object.keys(MESSAGE_SCREENS) as (keyof typeof MESSAGE_SCREENS)[]).map((key) => (
              <button key={key} type="button" aria-pressed={screen === key} onClick={() => setScreen(key)}>
                {MESSAGE_SCREENS[key].title}
              </button>
            ))}
          </nav>
          {View && <View key={screen} />}
        </>
      )}
      {state.kind === "error" && <ErrorMessage error={state.error} />}
      {stepUpPending && <StepUpDialog onDone={stepUpDone} />}
    </main>
  );
}
