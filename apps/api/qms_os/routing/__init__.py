"""The rules router after the policy gates (MVP-4 slice 5; ADR 0011 (i); R-134 A, R-145). Mode ``test``; Laya is not
installed (the *Scope statement* approves no external decision-routing integration).

- ``gates.py``: the ordered policy gates ``gates/1`` that run first; a request a gate refuses never reaches the router.
- ``rules.py``: the versioned rule set ``route/1`` (deterministic, no model) giving a typed route.
- ``service.py``: ``decide``, the gates then the rules, audited without the request's text.

A route is advice to the channel that asked: it grants, approves, assigns, creates or sends nothing, and it never
changes what its asker may read (retrieval still uses the asker's own access set)."""
