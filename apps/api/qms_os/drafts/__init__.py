"""External message drafts, human review and the outbox (MVP-4 slice 7; ADR 0011 (k); R-136 A, R-147). Synthetic only.

``service.py`` writes drafts (mode ``test``): a person or their agent writes a draft; only that person, signed in with a
fresh step-up, approves its exact digest (writing its one outbox row in the same transaction) or discards it.
``outbox.py`` delivers approved outbox rows through a sender, and the only sender is ``simulated``: it records the
delivery once per idempotency key and opens no connection. Nothing leaves the host. The audit module's
``notifications`` is a separate record and is not touched."""
