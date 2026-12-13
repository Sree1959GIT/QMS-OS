"""Complaint and CAPA records and their transitions (MVP-4 slice 6; ADR 0011 (j); R-135 A, R-146). Mode ``test``;
synthetic only. ``states.py`` is the state machine (pure, importing nothing from QMS OS); ``service.py`` writes the
records, one human transition at a time. The audit module's ``corrective_actions`` is a separate record and is not
touched (joining the two is a later decision)."""
